import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from contextcon.memory_store import InMemorySharedMemoryStore
from contextcon.metrics import render_metrics_table
from contextcon.orchestrator import run_incident
from contextcon.tickets import generate_incidents


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.store = InMemorySharedMemoryStore()
        self.results = [run_incident(i, self.store) for i in generate_incidents()]

    def test_first_miss_second_hit(self):
        hits = [r.memory_hit for r in self.results]
        self.assertEqual(hits, [False, False, True, True])

    def test_second_occurrence_cheaper(self):
        by_type = {}
        for r in self.results:
            by_type.setdefault(r.fault_type, []).append(r)
        for runs in by_type.values():
            first, second = runs
            self.assertLess(second.total_steps, first.total_steps)
            self.assertLess(second.total_tokens, first.total_tokens)

    def test_memory_written_and_traces_recorded(self):
        # 2 fault classes -> 1 memory/knowledge/artifact each, found by search.
        for fault_type in {r.fault_type for r in self.results}:
            self.assertTrue(self.store.search_memory(fault_type))
            self.assertTrue(self.store.search_knowledge(fault_type))
            self.assertTrue(self.store.search_artifacts(fault_type))
        # diagnosis + repair trace per incident.
        self.assertEqual(len(self.store.get_decision_traces()), 8)

    def test_metrics_table_renders(self):
        table = render_metrics_table(self.results)
        self.assertIn("INC-001", table)
        self.assertIn("Before/after", table)


if __name__ == "__main__":
    unittest.main()
