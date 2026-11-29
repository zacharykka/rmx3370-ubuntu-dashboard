# RMX3370 Ubuntu Dashboard

Web management dashboard for **realme GT Neo 2 (`RMX3370` / `bitra`)** running mainline Linux (`7.4.0-rc3-bitra14+`) and Ubuntu 24.04 LTS ARM64.

## Demo

![RMX3370 Ubuntu Dashboard Demo](docs/demo.gif)

> [Watch / Download Full 60fps HD Demo Video (MP4)](https://github.com/zacharykka/rmx3370-ubuntu-dashboard/raw/main/docs/demo.mp4)

## Features

- **Real-Time Device Telemetry (SSE)**
  - SM8250-AC 3-cluster CPU frequencies, per-core load, and PSCI OSI deep-idle residency (`cpu-sleep-0-0` / `cpu-sleep-1-0`).
  - RAM / `zram0` swap, UFS rootfs disk usage, key thermal zones, and live Wi-Fi 6 (`wlp1s0`) / USB (`usb0`) / 5G (`rmnet_data0`) throughput.
  - 2S Battery (`BQ28Z610`) & `MP2650` 24/7 anti-swelling charger controls (`auto` / `inhibit-charge` / `force-discharge` + live threshold editor).
- **Dual-SIM & 5G NR Management (`SDX55M`)**
  - Live per-slot SIM status (Slot 1 & Slot 2: card presence, active phone number via `EF_MSISDN`, ICCID, eUICC/EID, registration, operator, 5G/4G/2G signal strength).
  - Switch default AT slot and control `bitra-wwan` 5G cellular data (connect/disconnect, APN, slot, route metric, autostart).
- **Native eSIM LPA Manager (`lpac` over QMI QRTR)**
  - Pure-Python `AF_QIPCRTR` QMI `SVC_UIM` APDU bridge feeding `lpac v2.3.0` (`stdio` APDU driver) without disrupting 5G data or dual-SIM SMS.
  - Read eUICC chip info (`EID`, free NVM memory, SAS accreditation), list profiles, download/write new eSIM via `LPA:1$...` activation code or **QR code image upload**, enable/disable/rename/delete profiles, and process/clear carrier notifications.
- **Dual-SIM Concurrent SMS & Multi-Channel Forwarding**
  - Dedicated SDX55M AT+PDU dual-subscription engine (`AT$QCSIMAPP=0/1` + `AT+CPMS="MT"` + `AT+CMGL=4` / `AT+CMGS`) with full 3GPP TS 23.040 PDU codec (GSM-7, Chinese UCS-2/UTF-16BE, multipart UDH reassembly & sending) and automatic 11-slot modem buffer overflow protection.
  - Send/receive/search/delete SMS concurrently on Slot 1 and Slot 2.
  - Forwarding engine supporting **Webhook (JSON)**, **Telegram Bot**, **Bark (iOS)**, **Feishu**, **DingTalk**, **WeCom**, and **SMTP Email** with slot/sender/keyword filters, delivery logs, and one-click test.
- **RMX3370 Hardware Controls, Theme & Security**
  - Light / Dark theme toggle (persisted in browser `localStorage`).
  - OLED 4-rail status & `bitra-desktop` Phosh on-demand start/stop, `AW8697` linear haptics test buzz, live SLPI sensor sampling, Venus VPU/RTC/systemd health, safe reboot / Fastboot / poweroff.
  - PBKDF2-SHA256 admin login, HMAC-SHA256 HttpOnly session cookie, **per-IP sliding-window login rate limiting** (5 failures / 5 min), and **double-confirmation dialogs** for destructive actions.

## Architecture

- **Backend**: Python 3.12 + FastAPI + Uvicorn + SQLite (installed via Ubuntu 24.04 `apt` packages, ~25 MB RAM).
- **Frontend**: React 18 + TypeScript + Vite + Tailwind CSS + `jsqr`, compiled into static `frontend/dist/` served by FastAPI (zero Node.js required on the phone).

## Build Frontend (on Dev Machine)

```bash
cd frontend
npm install
npm run build
```

## Install on RMX3370

Copy the repository (including compiled `frontend/dist/`) to the phone and run:

```bash
sudo ./install.sh
```

The service runs via `systemd` (`rmx3370-dashboard.service`) on port **`8088`**.
On first run, `/etc/rmx3370-dashboard/config.json` is initialized with default password `bitra-admin` (or `DASHBOARD_PASSWORD` env var) — change it immediately in **硬件与系统 → 修改面板登录密码**.

## API Documentation

For scripts, Home Assistant, Shortcuts, automated SMS polling/webhooks, and eSIM profile switching by nickname (with permanent `X-API-Key` support):

- **English**: [docs/API.md](docs/API.md)
- **中文**: [docs/API.zh-CN.md](docs/API.zh-CN.md)
