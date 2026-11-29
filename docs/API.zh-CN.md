# RMX3370 Ubuntu Dashboard API 对接文档（中文）

[English Version](./API.md)

本文档整理了 **RMX3370 Ubuntu Dashboard** 暴露的全部 HTTP API，适用于外部脚本、Home Assistant、iOS 快捷指令、短信接码自动化及 eSIM 远程切卡等场景。

---

## 1. 基础信息

- **默认地址**：`http://<手机IP>:8088`（例如 USB 网卡 `http://192.168.2.15:8088` 或局域网 Wi-Fi `http://192.168.3.120:8088`）
- **数据格式**：请求体与响应体均为 `application/json; charset=utf-8`（SSE 实时流除外）
- **错误响应格式**：
  ```json
  {
    "detail": "具体错误信息"
  }
  ```
- **常见 HTTP 状态码**：
  - `200`：请求成功
  - `400`：参数错误、业务规则不满足（如名称匹配到多个 Profile）或硬件/调制解调器操作失败
  - `401`：未认证或 API Key / Token 无效
  - `404`：资源不存在（如未找到对应名称/ICCID 的 eSIM Profile、短信或转发规则）
  - `422`：请求体 JSON 字段类型或范围校验失败
  - `429`：登录失败次数过多（单 IP 5 分钟内失败 5 次触发限流，响应头含 `Retry-After`）

---

## 2. 鉴权方式

除 `POST /api/auth/login`、`POST /api/auth/logout`、`GET /api/auth/me` 外，所有 `/api/*` 接口均需鉴权。

### 方式一：固定 API Key（推荐用于脚本与自动化）

固定 API Key **永不过期**，不受密码修改或服务重启影响。

- **获取方式**：
  1. 在 Web 面板进入 **硬件与系统 → 固定 API Key**，点击「一键生成」或设置自定义 Key（16~128 位）；
  2. 或在首次启动前通过环境变量 `DASHBOARD_API_KEY` 初始化；
  3. 或通过下方 `/api/auth/api-key/*` 接口管理。
- **传参方式（任选其一）**：
  - Header（推荐）：`X-API-Key: rmx_xxx`
  - Header：`Authorization: Bearer rmx_xxx`
  - Query 参数：`?api_key=rmx_xxx` 或 `?token=rmx_xxx`

### 方式二：登录会话 Token（7 天有效）

调用 `POST /api/auth/login` 获取 `token`，通过 `Authorization: Bearer <token>`、Cookie `rmx3370_session` 或 `?token=<token>` 传递。修改登录密码后旧会话 Token 会立即失效。

---

## 3. 认证与 API Key 管理

### 3.1 管理员登录

`POST /api/auth/login`（无需鉴权）

**请求体**：
```json
{
  "password": "your-admin-password"
}
```

**响应**：
```json
{
  "ok": true,
  "token": "eyJleHAiOjE3OTY1..."
}
```

### 3.2 检查当前鉴权状态

`GET /api/auth/me`（无需鉴权）

**响应**：
```json
{
  "authenticated": true
}
```

### 3.3 退出登录

`POST /api/auth/logout`（无需鉴权）

清除浏览器会话 Cookie，返回 `{"ok": true}`。

### 3.4 修改管理员密码

`POST /api/auth/password`

**请求体**：
```json
{
  "current_password": "old-password",
  "new_password": "new-password-min-6-chars"
}
```

**响应**：`{"ok": true, "token": "<new_session_token>"}`

### 3.5 查看当前固定 API Key

`GET /api/auth/api-key`

**响应**：
```json
{
  "enabled": true,
  "api_key": "rmx_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
}
```

### 3.6 一键生成 / 轮换随机固定 API Key

`POST /api/auth/api-key/generate`

**响应**：
```json
{
  "ok": true,
  "enabled": true,
  "api_key": "rmx_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
}
```

### 3.7 设置自定义固定 API Key（或传空字符串停用）

`PUT /api/auth/api-key`

**请求体**：
```json
{
  "api_key": "my-custom-secret-key-at-least-16-chars"
}
```

> 长度要求：非空时为 `16 ~ 128` 字符；传 `""` 等同于停用。

### 3.8 停用并清空固定 API Key

`DELETE /api/auth/api-key`

**响应**：`{"ok": true, "enabled": false, "api_key": ""}`

---

## 4. eSIM 管理接口

底层通过 QMI `SVC_UIM` 逻辑通道桥接 `lpac v2.3.0`，不中断另一卡槽的短信与网络。

### 4.1 按备注名 / ICCID 快捷切换 Profile（推荐）

`POST /api/esim/profiles/switch`

自动查找并启用目标 eSIM Profile（同卡槽其他 Profile 会自动停用）。当 `refresh: true` 时，会自动等待 eUICC 刷新，必要时对单卡槽执行 QMI UIM 断电重上电并重新激活 `Primary/Secondary GW` 会话，确保新号码和运营商立即上线。

