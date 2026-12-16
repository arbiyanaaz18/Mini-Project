import os
import sys
import unittest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from engines.e1_memory_store import InMemoryResourceStore


class TestE1MemoryStore(unittest.TestCase):
    def _assert_list_consistency(self, store):
        forward = []
        curr = store.head
        while curr is not None:
            forward.append(curr.resource_id)
            if curr.next is not None:
                self.assertIs(curr.next.prev, curr)
            else:
                self.assertIs(curr, store.tail)
            curr = curr.next

        backward = []
        curr = store.tail
        while curr is not None:
            backward.append(curr.resource_id)
            if curr.prev is not None:
                self.assertIs(curr.prev.next, curr)
            else:
                self.assertIs(curr, store.head)
            curr = curr.prev

        self.assertEqual(forward, list(reversed(backward)))
        self.assertEqual(set(forward), set(store.hashmap.keys()))
        self.assertEqual(len(forward), store.size())

    def test_add_search_update_delete_and_dll_links(self):
        store = InMemoryResourceStore(capacity=3)
        store.add("1", {"resource_name": "Water", "available_quantity": 100})
        store.add("2", {"resource_name": "Food", "available_quantity": 50})
        self._assert_list_consistency(store)

        self.assertEqual(store.get_lru_id(), "1")
        self.assertEqual(store.get_mru_id(), "2")

        item = store.search("1")
        self.assertEqual(item["resource_name"], "Water")
        self.assertEqual(store.get_lru_id(), "2")
        self.assertEqual(store.get_mru_id(), "1")
        self._assert_list_consistency(store)

        updated = store.update("2", {"available_quantity": 75})
        self.assertEqual(updated["available_quantity"], 75)
        self.assertEqual(store.get_mru_id(), "2")
        self._assert_list_consistency(store)

        self.assertTrue(store.delete("2"))
        self.assertFalse(store.delete("999"))
        self.assertEqual(store.size(), 1)
        self._assert_list_consistency(store)

    def test_lru_eviction_and_capacity(self):
        store = InMemoryResourceStore(capacity=2)
        store.add("A", {"resource_name": "Item A"})
        store.add("B", {"resource_name": "Item B"})

        store.search("A")
        store.add("C", {"resource_name": "Item C"})

        self.assertFalse(store.contains("B"))
        self.assertIsNone(store.search("B"))
        self.assertTrue(store.contains("A"))
        self.assertTrue(store.contains("C"))
        self.assertEqual(store.size(), 2)
        self._assert_list_consistency(store)


if __name__ == "__main__":
    unittest.main()
