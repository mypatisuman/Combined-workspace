"""Start the isolated MCP pilot on an account-owned ngrok HTTPS hostname."""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, suppress
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from combined_ws_mcp.connector_pilot import LOCAL_ORIGIN, initialize, pilot_config, validate_origin

PORT = 8129
UPSTREAM = f"http://127.0.0.1:{PORT}"
AGENT_API = "http://127.0.0.1:4040"


def find_ngrok(executable: Path | None) -> str:
    if executable is not None:
        if not executable.is_file():
            raise SystemExit("The ngrok executable path does not exist.")
        return str(executable.resolve())
    installed = shutil.which("ngrok")
    if installed:
        return installed
    if os.name == "nt":
        import winreg

        with suppress(OSError), winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            folder, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
            downloads = Path(os.path.expandvars(folder))
            candidate = downloads / "ngrok-v3-stable-windows-amd64" / "ngrok.exe"
            if candidate.is_file():
                return str(candidate)
    raise SystemExit("Install the official ngrok CLI or pass --ngrok with the path to its executable.")


def discover_origin(tunnel: subprocess.Popen[bytes], endpoint_name: str) -> str:
    deadline = time.monotonic() + 30
    with httpx.Client(base_url=AGENT_API, timeout=2, trust_env=False) as client:
        while time.monotonic() < deadline and tunnel.poll() is None:
            try:
                status = client.get("/api/endpoints").raise_for_status().json()
                for endpoint in status.get("endpoints", []):
                    if (
                        endpoint.get("name") == endpoint_name
                        and endpoint.get("upstream", {}).get("url", "").rstrip("/") == UPSTREAM
                        and endpoint.get("url", "").startswith("https://")
                    ):
                        return validate_origin(endpoint["url"])
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(0.5)
    if tunnel.poll() is not None:
        raise SystemExit("ngrok exited before creating an endpoint. Check the ngrok message above.")
    raise SystemExit("Could not discover the ngrok URL. Check the local agent at port 4040 or pass --origin.")


def stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def wait_for_public_pilot(
    origin: str, pilot: subprocess.Popen[bytes], tunnel: subprocess.Popen[bytes],
) -> None:
    deadline = time.monotonic() + 35
    with httpx.Client(base_url=origin, timeout=3, trust_env=False) as client:
        while time.monotonic() < deadline and pilot.poll() is None and tunnel.poll() is None:
            try:
                health = client.get("/healthz").raise_for_status().json()
                metadata = client.get("/.well-known/oauth-protected-resource/mcp").raise_for_status().json()
                if (
                    health.get("service") == "combined-ws"
                    and health.get("status") == "ok"
                    and metadata.get("resource") == f"{origin}/mcp"
                    and metadata.get("authorization_servers") == [origin]
                ):
                    return
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(0.5)
    raise SystemExit("The pilot did not become reachable at the configured HTTPS origin.")


def start(origin: str | None, executable: Path | None, *, desktop: bool = False) -> None:
    ngrok = find_ngrok(executable)
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", PORT))
        except OSError as error:
            raise SystemExit(f"Port {PORT} is occupied. Stop the existing stable pilot first.") from error

    tunnel_env = os.environ.copy()
    if not tunnel_env.get("NGROK_AUTHTOKEN") and sys.stdin.isatty():
        provided = getpass("ngrok authtoken (Enter to use your existing ngrok configuration): ").strip()
        if provided:
            tunnel_env["NGROK_AUTHTOKEN"] = provided
    pilot_env = {key: value for key, value in os.environ.items() if key.upper() != "NGROK_AUTHTOKEN"}
    initialize()
    endpoint_name = f"combined-ws-pilot-{uuid4().hex[:8]}"
    print("Starting ngrok and checking the connector endpoint…", flush=True)
    with ExitStack() as children:
        tunnel = subprocess.Popen([
            ngrok, "http", UPSTREAM, "--url", origin or "https://", "--name", endpoint_name,
            "--inspect=false", "--log=stderr", "--log-level=warn",
        ], env=tunnel_env)
        children.callback(stop, tunnel)
        origin = origin or discover_origin(tunnel, endpoint_name)
        pilot = subprocess.Popen([
            sys.executable, "-m", "combined_ws_mcp.connector_pilot",
            "run", "--origin", origin, "--port", str(PORT),
            *(["--desktop"] if desktop else []),
        ], env=pilot_env)
        children.callback(stop, pilot)
        wait_for_public_pilot(origin, pilot, tunnel)
        pilot_config().with_name("pilot-stable-origin.txt").write_text(origin + "\n", encoding="utf-8")
        print(f"Connector ready: {origin}/mcp", flush=True)
        print("Keep this terminal open. Press Ctrl+C to stop the pilot and tunnel.", flush=True)
        while pilot.poll() is None and tunnel.poll() is None:
            time.sleep(1)
        raise SystemExit("The pilot or tunnel stopped. See the output above.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", help="Specify the HTTPS origin directly")
    parser.add_argument("--ngrok", type=Path, help="Path to the installed ngrok executable")
    parser.add_argument("--desktop", action="store_true", help="Enable the loopback-only Electron API")
    args = parser.parse_args()
    origin = validate_origin(args.origin) if args.origin else None
    if origin and (origin == LOCAL_ORIGIN or urlsplit(origin).hostname in ("localhost", "127.0.0.1")):
        parser.error("A public HTTPS hostname is required.")
    with suppress(KeyboardInterrupt):
        start(origin, args.ngrok, desktop=args.desktop)


if __name__ == "__main__":
    main()
