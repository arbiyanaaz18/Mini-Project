import json
import os
import socket
import sys
import threading
import unittest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from engines.e4_logger import OperationLogger
from engines.e4_network import TCPServer
from engines.e4_protocol import build_response, parse_request, validate_request
from engines.e4_tcp_client import TCPClient


class FakeEngineDispatcher:
    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    def handle(self, req):
        cmd = req["command"]
        rid = req["resource_id"]

        with self.lock:
            if cmd == "ADD":
                self.items[rid] = dict(req["data"])
                return build_response("OK", command=cmd, resource_id=rid, data=self.items[rid], code=201)

            if cmd == "SEARCH":
                if rid is not None:
                    item = self.items.get(rid)
                    if item is None:
                        return build_response("ERROR", command=cmd, resource_id=rid, error="Not found", code=404)
                    return build_response("OK", command=cmd, resource_id=rid, data=dict(item), code=200)
                return build_response("OK", command=cmd, data=list(self.items.values()), code=200)

            if cmd == "UPDATE":
                if rid not in self.items:
                    return build_response("ERROR", command=cmd, resource_id=rid, error="Not found", code=404)
                self.items[rid].update(req["data"])
                return build_response("OK", command=cmd, resource_id=rid, data=dict(self.items[rid]), code=200)

            if cmd == "DELETE":
                if rid not in self.items:
                    return build_response("ERROR", command=cmd, resource_id=rid, error="Not found", code=404)
                del self.items[rid]
                return build_response("OK", command=cmd, resource_id=rid, data={"deleted": True}, code=200)

        return build_response("ERROR", command=cmd, error="Unsupported command", code=400)


class TestE4NetworkEngine(unittest.TestCase):
    def setUp(self):
        self.dispatcher = FakeEngineDispatcher()
        self.logger = OperationLogger()
        self.server = TCPServer(
            host="127.0.0.1",
            port=0,
            request_handler=self.dispatcher.handle,
            logger=self.logger,
        )
        self.server.start()
        self.client = TCPClient(host="127.0.0.1", port=self.server.port)

    def tearDown(self):
        self.server.stop()

    def test_protocol_parsing_and_validation(self):
        parsed, err = parse_request('{"command": "add", "resource_id": 1, "data": {"name": "Water"}}')
        self.assertIsNone(err)
        norm, val_err = validate_request(parsed)
        self.assertIsNone(val_err)
        self.assertEqual(norm["command"], "ADD")
        self.assertEqual(norm["resource_id"], "1")

        _, bad_json_err = parse_request("{invalid")
        self.assertIsNotNone(bad_json_err)

        _, bad_cmd_err = validate_request({"command": "DROP", "resource_id": "1"})
        self.assertIsNotNone(bad_cmd_err)

        _, missing_data_err = validate_request({"command": "ADD", "resource_id": "1"})
        self.assertIsNotNone(missing_data_err)

    def test_tcp_crud_operations_and_logs(self):
        add_resp = self.client.add("101", {"resource_name": "Food Kits", "available_quantity": 50})
        self.assertEqual(add_resp["status"], "OK")
        self.assertEqual(add_resp["code"], 201)

        search_resp = self.client.search(resource_id="101")
        self.assertEqual(search_resp["status"], "OK")
        self.assertEqual(search_resp["data"]["resource_name"], "Food Kits")

        update_resp = self.client.update("101", {"available_quantity": 40})
        self.assertEqual(update_resp["status"], "OK")
        self.assertEqual(update_resp["data"]["available_quantity"], 40)

        delete_resp = self.client.delete("101")
        self.assertEqual(delete_resp["status"], "OK")

        missing_resp = self.client.search(resource_id="101")
        self.assertEqual(missing_resp["status"], "ERROR")
        self.assertEqual(missing_resp["code"], 404)

        logs = self.logger.get_logs()
        self.assertGreaterEqual(len(logs), 5)
        self.assertTrue(all("timestamp" in entry for entry in logs))

    def test_invalid_requests_over_tcp(self):
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=5.0) as sock:
            sock.sendall(b"not json\n")
            resp1 = json.loads(sock.recv(4096).decode("utf-8").strip())
            self.assertEqual(resp1["status"], "ERROR")
            self.assertEqual(resp1["code"], 400)

            sock.sendall(b'{"command": "INVALID", "resource_id": "1"}\n')
            resp2 = json.loads(sock.recv(4096).decode("utf-8").strip())
            self.assertEqual(resp2["status"], "ERROR")
            self.assertEqual(resp2["code"], 400)

    def test_multiple_simultaneous_clients(self):
        errors = []

        def worker(idx):
            try:
                c = TCPClient("127.0.0.1", self.server.port)
                rid = f"res-{idx}"
                r1 = c.add(rid, {"name": f"Item {idx}", "qty": idx})
                self.assertEqual(r1["status"], "OK")
                r2 = c.search(resource_id=rid)
                self.assertEqual(r2["data"]["qty"], idx)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(15)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        self.assertEqual(errors, [])

    def test_disconnected_client_does_not_affect_server(self):
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=5.0) as sock:
            sock.sendall(b'{"command": "ADD"')

        resp = self.client.add("202", {"name": "Medical Kit"})
        self.assertEqual(resp["status"], "OK")


if __name__ == "__main__":
    unittest.main()
