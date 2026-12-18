"""Pipeline: triage -> diagnosis -> repair over a shared memory store.

A fresh set of agent instances is created per incident, so the second
occurrence of a fault is handled by agents with no local state — anything
they know must come from the shared store (the Meko datapack stand-in).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .agents import DiagnosisAgent, RepairAgent, TriageAgent
from .memory_store import SharedMemoryStore
from .models import AgentResult
from .tickets import Incident


@dataclass
class IncidentRunResult:
    incident_id: str
    fault_type: str
    service: str
    memory_hit: bool
    total_steps: int
    total_tokens: int
    elapsed_ms: float
    phases: list[AgentResult] = field(default_factory=list)


def run_incident(incident: Incident, store: SharedMemoryStore) -> IncidentRunResult:
    start = time.perf_counter()
    conversation_id = store.create_conversation(
        f"{incident.id} {incident.title} ({incident.service})"
    )
    triage = TriageAgent(store).run(incident, conversation_id)
    diagnosis = DiagnosisAgent(store).run(
        incident, conversation_id, memory_hit=triage.memory_hit
    )
    repair = RepairAgent(store).run(
        incident, conversation_id, memory_hit=triage.memory_hit
    )
    elapsed_ms = (time.perf_counter() - start) * 1000
    phases = [triage, diagnosis, repair]
    return IncidentRunResult(
        incident_id=incident.id,
        fault_type=incident.fault_type,
        service=incident.service,
        memory_hit=triage.memory_hit,
        total_steps=sum(p.steps for p in phases),
        total_tokens=sum(p.tokens for p in phases),
        elapsed_ms=elapsed_ms,
        phases=phases,
    )
