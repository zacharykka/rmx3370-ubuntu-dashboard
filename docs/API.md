# RMX3370 Ubuntu Dashboard API Integration Guide

[中文版本](./API.zh-CN.md)

This document describes all HTTP APIs exposed by **RMX3370 Ubuntu Dashboard** for external scripts, Home Assistant, Apple Shortcuts, automated OTP/SMS collection, and remote eSIM profile switching.

---

## 1. Overview

- **Default Base URL**: `http://<device-ip>:8088` (e.g., `http://192.168.2.15:8088` over USB gadget or `http://192.168.3.120:8088` over LAN Wi-Fi)
- **Data Format**: `application/json; charset=utf-8` for all request and response bodies (except the SSE stream endpoint)
- **Error Response Format**:
  ```json
  {
    "detail": "Error description"
  }
  ```
- **Common HTTP Status Codes**:
  - `200`: Success
  - `400`: Invalid parameter, ambiguous match (e.g., multiple eSIM profiles matched), or modem/hardware error
  - `401`: Unauthenticated or invalid API Key / session token
  - `404`: Resource not found (e.g., eSIM profile, SMS message, or forwarding rule not found)
  - `422`: JSON schema validation error
  - `429`: Login rate limit exceeded (5 failed attempts per IP within 5 minutes; see `Retry-After` header)

---

## 2. Authentication

All `/api/*` endpoints require authentication except `POST /api/auth/login`, `POST /api/auth/logout`, and `GET /api/auth/me`.

### Option A: Permanent API Key (Recommended for Automation)

A permanent API Key **never expires** and survives password changes and service restarts.

- **How to configure**:
  1. Open **Hardware & System → Permanent API Key** in the Web UI and click **Generate** (or save a custom 16–128 char key);
  2. Or set the `DASHBOARD_API_KEY` environment variable before first initialization;
  3. Or manage it via the `/api/auth/api-key*` endpoints below.
- **How to authenticate (any of the following)**:
  - Header (recommended): `X-API-Key: rmx_xxx`
  - Header: `Authorization: Bearer rmx_xxx`
  - Query parameter: `?api_key=rmx_xxx` or `?token=rmx_xxx`

### Option B: Session Token (7-Day TTL)

Call `POST /api/auth/login` to receive a signed session `token` valid for 7 days, then pass it via `Authorization: Bearer <token>`, the `rmx3370_session` cookie, or `?token=<token>`. Changing the admin password immediately invalidates all existing session tokens.

---

## 3. Auth & API Key Management

### 3.1 Login

`POST /api/auth/login` (public)

**Request**:
```json
{
  "password": "your-admin-password"
}
```

**Response**:
```json
{
  "ok": true,
  "token": "eyJleHAiOjE3OTY1..."
}
```

### 3.2 Check Auth State

`GET /api/auth/me` (public)

**Response**:
```json
{
  "authenticated": true
}
```

### 3.3 Logout

`POST /api/auth/logout` (public)

Clears the browser session cookie and returns `{"ok": true}`.

### 3.4 Change Admin Password

`POST /api/auth/password`

**Request**:
```json
{
  "current_password": "old-password",
  "new_password": "new-password-min-6-chars"
}
```

**Response**: `{"ok": true, "token": "<new_session_token>"}`

### 3.5 Get Permanent API Key

`GET /api/auth/api-key`

**Response**:
```json
{
  "enabled": true,
  "api_key": "rmx_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
}
```

### 3.6 Generate / Rotate Random Permanent API Key

`POST /api/auth/api-key/generate`

**Response**:
```json
{
  "ok": true,
  "enabled": true,
  "api_key": "rmx_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
}
```

### 3.7 Set Custom Permanent API Key (or Disable with Empty String)

`PUT /api/auth/api-key`

**Request**:
```json
{
  "api_key": "my-custom-secret-key-at-least-16-chars"
}
```

> Length must be `16–128` characters when non-empty. Passing `""` disables the API Key.

### 3.8 Revoke / Disable Permanent API Key

`DELETE /api/auth/api-key`

**Response**: `{"ok": true, "enabled": false, "api_key": ""}`

---

## 4. eSIM Management

Backed by `lpac v2.3.0` over a pure-Python QMI `SVC_UIM` QRTR APDU bridge without disrupting the other SIM slot.

### 4.1 Switch Profile by Nickname or ICCID (Recommended Shortcut)

