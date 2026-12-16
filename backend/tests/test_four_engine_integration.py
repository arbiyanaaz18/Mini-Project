import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import app, get_engine_system, shutdown_engine_system
from database import DB_PATH, get_db_connection
from engines.e4_tcp_client import TCPClient
from engines.system import ResourceEngineSystem


class TestFourEngineIntegration(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_db = os.path.join(self.temp_dir.name, "integration.db")
        self.storage_dir = os.path.join(self.temp_dir.name, "storage")
        shutil.copyfile(DB_PATH, self.test_db)

        app.config["DATABASE"] = self.test_db
        app.config["STORAGE_DIR"] = self.storage_dir
        app.config["ENGINE_CAPACITY"] = 100
        app.config["SNAPSHOT_INTERVAL"] = 5
        app.config["TESTING"] = True
        self.client = app.test_client()

    def tearDown(self):
        shutdown_engine_system()
        app.config["DATABASE"] = None
        app.config["STORAGE_DIR"] = None
        app.config["ENGINE_CAPACITY"] = 100
        app.config["SNAPSHOT_INTERVAL"] = 50
        self.temp_dir.cleanup()

    def test_full_flask_to_tcp_to_e2_e3_e1_flow_and_restart_recovery(self):
        create_resp = self.client.post(
            "/api/resources",
            json={
                "resource_name": "Solar Lanterns",
                "category": "Power & Utility",
                "unit": "Units",
                "total_quantity": 300,
                "available_quantity": 300,
                "warehouse_location": "Guwahati Hub",
            },
        )
        self.assertEqual(create_resp.status_code, 201)
        created = create_resp.get_json()["resource"]
        rid = created["resource_id"]

        update_resp = self.client.put(
            f"/api/resources/{rid}",
            json={"available_quantity": 60, "warehouse_location": "Guwahati Central"},
        )
        self.assertEqual(update_resp.status_code, 200)
        self.assertEqual(update_resp.get_json()["resource"]["status"], "Low Stock")

        engine_sys = get_engine_system()
        self.assertTrue(os.path.exists(engine_sys.wal_path))
        self.assertGreater(len(engine_sys.wal_engine.read_records()), 0)
        self.assertGreater(len(engine_sys.logger.get_logs()), 0)

        engine_sys.concurrency_engine.create_checkpoint()
        self.assertTrue(os.path.exists(engine_sys.snapshot_engine.snapshot_path))

        # Add one more item after snapshot, then restart engine system to verify WAL + snapshot recovery
        post_snap_resp = self.client.post(
            "/api/resources",
            json={
                "resource_name": "Tarpaulin Sheets",
                "category": "Shelter & Bedding",
                "unit": "Sheets",
                "total_quantity": 400,
                "warehouse_location": "Patna Depot",
            },
        )
        self.assertEqual(post_snap_resp.status_code, 201)
        post_snap_id = post_snap_resp.get_json()["resource"]["resource_id"]

        shutdown_engine_system()

        recovered_resp = self.client.get(f"/api/resources/{post_snap_id}")
        self.assertEqual(recovered_resp.status_code, 200)
        self.assertEqual(recovered_resp.get_json()["resource"]["resource_name"], "Tarpaulin Sheets")

        recovered_updated = self.client.get(f"/api/resources/{rid}")
        self.assertEqual(recovered_updated.status_code, 200)
        self.assertEqual(recovered_updated.get_json()["resource"]["available_quantity"], 60)

    def test_wal_failure_rolls_back_sqlite_and_leaves_e1_unchanged(self):
        # Ensure engine system is initialized
        before = self.client.get("/api/resources").get_json()["total"]
        engine_sys = get_engine_system()

        with patch.object(engine_sys.wal_engine, "append_and_sync", side_effect=OSError("disk full")):
            fail_resp = self.client.post(
                "/api/resources",
                json={
                    "resource_name": "Should Not Persist",
                    "category": "Food",
                    "unit": "Packs",
                    "total_quantity": 100,
                    "warehouse_location": "Nowhere",
                },
            )

        self.assertEqual(fail_resp.status_code, 500)
        after = self.client.get("/api/resources").get_json()["total"]
        self.assertEqual(before, after)

        conn = get_db_connection(self.test_db)
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM resources WHERE resource_name = 'Should Not Persist';"
            ).fetchone()
            self.assertEqual(row["cnt"], 0)
        finally:
            conn.close()

    def test_concurrent_tcp_clients_and_lru_eviction_on_full_stack(self):
        storage2 = os.path.join(self.temp_dir.name, "cap_storage")
        sys2 = ResourceEngineSystem(
            db_path=None,
            storage_dir=storage2,
            capacity=3,
            port=0,
            snapshot_interval=10,
        ).start()
        try:
            c = TCPClient("127.0.0.1", sys2.port)
            c.add("1", {"resource_name": "Item 1"})
            c.add("2", {"resource_name": "Item 2"})
            c.add("3", {"resource_name": "Item 3"})
            # Touch 1 so 2 becomes LRU
            c.search(resource_id="1")
            c.add("4", {"resource_name": "Item 4"})

            self.assertEqual(c.search(resource_id="2")["code"], 404)
            self.assertEqual(c.search(resource_id="1")["status"], "OK")
            self.assertEqual(c.search(resource_id="4")["status"], "OK")

            errors = []

            def concurrent_reader():
                try:
                    rc = TCPClient("127.0.0.1", sys2.port)
                    for _ in range(15):
                        res = rc.search(resource_id="1")
                        self.assertEqual(res["status"], "OK")
                except Exception as exc:
                    errors.append(exc)

            def concurrent_updater():
                try:
                    wc = TCPClient("127.0.0.1", sys2.port)
                    for idx in range(15):
                        res = wc.update("4", {"available_quantity": idx})
                        self.assertEqual(res["status"], "OK")
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=concurrent_reader) for _ in range(5)]
            threads += [threading.Thread(target=concurrent_updater) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)
            self.assertEqual(errors, [])

            # Verify doubly linked list and HashMap consistency after concurrency
            entries = sys2.memory_store.export_entries()
            self.assertEqual(len(entries), sys2.memory_store.size())
            self.assertEqual({k for k, _ in entries}, set(sys2.memory_store.hashmap.keys()))
        finally:
            sys2.stop()

    def test_execution_order_fsync_before_e1(self):
        self.client.get("/api/resources")
        engine_sys = get_engine_system()
        call_trace = []

        orig_handle = engine_sys.concurrency_engine.handle_request
        orig_append = engine_sys.wal_engine.append_and_sync
        orig_add = engine_sys.memory_store.add

        def tracked_handle(req):
            call_trace.append("E2_ENTER")
            return orig_handle(req)

        def tracked_append(op, rid, data):
            call_trace.append("E3_WAL_FSYNC")
            return orig_append(op, rid, data)

        def tracked_add(rid, data):
            call_trace.append("E1_APPLY")
            return orig_add(rid, data)

        engine_sys.concurrency_engine.handle_request = tracked_handle
        engine_sys.server.request_handler = tracked_handle
        engine_sys.wal_engine.append_and_sync = tracked_append
        engine_sys.memory_store.add = tracked_add

        resp = self.client.post(
            "/api/resources",
            json={
                "resource_name": "Order Check Item",
                "category": "Medical",
                "unit": "Kits",
                "total_quantity": 25,
                "warehouse_location": "Delhi Hub",
            },
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(call_trace, ["E2_ENTER", "E3_WAL_FSYNC", "E1_APPLY"])

    def test_e1_failure_keeps_sqlite_and_memory_consistent(self):
        before = self.client.get("/api/resources").get_json()["total"]
        engine_sys = get_engine_system()

        with patch.object(engine_sys.memory_store, "add", side_effect=RuntimeError("E1 failure")):
            resp = self.client.post(
                "/api/resources",
                json={
                    "resource_name": "E1 Fail Item",
                    "category": "Food",
                    "unit": "Boxes",
                    "total_quantity": 40,
                    "warehouse_location": "Pune Hub",
                },
            )

        self.assertEqual(resp.status_code, 500)
        self.assertEqual(self.client.get("/api/resources").get_json()["total"], before)

        conn = get_db_connection(self.test_db)
        try:
            cnt = conn.execute(
                "SELECT COUNT(*) AS cnt FROM resources WHERE resource_name = 'E1 Fail Item';"
            ).fetchone()["cnt"]
            self.assertEqual(cnt, 0)
        finally:
            conn.close()

        # Verify restart recovery also does not resurrect the failed E1 item
        shutdown_engine_system()
        self.assertEqual(self.client.get("/api/resources").get_json()["total"], before)

    def test_sqlite_commit_failure_compensates_e1(self):
        before = self.client.get("/api/resources").get_json()["total"]
        real_conn = get_db_connection(self.test_db)

        class FailingCommitConn:
            def __init__(self, inner):
                self._inner = inner

            def cursor(self):
                return self._inner.cursor()

            def commit(self):
                raise RuntimeError("Simulated SQLite commit failure")

            def rollback(self):
                return self._inner.rollback()

            def close(self):
                return self._inner.close()

        with patch("app.get_db", return_value=FailingCommitConn(real_conn)):
            resp = self.client.post(
                "/api/resources",
                json={
                    "resource_name": "Commit Fail Item",
                    "category": "Food",
                    "unit": "Boxes",
                    "total_quantity": 50,
                    "warehouse_location": "Kochi Hub",
                },
            )

        self.assertEqual(resp.status_code, 500)
        self.assertEqual(self.client.get("/api/resources").get_json()["total"], before)

    def test_restart_after_delete_and_duplicate_wal_sequence(self):
        create_resp = self.client.post(
            "/api/resources",
            json={
                "resource_name": "Delete Recovery Item",
                "category": "Rescue",
                "unit": "Units",
                "total_quantity": 10,
                "warehouse_location": "Surat Hub",
            },
        )
        rid = create_resp.get_json()["resource"]["resource_id"]
        del_resp = self.client.delete(f"/api/resources/{rid}")
        self.assertEqual(del_resp.status_code, 200)

        engine_sys = get_engine_system()
        # Append a duplicate sequence record manually to verify duplicate replay protection
        records = engine_sys.wal_engine.read_records()
        dup_line = '{"seq": 1, "timestamp": "2026-01-01T00:00:00+00:00", "operation": "ADD", "resource_id": "9999", "data": {"resource_name": "Dup"}}\n'
        with open(engine_sys.wal_path, "a", encoding="utf-8") as f:
            f.write(dup_line)

        shutdown_engine_system()
        self.assertEqual(self.client.get(f"/api/resources/{rid}").status_code, 404)
        self.assertEqual(self.client.get("/api/resources/9999").status_code, 404)
        self.assertGreaterEqual(len(records), 2)


if __name__ == "__main__":
    unittest.main()
