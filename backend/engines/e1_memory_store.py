
from engines.e1_node import ResourceNode


class InMemoryResourceStore:
    def __init__(self, capacity=100):
        if capacity <= 0:
            raise ValueError("Capacity must be greater than zero.")

        self.capacity = capacity
        self.hashmap = {}
        self.head = None
        self.tail = None

    def _insert_at_mru(self, node):
        node.prev = self.tail
        node.next = None

        if self.tail:
            self.tail.next = node
        else:
            self.head = node

        self.tail = node

    def _remove_node(self, node):
        if node.prev:
            node.prev.next = node.next
        else:
            self.head = node.next

        if node.next:
            node.next.prev = node.prev
        else:
            self.tail = node.prev

        node.prev = None
        node.next = None

    def _move_to_mru(self, node):
        if node is self.tail:
            return

        self._remove_node(node)
        self._insert_at_mru(node)

    def _evict_lru(self):
        if self.head is None:
            return None

        victim = self.head
        self._remove_node(victim)
        del self.hashmap[victim.resource_id]

        return victim.resource_id

    def contains(self, resource_id):
        return str(resource_id) in self.hashmap

    def size(self):
        return len(self.hashmap)

    def get_lru_id(self):
        if self.head is None:
            return None
        return self.head.resource_id

    def get_mru_id(self):
        if self.tail is None:
            return None
        return self.tail.resource_id

    def add(self, resource_id, data):
        rid = str(resource_id).strip()

        if not rid:
            raise ValueError("resource_id must be a non-empty string.")

        if not isinstance(data, dict):
            raise ValueError("data must be a dictionary.")

        if rid in self.hashmap:
            node = self.hashmap[rid]
            node.data = dict(data)
            self._move_to_mru(node)
            return dict(node.data)

        if len(self.hashmap) >= self.capacity:
            self._evict_lru()

        node = ResourceNode(rid, data)
        self.hashmap[rid] = node
        self._insert_at_mru(node)

        return dict(node.data)

    def search(self, resource_id):
        rid = str(resource_id).strip()
        node = self.hashmap.get(rid)

        if node is None:
            return None

        self._move_to_mru(node)
        return dict(node.data)

    def search_filtered(self, filters):
        category = str(filters.get("category") or "").strip().lower()
        status = str(filters.get("status") or "").strip().lower()
        search_text = str(filters.get("search") or "").strip().lower()

        matched_nodes = []
        current = self.head

        while current is not None:
            item = current.data
            matches = True

            if category and category not in str(item.get("category", "")).lower():
                matches = False

            if matches and status:
                if str(item.get("status", "")).lower() != status:
                    matches = False

            if matches and search_text:
                name_match = search_text in str(
                    item.get("resource_name", "")
                ).lower()

                location_match = search_text in str(
                    item.get("warehouse_location", "")
                ).lower()

                if not (name_match or location_match):
                    matches = False

            if matches:
                matched_nodes.append(current)

            current = current.next

        for node in matched_nodes:
            self._move_to_mru(node)

        def sort_key(node):
            resource_id = node.data.get("resource_id", node.resource_id)

            try:
                return (0, int(resource_id))
            except (ValueError, TypeError):
                return (1, str(resource_id))

        matched_nodes.sort(key=sort_key)

        return [dict(node.data) for node in matched_nodes]

    def update(self, resource_id, data):
        rid = str(resource_id).strip()
        node = self.hashmap.get(rid)

        if node is None:
            raise KeyError(f"Resource '{rid}' not found.")

        node.data.update(data)
        self._move_to_mru(node)

        return dict(node.data)

    def delete(self, resource_id):
        rid = str(resource_id).strip()
        node = self.hashmap.get(rid)

        if node is None:
            return False

        self._remove_node(node)
        del self.hashmap[rid]

        return True

    def export_entries(self):
        entries = []
        current = self.head

        while current is not None:
            entries.append((current.resource_id, dict(current.data)))
            current = current.next

        return entries

    def clear(self):
        self.hashmap.clear()
        self.head = None
        self.tail = None
