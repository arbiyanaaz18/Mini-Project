from datetime import datetime, timezone
import json
import os
import threading


class SnapshotManager:
    def __init__(self, snapshot_dir, filename="snapshot.json"):
        self.snapshot_dir = snapshot_dir
        self.snapshot_path = os.path.join(self.snapshot_dir, filename)
        self._lock = threading.Lock()
        os.makedirs(self.snapshot_dir, exist_ok=True)

    def save_snapshot(self, entries, last_sequence):
        serialized_entries = [
            {"resource_id": str(rid), "data": dict(data)}
            for rid, data in entries
        ]
        payload = {
            "last_sequence": int(last_sequence),
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "entries": serialized_entries,
        }

        with self._lock:
            os.makedirs(self.snapshot_dir, exist_ok=True)
            tmp_path = self.snapshot_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.snapshot_path)

        return {
            "last_sequence": payload["last_sequence"],
            "timestamp": payload["timestamp"],
            "entry_count": len(serialized_entries),
            "path": self.snapshot_path,
        }

    def load_latest_snapshot(self):
        if not os.path.exists(self.snapshot_path):
            return None

        with self._lock:
            with open(self.snapshot_path, "r", encoding="utf-8") as f:
                payload = json.load(f)

        if not isinstance(payload, dict):
            raise ValueError("Invalid snapshot format.")

        last_seq = payload.get("last_sequence", 0)
        entries = payload.get("entries", [])
        if not isinstance(last_seq, int) or isinstance(last_seq, bool) or last_seq < 0:
            raise ValueError("Invalid snapshot sequence number.")
        if not isinstance(entries, list):
            raise ValueError("Invalid snapshot entries list.")

        validated_entries = []
        for item in entries:
            if not isinstance(item, dict):
                continue
            rid = item.get("resource_id")
            data = item.get("data")
            if isinstance(rid, str) and rid.strip() and isinstance(data, dict):
                validated_entries.append((rid, dict(data)))

        return {
            "last_sequence": last_seq,
            "timestamp": payload.get("timestamp"),
            "entries": validated_entries,
        }
