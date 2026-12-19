#!/usr/bin/env python3
"""Package a minimal, ready-to-run FabThermSim release ZIP and SHA256SUMS.txt.

Builds ``dist/FabThermSim-v<version>.zip`` (with top-level folder
``FabThermSim-v<version>/``) and ``dist/SHA256SUMS.txt`` containing only the
runtime Python packages, top-level launcher, end-user README, requirements,
licenses, and prebuilt native engine binaries—without repository/dev files or
modifying anything inside ``upstream/KiCad_Thermal_Sim``.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import subprocess
from typing import Any, Dict, List, Optional, Tuple
import zipfile


REPO_ROOT = Path(__file__).resolve().parent.parent

_EXCLUDED_DIR_NAMES = frozenset({".git", "__pycache__", "tests", "dist", "docs", ".pytest_cache"})
_EXCLUDED_FILE_SUFFIXES = frozenset({".pyc", ".pyo", ".pyd"})
_EXCLUDED_FILE_NAMES = frozenset({".DS_Store", "Thumbs.db"})
_NATIVE_BINARY_SUFFIXES = frozenset({".dll", ".so", ".dylib"})

# Exact runtime Python modules required from upstream/KiCad_Thermal_Sim.
# Excludes dev scripts, benchmarks, tests, PCM packager, standalone CLI, and installer.
_ENGINE_RUNTIME_PY_MODULES = (
    "__init__.py",
    "capabilities.py",
    "electrical_solver.py",
    "geometry_mapper.py",
    "gui_dialogs.py",
    "headless_api.py",
    "indexed_grid.py",
    "native_core.py",
    "pwl_parser.py",
    "simulation_core.py",
    "stackup_parser.py",
    "thermal_plugin.py",
    "thermal_report.py",
    "thermal_solver.py",
    "transient.py",
    "visualization.py",
    "workflow.py",
)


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


def _is_native_binary(path: Path) -> bool:
    """Return True if ``path`` is a distributable native shared library."""
    return (
        path.is_file()
        and not _is_excluded_file(path)
        and path.suffix.lower() in _NATIVE_BINARY_SUFFIXES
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


def build_release_readme(version: str) -> str:
    """Generate a concise end-user README.md for the release ZIP."""
    return f"""# FabThermSim v{version}

**Standalone IPC-2581 PCB Thermal & DC-Current Simulator** powered by `KiCad_Thermal_Sim`.

FabThermSim parses IPC-2581 (`.xml`, `.cvg`, `.zip`) board files directly and runs 2.5D steady-state/transient thermal and DC current-flow Joule heating simulations without requiring KiCad or `pcbnew`.

## Key Features

- **Pure IPC-2581 Input**: Loads `.xml`, `.cvg`, and `.zip` IPC-2581 boards with automatic stackup extraction and optional thickness overrides.
- **Thermal & Electro-Thermal Solvers**:
  - 2.5D multi-layer finite-difference thermal solver (steady-state and transient BDF2 with PWL power profiles, `0.01 mm` minimum cell size, custom grids up to **400M** nodes; unified matrix-free thermal solver with pure-NumPy Cholesky coarse solve, cutting 93.7M-node Peak RAM by 240 MiB to ~4.75 GiB)
  - DC current-flow Joule heating solver (pad-to-pad flows, equipotential sharing, 12-level `int64` Geometric-Aggregation `float32` Galerkin Multigrid PCG accelerated by ABI v6 OpenMP CSR kernels, pure-NumPy dense Cholesky/solve for small nets & coarse levels, 2-pass electro-thermal coupling, via barrel diagnostics)
  - **Zero-SciPy Runtime**: Requires only `numpy` and `matplotlib` (optional `wxPython` for the desktop GUI)
  - Universal prebuilt Native C++/OpenMP v6 acceleration for Windows (`thermalsim_core.dll`), Linux (`libthermalsim_core.so`), and macOS Universal2 (`libthermalsim_core.dylib`), with Compact Low-RAM operators, symmetric Red-Black Z-line Thomas smoother, OpenMP CSR electrical kernels, 64-thread OpenMP cap, x86-64 AVX2/FMA flags, and automatic pure-NumPy fallback
  - Top (`F.Cu`) or Bottom (`B.Cu`) heatsink side selection, rectangle & polygon thermal-pad boundaries with automatic `<board>.fabthermsim.json` sidecar persistence, `Save...`/`Load...` presets, `--heatsink-file`, per-run `heatsink_geometry.json` snapshots, interactive HTML reports, PNG thermal/current-density plots, parameter sweeps, and run comparisons
