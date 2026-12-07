#!/usr/bin/env bash
set -euo pipefail

# One-command installer for RMX3370 Ubuntu 24.04 Dashboard (run on the phone as root/sudo)
INSTALL_DIR="/opt/rmx3370-dashboard"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run as root (e.g., sudo ./install.sh)" >&2
  exit 1
fi

echo "[1/4] Installing Ubuntu 24.04 runtime packages..."
apt-get update -qq
apt-get install -y -qq \
  python3 python3-fastapi python3-uvicorn python3-psutil python3-requests \
  libcurl4-openssl-dev curl git cmake build-essential pkg-config

if [ ! -x /usr/local/bin/lpac ]; then
  echo "[2/4] Building lpac v2.3.0 (AT + patched stdio APDU driver for QMI QRTR bridge)..."
  TMP_LPAC="$(mktemp -d)"
  trap 'rm -rf "$TMP_LPAC"' EXIT
  git clone --depth 1 --branch v2.3.0 https://github.com/estkme-group/lpac.git "$TMP_LPAC/lpac"
  # Fix inverted json_request() return check in lpac v2.3.0 stdio.c
  python3 - "$TMP_LPAC/lpac/driver/apdu/stdio.c" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
if "if (json_request(" not in s:
    raise SystemExit("Expected json_request() check not found in lpac stdio.c; refusing unverified build")
open(p, "w", encoding="utf-8").write(s.replace("if (json_request(", "if (!json_request(", 1))
PY
  cmake -S "$TMP_LPAC/lpac" -B "$TMP_LPAC/build" \
    -DLPAC_WITH_APDU_QMI_QRTR=OFF \
    -DLPAC_WITH_APDU_AT=ON \
    -DLPAC_WITH_APDU_QMI=OFF \
    -DLPAC_WITH_APDU_PCSC=OFF \
    -DLPAC_WITH_APDU_GBINDER=OFF \
    -DLPAC_WITH_HTTP_CURL=ON
  cmake --build "$TMP_LPAC/build" -j"$(nproc)"
  install -m 0755 "$TMP_LPAC/build/output/lpac" /usr/local/bin/lpac
else
  echo "[2/4] /usr/local/bin/lpac already installed."
fi

echo "[3/4] Syncing dashboard files to ${INSTALL_DIR}..."
mkdir -p "$INSTALL_DIR" /etc/rmx3370-dashboard /var/lib/rmx3370-dashboard
if [ "$SCRIPT_DIR" != "$INSTALL_DIR" ]; then
  rm -rf "$INSTALL_DIR/backend"
  cp -a "$SCRIPT_DIR/backend" "$INSTALL_DIR/"
  find "$INSTALL_DIR/backend" -type d -name '__pycache__' -exec rm -rf {} +
  mkdir -p "$INSTALL_DIR/frontend"
  if [ -d "$SCRIPT_DIR/frontend/dist" ]; then
    rm -rf "$INSTALL_DIR/frontend/dist"
    cp -a "$SCRIPT_DIR/frontend/dist" "$INSTALL_DIR/frontend/"
  fi
fi

echo "[4/4] Configuring dedicated AT port udev rule & systemd service..."
cat >/etc/udev/rules.d/99-rmx3370-dashboard-at.rules <<'EOF'
# Reserve SDX55M AT port for rmx3370-ubuntu-dashboard Dual-SIM SMS engine
SUBSYSTEM=="wwan", KERNEL=="wwan0at0", ENV{ID_MM_PORT_IGNORE}="1"
EOF
udevadm control --reload-rules
udevadm trigger --subsystem-match=wwan --sysname-match=wwan0at0 || true
if systemctl is-active --quiet ModemManager.service; then
  systemctl restart ModemManager.service || true
fi

install -m 0644 "$SCRIPT_DIR/systemd/rmx3370-dashboard.service" /etc/systemd/system/rmx3370-dashboard.service
systemctl daemon-reload
systemctl enable rmx3370-dashboard.service
systemctl restart rmx3370-dashboard.service

echo ""
echo "RMX3370 Dashboard is running on http://$(hostname -I | awk '{print $1}'):8088"
echo "Default initial password (if first install): bitra-admin (change immediately in Settings!)"
