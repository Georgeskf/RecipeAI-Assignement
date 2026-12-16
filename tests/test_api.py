"""The API (Task 5) against a real PostgreSQL test database: login and roles, every endpoint, full-text
search. The queue is replaced by a stand-in, so no RabbitMQ is needed."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from scraper import control
from scraper.api.deps import get_db
from scraper.api.main import app
from scraper.auth import UserStore
from scraper.db.models import (
    Crawl,
    CrawlUrl,
    DeadLetter,
    Document,
    DocumentTable,
    Fetch,
    Link,
    Page,
    RawContent,
)
from scraper.db.session import session_scope
from scraper.search import safe_highlight
from scraper.urls import url_hash

pytestmark = pytest.mark.integration

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
HUMMUS = "https://en.wikibooks.org/wiki/Cookbook:Hummus"
FALAFEL = "https://en.wikibooks.org/wiki/Cookbook:Falafel"
PESTO = "https://eatfresh.org/recipe/cilantro-pesto/"
GONE = "https://en.wikibooks.org/wiki/Cookbook:Old_Chickpea_Stew"


def _para(t):
    return {"type": "paragraph", "text": t}


def _seed(engine) -> dict:
    """A crawl, four pages (hummus with two versions, one removed page), a table, links, fetches and a
    failed job in the dead-letter queue."""
    ids = {}
    with session_scope(engine) as s:
        s.add(Crawl(id="c1", site_id="wikibooks", mode="full", status="finished", max_pages=10,
                    created_at=T0, finished_at=T0 + timedelta(seconds=30)))
        s.flush()
        s.add_all([
            CrawlUrl(crawl_id="c1", url_hash=url_hash(HUMMUS), url=HUMMUS, status="done", outcome="changed",
                     attempts=1, http_status=200),
            CrawlUrl(crawl_id="c1", url_hash=url_hash(FALAFEL), url=FALAFEL, status="done", outcome="new",
                     attempts=1, http_status=200),
            CrawlUrl(crawl_id="c1", url_hash="f" * 40, url="https://en.wikibooks.org/wiki/Broken",
                     status="failed", attempts=4, http_status=500, last_error="HTTP 500"),
        ])
        s.add(DeadLetter(crawl_id="c1", site_id="wikibooks", url_hash="f" * 40,
                         url="https://en.wikibooks.org/wiki/Broken", last_error="HTTP 500", error_kind="http",
                         http_status=500, attempts=4, status="failed", failed_at=T0))
        s.add(RawContent(sha256="a" * 64, html="<html><body><h1>Hummus</h1></body></html>", size=41))
        pages = {}
        for key, site, url, status_ in (("hummus", "wikibooks", HUMMUS, "active"),
                                        ("falafel", "wikibooks", FALAFEL, "active"),
                                        ("pesto", "eatfresh", PESTO, "active"),
                                        ("gone", "wikibooks", GONE, "removed")):
            pages[key] = Page(site_id=site, url_hash=url_hash(url), url=url, status=status_, first_seen_at=T0)
            s.add(pages[key])
        s.flush()
        s.add_all([
            Fetch(page_id=pages["hummus"].id, crawl_id=None, status_code=200, fetched_at=T0, elapsed_ms=120,
                  renderer="http", raw_sha256="a" * 64, outcome="new", etag='"v1"'),
            Fetch(page_id=pages["hummus"].id, crawl_id="c1", status_code=304, fetched_at=T0 + timedelta(hours=1),
                  elapsed_ms=40, renderer="http", raw_sha256=None, outcome="not_modified", etag='"v1"'),
        ])

        def doc(page, version, title, paragraphs, minutes, crawl=None, fields=None):
            blocks = [{"type": "heading", "level": 1, "text": title}] + [_para(p) for p in paragraphs]
            d = Document(page_id=page.id, site_id=page.site_id, url=page.url, version=version, title=title,
                         blocks=blocks, fields=fields or {}, text="\n".join(paragraphs),
                         content_hash=f"{page.id:02d}{version}".ljust(64, "0"),
                         crawled_at=T0 + timedelta(minutes=minutes), crawl_id=crawl)
            s.add(d)
            s.flush()
            page.current_document_id, page.current_version, page.content_hash = d.id, version, d.content_hash
            return d

        ids["hummus_v1"] = doc(pages["hummus"], 1, "Hummus", ["Blend chickpeas with tahini."], 1).id
        hummus_v2 = doc(pages["hummus"], 2, "Hummus",
                        ["Blend chickpeas with tahini.", "Add lemon juice and garlic. <script>alert(1)</script>"],
                        2, crawl="c1", fields={"ingredients": ["chickpeas", "tahini", "lemon"]})
        ids["hummus_v2"] = hummus_v2.id
        s.add(DocumentTable(document_id=hummus_v2.id, position=0, caption="Nutrition", header=["kcal"],
                            rows=[["166"]], n_rows=1, n_cols=1))
        ids["falafel"] = doc(pages["falafel"], 1, "Falafel", ["Fried balls of ground chickpea and herbs."], 3,
                             crawl="c1").id
        ids["pesto"] = doc(pages["pesto"], 1, "Cilantro Pesto", ["Cilantro, garlic and olive oil."], 4).id
        ids["gone"] = doc(pages["gone"], 1, "Old Chickpea Stew", ["A chickpea stew."], 5).id
        s.add_all([
            Link(source_page_id=pages["falafel"].id, target_url=HUMMUS, target_url_hash=url_hash(HUMMUS),
                 text="hummus", internal=True),
            Link(source_page_id=pages["hummus"].id, target_url="https://example.org/tahini",
                 target_url_hash=url_hash("https://example.org/tahini"), text="About tahini", internal=False),
        ])
        ids.update({f"page_{k}": p.id for k, p in pages.items()})
        ids["dead_letter"] = s.query(DeadLetter.id).scalar()
    return ids


@pytest.fixture
def api(db_engine):
    users = UserStore(db_engine)
    users.save("admin", "admin-pw", "admin")
    users.save("viewer", "viewer-pw", "viewer")
    ids = _seed(db_engine)
    app.dependency_overrides[get_db] = lambda: db_engine
    client = TestClient(app)

    def login(username):
        r = client.post("/auth/login", data={"username": username, "password": f"{username}-pw"})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    client.ids, client.admin, client.viewer = ids, login("admin"), login("viewer")
    yield client
    app.dependency_overrides.clear()


# ------------------------------------------------------------------ authentication and roles

def test_login_returns_a_token_with_the_role(api):
    r = api.post("/auth/login", data={"username": "viewer", "password": "viewer-pw"})
    assert r.json()["role"] == "viewer" and r.json()["token_type"] == "bearer"
    assert api.get("/auth/me", headers=api.admin).json() == {"username": "admin", "role": "admin"}


@pytest.mark.parametrize("username, password", [("viewer", "wrong"), ("nobody", "viewer-pw")])
def test_wrong_credentials_are_refused(api, username, password):
    r = api.post("/auth/login", data={"username": username, "password": password})
    assert r.status_code == 401 and r.json()["detail"] == "wrong username or password"


@pytest.mark.parametrize("path", ["/documents", "/search?q=hummus", "/crawls/c1", "/pages/1/raw", "/stats",
                                  "/sites", "/dlq", "/documents/1/chunks", "/search/hybrid?q=hummus",
                                  "/ask/abc"])
def test_every_endpoint_except_health_needs_a_token(api, path):
    assert api.get(path).status_code == 401
    assert api.get(path, headers={"Authorization": "Bearer not-a-token"}).status_code == 401


def test_health_is_public(api, monkeypatch):
    from scraper.api.routes import system
    monkeypatch.setattr(system, "_check", lambda fn: True)
    monkeypatch.setattr(control, "queue_length", lambda: 3)
    monkeypatch.setattr(control, "active_workers", lambda: [{"hostname": "w1"}])
    r = api.get("/health")
    assert r.status_code == 200
    assert r.json() | {} == {"status": "ok", "database": True, "redis": True, "queue": True,
                             "queue_length": 3, "active_workers": 1}


def test_viewer_cannot_use_admin_endpoints(api):
    assert api.post("/crawls", json={"site": "wikibooks"}, headers=api.viewer).status_code == 403
    assert api.get("/dlq", headers=api.viewer).status_code == 403
    assert api.post(f"/dlq/{api.ids['dead_letter']}/retry", headers=api.viewer).status_code == 403


def test_deleted_account_token_stops_working(api, db_engine):
    with db_engine.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE username = 'viewer'"))
    assert api.get("/documents", headers=api.viewer).status_code == 401


# ------------------------------------------------------------------ crawls

def test_admin_starts_a_crawl(api, monkeypatch):
    calls = []

    def fake_start(site, mode, max_pages, store):
        calls.append((site, mode, max_pages))
        return store.create_crawl(site, mode, max_pages or 50)

    monkeypatch.setattr(control, "start_crawl", fake_start)
    r = api.post("/crawls", json={"site": "eatfresh", "mode": "incremental", "max_pages": 5},
                 headers=api.admin)
    assert r.status_code == 201, r.text
    assert calls == [("eatfresh", "incremental", 5)]
    assert r.json()["site"] == "eatfresh" and r.json()["status"] == "running"
    assert api.get(f"/crawls/{r.json()['id']}", headers=api.viewer).status_code == 200


def test_crawl_input_is_validated(api):
    assert api.post("/crawls", json={"site": "nope"}, headers=api.admin).status_code == 404
    assert api.post("/crawls", json={"site": "eatfresh", "mode": "partial"}, headers=api.admin).status_code == 422
    assert api.post("/crawls", json={"site": "eatfresh", "max_pages": 0}, headers=api.admin).status_code == 422


def test_crawl_progress_and_errors(api):
    c = api.get("/crawls/c1", headers=api.viewer).json()
    assert c["progress"] == {"done": 2, "failed": 1, "total": 3}
    assert c["outcomes"] == {"changed": 1, "new": 1}
    assert c["documents_saved"] == 2 and c["dead_letters"] == 1 and c["seconds"] == 30
    assert c["errors"][0]["last_error"] == "HTTP 500" and c["errors"][0]["attempts"] == 4
    assert api.get("/crawls/nope", headers=api.viewer).status_code == 404
    listing = api.get("/crawls?site=wikibooks", headers=api.viewer).json()
    assert listing["total"] == 1 and listing["items"][0]["progress"]["total"] == 3


# ------------------------------------------------------------------ pages and documents

def test_raw_page_with_fetch_details(api):
    r = api.get(f"/pages/{api.ids['page_hummus']}/raw", headers=api.viewer).json()
    assert r["fetch"]["status_code"] == 304                        # the latest fetch ...
    assert r["html"].startswith("<html>") and r["html_size"] == 41  # ... and the last HTML received
    assert [f["status_code"] for f in r["fetches"]] == [304, 200]
    assert api.get("/pages/999999/raw", headers=api.viewer).status_code == 404


def test_documents_list_shows_current_versions_with_filters_and_pages(api):
    r = api.get("/documents", headers=api.viewer).json()
    assert r["total"] == 4                                      # 4 pages, hummus only once (v2)
    assert {d["title"]: d["version"] for d in r["items"]}["Hummus"] == 2
    assert api.get("/documents?site=eatfresh", headers=api.viewer).json()["total"] == 1
    assert api.get("/documents?status=removed", headers=api.viewer).json()["items"][0]["title"] == \
        "Old Chickpea Stew"
    assert api.get("/documents?min_version=2", headers=api.viewer).json()["total"] == 1
    assert api.get("/documents?title=pESTO", headers=api.viewer).json()["total"] == 1
    assert api.get("/documents?title=%25", headers=api.viewer).json()["total"] == 0   # % is not a wildcard
    assert api.get("/documents?has_field=ingredients", headers=api.viewer).json()["total"] == 1
    page2 = api.get("/documents?page=2&page_size=3&sort=title&order=asc", headers=api.viewer).json()
    assert page2["total"] == 4 and [d["title"] for d in page2["items"]] == ["Old Chickpea Stew"]


def test_document_detail(api):
    d = api.get(f"/documents/{api.ids['hummus_v2']}", headers=api.viewer).json()
    assert d["version"] == 2 and d["is_latest"] and d["latest_version"] == 2
    assert d["blocks"][0] == {"type": "heading", "level": 1, "text": "Hummus"}
    assert d["fields"] == {"ingredients": ["chickpeas", "tahini", "lemon"]}
    assert d["tables"][0]["rows"] == [["166"]]
    assert d["links"] == [{"url": "https://example.org/tahini", "text": "About tahini", "internal": False}]
    assert d["linked_from"] == [{"page_id": api.ids["page_falafel"], "url": FALAFEL, "text": "hummus"}]
    old = api.get(f"/documents/{api.ids['hummus_v1']}", headers=api.viewer).json()
    assert old["version"] == 1 and not old["is_latest"]
    assert api.get("/documents/999999", headers=api.viewer).status_code == 404


def test_version_history(api):
    h = api.get(f"/documents/{api.ids['hummus_v1']}/versions", headers=api.viewer).json()
    assert h["current_version"] == 2 and h["url"] == HUMMUS
    v1, v2 = h["versions"]
    assert (v1["version"], v1["blocks_added"], v1["blocks_removed"]) == (1, 2, 0)
    assert (v2["version"], v2["blocks"], v2["blocks_added"], v2["blocks_removed"]) == (2, 3, 1, 0)


def test_document_chunks(api, db_engine):
    from scraper.rag.store import ChunkStore

    url = f"/documents/{api.ids['hummus_v2']}/chunks"
    empty = api.get(url, headers=api.viewer).json()
    assert empty["chunks"] == [] and empty["version"] == 2 and empty["scheme"] == "sections"
    ChunkStore(db_engine).chunk(api.ids["hummus_v2"])
    sections = api.get(url, headers=api.viewer).json()["chunks"]
    windows = api.get(url + "?scheme=windows", headers=api.viewer).json()["chunks"]
    assert sections and windows
    assert sections[0]["heading_path"][0] == "Hummus" and sections[0]["n_tokens"] > 0
    assert api.get(url + "?scheme=other", headers=api.viewer).status_code == 422
    assert api.get("/documents/999999/chunks", headers=api.viewer).status_code == 404


# ------------------------------------------------------------------ full-text search

def test_search_uses_stems_ranks_and_highlights(api):
    r = api.get("/search?q=chickpeas", headers=api.viewer).json()
    titles = [hit["title"] for hit in r["items"]]
    assert r["total"] == 2 and set(titles) == {"Hummus", "Falafel"}   # "chickpeas" also finds "chickpea"
    assert all("<mark>" in hit["snippet"] for hit in r["items"])
    falafel = next(hit for hit in r["items"] if hit["title"] == "Falafel")
    assert "<mark>chickpea</mark>" in falafel["snippet"]


def test_hybrid_search_returns_chunks_with_both_ranks(api, db_engine, monkeypatch):
    from scraper.ai.cache import ModelCache
    from scraper.ai.fake import FakeEmbeddings
    from scraper.db.models import EMBED_DIM
    from scraper.rag import hybrid
    from scraper.rag.chunking import embedding_text
    from scraper.rag.indexing import index_document
    from scraper.rag.store import ChunkStore
    embedder = FakeEmbeddings(dim=EMBED_DIM)
    monkeypatch.setattr(hybrid, "get_embedding_model", lambda settings: embedder)
    for name in ("hummus_v2", "falafel", "pesto"):
        index_document(api.ids[name], store=ChunkStore(db_engine), cache=ModelCache(db_engine), embedder=embedder)
    first = ChunkStore(db_engine).for_document(api.ids["hummus_v2"], "sections")[0]
    hummus_text = embedding_text(first.heading_path, first.text)
    monkeypatch.setattr("scraper.api.routes.search.query_vector",
                        lambda text, cache: embedder.vector(hummus_text))   # the "question" means hummus
    r = api.get("/search/hybrid?q=chickpea&k=5", headers=api.viewer)
    assert r.status_code == 200
    body = r.json()
    top = body["items"][0]
    assert body["mode"] == "hybrid" and body["scheme"] == "sections" and body["seconds"] >= 0
    assert top["document_id"] == api.ids["hummus_v2"] and top["vector_rank"] == 1 and top["keyword_rank"]
    assert top["url"] == HUMMUS and top["version"] == 2 and top["heading_path"][0] == "Hummus"
    keyword = api.get("/search/hybrid?q=chickpea&mode=keyword", headers=api.viewer).json()["items"]
    assert {i["document_id"] for i in keyword} == {api.ids["hummus_v2"], api.ids["falafel"]}
    assert all(i["vector_rank"] is None for i in keyword)
    only = api.get("/search/hybrid?q=chickpea&site=eatfresh", headers=api.viewer).json()["items"]
    assert {i["site"] for i in only} == {"eatfresh"}
    assert api.get("/search/hybrid?q=x&mode=bad", headers=api.viewer).status_code == 422


def test_hybrid_search_without_an_ai_worker_is_503(api, monkeypatch):
    from scraper.rag.query import QueryEmbeddingError

    def no_worker(text, cache):
        raise QueryEmbeddingError("no ai-worker embedded the question within 20 s")
    monkeypatch.setattr("scraper.api.routes.search.query_vector", no_worker)
    r = api.get("/search/hybrid?q=hummus", headers=api.viewer)
    assert r.status_code == 503 and "ai-worker" in r.json()["detail"]
    assert api.get("/search/hybrid?q=hummus&mode=keyword", headers=api.viewer).status_code == 200   # no vector


# ------------------------------------------------------------------ questions (Phase 2)

@pytest.fixture
def answering(api, db_engine, monkeypatch):
    """Index the seed pages with fake models; `publish` answers at once, like an ai-worker would."""
    import json

    from scraper.ai.cache import ModelCache
    from scraper.ai.fake import FakeChat, FakeEmbeddings
    from scraper.db.models import EMBED_DIM
    from scraper.rag.asks import AskStore, run_ask
    from scraper.rag.indexing import index_document
    from scraper.rag.store import ChunkStore

    embedder = FakeEmbeddings(dim=EMBED_DIM)
    chat = FakeChat(lambda prompt: json.dumps(
        {"answer": "Hummus is a dip of chickpeas [1]. Some versions add herbs [9].", "refused": False}))
    for name in ("hummus_v2", "falafel", "pesto"):
        index_document(api.ids[name], store=ChunkStore(db_engine), cache=ModelCache(db_engine),
                       embedder=embedder)
    answered = []

    def publish(ask_id):
        answered.append(ask_id)
        run_ask(ask_id, store=AskStore(db_engine), cache=ModelCache(db_engine), chat=chat, embedder=embedder)
    monkeypatch.setattr("scraper.api.routes.ask.publish", publish)
    monkeypatch.setattr("scraper.api.routes.ask.wait_for_answer", lambda ask_id, seconds: None)
    return answered


def test_ask_returns_a_cited_answer(api, answering):
    r = api.post("/ask", json={"question": "What is hummus?", "k": 3}, headers=api.viewer)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "done" and body["refused"] is False and body["k"] == 3
    assert body["answer"] == "Hummus is a dip of chickpeas [1]. Some versions add herbs."   # [9] removed
    assert body["dropped_citations"] == 1 and len(body["citations"]) == 1 and len(body["sources"]) == 3
    assert body["citations"][0]["n"] == 1 and body["citations"][0]["url"].startswith("https://")
    assert api.get(f"/ask/{body['id']}", headers=api.viewer).json()["answer"] == body["answer"]


def test_ask_without_a_worker_replies_202_and_can_be_polled(api, monkeypatch):
    monkeypatch.setattr("scraper.api.routes.ask.publish", lambda ask_id: None)   # nobody answers
    r = api.post("/ask?wait=0", json={"question": "What is hummus?", "site": "wikibooks"}, headers=api.viewer)
    assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["site"] == "wikibooks"
    assert api.get(f"/ask/{r.json()['id']}", headers=api.viewer).json()["status"] == "queued"
    assert api.get("/ask/nope", headers=api.viewer).status_code == 404


def test_ask_takes_graph_mode_and_rejects_bad_input(api, monkeypatch):
    monkeypatch.setattr("scraper.api.routes.ask.publish", lambda ask_id: None)   # nobody answers
    r = api.post("/ask?wait=0", json={"question": "What is hummus?", "mode": "graph"}, headers=api.viewer)
    assert r.status_code == 202 and api.get(f"/ask/{r.json()['id']}", headers=api.viewer).json()["mode"] == "graph"
    assert api.post("/ask", json={"question": "What is hummus?", "mode": "maps"},
                    headers=api.viewer).status_code == 422
    assert api.post("/ask", json={"question": ""}, headers=api.viewer).status_code == 422
    assert api.post("/ask", json={"question": "What is hummus?", "k": 99}, headers=api.viewer).status_code == 422
    assert api.post("/ask", json={"question": "What is hummus?"}).status_code == 401


def test_a_graph_answer_lists_its_facts_and_passages(api, db_engine):
    from scraper.rag.answer import Answer, Citation
    from scraper.rag.asks import AskStore
    store = AskStore(db_engine)
    ask_id = store.create("What is utazi?", mode="graph")
    store.start(ask_id)
    url = "https://en.wikibooks.org/wiki/Cookbook:Utazi"
    fact = {"n": 1, "kind": "fact", "text": "utazi: scientific name Gongronema latifolium",
            "quote": "Its scientific name is Gongronema latifolium.", "chunk_id": 5, "document_id": 2, "url": url,
            "version": 1, "heading_path": ["Utazi"], "hops": 1, "score": 9.5, "edge_id": None, "node_id": 7}
    passage = {"n": 2, "kind": "passage", "chunk_id": 6, "document_id": 2, "url": url, "version": 1,
               "heading_path": ["Utazi"], "score": 0.03, "keyword_rank": 1, "vector_rank": 2}
    store.finish(ask_id, Answer("Gongronema latifolium [1].", refused=False, sources=[fact, passage],
                                citations=[Citation(1, 5, 2, url, 1, ["Utazi"], None, "utazi: ...")]))
    r = api.get(f"/ask/{ask_id}", headers=api.viewer)
    assert r.status_code == 200
    first, second = r.json()["sources"]
    assert (first["kind"], first["hops"], first["quote"]) == ("fact", 1, fact["quote"])
    assert (second["kind"], second["keyword_rank"]) == ("passage", 1)


def test_search_title_matches_rank_first(api):
    r = api.get("/search?q=hummus", headers=api.viewer).json()
    assert r["items"][0]["title"] == "Hummus"
    assert r["items"][0]["title_highlight"] == "<mark>Hummus</mark>"


def test_search_filters_and_query_syntax(api):
    assert api.get("/search?q=garlic&site=eatfresh", headers=api.viewer).json()["total"] == 1
    assert api.get('/search?q="olive oil"', headers=api.viewer).json()["total"] == 1
    assert api.get("/search?q=chickpea -tahini", headers=api.viewer).json()["items"][0]["title"] == "Falafel"
    assert api.get("/search?q=stew", headers=api.viewer).json()["total"] == 0          # removed page
    assert api.get("/search?q=stew&include_removed=true", headers=api.viewer).json()["total"] == 1
    assert api.get("/search?q=blend", headers=api.viewer).json()["total"] == 1          # v1 not counted again
    assert api.get("/search?q=", headers=api.viewer).status_code == 422


def test_search_snippets_are_html_safe(api):
    hit = api.get("/search?q=lemon", headers=api.viewer).json()["items"][0]
    assert "<script>" not in hit["snippet"]
    # page text is escaped; only our own <mark> tags are HTML
    assert safe_highlight("a < b & \u27e6lemon\u27e7 <img onerror=x>") == \
        "a &lt; b &amp; <mark>lemon</mark> &lt;img onerror=x&gt;"
    assert safe_highlight("Serves: 4\n  Ready in 5 min\n") == "Serves: 4 · Ready in 5 min"


def test_search_uses_the_full_text_index(api, db_engine):
    """The query plan uses the GIN index (sequential scans turned off so the tiny test table counts)."""
    with db_engine.connect() as conn:
        conn.execute(text("SET enable_seqscan = off"))
        plan = "\n".join(r[0] for r in conn.execute(text(
            "EXPLAIN SELECT id FROM documents WHERE search_vector @@ websearch_to_tsquery('english', 'hummus')")))
    assert "ix_documents_search" in plan


# ------------------------------------------------------------------ dead-letter queue, sites, stats

def test_admin_lists_and_retries_dead_letters(api, monkeypatch):
    published = []
    monkeypatch.setattr("scraper.worker.tasks.publish", lambda jobs: published.extend(jobs))
    listing = api.get("/dlq", headers=api.admin).json()
    assert listing["total"] == 1 and listing["items"][0]["attempts"] == 4
    dl = api.ids["dead_letter"]
    r = api.post(f"/dlq/{dl}/retry", headers=api.admin)
    assert r.status_code == 200 and r.json()["status"] == "retried"
    assert [j.url for j in published] == ["https://en.wikibooks.org/wiki/Broken"]
    assert api.post(f"/dlq/{dl}/retry", headers=api.admin).status_code == 409   # only once
    assert api.post("/dlq/999999/retry", headers=api.admin).status_code == 404
    assert api.get("/dlq", headers=api.admin).json()["total"] == 0
    assert api.get("/dlq?status=retried", headers=api.admin).json()["total"] == 1
    assert api.get("/crawls/c1", headers=api.viewer).json()["status"] == "running"   # crawl reopened


def test_failed_index_jobs_share_the_dead_letter_queue(api, db_engine, monkeypatch):
    from scraper.jobs import CrawlStore
    queued = []
    monkeypatch.setattr("scraper.worker.ai_tasks.publish_index_jobs", queued.extend)
    CrawlStore(db_engine).model_job_failed("index", api.ids["hummus_v2"], "Ollama timed out", attempts=5)
    items = api.get("/dlq?job=index", headers=api.admin).json()["items"]
    assert len(items) == 1 and api.get("/dlq", headers=api.admin).json()["total"] == 2
    letter = items[0]
    assert letter["job"] == "index" and letter["document_id"] == api.ids["hummus_v2"]
    assert letter["crawl_id"] is None and letter["url"] == HUMMUS and letter["attempts"] == 5
    r = api.post(f"/dlq/{letter['id']}/retry", headers=api.admin)
    assert r.status_code == 200 and r.json()["job"] == "index"
    assert queued == [api.ids["hummus_v2"]]                     # back to the ai-workers


def test_failed_extract_jobs_are_listed_and_retried(api, db_engine, monkeypatch):
    from scraper.jobs import CrawlStore
    queued = []
    monkeypatch.setattr("scraper.worker.ai_tasks.publish_extract_jobs", queued.extend)
    CrawlStore(db_engine).model_job_failed("extract", api.ids["hummus_v2"], "model never stopped", attempts=5)
    r = api.get("/dlq", headers=api.admin)
    assert r.status_code == 200                                  # an extract job does not break the list
    items = api.get("/dlq?job=extract", headers=api.admin).json()["items"]
    assert len(items) == 1 and items[0]["job"] == "extract" and items[0]["document_id"] == api.ids["hummus_v2"]
    r = api.post(f"/dlq/{items[0]['id']}/retry", headers=api.admin)
    assert r.status_code == 200 and r.json()["job"] == "extract"
    assert queued == [api.ids["hummus_v2"]]


def test_sites_and_stats(api, monkeypatch):
    monkeypatch.setattr(control, "queue_length", lambda: 7)
    monkeypatch.setattr(control, "active_workers", lambda: [{"hostname": "w1", "jobs_done": 3,
                                                             "current_url": None}])
    sites = {s["id"]: s for s in api.get("/sites", headers=api.viewer).json()}
    assert {"wikibooks", "reciperadar", "eatfresh"} <= set(sites)
    assert (sites["wikibooks"]["pages"], sites["wikibooks"]["documents"], sites["wikibooks"]["removed"]) == \
        (3, 3, 1)
    stats = api.get("/stats", headers=api.viewer).json()
    assert stats["queue_length"] == 7 and stats["active_workers"] == 1 and stats["dead_letters"] == 1
    assert stats["workers"][0]["jobs_done"] == 3


def test_api_is_also_served_under_api_prefix(api):
    """The web UI's nginx forwards /api/...: same endpoints, and the docs point to /api."""
    assert api.get("/api/documents", headers=api.viewer).json() == api.get("/documents", headers=api.viewer).json()
    assert api.get("/api/dlq", headers=api.viewer).status_code == 403
    assert "'/api/openapi.json'" in api.get("/api/docs").text
    assert "'/openapi.json'" in api.get("/docs").text
    assert api.get("/api/openapi.json").json()["servers"][0]["url"] == "/api"
    assert api.get("/apis").status_code == 404           # only the exact /api prefix
    flows = api.get("/openapi.json").json()["components"]["securitySchemes"]["OAuth2PasswordBearer"]["flows"]
    assert flows["password"]["tokenUrl"] == "auth/login"  # relative: works under both addresses


def test_openapi_documents_roles(api):
    spec = api.get("/openapi.json").json()
    assert {"/crawls", "/crawls/{crawl_id}", "/pages/{page_id}/raw", "/documents", "/documents/{document_id}",
            "/documents/{document_id}/versions", "/search", "/dlq", "/dlq/{dead_letter_id}/retry",
            "/health", "/search/hybrid", "/ask", "/ask/{ask_id}"} <= set(spec["paths"])
    assert "OAuth2PasswordBearer" in spec["components"]["securitySchemes"]
    assert "security" not in spec["paths"]["/health"]["get"]
    assert "security" in spec["paths"]["/documents"]["get"]


def test_a_question_asks_for_reranking_or_takes_the_default(api, monkeypatch):
    monkeypatch.setattr("scraper.api.routes.ask.publish", lambda ask_id: None)
    off = api.post("/ask?wait=0", json={"question": "What is hummus?", "rerank": False}, headers=api.viewer)
    on = api.post("/ask?wait=0", json={"question": "What is hummus?", "rerank": True}, headers=api.viewer)
    assert (off.json()["rerank"], on.json()["rerank"]) == (False, True)
