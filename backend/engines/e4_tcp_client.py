import json
import socket

from engines.e4_protocol import encode_message


class TCPClient:
    def __init__(self, host="127.0.0.1", port=5050, timeout=5.0):
        self.host = host
        self.port = port
        self.timeout = timeout

    def send_raw(self, payload):
        with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
            sock.settimeout(self.timeout)
            sock.sendall(encode_message(payload))

            buffer = b""
            while b"\n" not in buffer:
                chunk = sock.recv(4096)
                if not chunk:
                    raise ConnectionError("Server closed connection before sending a complete response.")
                buffer += chunk

            line, _ = buffer.split(b"\n", 1)
            return json.loads(line.decode("utf-8"))

    def send_request(self, command, resource_id=None, data=None, filters=None):
        payload = {"command": command}
        if resource_id is not None:
            payload["resource_id"] = str(resource_id)
        if data is not None:
            payload["data"] = data
        if filters is not None:
            payload["filters"] = filters
        return self.send_raw(payload)

    def add(self, resource_id, data):
        return self.send_request("ADD", resource_id=resource_id, data=data)

    def search(self, resource_id=None, filters=None):
        return self.send_request("SEARCH", resource_id=resource_id, filters=filters)

    def update(self, resource_id, data):
        return self.send_request("UPDATE", resource_id=resource_id, data=data)

    def delete(self, resource_id):
        return self.send_request("DELETE", resource_id=resource_id)
