import socket
import threading

from engines.e4_logger import OperationLogger
from engines.e4_protocol import (
    build_response,
    encode_message,
    parse_request,
    validate_request,
)


class TCPServer:
    def __init__(
        self,
        host="127.0.0.1",
        port=5050,
        request_handler=None,
        logger=None,
        thread_manager=None,
    ):
        self.host = host
        self.port = port
        self.request_handler = request_handler
        self.logger = logger or OperationLogger()
        self.thread_manager = thread_manager

        self._server_socket = None
        self._accept_thread = None
        self._running = False
        self._clients_lock = threading.Lock()
        self._client_sockets = set()
        self._client_threads = []

    def is_running(self):
        return self._running

    def start(self):
        if self._running:
            return

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(64)
        sock.settimeout(0.5)

        self.port = sock.getsockname()[1]
        self._server_socket = sock
        self._running = True

        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()

    def stop(self):
        self._running = False

        if self._server_socket is not None:
            try:
                self._server_socket.close()
            except OSError:
                pass
            self._server_socket = None

        with self._clients_lock:
            sockets = list(self._client_sockets)
            self._client_sockets.clear()

        for client_sock in sockets:
            try:
                client_sock.close()
            except OSError:
                pass

        if self._accept_thread is not None and self._accept_thread.is_alive():
            self._accept_thread.join(timeout=2.0)

        for thread in list(self._client_threads):
            if thread.is_alive():
                thread.join(timeout=1.0)
        self._client_threads.clear()

    def _accept_loop(self):
        while self._running and self._server_socket is not None:
            try:
                client_sock, client_addr = self._server_socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            with self._clients_lock:
                self._client_sockets.add(client_sock)

            if self.thread_manager is not None:
                thread = self.thread_manager.start_client_thread(
                    target=self._handle_client,
                    args=(client_sock, client_addr),
                )
            else:
                thread = threading.Thread(
                    target=self._handle_client,
                    args=(client_sock, client_addr),
                    daemon=True,
                )
                thread.start()

            self._client_threads = [t for t in self._client_threads if t.is_alive()]
            if thread is not None:
                self._client_threads.append(thread)

    def _send_response(self, client_sock, payload):
        client_sock.sendall(encode_message(payload))

    def _process_line(self, line, client_addr):
        raw_req, parse_err = parse_request(line)
        if parse_err:
            self.logger.log_error(client_addr, parse_err)
            return build_response("ERROR", error=parse_err, code=400)

        req, val_err = validate_request(raw_req)
        if val_err:
            self.logger.log_error(
                client_addr,
                val_err,
                command=raw_req.get("command"),
                resource_id=raw_req.get("resource_id"),
            )
            return build_response(
                "ERROR",
                command=raw_req.get("command"),
                resource_id=raw_req.get("resource_id"),
                error=val_err,
                code=400,
            )

        if self.request_handler is None:
            err_msg = "No engine request handler configured."
            self.logger.log_error(
                client_addr,
                err_msg,
                command=req["command"],
                resource_id=req["resource_id"],
            )
            return build_response(
                "ERROR",
                command=req["command"],
                resource_id=req["resource_id"],
                error=err_msg,
                code=500,
            )

        try:
            response = self.request_handler(req)
        except Exception as exc:
            err_msg = str(exc)
            self.logger.log_error(
                client_addr,
                err_msg,
                command=req["command"],
                resource_id=req["resource_id"],
            )
            return build_response(
                "ERROR",
                command=req["command"],
                resource_id=req["resource_id"],
                error=err_msg,
                code=500,
            )

        status = response.get("status", "OK")
        if status == "OK":
            self.logger.log_operation(
                client_addr,
                req["command"],
                req["resource_id"],
                status,
                "Operation completed",
            )
        else:
            self.logger.log_error(
                client_addr,
                response.get("error", "Operation failed"),
                command=req["command"],
                resource_id=req["resource_id"],
            )
        return response

    def _handle_client(self, client_sock, client_addr):
        buffer = b""
        try:
            client_sock.settimeout(1.0)
            while self._running:
                try:
                    chunk = client_sock.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break

                if not chunk:
                    break

                buffer += chunk
                while b"\n" in buffer:
                    raw_line, buffer = buffer.split(b"\n", 1)
                    try:
                        line = raw_line.decode("utf-8")
                    except UnicodeDecodeError:
                        err_msg = "Invalid UTF-8 encoding."
                        self.logger.log_error(client_addr, err_msg)
                        response = build_response("ERROR", error=err_msg, code=400)
                    else:
                        response = self._process_line(line, client_addr)

                    try:
                        self._send_response(client_sock, response)
                    except OSError:
                        return
        except Exception as exc:
            self.logger.log_error(client_addr, f"Client handler error: {exc}")
        finally:
            with self._clients_lock:
                self._client_sockets.discard(client_sock)
            try:
                client_sock.close()
            except OSError:
                pass
