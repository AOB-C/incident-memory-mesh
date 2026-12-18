#!/usr/bin/env python3
"""Before/after demo against the real Meko datapack (one full run).

Credentials are read from the environment or from 0600 files — never
printed, never committed:

    MEKO_API_KEY / MEKO_DATAPACK_ID          (env), or
    ~/.agent-headed-browser/meko_key.txt     (0600 file)
    ~/.agent-headed-browser/meko_datapack_id.txt

Optional: MEKO_PROXY=socks5h://127.0.0.1:1080 when the MCP endpoint is
only reachable through a residential (SOCKS5) exit.

Run from the repo root:
    MEKO_PROXY=socks5h://127.0.0.1:1080 PYTHONPATH=src python3 scripts/run_demo_meko.py

Free-tier quota is finite: this runs the 2 fault classes x 2 occurrences
exactly once. Records are run-scoped, so a re-run still measures a true
first occurrence.
"""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from contextcon.memory_store import MekoMCPStore
from contextcon.metrics import render_metrics_table
from contextcon.orchestrator import run_incident
from contextcon.tickets import generate_incidents


def _read_secret(env_name: str, filename: str) -> str:
    value = os.environ.get(env_name, "").strip()
    if value:
        return value
    path = os.path.expanduser(f"~/.agent-headed-browser/{filename}")
    with open(path) as fh:
        return fh.read().strip()


def main() -> None:
    store = MekoMCPStore(
        endpoint=os.environ.get("MEKO_ENDPOINT", "https://mcp.mekodata.ai/mcp"),
        api_key=_read_secret("MEKO_API_KEY", "meko_key.txt"),
        datapack_id=_read_secret("MEKO_DATAPACK_ID", "meko_datapack_id.txt"),
        proxy=os.environ.get("MEKO_PROXY") or None,
    )
    print(f"Meko datapack run_id={store.run_id} proxy={'yes' if store.proxy else 'direct'}")
    results = []
    wall_start = time.perf_counter()
    for incident in generate_incidents():
        result = run_incident(incident, store)  # fresh agents each incident
        results.append(result)
        triage = result.phases[0]
        print(f"== {incident.id} {incident.fault_type} @ {incident.service} "
              f"(memory_hit={result.memory_hit}) "
              f"memory_hits={len(triage.detail.get('memory_hits', []))} "
              f"knowledge_hits={len(triage.detail.get('knowledge_hits', []))} ==")
        for phase in result.phases:
            print(f"  [{phase.agent}] steps={phase.steps} tokens={phase.tokens}")
            for line in phase.summary.splitlines():
                print(f"    {line}")
        print()

    print(render_metrics_table(results))
    print()
    print(f"Wall time total: {(time.perf_counter() - wall_start):.1f}s")
    print(f"Meko tool calls: {sum(store.tool_calls.values())} {store.tool_calls}")
    print(f"Decision traces recorded: {len(store.get_decision_traces())}")


if __name__ == "__main__":
    main()
