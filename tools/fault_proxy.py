"""Local test-only HTTP proxy. Never install it as a production endpoint."""
import socket
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx


@contextmanager
def fault_proxy(target, fault):
    if fault not in {"http_error_once", "lost_write_response_once"}:
        raise ValueError("Unknown fault")
    state = {"injected": False, "upstream_status": None}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def reply(self, status, content, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(content)
            self.close_connection = True

        def forward(self):
            if self.command == "GET" and fault == "http_error_once":
                with lock:
                    fail = not state["injected"]
                    if fail:
                        state["injected"] = True
                if fail:
                    self.reply(503, b'{"detail":"Injected HTTP failure"}')
                    return

            n = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(n) if n else b""
            allowed = {"authorization", "idempotency-key", "x-tools-write-token", "content-type"}
            headers = {k: v for k, v in self.headers.items() if k.lower() in allowed}
            try:
                with httpx.Client(timeout=15, trust_env=False) as client:
                    response = client.request(
                        self.command, target.rstrip("/") + self.path,
                        content=body, headers=headers,
                    )
            except httpx.RequestError:
                self.reply(502, b'{"detail":"Upstream unavailable"}')
                return

            if (self.command == "POST" and self.path.split("?")[0] == "/tickets"
                    and fault == "lost_write_response_once" and response.is_success):
                with lock:
                    lose = not state["injected"]
                    if lose:
                        state["injected"] = True
                        state["upstream_status"] = response.status_code
                if lose:
                    # Upstream already returned success; deliberately send no HTTP bytes.
                    self.close_connection = True
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return

            self.reply(response.status_code, response.content,
                       response.headers.get("Content-Type", "application/json"))

        do_GET = forward
        do_POST = forward

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