- **Desktop GUI & CLI**: Includes both a standalone wxPython desktop application and a JSON-output command-line interface.

## Requirements

- Python 3.10 or newer
- Install core simulation dependencies:

```bash
pip install -r requirements.txt
```

- **Optional (Desktop GUI)**: Install `wxPython` if you want to use the graphical interface:

```bash
pip install wxPython>=4.2
```

No `PYTHONPATH` setup or package installation of FabThermSim itself is required—run `FabThermSim.py` directly from this extracted folder.

## Quick Start

### Desktop GUI

- **Direct launch**: Double-click `FabThermSim.py`, right-click -> *Open with Python*, or run `python3 FabThermSim.py` with no arguments to open the desktop GUI.
- **Open a board directly**: Drag and drop an IPC-2581 `.xml`/`.cvg`/`.zip` file onto `FabThermSim.py`, or run:

```bash
# Launch the standalone desktop GUI
python3 FabThermSim.py

# Launch and load an IPC-2581 board immediately
python3 FabThermSim.py board.xml

# Launch with explicit GUI options (e.g., top-side heatsink)
python3 FabThermSim.py gui board.xml --heatsink-side top
```

### Command-Line Interface (CLI)

```bash
# Inspect board dimensions, stackup, components, pads, and nets
python3 FabThermSim.py inspect board.xml --pretty

# Check bundled engine version and native C++/OpenMP capabilities
python3 FabThermSim.py sync-info --pretty

# Validate a simulation job without solving
python3 FabThermSim.py validate board.xml --steady-state --pad U1.37=2.5W --pretty

# Run a steady-state thermal simulation
python3 FabThermSim.py run board.xml --steady-state --pad U1.37=2.5W --out ./results --pretty

# Run with an explicit heatsink rectangle (x,y,width,height in mm) on bottom or top (F.Cu)
python3 FabThermSim.py run board.xml --steady-state --pad U1.37=2.5W \\
  --use-heatsink --heatsink-side top --heatsink-rect 10,10,20,20 --out ./results

# Run with an explicit connected-point polygon heatsink (x1,y1;x2,y2;... in mm)
python3 FabThermSim.py run board.xml --steady-state --pad U1.37=2.5W \\
  --use-heatsink --heatsink-poly "10,10;30,10;30,20;20,20;20,30;10,30" --out ./results

# Reuse a saved TIM heatsink geometry file (<board>.fabthermsim.json)
python3 FabThermSim.py run board.xml --steady-state --pad U1.37=2.5W \\
  --heatsink-file board.fabthermsim.json --out ./results

# Run a DC current-flow Joule heating simulation
python3 FabThermSim.py run board.xml --steady-state --current-flow "J1.1->U1.1,U1.2:12A" --out ./results

# Run a 1D parameter sweep
python3 FabThermSim.py sweep board.xml --param res --values 0.5,1.0,2.0 \\
  --steady-state --pad U1.37=2.5W --out ./sweep_results

# Compare two simulation output directories
python3 FabThermSim.py compare ./results_a ./results_b --pretty
```

## Single-Window 2D PCB Viewer & Workflow

In the desktop GUI, the main window displays the board/stackup summary on the left alongside the single interactive **2D PCB Viewer** on the right:

- **Navigation & Overlays**: Scroll wheel zooms at the cursor; middle-drag or right-drag pans; press `F` or double-click empty space to fit the board. Toggle `F.Cu`, inner layers (`In*`), `B.Cu`, `Vias`, component `Labels`, and `Heatsink` overlays, or filter/zoom by net and reference/pin.
- **Direct Main-Board Pad Selection**: Click or drag a selection box on the main 2D board (hold `Shift` or `Ctrl` to add/toggle pads). Keep **Simulation Settings** open beside the main window and click **Add Selected** in **Heat Sources** or **Current Heating (`From` / `To`)** to add your main-board selection immediately—no second 2D board popup! You can also use **Pick...** in Current Heating for a compact net/pad search list.
- **Heatsink Side (`Bottom (B.Cu)` / `Top (F.Cu)`)**: Choose which face of the PCB the heatsink / thermal pad attaches to (`Bottom (B.Cu)` or `Top (F.Cu)`) in the main window or inside **Define Heatsink Region(s)...**. The active side is shown on the 2D board legend and applied to previews and simulation runs.
- **Interactive Heatsink Drawing & Persistence**:
  - **Heatsink Rect**: Switch to **Heatsink Rect** on the toolbar and drag rectangles directly over the PCB to add `User.Eco1` rectangular thermal-pad heatsink regions.
  - **Heatsink Poly (connected points)**: Switch to **Heatsink Poly** on the toolbar and click connected vertices on the PCB to draw an arbitrary polygon heatsink (click the highlighted start vertex, double-click, or press `Enter` to close; press `Backspace`/`Delete` or right-click to undo the last vertex; press `Esc` to cancel; right-drag still pans). Synchronized with **Define Heatsink Region(s)...** (which also accepts `x1,y1; x2,y2; x3,y3; ...` polygon coordinates).
  - **Automatic Sidecar & Export/Import**: Drawn TIM heatsink regions and `Heatsink Side` are automatically saved to `<board_stem>.fabthermsim.json` beside the board file and restored next time you open the board. Use **Save...** / **Load...** inside **Define Heatsink Region(s)...** to manage TIM presets, and pass `--heatsink-file PATH` in the CLI. Simulation runs also archive `heatsink_geometry.json` in the output directory.

