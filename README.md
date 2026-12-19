# FabThermSim

**Standalone IPC-2581 PCB Thermal & DC-Current Simulator** for **any EDA tool** (Altium Designer, Cadence Allegro/OrCAD, Siemens Xpedition/PADS, KiCad, Zuken, …) — no KiCad installation or `pcbnew` runtime required.

Powered by [`KiCad_Thermal_Sim`](https://github.com/PoeAlex/KiCad_Thermal_Sim) (`v0.6.2`) as an unmodified upstream git submodule.

![4-layer IPC-2581 thermal simulation result](docs/images/demo_heatmap.png)

## Scope & Physics

FabThermSim is a fast, layout-oriented **2.5D multi-layer finite-difference (FDM)** thermal and DC Joule-heating simulator designed for quick engineering trade-offs:

- Locate hotspots across all copper layers (`F.Cu` to `B.Cu`, including inner planes)
- Evaluate copper pours, thermal via stitching, and DC current paths (`A/mm²`, via current overload)
- Compare heatsink / TIM placements (`Top` vs. `Bottom`, open air vs. closed enclosure) and stackup variants

*Note: This is a practical 2.5D PCB conduction/convection solver, not a full 3D CFD/FEA package.*

## Download & Installation

> **100% Local & Offline:** FabThermSim runs entirely on your machine — no cloud uploads, no accounts, and no telemetry.

### Option A: Standalone Desktop App (Recommended — No Python Required)

Download the build for your OS from [GitHub Releases](https://github.com/PoeAlex/FabThermSim/releases):

- **Windows (x64)**:
  - **Installer**: `FabThermSim-vX.Y.Z-Windows-x64-Setup.exe` (Per-User install to `%LOCALAPPDATA%\Programs\FabThermSim` — **no admin rights required**, Start Menu entry, optional desktop icon & `.ipc2581`/`.cvg` association)
  - **Portable**: `FabThermSim-vX.Y.Z-Windows-x64-Portable.zip` (extract and double-click `FabThermSim.exe`)
- **Linux (x86_64)**: `FabThermSim-vX.Y.Z-Linux-x86_64.AppImage` (`chmod +x` and run or double-click)
- **macOS (Apple Silicon / arm64)**: `FabThermSim-vX.Y.Z-macOS-arm64.zip` (extract `FabThermSim.app` into `/Applications`)

*(All standalone builds bundle the trimmed GUI runtime and the matching **Native C++/OpenMP v6** core. Because unsigned open-source builds are not yet code-signed, Windows SmartScreen or macOS Gatekeeper may show a first-run warning — on Windows click **More info → Run anyway**; on macOS right-click → **Open**.)*

### Option B: Universal Python ZIP (Python / CLI / Scripting)

Lightweight cross-platform archive for users who already have Python installed or prefer CLI and scripting workflows:

1. Download the small (`< 1 MB`) `FabThermSim-vX.Y.Z.zip` from [GitHub Releases](https://github.com/PoeAlex/FabThermSim/releases) and extract it.
   - Bundles prebuilt **Native C++/OpenMP v6** binaries for Windows (`x64`), Linux (`x86_64`), and macOS (`Universal2`) — no C++ compiler required. (Automatic pure-NumPy fallback is included if a native binary cannot be loaded.)
2. Install Python dependencies (Python 3.10+):

```bash
pip install -r requirements.txt
# Optional: for the standalone desktop GUI
pip install wxPython>=4.2
```

3. Run directly from the extracted folder:

```bash
python3 FabThermSim.py                          # Launch desktop GUI
# On Windows: double-click FabThermSim.pyw for a windowless GUI launch
python3 FabThermSim.py examples/demo_board.xml  # Open a board in GUI
python3 FabThermSim.py inspect board.xml        # Headless CLI
```

### Option C: From Source (Developers)

Clone **with submodules**:

```bash
git clone --recursive https://github.com/PoeAlex/FabThermSim.git
cd FabThermSim
```

Build the optional (recommended) native C++/OpenMP acceleration library:

```bash
python3 scripts/build_native.py
```

Install in **editable** mode:

```bash
pip install -e .
# With standalone wxPython GUI:
pip install -e ".[gui]"
# With test dependencies:
pip install -e ".[dev]"
```

> **Note:** Install from a source checkout with `pip install -e .` (editable). A non-editable `pip install .` does not bundle the `upstream/KiCad_Thermal_Sim` git submodule; for standalone distribution, use the Release ZIP or `scripts/build_release_zip.py`.

## Quick Start

Try it immediately with the included 4-layer demo board ([`examples/demo_board.xml`](examples/demo_board.xml)):

```bash
# Inspect an IPC-2581 board (layers, stackup, components, pads, nets)
fabthermsim inspect examples/demo_board.xml --pretty

# Check bundled upstream ThermalSim version and native C++/OpenMP status
fabthermsim sync-info --pretty

# Run a steady-state thermal + DC current-flow simulation
fabthermsim run examples/demo_board.xml --steady-state \
  --pad U1.1=2.5W --current-flow "J1.1->U1.2:8A" --use-heatsink --out ./results --pretty

# Run with an explicit heatsink rectangle (x,y,w,h in KiCad Y-down mm) on top (F.Cu) or bottom (B.Cu)
fabthermsim run examples/demo_board.xml --steady-state --pad U1.1=2.5W \
  --use-heatsink --heatsink-side top --heatsink-rect 14,8,16,14 --out ./results

# Run with an explicit connected-point polygon heatsink (x1,y1;x2,y2;... in KiCad Y-down mm)
fabthermsim run examples/demo_board.xml --steady-state --pad U1.1=2.5W \
  --use-heatsink --heatsink-poly "10,10;30,10;30,20;20,20;20,30;10,30" --out ./results

# Reuse a saved TIM heatsink geometry file (<board>.fabthermsim.json)
fabthermsim run board.xml --steady-state --pad U1.37=2.5W \
  --heatsink-file board.fabthermsim.json --out ./results

# Launch the standalone desktop GUI
fabthermsim-gui examples/demo_board.xml --heatsink-side bottom
```

*(In extracted release ZIPs, replace `fabthermsim` / `fabthermsim-gui` with `python3 FabThermSim.py`.)*

## Highlights

- **Pure IPC-2581 Input (`.xml`, `.cvg`, `.zip`)**: Parses IPC-2581 Rev A/B/C files directly using Python's standard library XML streaming parser—no KiCad installation or `pcbnew` runtime required.
- **Full Thermal & Electro-Thermal Engine**:
  - 2.5D multi-layer finite-difference thermal solver (steady-state & BDF2 transient with PWL power profiles and early steady-state stop, `0.01 mm` minimum cell size, custom grids up to **400M** nodes; spacing-aware multigrid coarsening and lossless indexed column compression `indexed_grid.py`)
  - DC current-flow Joule heating solver (pad-to-pad flows, equipotential sharing, 12-level `int64` Geometric-Aggregation `float32` Galerkin Multigrid PCG accelerated by ABI v6 OpenMP CSR kernels, 2-pass / transient electro-thermal coupling, via barrel current density & peak-gap diagnostics)
  - **Zero-SciPy Runtime**: Requires only `numpy` and `matplotlib` (optional `wxPython` for the desktop GUI)
  - Universal Native C++/OpenMP v6 acceleration for Windows, Linux, and macOS Universal2 with automatic pure-NumPy fallback
  - Automatic stackup extraction from IPC-2581 (with optional manual override in the **Stackup** tab), sub-cell board outlines/cutouts, and IPC-2581 via/hole deduplication across `PadStack` and `DRILL` layers
  - Multi-pad heat-source groups (`Area` / `Equal`) with optional solver-coupled 0D junction nodes (`R_th,jc` / `T_j` / `R_th,ja` / `junction_capacity_j_k`) and **Closed Enclosure Mode** (`--environment-mode closed_enclosure`)
  - Heatsink / thermal-pad boundary support (from IPC-2581 layers or explicit CLI/GUI rectangle & polygon regions, attachable to **Bottom (`B.Cu`)** or **Top (`F.Cu`)** via `--heatsink-side`, with automatic `<board>.fabthermsim.json` sidecar persistence, `Save...`/`Load...` presets, `--heatsink-file`, and per-run `heatsink_geometry.json` snapshots)
  - Interactive HTML report (visual stackup diagram, per-pad transient chart with CSV export, editable self-saving notes), thermal & current-density plots, `summary.json`, `thermal_sim_settings.json`, parameter sweeps, and run comparisons
- **CLI & Standalone Desktop GUI**: Headless JSON CLI (`fabthermsim`) and optional wxPython desktop GUI (`fabthermsim-gui`, or direct `FabThermSim.py` in release bundles) featuring a resizable split workspace, live **Report Notes** tab, and an embedded **Interactive 2D PCB Viewer** for direct pad selection, net highlighting, heatsink side selection, and mouse-drag/connected-point heatsink region drawing.

## Standalone Desktop GUI & Single-Window 2D PCB Viewer

Launching `fabthermsim-gui` (or opening `FabThermSim.py` with Python in release archives—0 arguments opens the GUI directly, 1 board file opens the GUI with that board loaded, and CLI subcommands/flags route to the CLI) opens a split workspace with the board/stackup summary on the left and a single hardware-independent double-buffered **Interactive 2D PCB Viewer** on the right:

- **Pan & Zoom**: Scroll wheel zooms anchored at the cursor; middle-drag or right-drag pans; double-clicking empty space or pressing `F` / **Fit View** fits the board.
- **Layer & Overlay Toggles**: Toggle visibility of `F.Cu`, inner layers (`In*`), `B.Cu`, `Vias`, component `Labels`, and `Heatsink` overlays, or filter and search pads by net (`Net:` dropdown) or reference/pin (`Find:` + **Zoom**).
- **Single-Window Direct Pad Selection (Power & Current Paths)**:
  - Click or drag a selection box directly on the main window's 2D board (hold `Shift` or `Ctrl` to add/toggle pads).
  - Keep **Simulation Settings** open beside the main window and click **Add Selected** in **Heat Sources** or **Current Heating (`From` / `To`)** (or **-> Heat Sources** in the main window) to insert the selected main-board pads immediately with zero duplicate 2D popup. Use **Pick...** in Current Heating for a compact list/net-search dialog.
- **Heatsink Side (`Bottom (B.Cu)` / `Top (F.Cu)`)**:
  - Choose **Bottom (B.Cu)** or **Top (F.Cu)** in the main window (or inside **Define Heatsink Region(s)...** or via `--heatsink-side top|bottom`). The active side is shown on the 2D board legend and applied to previews and simulation runs.
- **Interactive Heatsink Drawing & Persistence**:
  - **Heatsink Rect**: Switch to **Heatsink Rect** on the toolbar and drag a rectangle directly over the PCB layout to add `User.Eco1` rectangular thermal-pad heatsink regions.
  - **Heatsink Poly (connected points)**: Switch to **Heatsink Poly** on the toolbar and click connected vertices on the PCB layout to draw an arbitrary polygon heatsink (click the highlighted start vertex, double-click, or press `Enter` to close; press `Backspace`/`Delete` or right-click to undo the last vertex; press `Esc` to cancel; right-drag still pans). Synchronized with **Define Heatsink Region(s)...** (which also accepts `x1,y1; x2,y2; x3,y3; ...` polygon coordinates).
  - **Automatic Sidecar & Export/Import**: Drawn TIM heatsink regions and `Heatsink Side` are automatically saved to `<board_stem>.fabthermsim.json` beside the board file (leaving the IPC-2581 file untouched) and restored next time you open the board. Use **Save...** / **Load...** inside **Define Heatsink Region(s)...** to compare or reuse multiple TIM variants, and pass `--heatsink-file PATH` in the CLI. Simulation runs also archive `heatsink_geometry.json` in the output directory.

## Native C++/OpenMP v6 Acceleration & Verification

Universal release archives bundle prebuilt native binaries inside `engine/KiCad_Thermal_Sim/native/bin/` for all three desktop platforms:

- **Windows (x64)**: `thermalsim_core.dll` (multi-core OpenMP via MSVC `vcomp140.dll`, AVX2; requires the standard Microsoft Visual C++ Redistributable x64)
- **Linux (x86_64)**: `libthermalsim_core.so` (multi-core OpenMP via `libgomp.so.1`, AVX2/FMA)
- **macOS (Universal2: Apple Silicon + Intel)**: `libthermalsim_core.dylib` (zero external Homebrew dependencies)

Verify that native acceleration is active on your system:

- **CLI**: Run `fabthermsim sync-info --pretty` (or `python3 FabThermSim.py sync-info --pretty` from an extracted release ZIP) and confirm `"has_native_core": true`, `"native_core_version": 6`, `"has_native_pcg": true`, `"has_native_zline": true`, and `"has_native_csr": true`.
- **Desktop GUI**: Check the **Engine** indicator in the left **Board & Stackup Summary** panel and status bar, which shows `Engine: Native C++/OpenMP v6 (multi-core)` when active (or fallback status if missing).

## Architecture (Strategy C)

- `upstream/KiCad_Thermal_Sim/` — Unmodified upstream git submodule tracking `origin/master`.
- `src/fabthermsim/ipc2581/` — Zero-dependency IPC-2581 XML/archive parser & normalized data models.
- `src/fabthermsim/pcbnew_shim.py` — Standalone `pcbnew` compatibility layer (active only when real `pcbnew` is absent or when loading IPC-2581).
- `src/fabthermsim/board_adapter.py` — Translates `IPC2581Document` to a duck-typed `BOARD` API (Y-flip, nanometers, stackup, outlines/cutouts, pads, tracks, arcs, vias, zones with cutouts, negative polarity copper, heatsinks).
- `src/fabthermsim/upstream_bridge.py` — Imports and bridges upstream solver/reporting/GUI modules safely.
- `src/fabthermsim/board_view_model.py`, `board_canvas.py` — Pure-Python 2D PCB view model, viewport transforms, exact rotated-shape pad hit-testing, and optional wxPython 2D canvas & visual pad picker.
- `src/fabthermsim/api.py`, `cli.py`, `gui.py` — Standalone Python API, JSON CLI, and wxPython desktop application.
- `scripts/sync_upstream.py` — Automated upstream submodule sync, native rebuild, and contract verification. See [UPSTREAM_SYNC.md](UPSTREAM_SYNC.md).

## Documentation & Contributing

- [CHANGELOG.md](CHANGELOG.md) — Release notes and change history
- [CONTRIBUTING.md](CONTRIBUTING.md) — Developer setup, Strategy C rules, and PR guidelines
- [UPSTREAM_SYNC.md](UPSTREAM_SYNC.md) — Upstream submodule sync workflow

## License

MIT License — see [LICENSE](LICENSE).
