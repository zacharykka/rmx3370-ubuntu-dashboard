"""Configuration management for RMX3370 Ubuntu Dashboard."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATHS = [
    Path("/etc/rmx3370-dashboard/config.json"),
    Path(__file__).resolve().parent.parent / "data" / "config.json",
]

DEFAULT_DATA_DIR = Path(
    os.environ.get(
        "DASHBOARD_DATA_DIR",
        "/var/lib/rmx3370-dashboard"
        if os.geteuid() == 0
        else str(Path(__file__).resolve().parent.parent / "data"),
    )
)


def hash_password(password: str, salt: str | None = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256."""
    actual_salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), actual_salt.encode("utf-8"), 200_000
    ).hex()
    return f"pbkdf2_sha256${actual_salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored PBKDF2 hash."""
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected = parts
    candidate = hash_password(password, salt=salt).split("$")[2]
    return hmac.compare_digest(candidate, expected)


def resolve_config_path() -> Path:
    env_path = os.environ.get("DASHBOARD_CONFIG")
    if env_path:
        return Path(env_path)
    for candidate in DEFAULT_CONFIG_PATHS:
        if candidate.exists():
            return candidate
    if os.geteuid() == 0:
        return DEFAULT_CONFIG_PATHS[0]
    return DEFAULT_CONFIG_PATHS[1]


class DashboardConfig:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.path = resolve_config_path()
        self.data_dir = DEFAULT_DATA_DIR
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.values: dict[str, Any] = {}
        self.initial_password_generated: str | None = None
        self.load_or_init()

    def load_or_init(self) -> None:
        if self.path.exists():
            self.values = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            initial_pw = os.environ.get("DASHBOARD_PASSWORD") or "bitra-admin"
            if "DASHBOARD_PASSWORD" not in os.environ:
                self.initial_password_generated = initial_pw
            self.values = {
                "host": os.environ.get("DASHBOARD_HOST", "0.0.0.0"),
                "port": int(os.environ.get("DASHBOARD_PORT", "8088")),
                "secret_key": secrets.token_hex(32),
                "password_hash": hash_password(initial_pw),
                "api_key": os.environ.get("DASHBOARD_API_KEY", "").strip(),
                "sms_poll_seconds": 5,
                "telemetry_interval_seconds": 2,
                "lpac_bin": "/usr/local/bin/lpac",
                "qmi_node": 3,
                "trusted_proxies": ["127.0.0.1", "::1"],
            }
            self.save()

        # Ensure required keys exist on upgraded configs
        changed = False
        defaults = {
            "host": "0.0.0.0",
            "port": 8088,
            "secret_key": secrets.token_hex(32),
            "api_key": "",
            "sms_poll_seconds": 5,
            "telemetry_interval_seconds": 2,
            "lpac_bin": "/usr/local/bin/lpac",
            "qmi_node": 3,
            "trusted_proxies": ["127.0.0.1", "::1"],
        }
        for key, default_value in defaults.items():
            if key not in self.values:
                self.values[key] = default_value
                changed = True
        if not str(self.values.get("secret_key") or "").strip():
            self.values["secret_key"] = secrets.token_hex(32)
            changed = True
        if changed:
            self.save()

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = (json.dumps(self.values, indent=2) + "\n").encode("utf-8")
            tmp_path = self.path.with_name(
                f".{self.path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
            )
            fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass
                view = memoryview(payload)
                written = 0
                while written < len(view):
                    n = os.write(fd, view[written:])
                    if n <= 0:
                        raise OSError("Short write saving config")
                    written += n
                os.fsync(fd)
            except BaseException:
                os.close(fd)
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            os.close(fd)
            try:
                os.replace(tmp_path, self.path)
            except BaseException:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self.values.get(key, default)

    def set_password(self, new_password: str) -> None:
        with self._lock:
            self.values["password_hash"] = hash_password(new_password)
            self.values["secret_key"] = secrets.token_hex(32)
            self.save()

    def get_api_key(self) -> str:
        with self._lock:
            return str(self.values.get("api_key") or "").strip()

    def set_api_key(self, api_key: str) -> str:
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in api_key):
            raise ValueError("API Key 不能包含换行或控制字符")
        cleaned = api_key.strip()
        if cleaned and len(cleaned) < 16:
            raise ValueError("API Key 长度至少需要 16 位")
        if len(cleaned) > 128:
            raise ValueError("API Key 长度不能超过 128 位")
        with self._lock:
            self.values["api_key"] = cleaned
            self.save()
        return cleaned

    def generate_api_key(self) -> str:
        key = f"rmx_{secrets.token_urlsafe(32)}"
        return self.set_api_key(key)
