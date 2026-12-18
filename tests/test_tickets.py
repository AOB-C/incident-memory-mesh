import os
import sys
import unittest
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from contextcon.tickets import generate_incidents


class TestTickets(unittest.TestCase):
    def test_two_fault_classes_twice_each(self):
        incidents = generate_incidents()
        self.assertEqual(len(incidents), 4)
        counts = Counter(i.fault_type for i in incidents)
        self.assertEqual(len(counts), 2)
        self.assertTrue(all(v == 2 for v in counts.values()))

    def test_second_occurrence_is_different_instance(self):
        incidents = generate_incidents()
        by_type = {}
        for inc in incidents:
            by_type.setdefault(inc.fault_type, []).append(inc)
        for runs in by_type.values():
            self.assertNotEqual(runs[0].id, runs[1].id)
            self.assertNotEqual(runs[0].service, runs[1].service)
            self.assertEqual(runs[0].root_cause, runs[1].root_cause)


if __name__ == "__main__":
    unittest.main()
