from contextlib import contextmanager
import threading

from engines.e4_protocol import build_response


class ClientThreadManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._threads = []

    def start_client_thread(self, target, args=()):
        thread = threading.Thread(target=target, args=args, daemon=True)
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)
        thread.start()
        return thread

    def active_count(self):
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            return len(self._threads)

    def join_all(self, timeout=2.0):
        with self._lock:
            threads = list(self._threads)
        for thread in threads:
            if thread.is_alive():
                thread.join(timeout=timeout)
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]


class ReadWriteLock:
    def __init__(self):
        self._cond = threading.Condition(threading.Lock())
        self._readers = 0
        self._writers_waiting = 0
        self._writer_active = False

    def acquire_read(self):
        with self._cond:
            while self._writer_active or self._writers_waiting > 0:
                self._cond.wait()
            self._readers += 1

    def release_read(self):
        with self._cond:
            if self._readers <= 0:
                raise RuntimeError("Cannot release unacquired read lock.")
            self._readers -= 1
            if self._readers == 0:
                self._cond.notify_all()

    def acquire_write(self):
        with self._cond:
            self._writers_waiting += 1
            try:
                while self._writer_active or self._readers > 0:
                    self._cond.wait()
                self._writer_active = True
            finally:
                self._writers_waiting -= 1

    def release_write(self):
        with self._cond:
            if not self._writer_active:
                raise RuntimeError("Cannot release unacquired write lock.")
            self._writer_active = False
            self._cond.notify_all()

    @contextmanager
    def read_lock(self):
        self.acquire_read()
        try:
            yield
        finally:
            self.release_read()

    @contextmanager
    def write_lock(self):
        self.acquire_write()
        try:
            yield
        finally:
            self.release_write()


