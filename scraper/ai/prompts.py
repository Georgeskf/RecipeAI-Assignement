"""Prompt templates, kept as text files in scraper/ai/prompts/ (a deliverable of Phase 2).

A template's version is the hash of its text. The version is part of the cache key, so editing a
prompt automatically makes its old cached answers unused, while unchanged prompts keep their cache.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class Prompt:
    name: str
    template: str

    @property
    def version(self) -> str:
        return f"{self.name}@{hashlib.sha256(self.template.encode()).hexdigest()[:12]}"

    def render(self, **values: str) -> str:
        return self.template.format(**values)


@lru_cache
def load_prompt(name: str) -> Prompt:
    return Prompt(name, (PROMPTS_DIR / f"{name}.txt").read_text(encoding="utf-8"))
