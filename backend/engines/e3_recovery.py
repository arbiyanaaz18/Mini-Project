class RecoveryManager:
    def recover(self, memory_store, wal_engine, snapshot_engine):
        snapshot = snapshot_engine.load_latest_snapshot()
        snapshot_seq = 0

        if snapshot is not None:
            snapshot_seq = snapshot["last_sequence"]
            for rid, data in snapshot["entries"]:
                memory_store.add(rid, data)

        records, skipped_incomplete = wal_engine.read_records_with_status()
        replayed_count = 0
        seen_sequences = set()
        deleted_ids = set()
        max_seq = snapshot_seq

        for record in records:
            seq = record["seq"]
            if seq <= snapshot_seq or seq in seen_sequences:
                continue

            seen_sequences.add(seq)
            if seq > max_seq:
                max_seq = seq

            op = record["operation"].upper()
            rid = record["resource_id"]
            data = record.get("data")

            if op == "ADD":
                if memory_store.contains(rid):
                    memory_store.update(rid, data or {})
                else:
                    memory_store.add(rid, data or {})
                deleted_ids.discard(rid)
                replayed_count += 1
            elif op == "UPDATE":
                if memory_store.contains(rid):
                    memory_store.update(rid, data or {})
                    replayed_count += 1
            elif op == "DELETE":
                if memory_store.contains(rid):
                    memory_store.delete(rid)
                    deleted_ids.add(rid)
                    replayed_count += 1

        wal_engine.set_min_sequence(max_seq)

        return {
            "snapshot_sequence": snapshot_seq,
            "replayed_count": replayed_count,
            "skipped_incomplete": skipped_incomplete,
            "final_sequence": max_seq,
            "recovered_count": memory_store.size(),
            "deleted_ids": sorted(deleted_ids),
        }
