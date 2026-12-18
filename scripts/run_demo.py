#!/usr/bin/env python3
"""Before/after demo: 2 fault classes x 2 occurrences over shared memory.

Run from the repo root:
    PYTHONPATH=src python3 scripts/run_demo.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from contextcon.memory_store import InMemorySharedMemoryStore
from contextcon.metrics import render_metrics_table
from contextcon.orchestrator import run_incident
from contextcon.tickets import generate_incidents


def main() -> None:
    store = InMemorySharedMemoryStore()  # stand-in for a Meko datapack
    results = []
    for incident in generate_incidents():
        result = run_incident(incident, store)  # fresh agents each incident
        results.append(result)
        print(f"== {incident.id} {incident.fault_type} @ {incident.service} "
              f"(memory_hit={result.memory_hit}) ==")
        for phase in result.phases:
            print(f"  [{phase.agent}] steps={phase.steps} tokens={phase.tokens}")
            for line in phase.summary.splitlines():
                print(f"    {line}")
        print()

    print(render_metrics_table(results))
    print()
    print(f"Shared store after run: decision_traces={len(store.get_decision_traces())} "
          f"(+ memory/knowledge/artifacts written on first occurrences)")


if __name__ == "__main__":
    main()
