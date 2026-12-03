#!/usr/bin/env python3
"""Build the upstream C++/OpenMP native acceleration library for FabThermSim.

Compiles ``upstream/KiCad_Thermal_Sim/native/thermalsim_core.cpp`` into
``upstream/KiCad_Thermal_Sim/native/bin/`` (which is gitignored in upstream)
without modifying any tracked files inside the submodule.
"""

from __future__ import annotations

import argparse
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import List, Optional


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPSTREAM_DIR = REPO_ROOT / "upstream" / "KiCad_Thermal_Sim"


def library_filename(platform: Optional[str] = None) -> str:
    """Return the platform-appropriate shared library filename."""
    plat = sys.platform if platform is None else platform
    if plat.startswith("win") or plat in ("cygwin", "msys"):
        return "thermalsim_core.dll"
    if plat == "darwin":
        return "libthermalsim_core.dylib"
    return "libthermalsim_core.so"


def _supports_openmp(compiler: str) -> bool:
    """Return True if the C++ compiler accepts ``-fopenmp``."""
    with tempfile.NamedTemporaryFile("w", suffix=".cpp", delete=False) as tmp:
        tmp.write("#include <omp.h>\nint main() { return omp_get_max_threads() > 0 ? 0 : 1; }\n")
        src_path = Path(tmp.name)
    out_path = src_path.with_suffix(".out")
    try:
        proc = subprocess.run(
            [compiler, "-std=c++17", str(src_path), "-fopenmp", "-o", str(out_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0
    finally:
        src_path.unlink(missing_ok=True)
        out_path.unlink(missing_ok=True)


def _find_compiler() -> Optional[str]:
    """Find an available C++ compiler."""
    env_cxx = os.environ.get("CXX")
    candidates = [env_cxx] if env_cxx else []
    candidates.extend(["g++", "clang++", "c++"])
    for cand in candidates:
        if not cand:
            continue
        resolved = shutil.which(cand)
        if resolved:
            return resolved
    return None


def _build_with_cmake(native_dir: Path, out_path: Path) -> None:
    """Build using CMakeLists.txt in a temporary build directory."""
    cmake_exe = shutil.which("cmake")
    if not cmake_exe:
        raise RuntimeError("cmake is not available on PATH.")

    with tempfile.TemporaryDirectory(prefix="fabthermsim_native_") as build_dir:
        cfg_cmd = [cmake_exe, "-S", str(native_dir), "-B", build_dir, "-DCMAKE_BUILD_TYPE=Release"]
        subprocess.run(cfg_cmd, check=True)
        build_cmd = [cmake_exe, "--build", build_dir, "--config", "Release", "--parallel"]
        subprocess.run(build_cmd, check=True)

    built_default = native_dir / "bin" / library_filename()
    if not built_default.is_file():
        raise RuntimeError(f"CMake build succeeded but expected output missing: {built_default}")
    if out_path.resolve() != built_default.resolve():
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(built_default, out_path)


def _build_with_compiler(native_dir: Path, out_path: Path, disable_openmp: bool = False) -> None:
    """Build directly with g++/clang++ using upstream optimization flags."""
    compiler = _find_compiler()
    if not compiler:
        raise RuntimeError("No C++ compiler (g++, clang++, or CXX) found on PATH.")

    src = native_dir / "thermalsim_core.cpp"
    if not src.is_file():
        raise FileNotFoundError(f"Native C++ source not found: {src}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd: List[str] = [
        compiler,
        "-std=c++17",
        "-O3",
        "-fno-fast-math",
        "-Wall",
        "-Wextra",
        "-shared",
    ]
    if not sys.platform.startswith("win"):
        cmd.append("-fPIC")

    if not disable_openmp and _supports_openmp(compiler):
        cmd.append("-fopenmp")
    elif not disable_openmp:
        print("Warning: compiler does not support -fopenmp; building single-threaded native core.", file=sys.stderr)

    cmd.extend([str(src), "-o", str(out_path)])
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, check=True)


def verify_library(lib_path: Path) -> int:
    """Load the compiled shared library and return ``thermalsim_core_version()``."""
    lib = ctypes.CDLL(str(lib_path))
    lib.thermalsim_core_version.argtypes = []
    lib.thermalsim_core_version.restype = ctypes.c_int
    version = int(lib.thermalsim_core_version())
    if version < 1:
        raise RuntimeError(f"Unexpected thermalsim_core_version(): {version}")
    return version


def build_native(
    upstream_dir: Path = DEFAULT_UPSTREAM_DIR,
    output_path: Optional[Path] = None,
    method: str = "auto",
    disable_openmp: bool = False,
) -> Path:
    """Build and verify the upstream native core shared library.

    Parameters
    ----------
    upstream_dir : Path
        Path to the ``upstream/KiCad_Thermal_Sim`` submodule.
    output_path : Path or None
        Destination path for the shared library. Defaults to
        ``<upstream_dir>/native/bin/<library_filename>``.
    method : str
        Build method: ``"auto"``, ``"cmake"``, or ``"compiler"``.
    disable_openmp : bool
        If True, compile without ``-fopenmp``.

    Returns
    -------
    Path
        Path to the compiled and verified shared library.
    """
    native_dir = Path(upstream_dir) / "native"
    if not native_dir.is_dir():
        raise FileNotFoundError(
            f"Upstream native directory not found: {native_dir}. "
            "Have you initialized the submodule (`git submodule update --init --recursive`)?"
        )

    target = Path(output_path) if output_path is not None else (native_dir / "bin" / library_filename())
    if method == "cmake":
        _build_with_cmake(native_dir, target)
    elif method == "compiler":
        _build_with_compiler(native_dir, target, disable_openmp=disable_openmp)
    elif method == "auto":
        if shutil.which("cmake") and not disable_openmp:
            try:
                _build_with_cmake(native_dir, target)
            except Exception as exc:
                print(f"CMake build failed ({exc}); falling back to direct compiler.", file=sys.stderr)
                _build_with_compiler(native_dir, target, disable_openmp=disable_openmp)
        else:
            _build_with_compiler(native_dir, target, disable_openmp=disable_openmp)
    else:
        raise ValueError(f"Unsupported build method: {method!r}")

    version = verify_library(target)
    print(f"Built native core: {target} (API v{version})")
    return target


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build upstream KiCad_Thermal_Sim C++/OpenMP native core.")
    parser.add_argument(
        "--upstream-dir",
        type=Path,
        default=DEFAULT_UPSTREAM_DIR,
        help="Path to upstream KiCad_Thermal_Sim submodule directory.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional explicit output path for the compiled shared library.",
    )
    parser.add_argument(
        "--method",
        choices=("auto", "cmake", "compiler"),
        default="auto",
        help="Build backend to use.",
    )
    parser.add_argument(
        "--no-openmp",
        action="store_true",
        help="Disable OpenMP flags when compiling directly.",
    )
    args = parser.parse_args(argv)
    build_native(
        upstream_dir=args.upstream_dir,
        output_path=args.output,
        method=args.method,
        disable_openmp=args.no_openmp,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
