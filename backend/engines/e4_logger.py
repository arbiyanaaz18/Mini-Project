from datetime import datetime, timezone
import os
import threading


class OperationLogger:
    def __init__(self, log_file=None, max_entries=1000):
        self.log_file = log_file
        self.max_entries = max_entries
        self.entries = []
        self._lock = threading.Lock()

        if self.log_file:
            log_dir = os.path.dirname(os.path.abspath(self.log_file))
            os.makedirs(log_dir, exist_ok=True)

    def _timestamp(self):
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

    def _record(self, level, client_addr, command, resource_id, status, message):
        entry = {
            "timestamp": self._timestamp(),
            "level": level,
            "client": f"{client_addr[0]}:{client_addr[1]}" if isinstance(client_addr, tuple) else str(client_addr),
            "command": command,
            "resource_id": resource_id,
            "status": status,
            "message": message,
        }

        with self._lock:
            self.entries.append(entry)
            if len(self.entries) > self.max_entries:
                self.entries.pop(0)

            if self.log_file:
                line = (
                    f"{entry['timestamp']} [{entry['level']}] "
                    f"client={entry['client']} cmd={entry['command']} "
                    f"id={entry['resource_id']} status={entry['status']} "
                    f"msg={entry['message']}\n"
                )
                with open(self.log_file, "a", encoding="utf-8") as f:
                    f.write(line)

        return entry

    def log_operation(self, client_addr, command, resource_id, status, message=""):
        return self._record("INFO", client_addr, command, resource_id, status, message)

    def log_error(self, client_addr, message, command=None, resource_id=None):
        return self._record("ERROR", client_addr, command, resource_id, "ERROR", message)

    def get_logs(self, limit=None):
        with self._lock:
            if limit is None:
                return list(self.entries)
            return list(self.entries[-limit:])
