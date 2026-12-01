"""The document schema (Pydantic). Every cleaned page must pass it before it is stored.

A document has: id (given by the database), url, site, title, content blocks, content hash,
crawl time, version, and the site-specific fields. Blocks are a tagged union, so a heading must have
a level 1-6, a list at least one item, a table at least one row (or a header), and so on.

An invalid document is not stored: it is written to `rejected_documents` with the reason and logged.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .cleaning import CleanedPage, content_hash

Text = Annotated[str, Field(min_length=1)]


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HeadingBlock(_Block):
    type: Literal["heading"]
    level: int = Field(ge=1, le=6)
    text: Text


class ParagraphBlock(_Block):
    type: Literal["paragraph"]
    text: Text


class CodeBlock(_Block):
    type: Literal["code"]
    text: Text


class ListBlock(_Block):
    type: Literal["list"]
    ordered: bool
    items: list[Text] = Field(min_length=1)


class TableBlock(_Block):
    type: Literal["table"]
    header: list[str] | None = None
    rows: list[list[str]]
    caption: str | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> TableBlock:
        if not self.rows and not self.header:
            raise ValueError("a table needs at least a header or one row")
        return self


Block = Annotated[HeadingBlock | ParagraphBlock | CodeBlock | ListBlock | TableBlock,
                  Field(discriminator="type")]


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | None = None                         # assigned by the database
    url: str = Field(pattern=r"^https?://\S+$")
    site_id: Text
    title: str = Field(min_length=1, max_length=500)
    blocks: list[Block] = Field(min_length=1)
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    crawled_at: datetime
    version: int = Field(ge=1)
    fields: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _hash_matches_content(cls, data: Any) -> Any:
        """The hash must be the hash of exactly these title + blocks (checked on the input as given)."""
        checkable = isinstance(data, dict) and isinstance(data.get("blocks"), list) \
            and isinstance(data.get("title"), str)
        if checkable:
            try:
                expected = content_hash(CleanedPage(data["title"], data["blocks"]))
            except (TypeError, ValueError):
                return data                      # malformed blocks: reported by the field checks
            if data.get("content_hash") and expected != data["content_hash"]:
                raise ValueError("content_hash does not match title + blocks")
        return data


def validation_reason(exc: ValidationError) -> str:
    """A short, readable reason: 'title: String should have at least 1 character; blocks: ...'"""
    parts = []
    for err in exc.errors():
        where = ".".join(str(p) for p in err["loc"]) or "document"
        parts.append(f"{where}: {err['msg']}")
    return "; ".join(parts)[:2000]


def validate_document(**values) -> tuple[Document | None, str | None]:
    """Returns (document, None) if valid, (None, reason) if not."""
    try:
        return Document(**values), None
    except ValidationError as exc:
        return None, validation_reason(exc)