## Native Acceleration & Verification

This release bundles prebuilt **Native C++/OpenMP v6** shared libraries for all desktop platforms inside `engine/KiCad_Thermal_Sim/native/bin/`:

- **Windows (x64)**: `thermalsim_core.dll` (multi-core OpenMP via MSVC `vcomp140.dll`, AVX2)
- **Linux (x86_64)**: `libthermalsim_core.so` (multi-core OpenMP via `libgomp.so.1`, AVX2/FMA)
- **macOS (Universal2: Apple Silicon + Intel)**: `libthermalsim_core.dylib` (zero external Homebrew dependencies)

How to verify native acceleration is active on your machine:

- **CLI**: Run `python FabThermSim.py sync-info --pretty` (or `python3 FabThermSim.py sync-info --pretty`) and confirm `"has_native_core": true`, `"native_core_version": 6`, `"has_native_pcg": true`, `"has_native_zline": true`, and `"has_native_csr": true`.
- **Desktop GUI**: Check the **Engine** indicator in the left **Board & Stackup Summary** panel and status bar, which shows `Engine: Native C++/OpenMP v6 (multi-core)` when active (or fallback status if unavailable).
- **Windows note**: `thermalsim_core.dll` uses the standard Microsoft Visual C++ Redistributable (`vcruntime140.dll` / `vcomp140.dll`). If your Windows installation reports fallback mode, install the official Microsoft Visual C++ Redistributable (x64).

## License

