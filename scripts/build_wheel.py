"""Build and compare two wheels in separate fresh copies of the package inputs."""
import argparse
import hashlib
import os
from importlib.metadata import version
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def build(parent, name):
    tree = parent / name
    tree.mkdir()
    for item in ["pyproject.toml", "README.md", "LICENSE"]:
        shutil.copy2(ROOT / item, tree / item)
    for area in ["src/sqlite_rehearsal", "examples/field_service"]:
        shutil.copytree(ROOT / area, tree / area,
                        ignore=shutil.ignore_patterns("__pycache__", "*.db", "*.pyc", "*.egg-info"))
    env = dict(os.environ, SOURCE_DATE_EPOCH="1735689600", PYTHONHASHSEED="0")
    subprocess.run([sys.executable, "-c", "from setuptools.build_meta import build_wheel; "
                    "build_wheel('dist')"], cwd=tree, env=env, check=True)
    (wheel,) = (tree / "dist").glob("*.whl")
    return wheel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if (version("setuptools"), version("wheel")) != ("80.9.0", "0.45.1"):
        parser.error("install setuptools==80.9.0 wheel==0.45.1 in the build environment")
    with tempfile.TemporaryDirectory() as tmp:
        a, b = (build(Path(tmp), n) for n in ("a", "b"))
        if a.read_bytes() != b.read_bytes():
            raise RuntimeError("the two builds differ")
        args.out.mkdir(parents=True, exist_ok=True)
        dst = args.out / a.name
        with dst.open("xb") as f:
            f.write(a.read_bytes())
        print("Rebuilt twice, matched:", hashlib.sha256(dst.read_bytes()).hexdigest(), dst.name)


if __name__ == "__main__":
    main()