**请求体**：

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `nickname` | `string` | 与 `iccid` 二选一 | `""` | 备注名 / Profile 名称 / 运营商名称（忽略大小写） |
| `iccid` | `string` | 与 `nickname` 二选一 | `""` | 精确 ICCID（自动忽略末尾 `F` 填充） |
| `slot` | `int \| null` | 否 | `null` | 卡槽 `1` 或 `2`；**不传时自动扫描卡槽 1 和 2 查找** |
| `refresh` | `bool` | 否 | `true` | 是否触发 SIM 刷新并等待基带会话重新注册 |
| `force` | `bool` | 否 | `false` | 目标已处于启用状态时，是否仍强制重新启用并刷卡 |

**名称匹配优先级**（不区分大小写）：
1. 精确匹配 `profileNickname`
2. 精确匹配 `profileName` 或 `serviceProviderName`
3. 唯一子串匹配（仅当只匹配到 1 条时生效；命中多条会返回 `400` 并列出候选项，避免误切）

**请求示例**：
```bash
curl -s -X POST "http://192.168.3.120:8088/api/esim/profiles/switch" \
  -H "X-API-Key: rmx_你的APIKey" \
  -H "Content-Type: application/json" \
  -d '{"nickname": "ClubSim"}'
```

**响应示例**：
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

> 切卡并等待基带重注册通常耗时 **3~10 秒**，建议外部脚本将 HTTP 超时设为至少 `30` 秒。

### 4.2 获取 eSIM 完整概览（芯片 + Profile + 通知队列）

`GET /api/esim/overview?slot=2&refresh=false`

- `slot`：`1` 或 `2`（默认 `1`）
- `refresh`：`true` 跳过 60 秒缓存强制重读芯片

### 4.3 获取 eUICC 芯片信息

`GET /api/esim/chip?slot=2`

返回 EID、剩余非易失存储（`free_nvm_bytes`）、SAS 认证、协议版本等。

### 4.4 获取已安装 Profile 列表

`GET /api/esim/profiles?slot=2`

**响应示例**：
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

### 4.5 下载并写入新 eSIM Profile

`POST /api/esim/profiles/download`

**请求体**：
```json
{
  "slot": 2,
  "activation_code": "LPA:1$SM-DP+$MatchingID",
  "confirmation_code": ""
}
```

### 4.6 启用指定 ICCID

`POST /api/esim/profiles/enable`

**请求体**：
```json
{
  "slot": 2,
  "iccid": "8985200014631218743",
  "refresh": true
}
```

### 4.7 停用指定 ICCID

`POST /api/esim/profiles/disable`

**请求体**：
```json
{
  "slot": 2,
  "iccid": "8985200014631218743",
  "refresh": true
}
```

### 4.8 删除 Profile（不可逆，需先停用）

`POST /api/esim/profiles/delete`

**请求体**：
```json
{
  "slot": 2,
  "iccid": "8985200014631218743"
}
```

### 4.9 修改 Profile 备注名

`POST /api/esim/profiles/nickname`

**请求体**：
```json
{
  "slot": 2,
  "iccid": "8985200014631218743",
  "nickname": "ClubSim"
}
```

### 4.10 运营商通知队列管理

- **查看通知列表**：`GET /api/esim/notifications?slot=2`
- **上报并清理通知**：`POST /api/esim/notifications/process`
  ```json
  {
    "slot": 2,
    "seq_number": null,
    "remove": true
  }
  ```
  （`seq_number` 为 `null` 时处理全部通知）
- **仅移除单条通知**：`POST /api/esim/notifications/remove`
  ```json
  {
    "slot": 2,
    "seq_number": 12
  }
  ```

---

## 5. 短信与多渠道转发接口

后台默认每 **5 秒**（收到 `+CMTI` 通知时立即）轮询同步卡槽 1 与卡槽 2 的短信至 SQLite，支持 GSM-7、中文 UCS-2 和超长拼接短信。

### 5.1 获取短信列表

`GET /api/sms`

**Query 参数（均可选）**：

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `direction` | `string` | 全部 | `in`（收件）或 `out`（发件） |
| `slot` | `int` | 全部 | `1` 或 `2` |
| `search` | `string` | `""` | 模糊搜索号码（`number`）或正文（`text`） |
| `limit` | `int` | `120` | 返回条数上限，按 `id` 倒序（最新在前） |

**请求示例**：
```bash
curl -s "http://192.168.3.120:8088/api/sms?direction=in&slot=2&limit=10" \
  -H "X-API-Key: rmx_你的APIKey"
```

