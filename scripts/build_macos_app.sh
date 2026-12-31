#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="${ROOT_DIR}/dist"
APP_NAME="Matrix Agent Hub"
APP_BUNDLE="${DIST_DIR}/${APP_NAME}.app"
DMG_STAGE="${DIST_DIR}/dmg_stage"
DMG_PATH="${DIST_DIR}/MatrixAgentHub-macOS.dmg"
VERSION="0.4.2"

echo "[1/5] Cleaning previous build..."
rm -rf "${APP_BUNDLE}" "${DMG_STAGE}" "${DMG_PATH}"
mkdir -p "${APP_BUNDLE}/Contents/MacOS" "${APP_BUNDLE}/Contents/Resources/app"

echo "[2/5] Copying client application files..."
cp -R "${ROOT_DIR}/client/matrix_agent" "${APP_BUNDLE}/Contents/Resources/app/"
cp "${ROOT_DIR}/client/run.py" "${APP_BUNDLE}/Contents/Resources/app/"
cp "${ROOT_DIR}/client/config.example.json" "${APP_BUNDLE}/Contents/Resources/app/"
find "${APP_BUNDLE}" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

echo "[3/5] Generating macOS App Icon (.icns)..."
ICONSET_DIR="${DIST_DIR}/AppIcon.iconset"
rm -rf "${ICONSET_DIR}"
mkdir -p "${ICONSET_DIR}"

PYTHON_BIN="/Users/a1-6/.local/bin/python3.12"
if [ ! -x "${PYTHON_BIN}" ]; then
  PYTHON_BIN="$(command -v python3)"
fi

"${PYTHON_BIN}" - "${DIST_DIR}/icon_1024.png" <<'PYEOF'
import math, struct, sys, zlib

out_path = sys.argv[1]
W = H = 512

def make_png(w, h, rgba_bytes):
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)
        raw.extend(rgba_bytes[y * stride : (y + 1) * stride])
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")

buf = bytearray(W * H * 4)
cx, cy = W / 2.0, H / 2.0
# Rounded square dark background (#0f172a -> #1e293b) with glowing blue-cyan hub node
for y in range(H):
    for x in range(W):
        idx = (y * W + x) * 4
        # Superellipse mask for macOS rounded icon
        nx = abs((x - cx) / (W * 0.44))
        ny = abs((y - cy) / (H * 0.44))
        if (nx ** 5 + ny ** 5) > 1.0:
            buf[idx:idx+4] = b"\x00\x00\x00\x00"
            continue

        # Gradient dark slate background
        t = y / H
        r = int(14 + 14 * t)
        g = int(20 + 20 * t)
        b = int(34 + 30 * t)

        # Draw stylized 'M' + central AI hub circle
        dx = (x - cx) / W
        dy = (y - cy) / H
        dist = math.hypot(dx, dy)

        # Outer ring
        if 0.25 < dist < 0.285:
            r, g, b = 59, 130, 246
        # Inner glowing core
        elif dist < 0.11:
            r, g, b = 56, 189, 248
        # Three satellite nodes at 120 deg
        for deg in (-90, 30, 150):
            rad = math.radians(deg)
            sx, sy = 0.268 * math.cos(rad), 0.268 * math.sin(rad)
            if math.hypot(dx - sx, dy - sy) < 0.055:
                r, g, b = 34, 197, 94

        buf[idx] = r
        buf[idx + 1] = g
        buf[idx + 2] = b
        buf[idx + 3] = 255

with open(out_path, "wb") as f:
    f.write(make_png(W, H, buf))
PYEOF

for sz in 16 32 128 256 512; do
  sips -z "$sz" "$sz" "${DIST_DIR}/icon_1024.png" --out "${ICONSET_DIR}/icon_${sz}x${sz}.png" >/dev/null
  sz2=$((sz * 2))
  if [ "$sz2" -le 512 ]; then
    sips -z "$sz2" "$sz2" "${DIST_DIR}/icon_1024.png" --out "${ICONSET_DIR}/icon_${sz}x${sz}@2x.png" >/dev/null
  fi
