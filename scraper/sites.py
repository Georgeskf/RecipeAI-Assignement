"""Site configuration: loads config/sites.yaml into typed, validated SiteConfig objects.

Every per-site rule (where to start, which links to follow, renderer, rate limit, selectors)
lives in the YAML file. The crawler only asks the SiteConfig questions such as
"is this URL in scope?" or "is this page a document?".
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import yaml

from .settings import get_settings
from .urls import is_allowed_domain, normalize_url

RENDERERS = {"http", "browser"}


class SiteConfigError(ValueError):
    """The YAML file has a missing or invalid value."""


def _compile(patterns: list[str] | None, site: str, key: str) -> list[re.Pattern[str]]:
    compiled = []
    for p in patterns or []:
        try:
            compiled.append(re.compile(p))
        except re.error as exc:
            raise SiteConfigError(f"{site}.{key}: invalid regex {p!r}: {exc}") from exc
    return compiled


def _expand_range(value: Any) -> list[str]:
    """'1-20' -> ['1', ..., '20']; a list stays a list; anything else -> [value]."""
    if isinstance(value, list):
        return [str(v) for v in value]
    text = str(value)
    m = re.fullmatch(r"(\d+)-(\d+)", text)
    if m:
        start, end = int(m.group(1)), int(m.group(2))
        return [str(i) for i in range(start, end + 1)]
    return [text]


def expand_template(template: str, values: dict[str, Any]) -> list[str]:
    """Every combination of the values, e.g. {ingredient} x {page}."""
    names = list(values)
    choices = [_expand_range(values[n]) for n in names]
    return [template.format(**dict(zip(names, combo, strict=True))) for combo in itertools.product(*choices)]


@dataclass(frozen=True)
class SiteConfig:
    id: str
    name: str
    kind: str
    seeds: tuple[str, ...]
    allowed_domains: tuple[str, ...]
    renderer: str = "http"
    description: str = ""
    terms_url: str = ""
    follow_patterns: tuple[re.Pattern[str], ...] = ()
    deny_patterns: tuple[re.Pattern[str], ...] = ()
    document_patterns: tuple[re.Pattern[str], ...] = ()
    depth_neutral_patterns: tuple[re.Pattern[str], ...] = ()
    keep_fragment: bool = False
    drop_params: tuple[str, ...] = ()
    content_selector: str | None = None
    title_selector: str | None = None
    remove_selectors: tuple[str, ...] = ()
    wait_for_selector: str | None = None
    rate_limit_rps: float = 1.0
    burst: int = 1
    max_depth: int = 3
    max_pages: int = 300
    timeout_s: float = 20.0
    max_retries: int = 4
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    # ------------------------------------------------------------------ questions the crawler asks

    def normalize(self, url: str | None, base: str | None = None) -> str | None:
        """Normalize a URL with this site's options (fragment kept or not, extra params dropped)."""
        return normalize_url(url, base, keep_fragment=self.keep_fragment, drop_params=self.drop_params)

    def in_scope(self, url: str) -> bool:
        """May this (normalized) URL be queued? Domain allowed, a follow pattern matches, no deny pattern."""
        if not is_allowed_domain(url, list(self.allowed_domains)):
            return False
        if any(p.search(url) for p in self.deny_patterns):
            return False
        return any(p.search(url) for p in self.follow_patterns)

    def is_document(self, url: str) -> bool:
        """Should this page be cleaned into a document? (Listing pages only provide links.)"""
        return any(p.search(url) for p in self.document_patterns)

    def is_depth_neutral(self, url: str) -> bool:
        """Pagination links do not count as one click deeper."""
        return any(p.search(url) for p in self.depth_neutral_patterns)

    def child_depth(self, parent_depth: int, child_url: str) -> int:
        return parent_depth if self.is_depth_neutral(child_url) else parent_depth + 1

    def all_seeds(self) -> list[str]:
        """Normalized seed URLs, including the ones generated from seed_templates (deduplicated, ordered)."""
        urls = list(self.seeds)
        for t in self.raw.get("seed_templates") or []:
            urls += expand_template(t["template"], t.get("values", {}))
        out: list[str] = []
        for u in urls:
            n = self.normalize(u)
            if n and n not in out:
                out.append(n)
        return out

    def title_for(self, url: str, cleaned_title: str) -> str:
        """`title_template` (config) filled with the URL's query and #fragment parameters, for pages whose
        own title is the same everywhere (single-page apps). Falls back to the cleaned title."""
        template = self.raw.get("title_template")
        if not template:
            return cleaned_title
        parts = urlsplit(url)
        params = dict(parse_qsl(parts.query)) | dict(parse_qsl(parts.fragment))
        try:
            return template.format_map(params)
        except (KeyError, ValueError):
            return cleaned_title

    @property
    def fields(self) -> dict[str, dict]:
        """Site-specific fields to extract (config `fields:`, see scraper/extract.py)."""
        return self.raw.get("fields") or {}

    def public(self) -> dict[str, Any]:
        """Settings that are safe to show in the API/UI."""
        return {
            "id": self.id, "name": self.name, "kind": self.kind, "renderer": self.renderer,
            "description": self.description, "terms_url": self.terms_url,
            "allowed_domains": list(self.allowed_domains), "rate_limit_rps": self.rate_limit_rps,
            "max_depth": self.max_depth, "max_pages": self.max_pages,
        }


