"""Serve the local home page and OAuth callback from one Uvicorn process."""

import os
import socket
import sys
from contextlib import ExitStack
from pathlib import Path

import uvicorn


def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    os.environ.setdefault("HR_AI_HOME_URL", "http://localhost:3000")
    os.environ.setdefault("HR_AI_ZOHO_REDIRECT_URI", "http://localhost:8000/auth/zoho/callback")
    server = uvicorn.Server(uvicorn.Config("hr_ai.interfaces.api.main:app"))
    with ExitStack() as stack:
        listeners = []
        for port in (3000, 8000):
            listener = stack.enter_context(socket.socket())
            listener.bind(("127.0.0.1", port))
            listener.listen()
            listeners.append(listener)
        server.run(sockets=listeners)


if __name__ == "__main__":
    main()