done
iconutil -c icns "${ICONSET_DIR}" -o "${APP_BUNDLE}/Contents/Resources/AppIcon.icns"
rm -rf "${ICONSET_DIR}" "${DIST_DIR}/icon_1024.png"

echo "[4/5] Writing Info.plist and macOS Launcher..."
cat > "${APP_BUNDLE}/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>${APP_NAME}</string>
  <key>CFBundleDisplayName</key>
  <string>${APP_NAME}</string>
  <key>CFBundleIdentifier</key>
  <string>com.matrixagenthub.app</string>
  <key>CFBundleVersion</key>
  <string>${VERSION}</string>
  <key>CFBundleShortVersionString</key>
  <string>${VERSION}</string>
  <key>CFBundleExecutable</key>
  <string>MatrixAgentHub</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
</dict>
</plist>
EOF

cat > "${APP_BUNDLE}/Contents/MacOS/MatrixAgentHub" <<'LAUNCHER'
#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.npm-global/bin:$HOME/.cargo/bin:/usr/bin:/bin:/usr/sbin:/sbin"

APP_CONTENTS="$(cd "$(dirname "$0")/.." && pwd)"
APP_RES="${APP_CONTENTS}/Resources/app"
DATA_DIR="${HOME}/Library/Application Support/MatrixAgentHub"
CONFIG_PATH="${DATA_DIR}/config.json"
DB_PATH="${DATA_DIR}/agent.db"
LOG_PATH="${DATA_DIR}/app.log"
PID_PATH="${DATA_DIR}/agent.pid"
PANEL_URL="http://127.0.0.1:8787"

mkdir -p "${DATA_DIR}"
chmod 700 "${DATA_DIR}"

# Pick a healthy Python 3.10+ interpreter
find_python() {
  for cand in \
    "$HOME/.local/bin/python3.12" \
    "$HOME/.local/bin/python3.13" \
    "/opt/homebrew/bin/python3.12" \
    "/opt/homebrew/bin/python3.13" \
    "/usr/local/bin/python3" \
    "/opt/homebrew/bin/python3" \
    "/usr/bin/python3"; do
    if [ -x "$cand" ]; then
      if "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
        echo "$cand"
        return 0
      fi
    fi
  done
  return 1
}

# If panel is already running, just open browser (single-instance)
if curl -sf "${PANEL_URL}/api/status" >/dev/null 2>&1; then
  open "${PANEL_URL}"
  exit 0
fi

PYTHON_BIN="$(find_python || true)"
if [ -z "${PYTHON_BIN}" ]; then
  osascript -e 'display dialog "未找到可用的 Python 3.10+ 运行环境，请先安装 Python 3.12 或 uv。" buttons {"确定"} default button 1 with icon stop with title "Matrix Agent Hub"'
  exit 1
fi

nohup "${PYTHON_BIN}" "${APP_RES}/run.py" \
  --config "${CONFIG_PATH}" \
  --db "${DB_PATH}" \
  >> "${LOG_PATH}" 2>&1 &
echo $! > "${PID_PATH}"

# Wait up to 6 seconds for local Web Panel to come up
for _ in $(seq 1 30); do
  if curl -sf "${PANEL_URL}/api/status" >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done

open "${PANEL_URL}"
LAUNCHER
chmod +x "${APP_BUNDLE}/Contents/MacOS/MatrixAgentHub"

echo "[5/5] Creating DMG installer (${DMG_PATH})..."
mkdir -p "${DMG_STAGE}"
cp -R "${APP_BUNDLE}" "${DMG_STAGE}/"
ln -s /Applications "${DMG_STAGE}/Applications"

hdiutil create \
  -volname "${APP_NAME}" \
  -srcfolder "${DMG_STAGE}" \
  -ov -format UDZO \
  "${DMG_PATH}" >/dev/null

rm -rf "${DMG_STAGE}"
echo "[OK] Build complete:"
echo "  App Bundle : ${APP_BUNDLE}"
echo "  DMG Package: ${DMG_PATH}"
