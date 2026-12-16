import os
import sys
import threading
import time
import unittest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from engines.e2_concurrency import ConcurrencyEngine, ReadWriteLock


class StubMemoryStore:
    def __init__(self):
        self.items = {}
        self.order = []

    def contains(self, resource_id):
        return resource_id in self.items

    def add(self, resource_id, data):
        self.items[resource_id] = dict(data)
        self.order.append(resource_id)
        return dict(self.items[resource_id])

    def search(self, resource_id):
        if resource_id not in self.items:
            return None
        self.order.remove(resource_id)
        self.order.append(resource_id)
        return dict(self.items[resource_id])

    def search_filtered(self, filters):
        return [dict(v) for v in self.items.values()]

    def update(self, resource_id, data):
        self.items[resource_id].update(data)
        self.order.remove(resource_id)
        self.order.append(resource_id)
        return dict(self.items[resource_id])

    def delete(self, resource_id):
        del self.items[resource_id]
        self.order.remove(resource_id)
        return True

    def export_entries(self):
        return [(rid, dict(self.items[rid])) for rid in self.order]


class StubWal:
    def __init__(self, fail=False):
        self.fail = fail
        self.seq = 0
        self.records = []

    def last_sequence(self):
        return self.seq

    def append_and_sync(self, op, resource_id, data):
        if self.fail:
            raise OSError("Simulated WAL failure")
        self.seq += 1
        self.records.append((self.seq, op, resource_id, data))
        return {"sequence": self.seq, "durable": True}


class TestE2ConcurrencyEngine(unittest.TestCase):
    def test_concurrent_readers_overlap(self):
        rw = ReadWriteLock()
        active_readers = 0
        max_concurrent = 0
        counter_lock = threading.Lock()
        barrier = threading.Barrier(4)

        def reader():
            nonlocal active_readers, max_concurrent
            with rw.read_lock():
                with counter_lock:
                    active_readers += 1
                    if active_readers > max_concurrent:
                        max_concurrent = active_readers
                barrier.wait(timeout=2.0)
                time.sleep(0.05)
                with counter_lock:
                    active_readers -= 1

        threads = [threading.Thread(target=reader) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=3.0)

        self.assertEqual(max_concurrent, 4)

    def test_writer_exclusion(self):
        rw = ReadWriteLock()
        active_writers = 0
        active_readers = 0
        violations = []
        state_lock = threading.Lock()

        def writer():
            nonlocal active_writers
            for _ in range(10):
                with rw.write_lock():
                    with state_lock:
                        active_writers += 1
                        if active_writers > 1 or active_readers > 0:
                            violations.append("writer overlap")
                    time.sleep(0.005)
                    with state_lock:
                        active_writers -= 1

        def reader():
            nonlocal active_readers
            for _ in range(10):
                with rw.read_lock():
                    with state_lock:
                        active_readers += 1
                        if active_writers > 0:
                            violations.append("reader during write")
                    time.sleep(0.003)
                    with state_lock:
                        active_readers -= 1

        threads = [threading.Thread(target=writer) for _ in range(3)]
        threads += [threading.Thread(target=reader) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        self.assertEqual(violations, [])

    def test_exception_releases_locks(self):
        rw = ReadWriteLock()
        with self.assertRaises(ValueError):
            with rw.write_lock():
                raise ValueError("boom")

        with rw.read_lock():
            pass

        with rw.write_lock():
            pass

    def test_concurrent_search_and_write_no_race_condition(self):
        store = StubMemoryStore()
        wal = StubWal()
        engine = ConcurrencyEngine(store, wal_engine=wal)

        engine.handle_request({"command": "ADD", "resource_id": "1", "data": {"qty": 100}})
        engine.handle_request({"command": "ADD", "resource_id": "2", "data": {"qty": 200}})

        errors = []

        def reader(idx):
            try:
                for _ in range(50):
                    resp = engine.handle_request({"command": "SEARCH", "resource_id": "1"})
                    self.assertEqual(resp["status"], "OK")
            except Exception as exc:
                errors.append(exc)

        def updater():
            try:
                for i in range(50):
                    resp = engine.handle_request(
                        {"command": "UPDATE", "resource_id": "2", "data": {"qty": 200 + i}}
                    )
                    self.assertEqual(resp["status"], "OK")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=reader, args=(i,)) for i in range(6)]
        threads.append(threading.Thread(target=updater))
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        self.assertEqual(errors, [])
        final = engine.handle_request({"command": "SEARCH", "resource_id": "2"})
        self.assertEqual(final["data"]["qty"], 249)

    def test_wal_failure_prevents_memory_mutation(self):
        store = StubMemoryStore()
        wal = StubWal(fail=True)
        engine = ConcurrencyEngine(store, wal_engine=wal)

        resp = engine.handle_request({"command": "ADD", "resource_id": "99", "data": {"qty": 10}})
        self.assertEqual(resp["status"], "ERROR")
        self.assertEqual(resp["code"], 500)

        self.assertFalse(store.contains("99"))
        with engine.rw_lock.write_lock():
            pass


if __name__ == "__main__":
    unittest.main()
