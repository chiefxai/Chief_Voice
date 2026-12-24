"""Start the local console API using the existing pilot data directory."""

import os
from pathlib import Path
import secrets
import sys

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))
from run_pilot import load_or_create, PILOT


def main() -> None:
    os.umask(0o077)
    PILOT.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("VOICE_PUBLIC_ORIGIN", "https://localhost:5173")
    os.environ.setdefault("VOICE_MEDIA_SECRET", load_or_create(PILOT / "media.secret"))
    os.environ.setdefault("VOICE_PROVIDER_CREDENTIAL_KEY", load_or_create(PILOT / "provider-credential.key"))
    os.environ.setdefault("VOICE_OPERATOR_TOKEN", load_or_create(PILOT / "operator.token"))
    os.environ.setdefault("VOICE_DB_PATH", str(PILOT / "calls.sqlite3"))
    os.environ.setdefault("VOICE_RECORDING_DIR", str(PILOT / "recordings"))
    os.environ.setdefault("VOICE_AUTH_PROVIDER", "local")
    os.environ.setdefault("VOICE_AUTH_COOKIE_SECURE", "false")
    os.environ.setdefault("VOICE_AUTH_BOOTSTRAP_WORKSPACE_IDS", "default")
    os.environ.setdefault("VOICE_SUPER_ADMIN_EMAILS", "demo@chiefvoice.local")
    token_file = PILOT / "vobiz.token"
    if token_file.is_file():
        os.environ.setdefault("VOBIZ_AUTH_TOKEN", token_file.read_text().strip())
    import uvicorn

    uvicorn.run("voice_platform.app:app", host="127.0.0.1", port=8080,
                reload=True, reload_dirs=[str(BACKEND / "voice_platform")],
                ws_max_size=65536, ws_max_queue=16, access_log=False)


if __name__ == "__main__":
    main()
