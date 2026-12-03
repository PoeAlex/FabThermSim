#!/usr/bin/env python3
"""Automate Strategy C upstream synchronization for FabThermSim.

Keeps ``upstream/KiCad_Thermal_Sim`` strictly unmodified, pulls the latest
tracked ``master`` commit when requested, rebuilds the native C++/OpenMP core
if ``thermalsim_core.cpp`` changed, runs the upstream contract tests and full
pytest suite, and prints an upstream commit summary.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import List, Optional, Tuple


REPO_ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_SUBMODULE_REL = Path("upstream") / "KiCad_Thermal_Sim"
UPSTREAM_DIR = REPO_ROOT / UPSTREAM_SUBMODULE_REL
NATIVE_SRC = UPSTREAM_DIR / "native" / "thermalsim_core.cpp"
CONTRACT_TEST = REPO_ROOT / "tests" / "test_upstream_contract.py"


def _run(
    cmd: List[str],
    cwd: Path = REPO_ROOT,
    capture: bool = False,
    check: bool = True,
) -> subprocess.CompletedProcess:
    """Run a subprocess command cleanly."""
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        text=True,
        capture_output=capture,
        check=check,
    )


def _sha256(path: Path) -> Optional[str]:
    """Return SHA-256 hex digest of ``path`` or None if missing."""
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_head(repo_dir: Path) -> str:
    """Return the HEAD commit SHA for ``repo_dir``."""
    proc = _run(["git", "rev-parse", "HEAD"], cwd=repo_dir, capture=True)
    return proc.stdout.strip()


def _git_describe_or_short(repo_dir: Path, ref: str = "HEAD") -> str:
    """Return short SHA and optional tag description for ``ref``."""
    short = _run(["git", "rev-parse", "--short", ref], cwd=repo_dir, capture=True).stdout.strip()
    desc = _run(["git", "describe", "--tags", "--always", ref], cwd=repo_dir, capture=True, check=False)
    tag = desc.stdout.strip() if desc.returncode == 0 else short
    return f"{short} ({tag})" if tag and tag != short else short


def _git_is_clean(repo_dir: Path, ignore_submodules: bool = False) -> Tuple[bool, str]:
    """Return ``(is_clean, porcelain_output)`` for ``repo_dir``."""
    cmd = ["git", "status", "--porcelain"]
    if ignore_submodules:
        cmd.append("--ignore-submodules=dirty")
    proc = _run(cmd, cwd=repo_dir, capture=True)
    out = proc.stdout.strip()
    return (out == "", out)


def _find_pytest_command() -> Optional[List[str]]:
    """Locate a working pytest command (preferring repo .venv, then current Python, then PATH)."""
    venv_pytest = REPO_ROOT / ".venv" / "bin" / "pytest"
    if venv_pytest.is_file():
        return [str(venv_pytest)]
    venv_win_pytest = REPO_ROOT / ".venv" / "Scripts" / "pytest.exe"
    if venv_win_pytest.is_file():
        return [str(venv_win_pytest)]

    check_cur = subprocess.run(
        [sys.executable, "-m", "pytest", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    if check_cur.returncode == 0:
        return [sys.executable, "-m", "pytest"]

    path_pytest = shutil.which("pytest")
    if path_pytest:
        return [path_pytest]
    return None


def _native_lib_path() -> Path:
    """Return the expected native shared library path inside the submodule."""
    if sys.platform.startswith("win") or sys.platform in ("cygwin", "msys"):
        name = "thermalsim_core.dll"
    elif sys.platform == "darwin":
        name = "libthermalsim_core.dylib"
    else:
        name = "libthermalsim_core.so"
    return UPSTREAM_DIR / "native" / "bin" / name


def _check_native_loads() -> Tuple[bool, str]:
    """Verify whether the native library loads and reports its version."""
    lib_path = _native_lib_path()
    if not lib_path.is_file():
        return False, f"missing ({lib_path})"
    try:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        from build_native import verify_library

        ver = verify_library(lib_path)
        return True, f"loaded API v{ver} ({lib_path})"
    except Exception as exc:
        return False, f"failed to load ({exc})"


def _run_pytest_target(pytest_cmd: List[str], target: Path, label: str) -> None:
    """Run pytest on ``target`` and raise RuntimeError on non-zero exit."""
    print(f"\n==> Running {label}: {' '.join(pytest_cmd + ['-v', str(target)])}")
    env = os.environ.copy()
    env.setdefault("THERMALSIM_HEADLESS", "1")
    proc = subprocess.run(pytest_cmd + ["-v", str(target)], cwd=str(REPO_ROOT), env=env, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"{label} failed with exit code {proc.returncode}.")


def sync_upstream(
    dry_run: bool = False,
    no_pull: bool = False,
    offline: bool = False,
    allow_dirty: bool = False,
    rebuild_native: bool = False,
) -> int:
    """Execute the upstream sync and verification workflow."""
    if not UPSTREAM_DIR.is_dir() or not (UPSTREAM_DIR / ".git").exists():
        raise RuntimeError(
            f"Upstream submodule is not initialized at {UPSTREAM_DIR}. "
            "Run: git submodule update --init --recursive"
        )

    sub_clean, sub_status = _git_is_clean(UPSTREAM_DIR)
    if not sub_clean:
        raise RuntimeError(
            "Upstream submodule has local modifications (forbidden under Strategy C):\n"
            f"{sub_status}"
        )

    root_clean, root_status = _git_is_clean(REPO_ROOT)
    if not root_clean and not allow_dirty:
        if dry_run:
            print(f"Warning: working tree has uncommitted changes:\n{root_status}\n")
        else:
            raise RuntimeError(
                "Working tree is not clean. Commit or stash changes (or pass --allow-dirty):\n"
                f"{root_status}"
            )

    old_sha = _git_head(UPSTREAM_DIR)
    old_desc = _git_describe_or_short(UPSTREAM_DIR, old_sha)
    old_cpp_hash = _sha256(NATIVE_SRC)

    print(f"Upstream submodule: {UPSTREAM_SUBMODULE_REL}")
    print(f"Current upstream PIN: {old_desc} [{old_sha}]")

    new_sha = old_sha
    if dry_run:
        if not no_pull and not offline:
            print("\n==> Checking upstream remote (origin/master)...")
            _run(["git", "-C", str(UPSTREAM_DIR), "fetch", "origin", "master"], check=True)
            remote_sha = _run(
                ["git", "-C", str(UPSTREAM_DIR), "rev-parse", "origin/master"],
                capture=True,
            ).stdout.strip()
            remote_desc = _git_describe_or_short(UPSTREAM_DIR, remote_sha)
            if remote_sha == old_sha:
                print(f"Upstream is already up to date with origin/master: {remote_desc}")
            else:
                print(f"Pending upstream update available: {old_desc} -> {remote_desc}")
                log_proc = _run(
                    ["git", "-C", str(UPSTREAM_DIR), "log", "--oneline", f"{old_sha}..{remote_sha}"],
                    capture=True,
                )
                print(log_proc.stdout.rstrip())
        else:
            print("\n==> Dry-run mode: skipping remote fetch.")
    elif not no_pull:
        print("\n==> Updating submodule from tracked upstream branch...")
        _run(["git", "submodule", "update", "--remote", str(UPSTREAM_SUBMODULE_REL)])
        new_sha = _git_head(UPSTREAM_DIR)
        new_desc = _git_describe_or_short(UPSTREAM_DIR, new_sha)
        if new_sha == old_sha:
            print(f"Upstream already up to date: {new_desc}")
        else:
            print(f"Updated upstream: {old_desc} -> {new_desc}")
            log_proc = _run(
                ["git", "-C", str(UPSTREAM_DIR), "log", "--oneline", f"{old_sha}..{new_sha}"],
                capture=True,
            )
            print("Upstream commits pulled:")
            print(log_proc.stdout.rstrip())
    else:
        print("\n==> --no-pull specified: keeping current pinned upstream commit.")

    new_cpp_hash = _sha256(NATIVE_SRC)
    native_path = _native_lib_path()
    cpp_changed = old_cpp_hash != new_cpp_hash

    if dry_run:
        ok_native, native_msg = _check_native_loads()
        print(f"\n==> Native core check: {native_msg}")
        if not ok_native:
            print("Note: run `python3 scripts/build_native.py` to build the native core.")
    else:
        if rebuild_native or cpp_changed or not native_path.is_file():
            reason = (
                "requested via --rebuild-native"
                if rebuild_native
                else ("thermalsim_core.cpp changed" if cpp_changed else "native library missing")
            )
            print(f"\n==> Rebuilding native C++/OpenMP core ({reason})...")
            _run([sys.executable, str(REPO_ROOT / "scripts" / "build_native.py")])
        else:
            ok_native, native_msg = _check_native_loads()
            print(f"\n==> Native core unchanged: {native_msg}")

    # Verify submodule remains clean after native build
    sub_clean_after, sub_status_after = _git_is_clean(UPSTREAM_DIR)
    if not sub_clean_after:
        raise RuntimeError(
            "Upstream submodule became dirty during sync/build:\n"
            f"{sub_status_after}"
        )

    pytest_cmd = _find_pytest_command()
    tests_dir = REPO_ROOT / "tests"
    test_files = sorted(tests_dir.glob("test_*.py")) if tests_dir.is_dir() else []

    if not test_files:
        print("\n==> No test_*.py files found yet; skipping pytest execution.")
    elif pytest_cmd is None:
        raise RuntimeError(
            "pytest is not available in the active Python environment or .venv. "
            "Install dev dependencies (`pip install -e .[dev]`) and re-run."
        )
    else:
        if CONTRACT_TEST.is_file():
            _run_pytest_target(pytest_cmd, CONTRACT_TEST, "upstream contract tests")
        _run_pytest_target(pytest_cmd, tests_dir, "full test suite")

    print("\n=== Upstream Sync Summary ===")
    print(f"Submodule path : {UPSTREAM_SUBMODULE_REL}")
    print(f"Old commit     : {old_sha[:12]}")
    print(f"New commit     : {new_sha[:12]}")
    print(f"C++ source diff: {'yes' if cpp_changed else 'no'}")
    ok_native, native_msg = _check_native_loads()
    print(f"Native core    : {native_msg}")
    print(f"Submodule clean: {'yes' if sub_clean_after else 'NO'}")
    if new_sha != old_sha and not dry_run:
        print(
            "\nNext step:\n"
            f"  git add {UPSTREAM_SUBMODULE_REL} && "
            f"git commit -m 'Bump upstream KiCad_Thermal_Sim to {new_sha[:8]}'"
        )
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync upstream KiCad_Thermal_Sim submodule and verify FabThermSim compatibility."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Check submodule cleanliness, upstream status, native core, and tests without modifying files.",
    )
    parser.add_argument(
        "--no-pull",
        action="store_true",
        help="Skip `git submodule update --remote` and validate the currently pinned commit.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="In --dry-run mode, skip `git fetch` against origin/master.",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Allow running even if the FabThermSim superproject has uncommitted changes.",
    )
    parser.add_argument(
        "--rebuild-native",
        action="store_true",
        help="Force rebuilding the C++/OpenMP native shared library.",
    )
    args = parser.parse_args(argv)
    try:
        return sync_upstream(
            dry_run=args.dry_run,
            no_pull=args.no_pull,
            offline=args.offline,
            allow_dirty=args.allow_dirty,
            rebuild_native=args.rebuild_native,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