`POST /api/esim/profiles/switch`

Resolves and enables the target eSIM profile (automatically disabling any other active profile on the same slot). When `refresh: true`, the backend waits for eUICC proactive refresh, power-cycles that single SIM slot over QMI UIM if the modem holds stale ICCID/MSISDN state, and activates the `Primary/Secondary GW` provisioning session so the new phone number and operator come online immediately.

**Request Body**:

| Field | Type | Required | Default | Description |
| :--- | :--- | :--- | :--- | :--- |
| `nickname` | `string` | Either `nickname` or `iccid` | `""` | Profile nickname, profile name, or service provider name (case-insensitive) |
| `iccid` | `string` | Either `nickname` or `iccid` | `""` | Exact ICCID (trailing `F` padding is ignored) |
| `slot` | `int \| null` | No | `null` | SIM slot `1` or `2`; **omitting `slot` auto-scans both slots** |
| `refresh` | `bool` | No | `true` | Trigger SIM slot refresh and re-activate GW provisioning session |
| `force` | `bool` | No | `false` | Force re-enable & refresh even if the profile is already enabled |

**Name Matching Priority** (case-insensitive):
1. Exact match on `profileNickname`
2. Exact match on `profileName` or `serviceProviderName`
3. Unambiguous substring match (only succeeds if exactly 1 profile matches; otherwise returns `400` listing all matched candidates)

**Example Request**:
```bash
curl -s -X POST "http://192.168.3.120:8088/api/esim/profiles/switch" \
  -H "X-API-Key: rmx_your_api_key" \
  -H "Content-Type: application/json" \
  -d '{"nickname": "ClubSim"}'
```

**Example Response**:
```json
{
  "ok": true,
  "already_enabled": false,
  "slot": 2,
  "iccid": "8985200014631218743",
  "nickname": "ClubSim",
  "profile_name": "Club",
  "service_provider": "Club",
  "msisdn": "+85290819347",
  "network": {
    "registration": "roaming",
    "cs_attached": true,
    "ps_attached": true,
    "operator": "CHN-CT Club",
    "rat": "4G LTE",
    "rsrp_dbm": -61,
    "rsrq_db": null,
    "snr_db": null
  }
}
```

> Switching and waiting for modem re-initialization typically takes **3–10 seconds**. Configure your HTTP client timeout to at least `30` seconds.

### 4.2 Get Full eSIM Overview (Chip + Profiles + Notifications)

`GET /api/esim/overview?slot=2&refresh=false`

- `slot`: `1` or `2` (default `1`)
- `refresh`: `true` bypasses the 60-second cache

### 4.3 Get eUICC Chip Info

`GET /api/esim/chip?slot=2`

Returns EID, `free_nvm_bytes`, SAS accreditation, profile version, and raw eUICC metadata.

### 4.4 List Installed Profiles

`GET /api/esim/profiles?slot=2`

**Example Response**:
```json
{
  "slot": 2,
  "profiles": [
    {
      "iccid": "8985200014631218743",
      "isdpAid": "a0000005591010ffffffff8900001500",
      "profileState": "enabled",
      "profileNickname": "ClubSim",
      "serviceProviderName": "Club",
      "profileName": "Club",
      "profileClass": "operational"
    }
  ]
}
```

### 4.5 Download & Install New Profile

`POST /api/esim/profiles/download`

**Request**:
```json
{
  "slot": 2,
  "activation_code": "LPA:1$SM-DP+$MatchingID",
  "confirmation_code": ""
}
```

### 4.6 Enable Profile by ICCID

`POST /api/esim/profiles/enable`

**Request**:
```json
{
  "slot": 2,
  "iccid": "8985200014631218743",
  "refresh": true
}
```

### 4.7 Disable Profile by ICCID

`POST /api/esim/profiles/disable`

**Request**:
```json
{
  "slot": 2,
  "iccid": "8985200014631218743",
  "refresh": true
}
```

### 4.8 Delete Profile (Irreversible; Must Be Disabled First)

`POST /api/esim/profiles/delete`

**Request**:
```json
{
  "slot": 2,
  "iccid": "8985200014631218743"
}
```

### 4.9 Set Profile Nickname

`POST /api/esim/profiles/nickname`

**Request**:
```json
{
  "slot": 2,
  "iccid": "8985200014631218743",
  "nickname": "ClubSim"
}
```

