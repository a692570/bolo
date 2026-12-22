"""Opt-in macOS smoke test. Public Telnyx calls use synthetic speech and may incur charges.

Run from a Bolo checkout with TELNYX_API_KEY set. The test uses a temporary
home for key validation and runs the release test binary with no inherited
credentials, shell profiles, or proxy settings.
"""
import argparse
import array
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app_window


def synthesize(home, env, case):
    path = Path(home) / "sample.wav"

    def say(phrase):
        subprocess.run(
            ["say", "-o", str(path), "--data-format=LEI16@16000", phrase],
            env=env, check=True,
        )
        with wave.open(str(path), "rb") as audio:
            return array.array("h", audio.readframes(audio.getnframes()))

    samples = say("Please send the revised meeting notes to the entire team before Friday.")
    if case == "default":
        return
    # Keep 20 ms after the last audible sample, or append 750 ms of quiet.
    last = max(i for i, sample in enumerate(samples) if abs(sample) > 150)
    samples = samples[:last + 321]
    if case == "quiet":
        samples.extend([0] * 12000)
    elif case == "pause":
        prefix = say("One more thing before we go, please.")
        samples = prefix + array.array("h", [0] * 20800) + samples
    elif case in ("thinking", "long-pause"):
        gap = 24000 if case == "thinking" else 128000  # 1.5 s, or 8 s: past AssemblyAI's 5 s turn cap
        samples = (say("Please send the revised meeting notes") + array.array("h", [0] * gap)
                   + say("to the entire team before Friday."))
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(samples.tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endings-only", action="store_true",
                        help="Test abrupt, quiet and resumed speech through paste preparation")
    args = parser.parse_args()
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
        if args.endings_only:
            env["BOLO_TEST_ENDINGS_ONLY"] = "1"
        for case in (["abrupt", "quiet", "pause", "thinking", "long-pause"]
                     if args.endings_only else ["default"]):
            print(case, flush=True)
            synthesize(home, env, case)
            env["BOLO_TEST_ONE_SENTENCE"] = "1" if case in ("thinking", "long-pause") else "0"
            subprocess.run(
                [binary, "--ignored", "--exact", "tests::live_public_dictation", "--nocapture"],
                cwd=ROOT, env=env, check=True,
            )


if __name__ == "__main__":
    main()
