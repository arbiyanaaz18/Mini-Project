import os

from database import get_db_connection
from engines.e1_memory_store import InMemoryResourceStore
from engines.e2_concurrency import ConcurrencyEngine
from engines.e3_recovery import RecoveryManager
from engines.e3_snapshot import SnapshotManager
from engines.e3_wal import WriteAheadLog
from engines.e4_logger import OperationLogger
from engines.e4_network import TCPServer
from engines.e4_tcp_client import TCPClient


class ResourceEngineSystem:
    def __init__(
        self,
        db_path,
        storage_dir,
        capacity=100,
        host="127.0.0.1",
        port=0,
        snapshot_interval=50,
    ):
        self.db_path = db_path
        self.storage_dir = storage_dir
        self.capacity = capacity
        self.host = host
        self.port = port

        os.makedirs(self.storage_dir, exist_ok=True)
        self.wal_path = os.path.join(self.storage_dir, "wal.log")
        self.snapshot_dir = os.path.join(self.storage_dir, "snapshots")
        self.log_path = os.path.join(self.storage_dir, "operations.log")

        self.memory_store = InMemoryResourceStore(capacity=capacity)
        self.wal_engine = WriteAheadLog(self.wal_path)
        self.snapshot_engine = SnapshotManager(self.snapshot_dir)
        self.recovery_manager = RecoveryManager()
        self.recovery_summary = self.recovery_manager.recover(
            self.memory_store,
            self.wal_engine,
            self.snapshot_engine,
        )

        self.concurrency_engine = ConcurrencyEngine(
            self.memory_store,
            wal_engine=self.wal_engine,
            snapshot_engine=self.snapshot_engine,
            snapshot_interval=snapshot_interval,
        )
        self.logger = OperationLogger(log_file=self.log_path)
        self.server = TCPServer(
            host=self.host,
            port=self.port,
            request_handler=self.concurrency_engine.handle_request,
            logger=self.logger,
            thread_manager=self.concurrency_engine.thread_manager,
        )
        self.client = None

    def start(self):
        if not self.server.is_running():
            self.server.start()
            self.port = self.server.port
            self.client = TCPClient(host=self.host, port=self.port)
            self._sync_initial_state()
        return self

    def stop(self):
        self.server.stop()
        self.concurrency_engine.thread_manager.join_all()

    def _sync_initial_state(self):
        if not self.db_path or not os.path.exists(self.db_path):
            return

        has_snapshot = self.snapshot_engine.load_latest_snapshot() is not None
        has_wal = self.wal_engine.last_sequence() > 0

        if not has_snapshot and not has_wal and self.memory_store.size() == 0:
            conn = get_db_connection(self.db_path)
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT * FROM resources ORDER BY resource_id ASC;")
                rows = [dict(row) for row in cursor.fetchall()]
            finally:
                conn.close()

            for row in rows:
                self.client.add(str(row["resource_id"]), row)
            return

        if self.recovery_summary.get("replayed_count", 0) > 0:
            self._sync_recovered_to_sqlite()

    def _sync_recovered_to_sqlite(self):
        conn = get_db_connection(self.db_path)
        try:
            cursor = conn.cursor()
            for rid_str in self.recovery_summary.get("deleted_ids", []):
                try:
                    rid = int(rid_str)
                except (ValueError, TypeError):
                    continue
                cursor.execute(
                    "SELECT COUNT(*) AS cnt FROM resource_requests WHERE resource_id = ?;",
                    (rid,),
                )
                if cursor.fetchone()["cnt"] == 0:
                    cursor.execute("DELETE FROM resources WHERE resource_id = ?;", (rid,))

            for rid_str, item in self.memory_store.export_entries():
                try:
                    rid = int(item.get("resource_id", rid_str))
                except (ValueError, TypeError):
                    continue

                cursor.execute(
                    """
                    INSERT INTO resources (
                        resource_id, resource_name, category, unit,
                        total_quantity, available_quantity, allocated_quantity,
                        warehouse_location, status, is_demo_data
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(resource_id) DO UPDATE SET
                        resource_name = excluded.resource_name,
                        category = excluded.category,
                        unit = excluded.unit,
                        total_quantity = excluded.total_quantity,
                        available_quantity = excluded.available_quantity,
                        allocated_quantity = excluded.allocated_quantity,
                        warehouse_location = excluded.warehouse_location,
                        status = excluded.status;
                    """,
                    (
                        rid,
                        item["resource_name"],
                        item["category"],
                        item["unit"],
                        item["total_quantity"],
                        item["available_quantity"],
                        item["allocated_quantity"],
                        item["warehouse_location"],
                        item["status"],
                        item.get("is_demo_data", 0),
                    ),
                )
            conn.commit()
        finally:
            conn.close()
