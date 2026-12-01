"""Exercise wheel entry points outside the checkout, including a failed CI gate."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def run(*args, expect=0):
            result = subprocess.run(args, cwd=root, env=env, text=True, capture_output=True)
            print(*args, "=>", result.returncode, flush=True)
            if result.returncode != expect:
                raise RuntimeError(result.stdout + result.stderr)

        cli = "sqlite-rehearsal-studio"
        run("sqlite-rehearsal-demo", "--out", "fleet")
        sources = sorted((root / "fleet/baselines").glob("*"))
        def fingerprints():
            return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
        original = fingerprints()
        run(cli, "plan", "fleet/matrix-good.json", "--json", "plan.json")
        run(cli, "run", "fleet/matrix-regression.json", "--json", "failed.json", "--html", "trace.html", expect=1)
        run(cli, "run", "fleet/matrix-good.json", "--json", "fixed.json")
        run(cli, "run", "fleet/matrix-good.json", "--json", "repeat.json")
        run(cli, "compare", "fixed.json", "repeat.json", "--json", "same.json")
        run(cli, "compare", "failed.json", "fixed.json", "--json", "delta.json", expect=1)
        run(cli, "report", "fixed.json", "--html", "offline.html")
        packet = json.loads((root / "failed.json").read_text("utf-8"))
        if packet["runs"][0]["failure"]["assertion"] != "minutes-match-independent-slips":
            raise RuntimeError("unexpected business regression")
        if fingerprints() != original or sorted((root / "fleet/baselines").glob("*")) != sources:
            raise RuntimeError("source bytes or directory entries changed")
        print("Wheel-only acceptance passed.")


if __name__ == "__main__":
    main()
