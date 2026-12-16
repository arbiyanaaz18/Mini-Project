from datetime import datetime, timezone
import json
import os
import threading


VALID_WAL_OPS = {"ADD", "UPDATE", "DELETE"}


class WriteAheadLog:
    def __init__(self, wal_path):
        self.wal_path = wal_path
        self._lock = threading.Lock()
        self._sequence = 0

        wal_dir = os.path.dirname(os.path.abspath(self.wal_path))
        os.makedirs(wal_dir, exist_ok=True)
        self._sync_sequence_from_disk()

    def _sync_sequence_from_disk(self):
        records, _ = self.read_records_with_status()
        if records:
            self._sequence = max(rec["seq"] for rec in records)

    def last_sequence(self):
        with self._lock:
            return self._sequence

    def set_min_sequence(self, seq):
        with self._lock:
            if seq > self._sequence:
                self._sequence = seq

    def append_and_sync(self, operation, resource_id, data):
        op = operation.strip().upper()
        if op not in VALID_WAL_OPS:
            raise ValueError(f"Unsupported WAL operation: {operation}")

        rid = str(resource_id).strip()
        if not rid:
            raise ValueError("WAL record requires a non-empty resource_id.")

        with self._lock:
            next_seq = self._sequence + 1
            record = {
                "seq": next_seq,
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "operation": op,
                "resource_id": rid,
                "data": data,
            }
            encoded = json.dumps(record) + "\n"

            with open(self.wal_path, "a", encoding="utf-8") as f:
                f.write(encoded)
                f.flush()
                os.fsync(f.fileno())

            self._sequence = next_seq
            return {
                "sequence": next_seq,
                "timestamp": record["timestamp"],
                "durable": True,
            }

    def read_records(self):
        records, _ = self.read_records_with_status()
        return records

    def read_records_with_status(self):
        if not os.path.exists(self.wal_path):
            return [], 0

        with open(self.wal_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        records = []
        skipped_incomplete = 0
        total_lines = len(lines)

        for idx, raw_line in enumerate(lines):
            is_last_line = idx == total_lines - 1
            stripped = raw_line.strip()
            if not stripped:
                continue

            if is_last_line and not raw_line.endswith("\n"):
                try:
                    parsed = json.loads(stripped)
                except ValueError:
                    skipped_incomplete += 1
                    continue
                if not self._is_valid_record(parsed):
                    skipped_incomplete += 1
                    continue
                records.append(parsed)
                continue

            try:
                parsed = json.loads(stripped)
            except ValueError:
                if is_last_line:
                    skipped_incomplete += 1
                    continue
                raise ValueError(f"Corrupt WAL record at line {idx + 1}.")

            if not self._is_valid_record(parsed):
                if is_last_line:
                    skipped_incomplete += 1
                    continue
                raise ValueError(f"Invalid WAL record structure at line {idx + 1}.")

            records.append(parsed)

        return records, skipped_incomplete

    def _is_valid_record(self, record):
        if not isinstance(record, dict):
            return False
        seq = record.get("seq")
        op = record.get("operation")
        rid = record.get("resource_id")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq <= 0:
            return False
        if not isinstance(op, str) or op.upper() not in VALID_WAL_OPS:
            return False
        if not isinstance(rid, str) or not rid.strip():
            return False
        return True
