"""Start only this project's three loopback processes, with one explicit command."""

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent


def wait_ready(url, child):
    with httpx.Client(trust_env=False, timeout=1) as client:
        for _ in range(150):
            if child.poll() is not None:
                raise RuntimeError(
                    "Owned child exited before readiness. Inspect the workspace log."
                )
            try:
                response = client.get(url)
                if response.status_code == 200 and response.json().get("ready"):
                    return
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(0.1)
    raise RuntimeError("Owned local service did not become ready.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", default=str(ROOT / ".crosswalk"))
    parser.add_argument("--port", type=int, default=8900)
    parser.add_argument("--source-port", type=int, default=8901)
    parser.add_argument("--crm-port", type=int, default=8902)
    args = parser.parse_args()
    ports = [args.port, args.source_port, args.crm_port]
    if len(set(ports)) != 3 or any(not 1024 <= p <= 65535 for p in ports):
        parser.error("Choose three different nonprivileged ports.")
    for port in ports:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    home = Path(args.home).resolve()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    fresh = not (home / "source.sqlite").exists()
    children, logs = [], []
    env = {
        **os.environ,
        "CROSSWALK_HOME": str(home),
        "CROSSWALK_SOURCE": f"http://127.0.0.1:{args.source_port}",
        "CROSSWALK_CRM": f"http://127.0.0.1:{args.crm_port}",
    }

    def start(name, factory, port, role=None):
        log = (home / (name + ".log")).open("a")
        logs.append(log)
        child = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                factory,
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env={**env, **({"CROSSWALK_ROLE": role} if role else {})},
            stdout=log,
            stderr=log,
        )
        children.append(child)
        wait_ready(
            f"http://127.0.0.1:{port}" + ("/api/health" if name == "operator" else "/health"), child
        )

    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        start("source", "crosswalk.reference:create_reference", args.source_port, "source")
        start("crm", "crosswalk.reference:create_reference", args.crm_port, "crm")
        if fresh:
            subprocess.run(
                [sys.executable, "-m", "scripts.seed", "--source", env["CROSSWALK_SOURCE"]],
                cwd=ROOT,
                check=True,
            )
        start("operator", "crosswalk.app:create_app", args.port)
        print(
            f"Crosswalk ready: http://127.0.0.1:{args.port}/ — only the three owned children are managed.",
            flush=True,
        )
        while all(child.poll() is None for child in children):
            time.sleep(0.5)
        raise RuntimeError("An owned service stopped. Inspect its local log.")
    except KeyboardInterrupt:
        print("Stopping only Crosswalk's owned children.", flush=True)
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=7)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=3)
        for log in logs:
            log.close()


if __name__ == "__main__":
    main()
