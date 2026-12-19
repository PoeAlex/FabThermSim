#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 3 ]; then
  echo "Usage: $0 <pyinstaller_dist_dir> <version> <out_dir>" >&2
  exit 2
fi

DIST_DIR="$1"
VERSION="$2"
OUT_DIR="$3"

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APPDIR="$(mktemp -d -t fabthermsim_appdir_XXXXXX)/FabThermSim.AppDir"
TOOL_DIR="$(mktemp -d -t fabthermsim_appimagetool_XXXXXX)"

trap 'rm -rf "$(dirname "$APPDIR")" "$TOOL_DIR"' EXIT

mkdir -p "$APPDIR/usr/bin" \
         "$APPDIR/usr/share/applications" \
         "$APPDIR/usr/share/icons/hicolor/256x256/apps" \
         "$OUT_DIR"

cp -a "$DIST_DIR" "$APPDIR/usr/bin/FabThermSim"
chmod +x "$APPDIR/usr/bin/FabThermSim/FabThermSim"

cp "$REPO_ROOT/assets/fabthermsim.png" "$APPDIR/fabthermsim.png"
cp "$REPO_ROOT/assets/fabthermsim.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/fabthermsim.png"

cat > "$APPDIR/fabthermsim.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=FabThermSim
Comment=Standalone IPC-2581 PCB Thermal & DC-Current Simulator
Exec=FabThermSim %f
Icon=fabthermsim
Categories=Science;Engineering;Electronics;
Terminal=false
StartupWMClass=FabThermSim
EOF
cp "$APPDIR/fabthermsim.desktop" "$APPDIR/usr/share/applications/fabthermsim.desktop"

cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
SELF="$(readlink -f "$0")"
HERE="${SELF%/*}"
exec "$HERE/usr/bin/FabThermSim/FabThermSim" "$@"
EOF
chmod +x "$APPDIR/AppRun"

TOOL_BIN="$TOOL_DIR/appimagetool"
curl -fsSL -o "$TOOL_BIN" \
  "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
chmod +x "$TOOL_BIN"

OUT_FILE="$OUT_DIR/FabThermSim-v${VERSION}-Linux-x86_64.AppImage"
ARCH=x86_64 "$TOOL_BIN" --appimage-extract-and-run --no-appstream --comp zstd "$APPDIR" "$OUT_FILE"
chmod +x "$OUT_FILE"
ls -lh "$OUT_FILE"