### 4.10 Carrier Notification Queue

- **List notifications**: `GET /api/esim/notifications?slot=2`
- **Process (report & remove)**: `POST /api/esim/notifications/process`
  ```json
  {
    "slot": 2,
    "seq_number": null,
    "remove": true
  }
  ```
  (`seq_number: null` processes all pending notifications)
- **Remove single notification without reporting**: `POST /api/esim/notifications/remove`
  ```json
  {
    "slot": 2,
    "seq_number": 12
  }
  ```

---

## 5. SMS & Multi-Channel Forwarding

The background Dual-SIM AT+PDU listener syncs incoming SMS from Slot 1 and Slot 2 every **5 seconds** (or immediately on `+CMTI` URC) into SQLite, with full GSM-7, UCS-2 Unicode, and multipart UDH reassembly support.

### 5.1 List SMS Messages

`GET /api/sms`

**Query Parameters (all optional)**:

| Parameter | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `direction` | `string` | all | `in` (received) or `out` (sent) |
| `slot` | `int` | all | `1` or `2` |
| `search` | `string` | `""` | Substring match against sender/recipient `number` or message `text` |
| `limit` | `int` | `120` | Max messages returned, ordered newest first (`id DESC`) |

**Example Request**:
```bash
curl -s "http://192.168.3.120:8088/api/sms?direction=in&slot=2&limit=10" \
  -H "X-API-Key: rmx_your_api_key"
```

**Example Response**:
```json
{
  "messages": [
    {
      "id": 42,
      "dedup_key": "in:a1b2c3...",
      "source": "at-pdu",
      "direction": "in",
      "slot": 2,
      "number": "10086",
      "text": "Your verification code is 123456",
      "sms_timestamp": "2026-11-29T15:40:12+08:00",
      "state": "received",
      "forwarded": 1,
      "created_at": 1795938012
    }
  ]
}
```

### 5.2 Trigger Immediate Modem SMS Sync

`POST /api/sms/sync`

**Response**: `{"ok": true, "new_messages": 1}`

### 5.3 Send SMS

`POST /api/sms/send`

**Request**:
```json
{
  "slot": 2,
  "number": "+8613800138000",
  "text": "Hello from RMX3370 (ASCII, Unicode, and multipart supported)"
}
```

**Response**:
```json
{
  "ok": true,
  "id": 43,
  "slot": 2,
  "parts": 1,
  "via": "at-pdu"
}
```

### 5.4 Delete SMS

`DELETE /api/sms/{sms_id}`

Deletes the SMS from SQLite, records a deletion tombstone to prevent re-import, and attempts to delete the corresponding modem MT slot. Returns `{"ok": true}`.

### 5.5 SMS Forwarding Rules

Supported `channel` values: `webhook`, `telegram`, `bark`, `feishu`, `dingtalk`, `wecom`, `smtp`.

- **List rules**: `GET /api/forward/rules` → `{"rules": [...], "channels": [...]}`
- **Create rule**: `POST /api/forward/rules`
  ```json
  {
    "name": "OTP Webhook",
    "enabled": true,
    "channel": "webhook",
    "config": {
      "url": "https://example.com/sms-hook",
      "secret": "optional-bearer-secret"
    },
    "filter_slot": 0,
    "filter_sender": "",
    "filter_keyword": "code,OTP"
  }
  ```
  - `filter_slot`: `0` = both slots, `1` = Slot 1 only, `2` = Slot 2 only
  - `filter_keyword`: comma-separated keywords (matches if any keyword appears in the text)
- **Update rule**: `PUT /api/forward/rules/{rule_id}` (same request schema)
- **Delete rule**: `DELETE /api/forward/rules/{rule_id}`
- **Test rule**: `POST /api/forward/rules/{rule_id}/test`
- **List delivery logs**: `GET /api/forward/logs?limit=80`

### 5.6 Webhook Push Payload

When a `webhook` forwarding rule matches an incoming SMS, the backend sends an HTTP `POST` (including `Authorization: Bearer <secret>` if `secret` is configured):

```json
{
  "event": "sms.received",
  "slot": 2,
  "sender": "+85212345678",
  "text": "Your verification code is 654321",
  "timestamp": "2026-11-29T15:40:12+08:00",
  "title": "[SIM 2] SMS from +85212345678",
  "body": "From: +85212345678\nSIM: Slot 2\nTime: 2026-11-29 15:40:12+08:00\n\nYour verification code is 654321"
}
```

