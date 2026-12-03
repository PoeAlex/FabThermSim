# FabThermSim

**Standalone IPC-2581 PCB Thermal & DC-Current Simulator** powered by [`KiCad_Thermal_Sim`](https://github.com/PoeAlex/KiCad_Thermal_Sim) (`v0.5.3+`) as an unmodified upstream git submodule.

## Highlights

- **Pure IPC-2581 Input (`.xml`, `.cvg`, `.zip`)**: Parses IPC-2581 Rev A/B/C files directly using Python's standard library XML streaming parser—no KiCad installation or `pcbnew` runtime required.
- **Full Thermal & Electro-Thermal Engine**:
  - 2.5D multi-layer finite-difference thermal solver (steady-state & BDF2 transient with PWL power profiles and early steady-state stop)
  - DC current-flow Joule heating solver (pad-to-pad flows, equipotential sharing, MG-PCG, 2-pass electro-thermal coupling, via barrel current density & peak-gap diagnostics)
  - Native C++/OpenMP v4 acceleration with automatic NumPy/SciPy fallback
  - Automatic stackup extraction from IPC-2581 (with optional manual override)
  - Heatsink / thermal-pad boundary support (from IPC-2581 layers or explicit CLI/GUI rectangle regions)
  - Interactive HTML report, thermal & current-density plots, `summary.json`, parameter sweeps, and run comparisons
- **CLI & Standalone Desktop GUI**: Headless JSON CLI (`fabthermsim`) and optional wxPython desktop GUI (`fabthermsim-gui`).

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
fabthermsim sync-info

# Run a steady-state thermal simulation
fabthermsim run board.xml --steady-state --pad U1.37=2.5W --out ./results

# Run with an explicit heatsink rectangle (x,y,w,h in KiCad Y-down mm)
fabthermsim run board.xml --steady-state --pad U1.37=2.5W \
  --use-heatsink --heatsink-rect 10,10,20,20 --out ./results

# Run a DC current-flow Joule heating simulation
fabthermsim run board.xml --steady-state --current-flow "J1.1->U1.1,U1.2:12A" --out ./results

# Launch the standalone desktop GUI
fabthermsim-gui board.xml
```

## Architecture (Strategy C)

- `upstream/KiCad_Thermal_Sim/` — Unmodified upstream git submodule tracking `origin/master`.
- `src/fabthermsim/ipc2581/` — Zero-dependency IPC-2581 XML/archive parser & normalized data models.
- `src/fabthermsim/pcbnew_shim.py` — Standalone `pcbnew` compatibility layer (active only when real `pcbnew` is absent or when loading IPC-2581).
- `src/fabthermsim/board_adapter.py` — Translates `IPC2581Document` to a duck-typed `BOARD` API (Y-flip, nanometers, stackup, pads, tracks, arcs, vias, zones with cutouts, negative polarity copper, heatsinks).
- `src/fabthermsim/upstream_bridge.py` — Imports and bridges upstream solver/reporting/GUI modules safely.
- `src/fabthermsim/api.py`, `cli.py`, `gui.py` — Standalone Python API, JSON CLI, and wxPython desktop application.
- `scripts/sync_upstream.py` — Automated upstream submodule sync, native rebuild, and contract verification. See [UPSTREAM_SYNC.md](UPSTREAM_SYNC.md).

## License

MIT License — see [LICENSE](LICENSE).
