"""Keyword search over the chunks (Phase 2, Task 4): the exact-words half of hybrid search.

Same PostgreSQL full-text search as Phase 1's /search, but on chunks instead of whole documents
(chunks.search_vector, GIN index): `websearch_to_tsquery` understands `"olive oil"`, `-tomato` and `or`,
words match by their stem ("chickpeas" finds "chickpea"), and `ts_rank_cd` ranks the matches, with words in
the heading path counting more than words in the text. Current versions of active pages only.

match="all" keeps only chunks with every word (like /search). match="any" (the default for questions) keeps
chunks with at least one of the words, and ts_rank_cd ranks those with more of them higher: a question in
plain language ("how much tahini is in hummus") rarely has all its words in one chunk.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import Text, cast, func
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.engine import Engine

from ..db.models import ChunkRow
from ..db.session import get_engine, session_scope
from .vector import Hit, current_chunks


def keyword_search(q: str, *, scheme: str = "sections", sites: list[str] | None = None, k: int = 10,
                   match: Literal["all", "any"] = "any", engine: Engine | None = None) -> list[Hit]:
    tsquery = func.websearch_to_tsquery("english", q)
    if match == "any":
        # 'tahini' & 'hummus' -> 'tahini' | 'hummus'. Phrases stay phrases, and "& !word" (-word) stays.
        tsquery = cast(func.regexp_replace(cast(tsquery, Text), " & (?!!)", " | ", "g"), TSQUERY)
    rank = func.ts_rank_cd(ChunkRow.search_vector, tsquery, 32)      # 32: rank / (rank + 1), between 0 and 1
    query = (current_chunks(rank, scheme, sites)
             .where(ChunkRow.search_vector.op("@@")(tsquery))
             .order_by(rank.desc(), ChunkRow.id).limit(k))
    with session_scope(engine or get_engine()) as s:
        rows = s.execute(query).all()
    return [Hit(*row[:-1], score=round(float(row[-1]), 4)) for row in rows]
