"""Repair agent: apply fix; first time also writes memory/knowledge/artifact."""

from __future__ import annotations

from ..memory_store import SharedMemoryStore
from ..models import AgentResult, estimate_tokens
from ..tickets import Incident


class RepairAgent:
    name = "repair"

    def __init__(self, store: SharedMemoryStore) -> None:
        self.store = store

    def run(self, incident: Incident, conversation_id: str,
            memory_hit: bool) -> AgentResult:
        fix_plan = "\n".join(f"- {s}" for s in incident.fix_steps)
        if memory_hit:
            artifacts = [a for a in self.store.search_artifacts(incident.query_text)
                         if incident.fault_type in a.tags]
            # 1 step: fetch + apply the stored repair artifact.
            steps = 1
            summary = (
                f"Reused repair artifact "
                f"{artifacts[0].id if artifacts else '(from knowledge)'} "
                f"for {incident.service}:\n{fix_plan}"
            )
        else:
            # Design fix, apply it, verify recovery, then persist everything
            # so the next agent (possibly a fresh instance) can reuse it.
            steps = 4  # design, apply, verify, persist-to-shared-memory
            summary = f"Designed and applied fix for {incident.service}:\n{fix_plan}"
            self.store.put_memory(
                title=f"{incident.id}: {incident.title}",
                body=(f"Service {incident.service}. Symptoms: "
                      f"{'; '.join(incident.symptoms)}. "
                      f"Root cause: {incident.root_cause}"),
                tags=[incident.fault_type],
                metadata={"incident": incident.id},
            )
            self.store.put_knowledge(
                title=f"Runbook: {incident.fault_type}",
                body=(f"Root cause: {incident.root_cause}\nFix:\n{fix_plan}"),
                tags=[incident.fault_type],
                metadata={"source_incident": incident.id},
            )
            self.store.put_artifact(
                title=f"Repair plan: {incident.fault_type}",
                body=fix_plan,
                tags=[incident.fault_type],
                metadata={"source_incident": incident.id},
            )

        self.store.add_message(conversation_id, self.name, summary)
        self.store.record_decision_trace(
            title=f"{incident.id} repair ({'reused artifact' if memory_hit else 'new fix'})",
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
