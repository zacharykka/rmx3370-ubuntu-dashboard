"""Session cookie, Bearer token authentication, and per-IP login rate limiting."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import threading
import time
from collections import deque
from typing import Any, Iterable

from fastapi import HTTPException, Request, status

from .config import DashboardConfig, verify_password

SESSION_COOKIE = "rmx3370_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600


class LoginRateLimiter:
    """Sliding-window per-IP login failure rate limiter with bounded memory."""

    def __init__(
        self,
        max_attempts: int = 5,
        window_seconds: int = 300,
        max_entries: int = 1024,
    ) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_entries = max(16, max_entries)
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = {}

    def _prune(self, ip: str, now: float) -> deque[float] | None:
        q = self._failures.get(ip)
        if q is None:
            return None
        cutoff = now - self.window_seconds
        while q and q[0] < cutoff:
            q.popleft()
        if not q:
            self._failures.pop(ip, None)
            return None
        return q

    def _evict_if_full(self, now: float) -> None:
        if len(self._failures) < self.max_entries:
            return
        cutoff = now - self.window_seconds
        stale_ips = []
        for ip, q in self._failures.items():
            while q and q[0] < cutoff:
                q.popleft()
            if not q:
                stale_ips.append(ip)
        for ip in stale_ips:
            self._failures.pop(ip, None)
        while len(self._failures) >= self.max_entries:
            oldest_ip = min(self._failures.items(), key=lambda item: item[1][-1])[0]
            self._failures.pop(oldest_ip, None)

    def check(self, ip: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        with self._lock:
            q = self._prune(ip, now)
            if q is not None and len(q) >= self.max_attempts:
                retry_after = max(1, int(self.window_seconds - (now - q[0])))
                return False, retry_after
            return True, 0

    def record_failure(self, ip: str) -> tuple[int, int]:
        """Record a failed login attempt. Returns (remaining_attempts, retry_after_seconds)."""
        now = time.monotonic()
        with self._lock:
            q = self._prune(ip, now)
            if q is None:
                self._evict_if_full(now)
                q = deque()
                self._failures[ip] = q
            q.append(now)
            remaining = max(0, self.max_attempts - len(q))
            retry_after = (
                max(1, int(self.window_seconds - (now - q[0]))) if remaining == 0 else 0
            )
            return remaining, retry_after

    def reset(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)


def get_client_ip(
    request: Request,
    trusted_proxies: Iterable[str] | None = None,
) -> str:
    direct_ip = request.client.host if request.client else "unknown"
    trusted = {"127.0.0.1", "::1"} if trusted_proxies is None else set(trusted_proxies)
    if direct_ip not in trusted:
        return direct_ip
    raw_xff = request.headers.get("x-forwarded-for", "")
    if not raw_xff:
        return direct_ip
    chain = [part.strip() for part in raw_xff.split(",") if part.strip()]
    for ip in reversed(chain):
        if ip not in trusted:
            return ip
    return chain[0] if chain else direct_ip


def create_session_token(config: DashboardConfig, ttl: int = SESSION_TTL_SECONDS) -> str:
    payload = {"exp": int(time.time()) + ttl, "sub": "admin"}
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(
        config.get("secret_key", "").encode("utf-8"),
        b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(config: DashboardConfig, token: str) -> bool:
    if not token or "." not in token:
        return False
    b64, sig = token.split(".", 1)
    expected = hmac.new(
        config.get("secret_key", "").encode("utf-8"),
        b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        padded = b64 + "=" * (-len(b64) % 4)
        payload: dict[str, Any] = json.loads(base64.urlsafe_b64decode(padded))
        return int(payload.get("exp", 0)) > int(time.time())
    except Exception:
        return False


def authenticate_password(config: DashboardConfig, password: str) -> bool:
    return verify_password(password, config.get("password_hash", ""))


def verify_api_key(config: DashboardConfig, candidate: str) -> bool:
    configured = config.get_api_key()
    if not configured or not candidate:
        return False
    return hmac.compare_digest(configured, candidate)


def extract_token(request: Request) -> str | None:
    api_key_header = request.headers.get("x-api-key", "").strip()
    if api_key_header:
        return api_key_header
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    cookie_token = request.cookies.get(SESSION_COOKIE)
    if cookie_token:
        return cookie_token
    query_key = request.query_params.get("api_key")
    if query_key:
        return query_key
    query_token = request.query_params.get("token")
    if query_token:
        return query_token
    return None


def verify_request_auth(config: DashboardConfig, request: Request) -> bool:
    candidates: list[str] = []
    api_key_header = request.headers.get("x-api-key", "").strip()
    if api_key_header:
        candidates.append(api_key_header)
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        bearer = auth_header[7:].strip()
        if bearer:
            candidates.append(bearer)
    cookie_token = request.cookies.get(SESSION_COOKIE)
    if cookie_token:
        candidates.append(cookie_token)
    for param in ("api_key", "token"):
        val = (request.query_params.get(param) or "").strip()
        if val:
            candidates.append(val)

    for candidate in candidates:
        if verify_session_token(config, candidate) or verify_api_key(config, candidate):
            return True
    return False


def require_auth(request: Request, config: DashboardConfig) -> None:
    if not verify_request_auth(config, request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
