"""HTTP server for the API and the shop page."""

import json
import sqlite3
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

from backend.api.errors import ApiError
from backend.api.routes import handle
from backend.db.connection import connect

FRONTEND = Path(__file__).parents[2] / "frontend"


class ShopHandler(SimpleHTTPRequestHandler):
    """Answers /api requests and serves the front end for everything else."""

    def __init__(self, *args, conn: sqlite3.Connection, **kwargs) -> None:
        self.conn = conn
        super().__init__(*args, directory=str(FRONTEND), **kwargs)

    def do_GET(self) -> None:
        if self.path.startswith("/api/"):
            self.answer("GET")
        else:
            super().do_GET()

    def do_POST(self) -> None:
        self.answer("POST")

    def answer(self, method: str) -> None:
        """Run an API request and reply with JSON."""
        try:
            size = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(size) or b"{}")
            token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            status, reply = 200, handle(self.conn, method, self.path, body, token)
        except ApiError as error:
            status, reply = error.status, {"error": error.message}
        except (KeyError, TypeError, ValueError, sqlite3.IntegrityError) as error:
            status, reply = 400, {"error": str(error)}
        data = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main(port: int = 8090) -> None:
    """Start the shop on this computer."""
    handler = partial(ShopHandler, conn=connect("shop.db"))
    print(f"Corner Shop is at http://127.0.0.1:{port}")
    HTTPServer(("127.0.0.1", port), handler).serve_forever()


if __name__ == "__main__":
    main()
