"""Triage agent: classify the ticket and check shared memory first."""

from __future__ import annotations

from ..memory_store import SharedMemoryStore
from ..models import AgentResult, estimate_tokens
from ..tickets import Incident


class TriageAgent:
    name = "triage"

    def __init__(self, store: SharedMemoryStore) -> None:
        self.store = store

    def run(self, incident: Incident, conversation_id: str) -> AgentResult:
        # Step 1: classify. Step 2: search shared memory + knowledge.
        steps = 2
        memory_hits = self.store.search_memory(incident.query_text)
        knowledge_hits = self.store.search_knowledge(incident.query_text)
        # Only trust a hit for the same fault class (tag match), so a
        # different fault with overlapping symptom words cannot false-hit.
        memory_hits = [h for h in memory_hits if incident.fault_type in h.tags]
        knowledge_hits = [h for h in knowledge_hits if incident.fault_type in h.tags]
        hit = bool(memory_hits or knowledge_hits)

        summary = (
            f"[{incident.severity}] {incident.service}: {incident.title} "
            f"(fault_type={incident.fault_type}); "
            + ("shared-memory HIT — prior solution available"
               if hit else "no prior memory — full investigation needed")
        )
        self.store.add_message(conversation_id, self.name, summary)
        tokens = estimate_tokens(summary) + estimate_tokens(incident.query_text)
        return AgentResult(
            agent=self.name,
            steps=steps,
            tokens=tokens,
            summary=summary,
            memory_hit=hit,
            detail={
                "memory_hits": [h.id for h in memory_hits],
                "knowledge_hits": [h.id for h in knowledge_hits],
            },
        )
