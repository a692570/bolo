"""Opt-in macOS smoke test. Public Telnyx calls use synthetic speech and may incur charges.

Run from a Bolo checkout with TELNYX_API_KEY set. The test uses a temporary
home for key validation and runs the release test binary with no inherited
credentials, shell profiles, or proxy settings.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app_window


def main():
    key = os.environ.get("TELNYX_API_KEY")
    if not key:
        raise SystemExit("Set TELNYX_API_KEY to run this live test.")
    build = subprocess.check_output(
        ["cargo", "test", "--release", "--locked", "--no-run", "--message-format=json"],
        text=True, cwd=ROOT,
    )
    binary = next(
        item["executable"] for item in map(json.loads, build.splitlines())
        if item.get("executable") and item["target"]["name"] == "bolo"
    )
    with tempfile.TemporaryDirectory() as home:
        env = {"HOME": home, "PATH": "/usr/bin:/bin", "BOLO_SYNTHETIC_TEST": "1"}
        path = Path(home) / ".bolo/env"
        path.parent.mkdir(mode=0o700)
        verdict, detail = app_window.validate_and_save_key(key, env_path=path)
        if verdict != "valid":
            raise SystemExit(detail)
        if path.stat().st_mode & 0o777 != 0o600:
            raise SystemExit("Expected an owner-only credentials file.")
        subprocess.run(
            ["say", "-o", str(Path(home) / "sample.wav"), "--data-format=LEI16@16000",
             "Please send the revised meeting notes to the entire team before Friday."],
            env=env, check=True,
        )
        subprocess.run(
            [binary, "--ignored", "--exact", "tests::live_public_dictation"],
            cwd=ROOT, env=env, check=True,
        )


if __name__ == "__main__":
    main()
