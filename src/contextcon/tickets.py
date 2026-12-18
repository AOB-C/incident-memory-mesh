"""Synthetic incident-ticket generator.

Two fault classes, each occurring twice: the first occurrence is solved from
scratch and written to shared memory; the second (same class, different
service/instance) should hit that memory. Fully deterministic — no randomness
or network — so before/after numbers are reproducible.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Incident:
    id: str
    fault_type: str
    title: str
    service: str
    severity: str
    symptoms: list[str]
    # Ground truth the diagnosis agent "discovers" during investigation.
    # In a real deployment this comes from logs/metrics, not the ticket.
    root_cause: str
    fix_steps: list[str] = field(default_factory=list)

    @property
    def query_text(self) -> str:
        """Text used to search shared memory for prior incidents."""
        return f"{self.fault_type} {' '.join(self.symptoms)}"


_FAULTS = {
    "db_connection_pool_exhausted": {
        "title": "API latency spike, requests timing out on DB checkout",
        "symptoms": [
            "p99 latency > 5s on checkout endpoints",
            "error: timeout acquiring connection from pool",
            "active DB connections pinned at pool max",
        ],
        "root_cause": (
            "A deploy raised worker concurrency without raising the DB pool "
            "size; slow queries hold connections and the pool starves."
        ),
        "fix_steps": [
            "Raise pool size to match worker concurrency",
            "Add statement timeout to kill runaway queries",
            "Alert when pool wait queue > 0 for 5 minutes",
        ],
        "investigation": [
            "Check service dashboards: latency and error-rate onset",
            "Inspect DB metrics: active connections vs pool max",
            "Search logs for connection-checkout timeouts",
            "Correlate onset with recent deploys / config changes",
            "Identify top slow queries holding connections",
            "Confirm hypothesis: concurrency raised, pool size unchanged",
        ],
    },
    "disk_full_log_rotation": {
        "title": "Writes failing, disk at 100% on log volume",
        "symptoms": [
            "error: no space left on device",
            "log volume usage 100%",
            "application writes failing with ENOSPC",
        ],
        "root_cause": (
            "Log rotation was disabled by a config change; debug logs grew "
            "unbounded and filled the volume."
        ),
        "fix_steps": [
            "Truncate oversized debug logs to recover space",
            "Re-enable log rotation with size cap and retention",
            "Alert at 80% disk usage on log volume",
        ],
        "investigation": [
            "Check disk usage by mount and top directories",
            "Find largest files on the full volume",
            "Inspect log-rotation config and last rotation time",
            "Correlate growth onset with recent config changes",
            "Confirm hypothesis: rotation disabled, debug logs unbounded",
        ],
    },
}


def investigation_steps(fault_type: str) -> list[str]:
    return list(_FAULTS[fault_type]["investigation"])


def generate_incidents() -> list[Incident]:
    """Return [A1, B1, A2, B2]: two fault classes, second occurrence interleaved."""
    plan = [
        ("INC-001", "db_connection_pool_exhausted", "checkout-api", "SEV2"),
        ("INC-002", "disk_full_log_rotation", "ingest-worker-1", "SEV2"),
        ("INC-003", "db_connection_pool_exhausted", "orders-api", "SEV2"),
        ("INC-004", "disk_full_log_rotation", "ingest-worker-2", "SEV3"),
    ]
    incidents = []
    for inc_id, fault_type, service, severity in plan:
        spec = _FAULTS[fault_type]
        incidents.append(
            Incident(
                id=inc_id,
                fault_type=fault_type,
                title=spec["title"],
                service=service,
                severity=severity,
                symptoms=list(spec["symptoms"]),
                root_cause=spec["root_cause"],
                fix_steps=list(spec["fix_steps"]),
            )
        )
    return incidents