class ConcurrencyEngine:
    # Lock acquisition order: rw_lock (read or write) -> lru_lock.
    def __init__(self, memory_store, wal_engine=None, snapshot_engine=None, snapshot_interval=50):
        self.memory_store = memory_store
        self.wal_engine = wal_engine
        self.snapshot_engine = snapshot_engine
        self.snapshot_interval = snapshot_interval

        self.thread_manager = ClientThreadManager()
        self.rw_lock = ReadWriteLock()
        self.lru_lock = threading.Lock()
        self._ops_since_snapshot = 0

    @contextmanager
    def lru_mutation_lock(self):
        self.lru_lock.acquire()
        try:
            yield
        finally:
            self.lru_lock.release()

    def _maybe_checkpoint(self, seq):
        if self.snapshot_engine is None or self.snapshot_interval <= 0:
            return
        self._ops_since_snapshot += 1
        if self._ops_since_snapshot >= self.snapshot_interval:
            with self.lru_mutation_lock():
                entries = self.memory_store.export_entries()
            self.snapshot_engine.save_snapshot(entries, seq)
            self._ops_since_snapshot = 0

    def create_checkpoint(self):
        if self.snapshot_engine is None:
            return None
        with self.rw_lock.write_lock():
            with self.lru_mutation_lock():
                entries = self.memory_store.export_entries()
            last_seq = self.wal_engine.last_sequence() if self.wal_engine is not None else 0
            return self.snapshot_engine.save_snapshot(entries, last_seq)

    def handle_request(self, request):
        command = request["command"]
        resource_id = request.get("resource_id")
        data = request.get("data")
        filters = request.get("filters")

        if command == "SEARCH":
            return self._handle_search(resource_id, filters)
        if command == "ADD":
            return self._handle_add(resource_id, data)
        if command == "UPDATE":
            return self._handle_update(resource_id, data)
        if command == "DELETE":
            return self._handle_delete(resource_id)

        return build_response("ERROR", command=command, error="Unsupported command.", code=400)

    def _handle_search(self, resource_id, filters):
        with self.rw_lock.read_lock():
            if resource_id is not None:
                with self.lru_mutation_lock():
                    item = self.memory_store.search(resource_id)
                if item is None:
                    return build_response(
                        "ERROR",
                        command="SEARCH",
                        resource_id=resource_id,
                        error=f"Resource '{resource_id}' not found.",
                        code=404,
                    )
                return build_response(
                    "OK",
                    command="SEARCH",
                    resource_id=resource_id,
                    data=item,
                    code=200,
                )

            with self.lru_mutation_lock():
                items = self.memory_store.search_filtered(filters or {})
            return build_response(
                "OK",
                command="SEARCH",
                data={"resources": items, "total": len(items)},
                code=200,
            )

    def _append_wal(self, command, resource_id, data):
        if self.wal_engine is None:
            return 0, None
        try:
            ack = self.wal_engine.append_and_sync(command, resource_id, data)
        except Exception as exc:
            return None, build_response(
                "ERROR",
                command=command,
                resource_id=resource_id,
                error=f"WAL durability write failed: {exc}",
                code=500,
            )
        if not ack or not ack.get("durable"):
            return None, build_response(
                "ERROR",
                command=command,
                resource_id=resource_id,
                error="WAL durability write failed.",
                code=500,
            )
        return ack["sequence"], None

    def _handle_add(self, resource_id, data):
        with self.rw_lock.write_lock():
            if self.memory_store.contains(resource_id):
                return build_response(
                    "ERROR",
                    command="ADD",
                    resource_id=resource_id,
                    error=f"Resource '{resource_id}' already exists.",
                    code=409,
                )

            seq, err_resp = self._append_wal("ADD", resource_id, data)
            if err_resp is not None:
                return err_resp

            try:
                with self.lru_mutation_lock():
                    stored = self.memory_store.add(resource_id, data)
            except Exception as exc:
                if self.wal_engine is not None:
                    try:
                        self.wal_engine.append_and_sync("DELETE", resource_id, None)
                    except Exception:
                        pass
                return build_response(
                    "ERROR",
                    command="ADD",
                    resource_id=resource_id,
                    error=f"In-memory store update failed: {exc}",
                    code=500,
                )

            self._maybe_checkpoint(seq)
            return build_response(
                "OK",
                command="ADD",
                resource_id=resource_id,
                data=stored,
                code=201,
            )

    def _handle_update(self, resource_id, data):
        with self.rw_lock.write_lock():
            if not self.memory_store.contains(resource_id):
                return build_response(
                    "ERROR",
                    command="UPDATE",
                    resource_id=resource_id,
                    error=f"Resource '{resource_id}' not found.",
                    code=404,
                )

            prev_snapshot = dict(self.memory_store.hashmap[str(resource_id)].data) if hasattr(self.memory_store, "hashmap") else None

            seq, err_resp = self._append_wal("UPDATE", resource_id, data)
            if err_resp is not None:
                return err_resp

            try:
                with self.lru_mutation_lock():
                    updated = self.memory_store.update(resource_id, data)
            except Exception as exc:
                if self.wal_engine is not None and prev_snapshot is not None:
                    try:
                        self.wal_engine.append_and_sync("UPDATE", resource_id, prev_snapshot)
                    except Exception:
                        pass
                return build_response(
                    "ERROR",
                    command="UPDATE",
                    resource_id=resource_id,
                    error=f"In-memory store update failed: {exc}",
                    code=500,
                )

            self._maybe_checkpoint(seq)
            return build_response(
                "OK",
                command="UPDATE",
                resource_id=resource_id,
                data=updated,
                code=200,
            )

    def _handle_delete(self, resource_id):
        with self.rw_lock.write_lock():
            if not self.memory_store.contains(resource_id):
                return build_response(
                    "ERROR",
                    command="DELETE",
                    resource_id=resource_id,
                    error=f"Resource '{resource_id}' not found.",
                    code=404,
                )

            prev_snapshot = dict(self.memory_store.hashmap[str(resource_id)].data) if hasattr(self.memory_store, "hashmap") else None

            seq, err_resp = self._append_wal("DELETE", resource_id, None)
            if err_resp is not None:
                return err_resp

            try:
                with self.lru_mutation_lock():
                    self.memory_store.delete(resource_id)
            except Exception as exc:
                if self.wal_engine is not None and prev_snapshot is not None:
                    try:
                        self.wal_engine.append_and_sync("ADD", resource_id, prev_snapshot)
                    except Exception:
                        pass
                return build_response(
                    "ERROR",
                    command="DELETE",
                    resource_id=resource_id,
                    error=f"In-memory store delete failed: {exc}",
                    code=500,
                )

            self._maybe_checkpoint(seq)
            return build_response(
                "OK",
                command="DELETE",
                resource_id=resource_id,
                data={"deleted": True},
                code=200,
            )