**响应示例**：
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
      "text": "您的验证码是 123456",
      "sms_timestamp": "2026-11-29T15:40:12+08:00",
      "state": "received",
      "forwarded": 1,
      "created_at": 1795938012
    }
  ]
}
```

### 5.2 立即同步基带新短信

`POST /api/sms/sync`

**响应**：`{"ok": true, "new_messages": 1}`

### 5.3 发送短信

`POST /api/sms/send`

**请求体**：
```json
{
  "slot": 2,
  "number": "+8613800138000",
  "text": "测试短信内容（支持中文与长短信）"
}
```

**响应**：
```json
{
  "ok": true,
  "id": 43,
  "slot": 2,
  "parts": 1,
  "via": "at-pdu"
}
```

### 5.4 删除短信

`DELETE /api/sms/{sms_id}`

同步删除数据库记录、写入防复活标记并尝试清理基带缓存。返回 `{"ok": true}`。

### 5.5 短信转发规则管理

支持渠道（`channel`）：`webhook`、`telegram`、`bark`、`feishu`、`dingtalk`、`wecom`、`smtp`。

- **列出规则**：`GET /api/forward/rules` → `{"rules": [...], "channels": [...]}`
- **创建规则**：`POST /api/forward/rules`
  ```json
  {
    "name": "接码 Webhook",
    "enabled": true,
    "channel": "webhook",
    "config": {
      "url": "https://example.com/sms-hook",
      "secret": "optional-bearer-secret"
    },
    "filter_slot": 0,
    "filter_sender": "",
    "filter_keyword": "验证码,OTP"
  }
  ```
  - `filter_slot`：`0` 表示双卡全部，`1` 仅卡槽 1，`2` 仅卡槽 2
  - `filter_keyword`：多个关键词用英文逗号 `,` 分隔，命中任一即触发
- **更新规则**：`PUT /api/forward/rules/{rule_id}`（请求体同上）
- **删除规则**：`DELETE /api/forward/rules/{rule_id}`
- **发送测试推送**：`POST /api/forward/rules/{rule_id}/test`
- **查看转发日志**：`GET /api/forward/logs?limit=80`

### 5.6 Webhook 推送报文格式

当配置了 `channel: "webhook"` 规则时，每次收到匹配的新短信，系统会向目标 `url` 发送 `POST` 请求（若配置了 `secret` 则附带 `Authorization: Bearer <secret>`）：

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

## 6. 双卡状态与 5G 蜂窝数据（WWAN）

### 6.1 查询双卡与 5G 状态

`GET /api/sim/status?refresh=false`

- `refresh=true`（或 `refresh=1`）：跳过 20 秒缓存，实时向基带查询。

**响应示例**：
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

### 6.2 切换默认 AT 卡槽

`POST /api/sim/switch-at-slot`

**请求体**：`{"slot": 2}`

### 6.3 保存 5G 拨号配置

`PUT /api/wwan/config`

**请求体**：
```json
{
  "autostart": false,
  "slot": 1,
  "apn": "3gnet",
  "metric": 700
}
```

### 6.4 控制 5G 拨号连接

`POST /api/wwan/action`

**请求体**：`{"action": "up"}`（支持 `"up"` / `"down"` / `"status"`）

---

## 7. 系统监控与硬件控制

| 功能 | 方法与路径 | 请求体 / 说明 |
| :--- | :--- | :--- |
| 系统实时快照 | `GET /api/telemetry` | CPU、内存、电池、温度、网卡速率、硬件健康状态与历史曲线 |
| 实时遥测流（SSE） | `GET /api/stream` | `text/event-stream`，默认每 2 秒推送一条 JSON 快照 |
| 充电行为控制 | `POST /api/hardware/charge-behaviour` | `{"mode": "auto" \| "inhibit-charge" \| "force-discharge"}` |
| 防鼓包阈值配置 | `PUT /api/hardware/charge-limit` | `{"enabled": true, "low_pct": 55, "high_pct": 65, "drain_above_pct": 70}` |
| OLED 与 Phosh 桌面 | `POST /api/hardware/desktop` | `{"action": "start" \| "stop" \| "status"}` |
| 线性马达震动测试 | `POST /api/hardware/haptics-test` | `{"duration_ms": 180, "strength": 50000}` |
| 读取 SLPI 传感器 | `GET /api/hardware/sensors` | 返回加速度计、陀螺仪、光距等实时读数 |
| 电源控制 | `POST /api/hardware/power` | `{"action": "reboot" \| "bootloader" \| "poweroff"}` |

---

## 8. 典型对接脚本示例（Python）

以下示例演示：**自动切到 `ClubSim` → 同步拉取最新收件短信**。

```python
import time
import requests

BASE_URL = "http://192.168.3.120:8088"
API_KEY = "rmx_你的固定APIKey"
HEADERS = {"X-API-Key": API_KEY}

# 1. 按备注名一键切卡（自动识别卡槽并等待新号注册）
r = requests.post(
    f"{BASE_URL}/api/esim/profiles/switch",
    headers=HEADERS,
    json={"nickname": "ClubSim"},
    timeout=40,
)
r.raise_for_status()
info = r.json()
print(f"已切换到 Slot {info['slot']} | 号码: {info['msisdn']} | 运营商: {(info.get('network') or {}).get('operator')}")

# 2. 触发一次立即同步并读取该卡槽最新 5 条收件短信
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
