# FabThermSim

**Standalone IPC-2581 PCB Thermal & DC-Current Simulator** powered by [`KiCad_Thermal_Sim`](https://github.com/PoeAlex/KiCad_Thermal_Sim) (`v0.6.0+`) as an unmodified upstream git submodule.

## What's New in v0.2.2

- **Synced `KiCad_Thermal_Sim v0.6.2`**:
  - **Faster & Leaner Solver**: Spacing-aware multigrid coarsening (~40–50% fewer PCG iterations), lossless indexed column compression (`indexed_grid.py`) with dictionary-level Thomas factorization, fused native PCG direction updates, and active-edge native polygon rasterization.
  - **Improved Board & Transient Physics**: Sub-cell board outlines/cutouts & `Eco1.User` contacts, narrow trace copper fractions, via barrel height & heat capacity, anisotropic FR4 / custom material overrides, incremental transient electro-thermal feedback, optional 0D die thermal capacity (`junction_capacity_j_k`), fixed-offset sink `R_th,self`, and peak-vs-final transient reporting.
  - **GUI & Workflow**: Decimal comma support, Undo/Redo, reversible Group/Ungroup, persistent Pad Picker selection while filtering, quick flow pair/swap, automatic transient mode for PWL profiles, stackup cross-section preview, and memory pressure preflight warnings.

## What's New in v0.2.1

- **Synced `KiCad_Thermal_Sim v0.6.1`**:
  - **Closed Enclosure Mode (`environment_mode` / `--environment-mode`)**: Couples top (`h_conv`) and uncovered bottom (`h_conv_bottom`) surfaces directly to the 0D enclosure/heatsink sink node (or fixed enclosure temperature) so 100% of PCB heat flows through the enclosure (`T_hs = T_amb + R_th,hs * P_total`), working both with and without a TIM pad, with TIM-pad vs. internal convection breakdown in the HTML report and `summary.json`.
  - **Specific Blocking Input Feedback**: Per-field GUI validation and detailed preflight messages identify exact invalid fields, missing pad names, unbalanced current nets (with amp imbalance), invalid power/PWL sources, and unwritable output paths.
  - **Automatic Settings Snapshot per Run**: Every GUI and headless simulation run automatically saves `thermal_sim_settings.json` inside its output directory alongside the report and results.

## What's New in v0.2.0

- **Synced `KiCad_Thermal_Sim v0.6.0`**:
  - Multi-pad heat-source groups (`Area` / `Equal` distribution) with optional **`R_th,jc`** coupled as a **0D junction node** directly in the thermal solver (eliminating artificial `T_j < T_pad,max` uniform-flux artifacts; `R_th,jc` remains fully optional).
  - HTML report overhaul: visual stackup diagram, **Custom Stackup** header pill, interactive per-pad transient temperature chart (**Hotspot / Average / Junction (`T_j`)** toggle, legend filtering, and CSV export), and editable self-saving report notes (`Ctrl+S`, file-handle caching, auto-save).
  - In-dialog **Report Notes** tab (stays editable while solving via the inline footer progress bar), **Edit Report** live-save server, and **Custom Stackup** thickness override tab.
- **FabThermSim GUI & IPC-2581 Improvements**:
  - Default simulation output folder automatically resolves to the loaded IPC-2581 board's directory.
  - Resizable main workspace splitter and full `stack_info` propagation into the **Stackup** tab.
  - Deduplication of IPC-2581 vias and holes across `PadStack` and `DRILL` layers.

## Highlights

- **Pure IPC-2581 Input (`.xml`, `.cvg`, `.zip`)**: Parses IPC-2581 Rev A/B/C files directly using Python's standard library XML streaming parser—no KiCad installation or `pcbnew` runtime required.
- **Full Thermal & Electro-Thermal Engine**:
  - 2.5D multi-layer finite-difference thermal solver (steady-state & BDF2 transient with PWL power profiles and early steady-state stop, `0.01 mm` minimum cell size, custom grids up to **400M** nodes; unified matrix-free thermal solver with pure-NumPy Cholesky coarse solve, `v0.5.6` cut 93.7M-node Peak RAM by 240 MiB to ~4.75 GiB, ~55–85 MB/M thermal or ~85–130 MB/M with Current Heating)
  - DC current-flow Joule heating solver (pad-to-pad flows, equipotential sharing, 12-level `int64` Geometric-Aggregation `float32` Galerkin Multigrid PCG accelerated by ABI v6 OpenMP CSR kernels `connected_components`, `spmv`, `jacobi_smooth`, `galerkin_coarsen`, pure-NumPy dense Cholesky/solve for `<= 1500`-node nets & coarse levels, 2-pass electro-thermal coupling, via barrel current density & peak-gap diagnostics)
  - **Zero-SciPy Runtime**: Requires only `numpy` and `matplotlib` (optional `wxPython` for the desktop GUI)
  - Universal Native C++/OpenMP v6 acceleration for Windows (`thermalsim_core.dll`), Linux (`libthermalsim_core.so`), and macOS Universal2 (`libthermalsim_core.dylib`), featuring Compact Low-RAM operators, symmetric Red-Black Z-line Thomas smoother, OpenMP CSR electrical kernels, 64-thread OpenMP cap, x86-64 AVX2/FMA build flags, and automatic pure-NumPy fallback
  - Automatic stackup extraction from IPC-2581 (with optional manual override in the **Stackup** tab) and IPC-2581 via/hole deduplication across `PadStack` and `DRILL` layers
  - Multi-pad heat-source groups (`Area` / `Equal`) with optional solver-coupled 0D junction nodes (`R_th,jc` / `T_j` / `R_th,ja`)
  - Heatsink / thermal-pad boundary support (from IPC-2581 layers or explicit CLI/GUI rectangle & polygon regions, attachable to **Bottom (`B.Cu`)** or **Top (`F.Cu`)** via `--heatsink-side`, with automatic `<board>.fabthermsim.json` sidecar persistence, `Save...`/`Load...` presets, `--heatsink-file`, and per-run `heatsink_geometry.json` snapshots)
  - Interactive HTML report (visual stackup diagram, per-pad transient chart with CSV export, editable self-saving notes), thermal & current-density plots, `summary.json`, parameter sweeps, and run comparisons
- **CLI & Standalone Desktop GUI**: Headless JSON CLI (`fabthermsim`) and optional wxPython desktop GUI (`fabthermsim-gui`, or direct `FabThermSim.py` in release bundles) featuring a resizable split workspace, live **Report Notes** tab, and an embedded **Interactive 2D PCB Viewer** for direct pad selection, net highlighting, heatsink side selection, and mouse-drag/connected-point heatsink region drawing.

## Installation

Clone with submodules:

```bash
git clone --recursive https://github.com/PoeAlex/FabThermSim.git
cd FabThermSim
```

Build the optional (recommended) native C++/OpenMP acceleration library:

```bash
python3 scripts/build_native.py
```

Install the package (CLI/API only, or with GUI/dev extras):

```bash
pip install -e .
# With standalone wxPython GUI:
pip install -e ".[gui]"
# With test dependencies:
pip install -e ".[dev]"
```

## Quick Start

```bash
# Inspect an IPC-2581 board (layers, stackup, components, pads, nets)
fabthermsim inspect board.xml

# Check bundled upstream ThermalSim version and native C++/OpenMP status
fabthermsim sync-info --pretty
# (Or in standalone release ZIPs: python FabThermSim.py sync-info --pretty)

# Run a steady-state thermal simulation
fabthermsim run board.xml --steady-state --pad U1.37=2.5W --out ./results

# Run with an explicit heatsink rectangle (x,y,w,h in KiCad Y-down mm) on top (F.Cu) or bottom (B.Cu)
fabthermsim run board.xml --steady-state --pad U1.37=2.5W \
  --use-heatsink --heatsink-side top --heatsink-rect 10,10,20,20 --out ./results

# Run with an explicit connected-point polygon heatsink (x1,y1;x2,y2;... in KiCad Y-down mm)
fabthermsim run board.xml --steady-state --pad U1.37=2.5W \
  --use-heatsink --heatsink-poly "10,10;30,10;30,20;20,20;20,30;10,30" --out ./results

# Reuse a saved TIM heatsink geometry file (<board>.fabthermsim.json)
fabthermsim run board.xml --steady-state --pad U1.37=2.5W \
  --heatsink-file board.fabthermsim.json --out ./results

# Run a DC current-flow Joule heating simulation
fabthermsim run board.xml --steady-state --current-flow "J1.1->U1.1,U1.2:12A" --out ./results

# Launch the standalone desktop GUI (or run `python3 FabThermSim.py` / drag-drop a `.xml` in release bundles)
fabthermsim-gui board.xml --heatsink-side bottom
```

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

- **CLI**: Run `fabthermsim sync-info --pretty` (or `python FabThermSim.py sync-info --pretty` from an extracted release ZIP) and confirm `"has_native_core": true`, `"native_core_version": 6`, `"has_native_pcg": true`, `"has_native_zline": true`, and `"has_native_csr": true`.
- **Desktop GUI**: Check the **Engine** indicator in the left **Board & Stackup Summary** panel and status bar, which shows `Engine: Native C++/OpenMP v6 (multi-core)` when active (or fallback status if missing).

## Architecture (Strategy C)

- `upstream/KiCad_Thermal_Sim/` — Unmodified upstream git submodule tracking `origin/master`.
- `src/fabthermsim/ipc2581/` — Zero-dependency IPC-2581 XML/archive parser & normalized data models.
- `src/fabthermsim/pcbnew_shim.py` — Standalone `pcbnew` compatibility layer (active only when real `pcbnew` is absent or when loading IPC-2581).
- `src/fabthermsim/board_adapter.py` — Translates `IPC2581Document` to a duck-typed `BOARD` API (Y-flip, nanometers, stackup, pads, tracks, arcs, vias, zones with cutouts, negative polarity copper, heatsinks).
- `src/fabthermsim/upstream_bridge.py` — Imports and bridges upstream solver/reporting/GUI modules safely.
- `src/fabthermsim/board_view_model.py`, `board_canvas.py` — Pure-Python 2D PCB view model, viewport transforms, exact rotated-shape pad hit-testing, and optional wxPython 2D canvas & visual pad picker.
- `src/fabthermsim/api.py`, `cli.py`, `gui.py` — Standalone Python API, JSON CLI, and wxPython desktop application.
- `scripts/sync_upstream.py` — Automated upstream submodule sync, native rebuild, and contract verification. See [UPSTREAM_SYNC.md](UPSTREAM_SYNC.md).

## License

MIT License — see [LICENSE](LICENSE).
