#!/usr/bin/env python3
"""PyInstaller entrypoint for the standalone FabThermSim desktop application."""

from __future__ import annotations

import json
import multiprocessing
import os
from pathlib import Path
import sys
import traceback
from typing import List, Optional


_CLI_SUBCOMMANDS = frozenset({
    "inspect",
    "validate",
    "run",
    "sweep",
    "compare",
    "gui",
    "sync-info",
})


def _guard_windowed_streams() -> None:
    """Prevent crashes when stdout/stderr are None in windowed GUI builds."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _run_frozen_smoke_test(out_path_str: str) -> int:
    """Verify wx, matplotlib, GUI import, and native C++/OpenMP core in a frozen build."""
    out_path = Path(out_path_str)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt  # noqa: F401
        import numpy as np
        import wx  # noqa: F401
        import wx.adv  # noqa: F401

        import fabthermsim
        from fabthermsim import gui  # noqa: F401

        info = fabthermsim.get_upstream_info()
        caps = info.get("capabilities", {})
        assert caps.get("has_numpy") is True, f"numpy missing: {caps}"
        assert caps.get("has_matplotlib") is True, f"matplotlib missing: {caps}"
        assert caps.get("has_native_core") is True, f"native core missing: {caps}"
        assert int(caps.get("native_core_version") or 0) >= 6, f"unexpected native ABI: {caps}"

        # Verify matplotlib Agg PNG rendering works in the trimmed bundle
        smoke_png = out_path.with_suffix(".png")
        fig, ax = plt.subplots(figsize=(2, 2))
        ax.imshow(np.linspace(0, 1, 16).reshape(4, 4), cmap="inferno")
        ax.set_title("Smoke")
        fig.savefig(smoke_png, dpi=60)
        plt.close(fig)
        assert smoke_png.is_file() and smoke_png.stat().st_size > 100

        payload = {
            "status": "ok",
            "frozen": bool(getattr(sys, "frozen", False)),
            "fabthermsim_version": fabthermsim.__version__,
            "plugin_version": info.get("plugin_version"),
            "capabilities": caps,
            "smoke_png_bytes": smoke_png.stat().st_size,
        }
        out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return 0
    except BaseException as exc:
        tb = traceback.format_exc()
        err_payload = {
            "status": "error",
            "error": repr(exc),
            "traceback": tb,
        }
        try:
            out_path.write_text(json.dumps(err_payload, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
        try:
            sys.stderr.write(tb + "\n")
            sys.stderr.flush()
        except Exception:
            pass
        return 1


def main(argv: Optional[List[str]] = None) -> int:
    multiprocessing.freeze_support()
    _guard_windowed_streams()

    smoke_out = os.environ.get("FABTHERMSIM_FROZEN_SMOKE_OUT", "").strip()
    if smoke_out:
        return _run_frozen_smoke_test(smoke_out)

    raw_args = list(sys.argv[1:] if argv is None else argv)
    # Strip macOS LaunchServices process serial number flag
    args = [arg for arg in raw_args if not arg.startswith("-psn_")]

    if not args:
        from fabthermsim.gui import main as gui_main

        return int(gui_main([]))
    if len(args) == 1 and args[0] not in _CLI_SUBCOMMANDS and not args[0].startswith("-"):
        from fabthermsim.gui import main as gui_main

        return int(gui_main([args[0]]))

    try:
        from fabthermsim.cli import main as cli_main

        return int(cli_main(args))
    except Exception:
        try:
            sys.stderr.write(traceback.format_exc() + "\n")
            sys.stderr.flush()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
