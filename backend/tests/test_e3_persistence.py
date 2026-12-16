import os
import sys
import tempfile
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from engines.e3_recovery import RecoveryManager
from engines.e3_snapshot import SnapshotManager
from engines.e3_wal import WriteAheadLog


class StubStoreForRecovery:
    def __init__(self):
        self.items = {}
        self.order = []

    def contains(self, rid):
        return rid in self.items

    def size(self):
        return len(self.items)

    def add(self, rid, data):
        self.items[rid] = dict(data)
        if rid in self.order:
            self.order.remove(rid)
        self.order.append(rid)
        return dict(self.items[rid])

    def update(self, rid, data):
        self.items[rid].update(data)
        if rid in self.order:
            self.order.remove(rid)
        self.order.append(rid)
        return dict(self.items[rid])

    def delete(self, rid):
        del self.items[rid]
        if rid in self.order:
            self.order.remove(rid)
        return True

    def export_entries(self):
        return [(rid, dict(self.items[rid])) for rid in self.order]


class TestE3PersistenceAndRecovery(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.wal_path = os.path.join(self.temp_dir.name, "wal.log")
        self.snapshot_dir = os.path.join(self.temp_dir.name, "snapshots")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_wal_append_and_fsync_called(self):
        wal = WriteAheadLog(self.wal_path)
        with patch("engines.e3_wal.os.fsync", wraps=os.fsync) as mock_fsync:
            ack1 = wal.append_and_sync("ADD", "1", {"resource_name": "Water", "qty": 100})
            ack2 = wal.append_and_sync("UPDATE", "1", {"qty": 80})

        self.assertTrue(ack1["durable"])
        self.assertEqual(ack1["sequence"], 1)
        self.assertEqual(ack2["sequence"], 2)
        self.assertEqual(mock_fsync.call_count, 2)

        records = wal.read_records()
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["operation"], "ADD")
        self.assertEqual(records[1]["operation"], "UPDATE")

    def test_wal_fsync_failure_does_not_advance_sequence(self):
        wal = WriteAheadLog(self.wal_path)
        wal.append_and_sync("ADD", "1", {"qty": 10})
        self.assertEqual(wal.last_sequence(), 1)

        with patch("engines.e3_wal.os.fsync", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                wal.append_and_sync("ADD", "2", {"qty": 20})

        self.assertEqual(wal.last_sequence(), 1)

    def test_snapshot_save_and_load(self):
        snap_mgr = SnapshotManager(self.snapshot_dir)
        entries = [("1", {"name": "Food"}), ("2", {"name": "Medical"})]
        meta = snap_mgr.save_snapshot(entries, last_sequence=5)

        self.assertEqual(meta["last_sequence"], 5)
        self.assertEqual(meta["entry_count"], 2)

        loaded = snap_mgr.load_latest_snapshot()
        self.assertEqual(loaded["last_sequence"], 5)
        self.assertEqual(loaded["entries"], entries)

    def test_crash_recovery_replays_only_post_snapshot_wal_and_ignores_incomplete_tail(self):
        wal1 = WriteAheadLog(self.wal_path)
        snap1 = SnapshotManager(self.snapshot_dir)
        store1 = StubStoreForRecovery()

        wal1.append_and_sync("ADD", "1", {"name": "Water", "qty": 100})
        store1.add("1", {"name": "Water", "qty": 100})
        wal1.append_and_sync("ADD", "2", {"name": "Tents", "qty": 50})
        store1.add("2", {"name": "Tents", "qty": 50})

        snap1.save_snapshot(store1.export_entries(), last_sequence=2)

        wal1.append_and_sync("UPDATE", "1", {"qty": 75})
        wal1.append_and_sync("DELETE", "2", None)
        wal1.append_and_sync("ADD", "3", {"name": "Blankets", "qty": 200})

        with open(self.wal_path, "a", encoding="utf-8") as f:
            f.write('{"seq": 6, "operation": "ADD", "resource_id": "4"')

        wal2 = WriteAheadLog(self.wal_path)
        snap2 = SnapshotManager(self.snapshot_dir)
        store2 = StubStoreForRecovery()
        recovery = RecoveryManager()

        summary = recovery.recover(store2, wal2, snap2)

        self.assertEqual(summary["snapshot_sequence"], 2)
        self.assertEqual(summary["replayed_count"], 3)
        self.assertEqual(summary["skipped_incomplete"], 1)
        self.assertEqual(summary["final_sequence"], 5)
        self.assertEqual(store2.items["1"]["qty"], 75)
        self.assertFalse(store2.contains("2"))
        self.assertEqual(store2.items["3"]["name"], "Blankets")
        self.assertFalse(store2.contains("4"))
        self.assertEqual(wal2.last_sequence(), 5)


if __name__ == "__main__":
    unittest.main()
