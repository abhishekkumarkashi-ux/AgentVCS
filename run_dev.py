"""Run AgentVCS locally without competing with Docker on port 8000."""

import os
from pathlib import Path
import socket

import httpx
import uvicorn


def main():
    os.chdir(Path(__file__).resolve().parent)
    host = "127.0.0.1"
    for port in range(8001, 8011):
        url = f"http://{host}:{port}/dashboard"
        with socket.socket() as probe:
            try:
                probe.bind((host, port))
            except OSError:
                try:
                    response = httpx.get(url, timeout=2, trust_env=False)
                except httpx.HTTPError:
                    continue
                if response.is_success and "AgentVCS" in response.text and 'id="connect-form"' in response.text:
                    print(f"AgentVCS is already running at {url}")
                    return
                continue
        print(f"Dashboard at {url}", flush=True)
        uvicorn.run("server.main:app", host=host, port=port, reload=True, reload_dirs=["server"])
        return
    raise SystemExit("No available local port between 8001 and 8010.")


if __name__ == "__main__":
    main()
