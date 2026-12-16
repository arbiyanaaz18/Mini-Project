import os
import shutil
import sys
import tempfile
import unittest

BACKEND_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..")
)

if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import app, get_engine_system, shutdown_engine_system
from database import DB_PATH


class TestResourceCache(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.test_db = os.path.join(self.temp_dir.name, "test_resources.db")
        self.storage_dir = os.path.join(self.temp_dir.name, "storage")
        shutil.copyfile(DB_PATH, self.test_db)

        app.config["DATABASE"] = self.test_db
        app.config["STORAGE_DIR"] = self.storage_dir
        app.config["TESTING"] = True
        self.client = app.test_client()

    def tearDown(self):
        shutdown_engine_system()
        app.config["DATABASE"] = None
        app.config["STORAGE_DIR"] = None
        self.temp_dir.cleanup()

    def test_01_get_populates_and_reads_from_memory_store(self):
        response = self.client.get("/api/resources")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertGreater(data["total"], 0)
        engine_sys = get_engine_system()
        self.assertEqual(engine_sys.memory_store.size(), data["total"])

    def test_02_repeated_get_returns_consistent_results(self):
        first_response = self.client.get("/api/resources")
        self.assertEqual(first_response.status_code, 200)

        second_response = self.client.get("/api/resources")
        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(first_response.get_json(), second_response.get_json())

    def test_03_different_filters_return_matching_subsets(self):
        response_all = self.client.get("/api/resources")
        self.assertEqual(response_all.status_code, 200)

        response_category = self.client.get("/api/resources?category=Food")
        self.assertEqual(response_category.status_code, 200)
        cat_data = response_category.get_json()
        self.assertGreater(cat_data["total"], 0)
        self.assertLessEqual(cat_data["total"], response_all.get_json()["total"])
        for item in cat_data["resources"]:
            self.assertIn("food", item["category"].lower())

    def test_04_add_resource_updates_store_and_search(self):
        before = self.client.get("/api/resources").get_json()["total"]

        payload = {
            "resource_name": "Cache Test Resource",
            "category": "Food",
            "unit": "units",
            "total_quantity": 100,
            "available_quantity": 100,
            "warehouse_location": "Cache Test Warehouse",
        }
        add_response = self.client.post("/api/resources", json=payload)
        self.assertEqual(add_response.status_code, 201)
        resource_id = add_response.get_json()["resource"]["resource_id"]

        after = self.client.get("/api/resources").get_json()["total"]
        self.assertEqual(after, before + 1)

        single = self.client.get(f"/api/resources/{resource_id}")
        self.assertEqual(single.status_code, 200)
        self.assertEqual(single.get_json()["resource"]["resource_name"], "Cache Test Resource")

    def test_05_update_resource_updates_store_and_search(self):
        response = self.client.get("/api/resources")
        resource = response.get_json()["resources"][0]
        resource_id = resource["resource_id"]

        update_response = self.client.put(
            f"/api/resources/{resource_id}",
            json={
                "resource_name": resource["resource_name"],
                "category": resource["category"],
                "unit": resource["unit"],
                "total_quantity": resource["total_quantity"],
                "available_quantity": max(0, resource["available_quantity"] - 1),
                "warehouse_location": "Updated Hub",
            },
        )
        self.assertEqual(update_response.status_code, 200)

        fetched = self.client.get(f"/api/resources/{resource_id}").get_json()["resource"]
        self.assertEqual(fetched["warehouse_location"], "Updated Hub")

    def test_06_delete_resource_removes_from_store_and_search(self):
        create_response = self.client.post(
            "/api/resources",
            json={
                "resource_name": "Cache Delete Test",
                "category": "Medical",
                "unit": "units",
                "total_quantity": 50,
                "available_quantity": 50,
                "warehouse_location": "Cache Delete Warehouse",
            },
        )
        self.assertEqual(create_response.status_code, 201)
        resource_id = create_response.get_json()["resource"]["resource_id"]

        delete_response = self.client.delete(f"/api/resources/{resource_id}")
        self.assertIn(delete_response.status_code, [200, 204])

        missing = self.client.get(f"/api/resources/{resource_id}")
        self.assertEqual(missing.status_code, 404)

    def test_07_approval_synchronizes_resource_store(self):
        resources = self.client.get("/api/resources").get_json()["resources"]
        resource = next((r for r in resources if r["available_quantity"] >= 1), None)
        self.assertIsNotNone(resource, "No resource has available stock.")

        before_available = resource["available_quantity"]
        request_response = self.client.post(
            "/api/resources/request",
            json={
                "district_id": 1,
                "resource_id": resource["resource_id"],
                "requester_name": "Cache Approval Tester",
                "requester_contact": "9876543210",
                "quantity_requested": 1,
                "urgency_level": "High",
            },
        )
        self.assertEqual(request_response.status_code, 201)
        request_id = request_response.get_json()["request"]["request_id"]

        approval_response = self.client.put(
            f"/api/resources/requests/{request_id}/status",
            json={"status": "Approved", "reviewed_by": "Cache Test Coordinator"},
        )
        self.assertEqual(approval_response.status_code, 200)

        updated = self.client.get(f"/api/resources/{resource['resource_id']}").get_json()["resource"]
        self.assertEqual(updated["available_quantity"], before_available - 1)


if __name__ == "__main__":
    unittest.main()