def _build(site_id: str, values: dict[str, Any], defaults: dict[str, Any]) -> SiteConfig:
    v = {**defaults, **values}
    for required in ("name", "allowed_domains"):
        if not v.get(required):
            raise SiteConfigError(f"{site_id}: '{required}' is required")
    if not v.get("seeds") and not v.get("seed_templates"):
        raise SiteConfigError(f"{site_id}: needs 'seeds' or 'seed_templates'")
    renderer = v.get("renderer", "http")
    if renderer not in RENDERERS:
        raise SiteConfigError(f"{site_id}: renderer must be one of {sorted(RENDERERS)}, not {renderer!r}")
    rps = float(v.get("rate_limit_rps", 1.0))
    if rps <= 0:
        raise SiteConfigError(f"{site_id}: rate_limit_rps must be > 0")
    return SiteConfig(
        id=site_id,
        name=v["name"],
        kind=v.get("kind", "static"),
        description=v.get("description", ""),
        terms_url=v.get("terms_url", ""),
        seeds=tuple(v.get("seeds") or ()),
        allowed_domains=tuple(v["allowed_domains"]),
        renderer=renderer,
        follow_patterns=tuple(_compile(v.get("follow_patterns"), site_id, "follow_patterns")),
        deny_patterns=tuple(_compile(v.get("deny_patterns"), site_id, "deny_patterns")),
        document_patterns=tuple(_compile(v.get("document_patterns"), site_id, "document_patterns")),
        depth_neutral_patterns=tuple(
            _compile(v.get("depth_neutral_patterns"), site_id, "depth_neutral_patterns")
        ),
        keep_fragment=bool(v.get("keep_fragment", False)),
        drop_params=tuple(v.get("drop_params") or ()),
        content_selector=v.get("content_selector"),
        title_selector=v.get("title_selector"),
        remove_selectors=tuple(v.get("remove_selectors") or ()),
        wait_for_selector=v.get("wait_for_selector"),
        rate_limit_rps=rps,
        burst=int(v.get("burst", 1)),
        max_depth=int(v.get("max_depth", 3)),
        max_pages=int(v.get("max_pages", 300)),
        timeout_s=float(v.get("timeout_s", 20)),
        max_retries=int(v.get("max_retries", 4)),
        raw=values,
    )


def load_sites(path: str | Path | None = None) -> dict[str, SiteConfig]:
    """Read and validate the YAML file. Raises SiteConfigError with a clear message on mistakes."""
    path = Path(path or get_settings().sites_file)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    defaults = data.get("defaults") or {}
    sites = data.get("sites") or {}
    if not sites:
        raise SiteConfigError(f"{path}: no sites defined")
    return {site_id: _build(site_id, values or {}, defaults) for site_id, values in sites.items()}


@lru_cache
def get_sites() -> dict[str, SiteConfig]:
    return load_sites()


def get_site(site_id: str) -> SiteConfig:
    try:
        return get_sites()[site_id]
    except KeyError:
        raise SiteConfigError(f"unknown site {site_id!r}; known: {', '.join(get_sites())}") from None