MIT License — see [LICENSE](LICENSE) and [engine/KiCad_Thermal_Sim/LICENSE.txt](engine/KiCad_Thermal_Sim/LICENSE.txt).
"""


def build_release_requirements() -> str:
    """Generate requirements.txt for the standalone release ZIP."""
    return (
        "numpy>=1.20\n"
        "matplotlib>=3.5\n\n"
        "# Optional: required only for the desktop GUI (`python3 FabThermSim.py`)\n"
        "# wxPython>=4.2\n"
    )


def build_launcher_script() -> str:
    """Generate the top-level ``FabThermSim.py`` launcher script."""
    return (
        "#!/usr/bin/env python3\n"
        '"""Standalone launcher for FabThermSim (Direct Desktop GUI and CLI)."""\n\n'
        "from __future__ import annotations\n\n"
        "import os\n"
        "import sys\n"
        "from typing import List, Optional\n\n"
        "_CLI_SUBCOMMANDS = frozenset({\n"
        '    "inspect",\n'
        '    "validate",\n'
        '    "run",\n'
        '    "sweep",\n'
        '    "compare",\n'
        '    "gui",\n'
        '    "sync-info",\n'
        "})\n\n\n"
        "def _ensure_root_on_sys_path() -> None:\n"
        "    root = os.path.dirname(os.path.abspath(__file__))\n"
        "    if root not in sys.path:\n"
        "        sys.path.insert(0, root)\n\n\n"
        "def _pause_if_windows_console() -> None:\n"
        '    """Keep Windows console open on error when launched interactively."""\n'
        "    try:\n"
        '        if os.name == "nt" and sys.stdin is not None and sys.stdin.isatty():\n'
        '            input("Press Enter to exit...")\n'
        "    except Exception:\n"
        "        pass\n\n\n"
        "def _launch_gui_direct(gui_args: List[str]) -> int:\n"
        "    try:\n"
        "        from fabthermsim.gui import main as gui_main\n"
        "    except ImportError as exc:\n"
        "        sys.stderr.write(\n"
        '            "wxPython is required for the FabThermSim desktop GUI.\\n"\n'
        '            "Install it with:\\n"\n'
        '            "  pip install wxPython\\n"\n'
        '            f"Details: {exc}\\n"\n'
        "        )\n"
        "        sys.stderr.flush()\n"
        "        _pause_if_windows_console()\n"
        "        return 1\n"
        "    rc = int(gui_main(gui_args))\n"
        "    if rc != 0:\n"
        "        _pause_if_windows_console()\n"
        "    return rc\n\n\n"
        "def main(argv: Optional[List[str]] = None) -> int:\n"
        "    _ensure_root_on_sys_path()\n"
        "    args = list(sys.argv[1:] if argv is None else argv)\n"
        "    if not args:\n"
        "        return _launch_gui_direct([])\n"
        '    if len(args) == 1 and args[0] not in _CLI_SUBCOMMANDS and not args[0].startswith("-"):\n'
        "        return _launch_gui_direct([args[0]])\n"
        "    from fabthermsim.cli import main as cli_main\n\n"
        "    return int(cli_main(args))\n\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n"
    )


def collect_release_entries(
    repo_root: Path,
    native_bin_dir: Optional[Path] = None,
) -> Tuple[List[Tuple[Path, str]], List[str]]:
    """Collect ``(source_path, archive_relative_path)`` entries for the release ZIP.

    Parameters
    ----------
    repo_root : Path
        Root directory of the FabThermSim repository.
    native_bin_dir : Path or None, optional
        Optional directory containing prebuilt native binaries
        (``.dll``, ``.so``, ``.dylib``). Defaults to
        ``<repo_root>/upstream/KiCad_Thermal_Sim/native/bin``.

    Returns
    -------
    tuple
        ``(entries, native_binaries_included)`` where ``entries`` is sorted by
        archive path (relative to ``FabThermSim-v<version>/``) and
        ``native_binaries_included`` lists archive paths of packaged native
        binaries under ``engine/KiCad_Thermal_Sim/native/bin/``.
    """
    entries: Dict[str, Path] = {}

    def add_required(src_rel: str, arc_rel: str) -> None:
        src = repo_root / src_rel
        if not src.is_file():
            raise FileNotFoundError(f"Required release file missing: {src}")
        entries[arc_rel] = src

    def add_optional(src_rel: str, arc_rel: str) -> None:
        src = repo_root / src_rel
        if src.is_file():
            entries[arc_rel] = src

    add_required("LICENSE", "LICENSE")
    add_optional("assets/fabthermsim.png", "assets/fabthermsim.png")

    # Runtime fabthermsim package (flattened from src/fabthermsim -> fabthermsim/)
    src_pkg_dir = repo_root / "src" / "fabthermsim"
    if not src_pkg_dir.is_dir():
        raise FileNotFoundError(f"Package source directory missing: {src_pkg_dir}")
    for py_path in _walk_clean_files(src_pkg_dir, py_only=True):
        rel = f"fabthermsim/{py_path.relative_to(src_pkg_dir).as_posix()}"
        entries[rel] = py_path

    # Minimal runtime engine subset from upstream/KiCad_Thermal_Sim -> engine/KiCad_Thermal_Sim/
    upstream_dir = repo_root / "upstream" / "KiCad_Thermal_Sim"
    if not upstream_dir.is_dir():
        raise FileNotFoundError(f"Upstream submodule directory missing: {upstream_dir}")

    engine_prefix = "engine/KiCad_Thermal_Sim"
    add_required("upstream/KiCad_Thermal_Sim/__init__.py", f"{engine_prefix}/__init__.py")
    add_required("upstream/KiCad_Thermal_Sim/headless_api.py", f"{engine_prefix}/headless_api.py")
    for mod_name in _ENGINE_RUNTIME_PY_MODULES:
        add_optional(f"upstream/KiCad_Thermal_Sim/{mod_name}", f"{engine_prefix}/{mod_name}")

    add_required("upstream/KiCad_Thermal_Sim/LICENSE.txt", f"{engine_prefix}/LICENSE.txt")
    add_optional("upstream/KiCad_Thermal_Sim/ThermalSim_icon.png", f"{engine_prefix}/ThermalSim_icon.png")

    native_binaries_included: List[str] = []
    if native_bin_dir is not None:
        resolved_native_bin_dir = Path(native_bin_dir).resolve()
        if not resolved_native_bin_dir.is_dir():
            raise FileNotFoundError(
                f"Native binary staging directory not found: {resolved_native_bin_dir}"
            )
    else:
        resolved_native_bin_dir = upstream_dir / "native" / "bin"

    if resolved_native_bin_dir.is_dir():
        for bin_file in sorted(resolved_native_bin_dir.iterdir()):
            if _is_native_binary(bin_file):
                rel = f"{engine_prefix}/native/bin/{bin_file.name}"
                entries[rel] = bin_file
                native_binaries_included.append(rel)

    sorted_entries = [(entries[rel], rel) for rel in sorted(entries)]
    return sorted_entries, native_binaries_included


def _write_zip_text(
    zf: zipfile.ZipFile,
    arcname: str,
    text: str,
    *,
    executable: bool = False,
) -> None:
    """Write UTF-8 text entry into ``zf`` with clean POSIX permissions."""
    info = zipfile.ZipInfo(arcname)
    info.date_time = datetime.now(timezone.utc).timetuple()[:6]
    info.compress_type = zipfile.ZIP_DEFLATED
    mode = 0o755 if executable else 0o644
    info.external_attr = (0o100000 | mode) << 16
    zf.writestr(info, text.encode("utf-8"))


def build_release_zip(
    repo_root: Path = REPO_ROOT,
    output_dir: Optional[Path] = None,
    version: Optional[str] = None,
    native_bin_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Create minimal ``FabThermSim-v<version>.zip`` and ``SHA256SUMS.txt``."""
    repo_root = Path(repo_root).resolve()
    out_dir = Path(output_dir).resolve() if output_dir is not None else (repo_root / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)

    resolved_version = version or read_project_version(repo_root / "pyproject.toml")
    top_dir = f"FabThermSim-v{resolved_version}"
    zip_name = f"{top_dir}.zip"
    zip_path = out_dir / zip_name
    sha256_path = out_dir / "SHA256SUMS.txt"

    entries, native_binaries_included = collect_release_entries(
        repo_root,
        native_bin_dir=native_bin_dir,
    )
    upstream_dir = repo_root / "upstream" / "KiCad_Thermal_Sim"

    metadata: Dict[str, Any] = {
        "version": resolved_version,
        "commit_sha": _read_git_sha(repo_root),
        "upstream_submodule_sha": _read_git_sha(upstream_dir),
        "upstream_version": read_upstream_version(upstream_dir),
        "native_binaries_included": native_binaries_included,
        "built_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    generated_entries: List[Tuple[str, str, bool]] = [
        ("README.md", build_release_readme(resolved_version), False),
        ("FabThermSim.py", build_launcher_script(), True),
        ("FabThermSim.pyw", build_launcher_script(), True),
        ("requirements.txt", build_release_requirements(), False),
    ]

    archived_files: List[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel_path, content, is_exec in sorted(generated_entries, key=lambda item: item[0]):
            arcname = f"{top_dir}/{rel_path}"
            _write_zip_text(zf, arcname, content, executable=is_exec)
            archived_files.append(arcname)

        for src_path, rel_path in entries:
            arcname = f"{top_dir}/{rel_path}"
            zf.write(src_path, arcname=arcname)
            archived_files.append(arcname)

    zip_sha256 = _sha256_file(zip_path)
    sha256_path.write_text(f"{zip_sha256}  {zip_name}\n", encoding="utf-8")

    return {
        "version": resolved_version,
        "zip_path": str(zip_path),
        "sha256_path": str(sha256_path),
        "sha256": zip_sha256,
        "size_bytes": zip_path.stat().st_size,
        "file_count": len(archived_files),
        "archived_files": sorted(archived_files),
        "metadata": metadata,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build minimal ready-to-run FabThermSim release ZIP and SHA256SUMS.txt."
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
    parser.add_argument(
        "--native-bin-dir",
        type=Path,
        default=None,
        help=(
            "Directory containing prebuilt native binaries (.dll, .so, .dylib). "
            "Defaults to <repo-root>/upstream/KiCad_Thermal_Sim/native/bin."
        ),
    )
    args = parser.parse_args(argv)
    summary = build_release_zip(
        repo_root=args.repo_root,
        output_dir=args.output_dir,
        version=args.version,
        native_bin_dir=args.native_bin_dir,
    )
    print(f"Created release archive: {summary['zip_path']}")
    print(f"Size (bytes)           : {summary['size_bytes']}")
    print(f"Files packaged         : {summary['file_count']}")
    print(f"SHA256                 : {summary['sha256']}")
    print(f"Checksums file         : {summary['sha256_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
