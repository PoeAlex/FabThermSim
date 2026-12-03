#!/usr/bin/env python3
"""Package a self-contained FabThermSim release ZIP and SHA256SUMS.txt.

Builds ``dist/FabThermSim-v<version>.zip`` (with top-level folder
``FabThermSim-v<version>/``) and ``dist/SHA256SUMS.txt`` without modifying
anything inside ``upstream/KiCad_Thermal_Sim``.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple
import zipfile


REPO_ROOT = Path(__file__).resolve().parent.parent

_EXCLUDED_DIR_NAMES = frozenset({".git", "__pycache__", "tests", "dist", "docs", ".pytest_cache"})
_EXCLUDED_UPSTREAM_SCRIPTS = frozenset(
    {
        "benchmark_fast_engine.py",
        "benchmark_real_board.py",
        "build_pcm_package.py",
        "run_tests.py",
    }
)
_EXCLUDED_FILE_SUFFIXES = frozenset({".pyc", ".pyo", ".pyd"})
_EXCLUDED_FILE_NAMES = frozenset({".DS_Store", "Thumbs.db"})


def read_project_version(pyproject_path: Path) -> str:
    """Read ``[project].version`` from ``pyproject.toml``."""
    raw = pyproject_path.read_text(encoding="utf-8")
    try:
        import tomllib  # Python 3.11+

        data = tomllib.loads(raw)
        version = data.get("project", {}).get("version")
        if isinstance(version, str) and version.strip():
            return version.strip()
    except ModuleNotFoundError:
        pass

    in_project = False
    for line in raw.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_project = stripped == "[project]"
            continue
        if in_project:
            match = re.match(r'^version\s*=\s*["\']([^"\']+)["\']', stripped)
            if match:
                return match.group(1).strip()

    raise ValueError(f"Could not determine [project].version from {pyproject_path}")


def read_upstream_version(upstream_dir: Path) -> str:
    """Read ``PLUGIN_VERSION`` from ``upstream/KiCad_Thermal_Sim/headless_api.py``."""
    headless_api_path = upstream_dir / "headless_api.py"
    if not headless_api_path.is_file():
        return "unknown"
    text = headless_api_path.read_text(encoding="utf-8")
    match = re.search(r'^PLUGIN_VERSION\s*=\s*["\']([^"\']+)["\']', text, flags=re.MULTILINE)
    return match.group(1).strip() if match else "unknown"


def _read_git_sha(repo_dir: Path) -> str:
    """Return full HEAD commit SHA for ``repo_dir``, or ``'unknown'`` if unavailable."""
    if not (repo_dir / ".git").exists():
        return "unknown"
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except OSError:
        pass
    return "unknown"


def _sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_excluded_file(path: Path) -> bool:
    """Return True if file should never be packaged in a release archive."""
    return (
        path.name in _EXCLUDED_FILE_NAMES
        or path.suffix.lower() in _EXCLUDED_FILE_SUFFIXES
    )


def _walk_clean_files(root: Path, *, py_only: bool = False) -> List[Path]:
    """Recursively collect non-excluded files under ``root``."""
    if not root.is_dir():
        return []
    collected: List[Path] = []
    for item in sorted(root.rglob("*")):
        if not item.is_file():
            continue
        rel_parts = item.relative_to(root).parts
        if any(part in _EXCLUDED_DIR_NAMES for part in rel_parts[:-1]):
            continue
        if _is_excluded_file(item):
            continue
        if py_only and item.suffix != ".py":
            continue
        collected.append(item)
    return collected


def collect_release_entries(repo_root: Path) -> Tuple[List[Tuple[Path, str]], List[str]]:
    """Collect ``(source_path, archive_relative_path)`` entries for the release ZIP.

    Returns
    -------
    tuple
        ``(entries, native_binaries_included)`` where ``entries`` is sorted by
        archive path and ``native_binaries_included`` lists relative archive paths
        of any packaged files under ``upstream/KiCad_Thermal_Sim/native/bin/``.
    """
    entries: Dict[str, Path] = {}

    def add_required(rel_path: str) -> None:
        src = repo_root / rel_path
        if not src.is_file():
            raise FileNotFoundError(f"Required release file missing: {src}")
        entries[rel_path] = src

    def add_optional(rel_path: str) -> None:
        src = repo_root / rel_path
        if src.is_file():
            entries[rel_path] = src

    # Top-level project files
    for rel in ("pyproject.toml", "README.md", "UPSTREAM_SYNC.md", "LICENSE"):
        add_required(rel)

    # Package source tree
    src_pkg_dir = repo_root / "src" / "fabthermsim"
    if not src_pkg_dir.is_dir():
        raise FileNotFoundError(f"Package source directory missing: {src_pkg_dir}")
    for file_path in _walk_clean_files(src_pkg_dir):
        rel = file_path.relative_to(repo_root).as_posix()
        entries[rel] = file_path

    # Release & maintenance scripts
    for rel in (
        "scripts/build_native.py",
        "scripts/sync_upstream.py",
        "scripts/build_release_zip.py",
    ):
        add_required(rel)

    # Upstream submodule runtime subset (strictly read-only)
    upstream_dir = repo_root / "upstream" / "KiCad_Thermal_Sim"
    if not upstream_dir.is_dir():
        raise FileNotFoundError(f"Upstream submodule directory missing: {upstream_dir}")

    for py_path in _walk_clean_files(upstream_dir, py_only=True):
        rel_in_upstream = py_path.relative_to(upstream_dir)
        if len(rel_in_upstream.parts) == 1 and rel_in_upstream.name in _EXCLUDED_UPSTREAM_SCRIPTS:
            continue
        rel = py_path.relative_to(repo_root).as_posix()
        entries[rel] = py_path

    schema_dir = upstream_dir / "schema"
    if not schema_dir.is_dir():
        raise FileNotFoundError(f"Upstream schema directory missing: {schema_dir}")
    for schema_file in _walk_clean_files(schema_dir):
        rel = schema_file.relative_to(repo_root).as_posix()
        entries[rel] = schema_file

    add_required("upstream/KiCad_Thermal_Sim/native/CMakeLists.txt")
    add_required("upstream/KiCad_Thermal_Sim/native/thermalsim_core.cpp")
    add_required("upstream/KiCad_Thermal_Sim/LICENSE.txt")
    add_optional("upstream/KiCad_Thermal_Sim/ThermalSim_icon.png")

    native_binaries_included: List[str] = []
    native_bin_dir = upstream_dir / "native" / "bin"
    if native_bin_dir.is_dir():
        for bin_file in sorted(native_bin_dir.iterdir()):
            if bin_file.is_file() and not _is_excluded_file(bin_file):
                rel = bin_file.relative_to(repo_root).as_posix()
                entries[rel] = bin_file
                native_binaries_included.append(rel)

    sorted_entries = [(entries[rel], rel) for rel in sorted(entries)]
    return sorted_entries, native_binaries_included


def build_release_zip(
    repo_root: Path = REPO_ROOT,
    output_dir: Optional[Path] = None,
    version: Optional[str] = None,
) -> Dict[str, Any]:
    """Create ``FabThermSim-v<version>.zip`` and ``SHA256SUMS.txt`` in ``output_dir``."""
    repo_root = Path(repo_root).resolve()
    out_dir = Path(output_dir).resolve() if output_dir is not None else (repo_root / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)

    resolved_version = version or read_project_version(repo_root / "pyproject.toml")
    top_dir = f"FabThermSim-v{resolved_version}"
    zip_name = f"{top_dir}.zip"
    zip_path = out_dir / zip_name
    sha256_path = out_dir / "SHA256SUMS.txt"

    entries, native_binaries_included = collect_release_entries(repo_root)
    upstream_dir = repo_root / "upstream" / "KiCad_Thermal_Sim"

    metadata: Dict[str, Any] = {
        "version": resolved_version,
        "commit_sha": _read_git_sha(repo_root),
        "upstream_submodule_sha": _read_git_sha(upstream_dir),
        "upstream_version": read_upstream_version(upstream_dir),
        "native_binaries_included": native_binaries_included,
        "built_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    archived_files: List[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for src_path, rel_path in entries:
            arcname = f"{top_dir}/{rel_path}"
            zf.write(src_path, arcname=arcname)
            archived_files.append(arcname)

        metadata_arcname = f"{top_dir}/RELEASE_METADATA.json"
        zf.writestr(metadata_arcname, json.dumps(metadata, indent=2) + "\n")
        archived_files.append(metadata_arcname)

    zip_sha256 = _sha256_file(zip_path)
    sha256_path.write_text(f"{zip_sha256}  {zip_name}\n", encoding="utf-8")

    return {
        "version": resolved_version,
        "zip_path": str(zip_path),
        "sha256_path": str(sha256_path),
        "sha256": zip_sha256,
        "size_bytes": zip_path.stat().st_size,
        "file_count": len(archived_files),
        "archived_files": archived_files,
        "metadata": metadata,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build self-contained FabThermSim release ZIP and SHA256SUMS.txt."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Path to the FabThermSim repository root.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Destination directory for release artifacts (defaults to <repo-root>/dist).",
    )
    parser.add_argument(
        "--version",
        type=str,
        default=None,
        help="Override release version string (defaults to pyproject.toml version).",
    )
    args = parser.parse_args(argv)
    summary = build_release_zip(
        repo_root=args.repo_root,
        output_dir=args.output_dir,
        version=args.version,
    )
    print(f"Created release archive: {summary['zip_path']}")
    print(f"Size (bytes)           : {summary['size_bytes']}")
    print(f"Files packaged         : {summary['file_count']}")
    print(f"SHA256                 : {summary['sha256']}")
    print(f"Checksums file         : {summary['sha256_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
