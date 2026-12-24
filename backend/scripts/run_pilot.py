"""Run the single-worker pilot with separate private and tunnel listeners."""

import argparse
from contextlib import ExitStack
import getpass
import os
from pathlib import Path
import re
import secrets
import socket
import sys

import uvicorn

# Allow execution from the project checkout without installing this runner.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from voice_platform.app import ANSWER_PATH, HANGUP_PATH, MEDIA_PATH, RECORDING_PATH, app

PRIVATE_PORT = 8080
TUNNEL_PORT = 8081
PILOT = Path(__file__).resolve().parents[2] / "data" / "pilot"


def write_private(path: Path, value: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        os.fchmod(out.fileno(), 0o600)
        out.write(value + "\n")


def load_or_create(path: Path) -> str:
    if not path.exists():
        write_private(path, secrets.token_hex(32))
    return path.read_text().strip()


async def ingress(scope, receive, send):
    kind = scope["type"]
    server = scope.get("server")
    if kind not in {"http", "websocket"} or (server and server[1] == PRIVATE_PORT):
        await app(scope, receive, send)
        return

    path = scope.get("path", "")
    if kind == "http":
        method = scope["method"]
        allowed = method == "POST" and (
            path in {ANSWER_PATH, HANGUP_PATH, RECORDING_PATH}
            or re.fullmatch(r"/vobiz/accounts/[^/]+/(answer|hangup|recording-ready)", path)
            or re.fullmatch(r"/vobiz/outbound/[^/]+/(ring|answer|hangup)", path)
        )
        if allowed or (method == "GET" and path == "/healthz"):
            await app(scope, receive, send)
        else:
            await send({"type": "http.response.start", "status": 404, "headers": []})
            await send({"type": "http.response.body", "body": b""})
    elif path.startswith(MEDIA_PATH + "/") or path.startswith("/media/direct/"):
        await app(scope, receive, send)
    else:
        await send({"type": "websocket.close", "code": 1008})


def serve(origin: str, mode: str, preflight: bool, direct_only: bool = False) -> None:
    token_path = PILOT / "vobiz.token"
    signing_token = os.environ.get("VOBIZ_AUTH_TOKEN")
    if not signing_token and token_path.is_file():
        signing_token = token_path.read_text().strip()
    if not signing_token and not preflight and not direct_only and not os.getenv("VOICE_CUSTOMERS_CONFIG"):
        raise SystemExit("Save the carrier token with --set-vobiz-token before starting live mode.")
    if preflight:
        os.environ.pop("VOICE_CUSTOMERS_CONFIG", None)

    os.environ["VOICE_PUBLIC_ORIGIN"] = origin
    os.environ["VOICE_RECORDING_MODE"] = "off" if preflight else mode
    os.environ["VOBIZ_AUTH_TOKEN"] = secrets.token_hex(32) if preflight else (signing_token or "")
    os.environ.setdefault("VOICE_MEDIA_SECRET", load_or_create(PILOT / "media.secret"))
    os.environ.setdefault("VOICE_PROVIDER_CREDENTIAL_KEY", load_or_create(PILOT / "provider-credential.key"))
    os.environ.setdefault("VOICE_OPERATOR_TOKEN", load_or_create(PILOT / "operator.token"))
    os.environ["VOICE_DB_PATH"] = str(PILOT / "preflight.sqlite3") if preflight else os.getenv(
        "VOICE_DB_PATH", str(PILOT / "calls.sqlite3"),
    )
    os.environ.setdefault("VOICE_RECORDING_DIR", str(PILOT / "recordings"))

    with ExitStack() as resources:
        listeners = []
        for port in (PRIVATE_PORT, TUNNEL_PORT):
            listener = resources.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", port))
            listeners.append(listener)
        print(f"{'Preflight' if preflight else 'Live pilot'} on ports {PRIVATE_PORT} and {TUNNEL_PORT}", flush=True)
        server = uvicorn.Server(uvicorn.Config(
            ingress, lifespan="on", access_log=False, log_level="warning",
            proxy_headers=False, ws="websockets", ws_max_size=65536,
            ws_max_queue=16, ws_ping_interval=15, ws_ping_timeout=10,
        ))
        server.run(sockets=listeners)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", help="Public HTTPS origin of the callback tunnel")
    parser.add_argument("--mode", default="platform", choices=("off", "vobiz", "platform"))
    parser.add_argument("--preflight", action="store_true", help="Use a random signing token and a separate call DB")
    parser.add_argument("--direct-only", action="store_true", help="Allow web/mobile sessions without a carrier token")
    parser.add_argument("--set-vobiz-token", action="store_true", help="Save the carrier signing token with a hidden prompt")
    args = parser.parse_args()
    os.umask(0o077)
    PILOT.mkdir(parents=True, exist_ok=True)
    if args.set_vobiz_token:
        if not sys.stdin.isatty():
            raise SystemExit("Run this command in your terminal so the token can be entered without echo.")
        token = getpass.getpass("Vobiz Auth Token: ").strip()
        if not token:
            raise SystemExit("The token cannot be empty.")
        write_private(PILOT / "vobiz.token", token)
        print("Vobiz Auth Token saved locally.")
        return
    if not args.origin:
        parser.error("--origin is required to start the bridge")
    serve(args.origin, args.mode, args.preflight, args.direct_only)


if __name__ == "__main__":
    main()
