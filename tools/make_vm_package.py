"""Build the VM package: a zip of Eric's code, tests, docs and the VM install script, with a SHA-256 list. Changes nothing else.

    python tools/make_vm_package.py                  # writes sandbox/package/eric_vm_<YYYYMMDD>.zip and prints its SHA-256

Included: approved_sources.json, README.md, pyproject.toml and the folders docs, etl, synthetic_data, tests, tools, vm, watch.
Never included: sandbox (Eric's own records), data, caches, keys or anything else. The zip holds MANIFEST.sha256 so the VM copy can be
checked file by file (install_eric_vm.ps1 does this before installing).
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import zipfile
from datetime import date
from pathlib import Path
from typing import List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
FILES = ("approved_sources.json", "README.md", "pyproject.toml", ".gitattributes")
FOLDERS = ("docs", "etl", "synthetic_data", "tests", "tools", "vm", "watch")
SKIP_PARTS = {"__pycache__", ".mypy_cache", ".ruff_cache", "sandbox", "data"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".db", ".tmp"}


def package_files(root: Path) -> List[Path]:
    out = [root / f for f in FILES if (root / f).is_file()]
    for folder in FOLDERS:
        for p in sorted((root / folder).rglob("*")):
            rel = p.relative_to(root)
            if p.is_file() and not (set(rel.parts) & SKIP_PARTS) and p.suffix not in SKIP_SUFFIXES:
                out.append(p)
    return out


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(root: Path, out_dir: Path, stamp: str) -> Path:
    files = package_files(root)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"eric_vm_{stamp}.zip"
    manifest = "".join(f"{sha256(p)}  {p.relative_to(root).as_posix()}\n" for p in files)
    with zipfile.ZipFile(str(target), "w", compression=zipfile.ZIP_DEFLATED) as z:
        for p in files:
            z.write(str(p), p.relative_to(root).as_posix())
        z.writestr("MANIFEST.sha256", manifest)
    return target


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "sandbox" / "package")
    args = ap.parse_args(argv)
    target = build(ROOT, args.out, f"{date.today():%Y%m%d}")
    print(f"package: {target}")
    print(f"sha256:  {sha256(target)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
