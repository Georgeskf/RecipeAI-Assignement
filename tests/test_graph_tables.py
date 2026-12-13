"""The knowledge graph tables (Phase 2, Task 7): identity, one edge per fact, provenance."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from scraper.db.models import ChunkRow, Document, KgAlias, KgEdge, KgEvidence, KgNode
from scraper.db.session import session_scope
from tests.test_chunk_store import add_page

pytestmark = pytest.mark.integration

URL = "https://en.wikibooks.org/wiki/Cookbook:Utazi"


@pytest.fixture
def graph(db_engine):
    """utazi -ORIGINATES_IN-> Nigeria, found in one chunk of the Utazi page."""
    doc_id, = add_page(db_engine, url=URL)
    with session_scope(db_engine) as s:
        doc = s.get(Document, doc_id)
        chunk = ChunkRow(document_id=doc_id, page_id=doc.page_id, site_id="wikibooks", url=URL, version=1,
                         scheme="sections", position=0, heading_path=["Utazi"], n_tokens=10, content_hash="h",
                         text="Utazi or arokeke is a plant cultivated in Nigeria.")
        utazi = KgNode(type="Ingredient", name="Utazi", key="utazi")
        nigeria = KgNode(type="Region", name="Nigeria", key="nigeria")
        s.add_all([chunk, utazi, nigeria])
        s.flush()
        s.add(KgAlias(node_id=utazi.id, type="Ingredient", alias="arokeke", key="arokeke"))
        edge = KgEdge(source_id=utazi.id, target_id=nigeria.id, type="ORIGINATES_IN")
        s.add(edge)
        s.flush()
        s.add(KgEvidence(edge_id=edge.id, chunk_id=chunk.id, document_id=doc_id, url=URL, version=1,
                         quote="a plant cultivated in Nigeria", model="qwen2.5:7b-instruct"))
        return {"utazi": utazi.id, "nigeria": nigeria.id, "edge": edge.id, "chunk": chunk.id, "doc": doc_id}


def count(engine, table):
    with session_scope(engine) as s:
        return s.scalar(select(func.count()).select_from(table))


@pytest.mark.parametrize("make", [
    lambda g: KgNode(type="Ingredient", name="UTAZI", key="utazi"),                     # same type and key
    lambda g: KgAlias(node_id=g["nigeria"], type="Ingredient", alias="Arokeke", key="arokeke"),
    lambda g: KgEdge(source_id=g["utazi"], target_id=g["nigeria"], type="ORIGINATES_IN"),
    lambda g: KgEvidence(node_id=g["utazi"], edge_id=g["edge"], chunk_id=g["chunk"], document_id=g["doc"],
                         url=URL, version=1),                                           # both node and edge
    lambda g: KgEvidence(chunk_id=g["chunk"], document_id=g["doc"], url=URL, version=1),  # neither
])
def test_duplicates_and_evidence_without_one_target_are_refused(db_engine, graph, make):
    with pytest.raises(IntegrityError), session_scope(db_engine) as s:
        s.add(make(graph))


def test_the_same_name_in_another_type_is_another_node(db_engine, graph):
    with session_scope(db_engine) as s:
        s.add(KgNode(type="Region", name="Utazi", key="utazi"))
    assert count(db_engine, KgNode) == 3


def test_deleting_a_chunk_deletes_its_evidence_and_a_node_its_edges(db_engine, graph):
    with session_scope(db_engine) as s:
        s.delete(s.get(ChunkRow, graph["chunk"]))
    assert count(db_engine, KgEvidence) == 0 and count(db_engine, KgEdge) == 1   # Task 9 removes the edge
    with session_scope(db_engine) as s:
        s.delete(s.get(KgNode, graph["nigeria"]))
    assert count(db_engine, KgEdge) == 0 and count(db_engine, KgAlias) == 1
