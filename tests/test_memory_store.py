import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from contextcon.memory_store import InMemorySharedMemoryStore, MekoMCPStore


class TestInMemoryStore(unittest.TestCase):
    def setUp(self):
        self.store = InMemorySharedMemoryStore()

    def test_conversation_roundtrip(self):
        cid = self.store.create_conversation("INC-001 test")
        self.store.add_message(cid, "triage", "classified")
        msgs = self.store.get_conversation(cid)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[1]["author"], "triage")

    def test_memory_knowledge_artifact_search(self):
        self.store.put_memory("pool exhausted", "connections pinned",
                              tags=["db_connection_pool_exhausted"])
        self.store.put_knowledge("runbook pool", "raise pool size",
                                 tags=["db_connection_pool_exhausted"])
        self.store.put_artifact("repair pool", "- raise pool size",
                                tags=["db_connection_pool_exhausted"])
        self.assertEqual(len(self.store.search_memory("pool")), 1)
        self.assertEqual(len(self.store.search_knowledge("pool")), 1)
        self.assertEqual(len(self.store.search_artifacts("pool")), 1)
        self.assertEqual(self.store.search_memory("unrelated-zzz"), [])

    def test_decision_traces(self):
        self.store.record_decision_trace("d1", "because X")
        self.assertEqual(len(self.store.get_decision_traces()), 1)

    def test_meko_mapping_offline(self):
        """MekoMCPStore maps onto MCP tools; fake transport, no network."""
        import json as _json

        memories = []
        calls = []

        def fake(tool, args):
            calls.append(tool)
            if tool == "conversation_create":
                return {"id": "c" * 32}
            if tool == "conversation_add_message":
                return {"id": "m1"}
            if tool == "memory_add":
                memories.append({
                    "id": f"mem-{len(memories)}",
                    "memory": args["text"],
                    "metadata": _json.loads(args["metadata"]),
                })
                return {"results": [{"id": memories[-1]["id"]}]}
            if tool == "memory_search":
                q = args["query"].lower()
                return {"results": [
                    m for m in memories
                    if any(w in m["memory"].lower() for w in q.split())
                ]}
            if tool == "knowledgebase_upload_document":
                return {"key": "kb-key-1", "already_uploaded": True}
            if tool == "knowledgebase_document_status":
                return {"state": "indexed"}
            if tool == "knowledgebase_search":
                return {"results": [{
                    "document_id": "doc-1",
                    "content": "tags: db_connection_pool_exhausted\n"
                               "run_id: testrun\nRunbook body",
                }]}
            if tool == "artifact_put":
                return {"content_hash": "abc123"}
            raise AssertionError(f"unexpected tool {tool}")

        store = MekoMCPStore(endpoint="https://example.invalid",
                             api_key="dummy", datapack_id="dp-1",
                             run_id="testrun", tool_caller=fake)
        cid = store.create_conversation("INC-001 test")
        self.assertEqual(cid, "c" * 32)
        store.add_message(cid, "triage", "classified")
        store.put_memory("pool exhausted", "connections pinned",
                         tags=["db_connection_pool_exhausted"])
        store.put_knowledge("Runbook: db_connection_pool_exhausted",
                            "raise pool size",
                            tags=["db_connection_pool_exhausted"])
        art = store.put_artifact("Repair plan: db_connection_pool_exhausted",
                                 "- raise pool size",
                                 tags=["db_connection_pool_exhausted"])
        self.assertEqual(art.id, "abc123")
        store.record_decision_trace("INC-001 diagnosis (full)", "because X")

        mem = store.search_memory("db_connection_pool_exhausted pool")
        self.assertEqual([r.kind for r in mem], ["memory"])
        self.assertEqual(mem[0].tags, ["db_connection_pool_exhausted"])
        know = store.search_knowledge("db_connection_pool_exhausted")
        self.assertEqual(know[0].tags, ["db_connection_pool_exhausted"])
        arts = store.search_artifacts("db_connection_pool_exhausted repair")
        self.assertEqual([r.kind for r in arts], ["artifact"])
        self.assertEqual(len(store.get_decision_traces()), 1)
        for tool in ("conversation_create", "memory_add", "memory_search",
                     "knowledgebase_upload_document", "knowledgebase_search",
                     "artifact_put"):
            self.assertIn(tool, calls)



if __name__ == "__main__":
    unittest.main()
