"""Shared data models."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class AgentResult:
    agent: str
    steps: int
    tokens: int
    summary: str
    memory_hit: bool = False
    detail: dict = field(default_factory=dict)


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token), deterministic and dependency-free.

    This is an estimate for before/after comparison, not a billing figure.
    Swap in a real tokenizer / provider usage numbers when an LLM is wired in.
    """
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)
