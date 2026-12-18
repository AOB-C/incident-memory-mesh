"""Before/after metrics table rendering."""

from __future__ import annotations

from .orchestrator import IncidentRunResult


def _pct_reduction(before: float, after: float) -> str:
    if before == 0:
        return "n/a"
    return f"{(1 - after / before) * 100:.0f}%"


def render_metrics_table(results: list[IncidentRunResult]) -> str:
    lines = [
        "| Incident | Fault type | Service | Memory hit | Steps | Tokens (est.) | Time (ms) |",
        "|---|---|---|---|---:|---:|---:|",
    ]
    for r in results:
        lines.append(
            f"| {r.incident_id} | {r.fault_type} | {r.service} | "
            f"{'yes' if r.memory_hit else 'no'} | {r.total_steps} | "
            f"{r.total_tokens} | {r.elapsed_ms:.2f} |"
        )

    # Pair first vs second occurrence per fault type.
    by_type: dict[str, list[IncidentRunResult]] = {}
    for r in results:
        by_type.setdefault(r.fault_type, []).append(r)
    lines += ["", "Before/after (1st occurrence -> 2nd, same fault class):", ""]
    for fault_type, runs in by_type.items():
        if len(runs) < 2:
            continue
        first, second = runs[0], runs[1]
        lines.append(
            f"- {fault_type}: steps {first.total_steps} -> {second.total_steps} "
            f"(-{_pct_reduction(first.total_steps, second.total_steps)}), "
            f"tokens {first.total_tokens} -> {second.total_tokens} "
            f"(-{_pct_reduction(first.total_tokens, second.total_tokens)}), "
            f"time {first.elapsed_ms:.2f}ms -> {second.elapsed_ms:.2f}ms"
        )
    return "\n".join(lines)