---

## 6. Dual-SIM Status & 5G WWAN

### 6.1 Get Dual-SIM & 5G Cellular Status

`GET /api/sim/status?refresh=false`

- Pass `refresh=true` (or `refresh=1`) to bypass the 20-second status cache.

**Example Response**:
```json
{
  "slots": [
    {
      "slot": 2,
      "card_status": "present",
      "slot_status": "active",
      "logical_slot": 2,
      "iccid": "8985200014631218743",
      "msisdn": "+85290819347",
      "protocol": "uicc",
      "is_euicc": false,
      "eid": "",
      "network": {
        "registration": "roaming",
        "cs_attached": true,
        "ps_attached": true,
        "operator": "CHN-CT Club",
        "rat": "4G LTE",
        "rsrp_dbm": -61,
        "rsrq_db": null,
        "snr_db": null
      }
    }
  ],
  "active_at_slot": 2,
  "wwan": {
    "connected": false,
    "interface": "rmnet_data0",
    "ipv4": "",
    "config": {
      "autostart": false,
      "slot": 1,
      "apn": "3gnet",
      "metric": 700
    }
  }
}
```

### 6.2 Switch Default AT Slot

`POST /api/sim/switch-at-slot`

**Request**: `{"slot": 2}`

### 6.3 Update 5G WWAN Configuration

`PUT /api/wwan/config`

**Request**:
```json
{
  "autostart": false,
  "slot": 1,
  "apn": "3gnet",
  "metric": 700
}
```

### 6.4 Control 5G WWAN Connection

`POST /api/wwan/action`

**Request**: `{"action": "up"}` (`"up"` | `"down"` | `"status"`)

---

## 7. System Telemetry & Hardware Controls

| Feature | Method & Path | Payload / Notes |
| :--- | :--- | :--- |
| Telemetry snapshot | `GET /api/telemetry` | CPU, RAM/zram, battery, thermals, network rates, hardware health, history |
| Live telemetry stream (SSE) | `GET /api/stream` | `text/event-stream`, pushes a JSON snapshot every 2 seconds by default |
| Charger behaviour | `POST /api/hardware/charge-behaviour` | `{"mode": "auto" \| "inhibit-charge" \| "force-discharge"}` |
| Anti-swelling thresholds | `PUT /api/hardware/charge-limit` | `{"enabled": true, "low_pct": 55, "high_pct": 65, "drain_above_pct": 70}` |
| OLED & Phosh desktop | `POST /api/hardware/desktop` | `{"action": "start" \| "stop" \| "status"}` |
| Linear haptics test | `POST /api/hardware/haptics-test` | `{"duration_ms": 180, "strength": 50000}` |
| Read SLPI sensors | `GET /api/hardware/sensors` | Returns live accelerometer, gyro, light/proximity readings |
| Power control | `POST /api/hardware/power` | `{"action": "reboot" \| "bootloader" \| "poweroff"}` |

---

## 8. End-to-End Python Example

Switch eSIM profile by nickname, trigger an immediate SMS sync, and read the latest incoming messages:

```python
import time
import requests

BASE_URL = "http://192.168.3.120:8088"
API_KEY = "rmx_your_permanent_api_key"
HEADERS = {"X-API-Key": API_KEY}

# 1. Switch eSIM profile by nickname (auto-detects slot and refreshes modem session)
r = requests.post(
    f"{BASE_URL}/api/esim/profiles/switch",
    headers=HEADERS,
    json={"nickname": "ClubSim"},
    timeout=40,
)
r.raise_for_status()
info = r.json()
print(
    f"Switched Slot {info['slot']} | MSISDN: {info['msisdn']} | "
    f"Operator: {(info.get('network') or {}).get('operator')}"
)

# 2. Sync and read latest 5 incoming SMS on that slot
time.sleep(3)
requests.post(f"{BASE_URL}/api/sms/sync", headers=HEADERS, timeout=15).raise_for_status()
sms_resp = requests.get(
    f"{BASE_URL}/api/sms",
    headers=HEADERS,
    params={"direction": "in", "slot": info["slot"], "limit": 5},
    timeout=10,
)
sms_resp.raise_for_status()
for msg in sms_resp.json()["messages"]:
    print(f"[{msg['sms_timestamp']}] {msg['number']}: {msg['text']}")
```
