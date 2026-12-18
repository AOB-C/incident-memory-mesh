"""Diagnosis agent: full investigation, or verify a remembered root cause."""

from __future__ import annotations

from ..memory_store import SharedMemoryStore
from ..models import AgentResult, estimate_tokens
from ..tickets import Incident, investigation_steps


class DiagnosisAgent:
    name = "diagnosis"

    def __init__(self, store: SharedMemoryStore) -> None:
        self.store = store

    def run(self, incident: Incident, conversation_id: str,
            memory_hit: bool) -> AgentResult:
        if memory_hit:
            # Retrieve the remembered root cause and verify it still fits:
            # 1 retrieval + 1 verification check instead of full investigation.
            hits = [h for h in self.store.search_knowledge(incident.query_text)
                    if incident.fault_type in h.tags]
            steps = 2
            summary = (
                f"Retrieved prior diagnosis for {incident.fault_type} from "
                f"shared knowledge ({hits[0].id if hits else 'memory'}); "
                f"verified symptoms match. Root cause: {incident.root_cause}"
            )
        else:
            steps_list = investigation_steps(incident.fault_type)
            steps = len(steps_list)
            summary = (
                "Full investigation: " + "; ".join(steps_list)
                + f". Root cause: {incident.root_cause}"
            )

        self.store.add_message(conversation_id, self.name, summary)
        self.store.record_decision_trace(
            title=f"{incident.id} diagnosis ({'memory-hit' if memory_hit else 'full'})",
            body=summary,
            metadata={"incident": incident.id, "fault_type": incident.fault_type,
                      "memory_hit": memory_hit},
        )
        return AgentResult(
            agent=self.name,
            steps=steps,
            tokens=estimate_tokens(summary),
            summary=summary,
            memory_hit=memory_hit,
        )
