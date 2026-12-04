"""FabThermSim: Standalone IPC-2581 PCB thermal and DC-current simulator."""

from __future__ import annotations

from .api import (
    compare_runs,
    get_upstream_info,
    inspect_board,
    load_board,
    normalize_heatsink_regions,
    run_parameter_sweep,
    run_simulation,
    validate_job,
)

__version__ = "0.1.4"

__all__ = [
    "__version__",
    "compare_runs",
    "get_upstream_info",
    "inspect_board",
    "load_board",
    "normalize_heatsink_regions",
    "run_parameter_sweep",
    "run_simulation",
    "validate_job",
]
