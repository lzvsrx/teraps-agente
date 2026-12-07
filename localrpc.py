"""Private connection between the desktop window and the background service."""
import http.client
import os
import socket
from pathlib import Path

HOST = "teraps.local"
ORIGIN = "teraps://app"


def socket_path():
    configured = os.environ.get("TERAPS_SOCKET")
    if configured:
        return Path(configured)
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    return runtime / "teraps" / "service.sock"


class LocalConnection(http.client.HTTPConnection):
    def __init__(self):
        super().__init__(HOST, timeout=180)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        try:
            self.sock.connect(str(socket_path()))
        except OSError:
            self.sock.close()
            self.sock = None
            raise


def call(method, path, body=None, content_type=None):
    headers = {"X-Teraps": "local"}
    if content_type:
        headers["Content-Type"] = content_type
    connection = LocalConnection()
    try:
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        return response.status, response.reason, response.getheaders(), response.read()
    finally:
        connection.close()
