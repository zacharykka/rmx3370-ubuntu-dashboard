"""Authentication, session management, and permanent API Key routes."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from ..auth import (
    SESSION_COOKIE,
    LoginRateLimiter,
    authenticate_password,
    create_session_token,
    get_client_ip,
    verify_request_auth,
)
from ..config import DashboardConfig
from ..schemas import ApiKeyUpdateRequest, LoginRequest, PasswordChangeRequest


def build_auth_router(
    config: DashboardConfig,
    rate_limiter: LoginRateLimiter,
    auth_guard: Callable[[Request], None],
) -> APIRouter:
    router = APIRouter()

    @router.post("/api/auth/login")
    def api_login(body: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        client_ip = get_client_ip(
            request, trusted_proxies=config.get("trusted_proxies", ["127.0.0.1", "::1"])
        )
        allowed, retry_after = rate_limiter.check(client_ip)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"登录失败次数过多，请在 {retry_after} 秒后再试",
                headers={"Retry-After": str(retry_after)},
            )

        if not authenticate_password(config, body.password):
            remaining, lock_sec = rate_limiter.record_failure(client_ip)
            if remaining == 0:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"密码错误次数过多，已锁定 {lock_sec} 秒",
                    headers={"Retry-After": str(lock_sec)},
                )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"密码错误（剩余 {remaining} 次尝试机会）",
            )

        rate_limiter.reset(client_ip)
        token = create_session_token(config)
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=7 * 24 * 3600,
        )
        return {"ok": True, "token": token}

    @router.post("/api/auth/logout")
    def api_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(SESSION_COOKIE)
        return {"ok": True}

    @router.get("/api/auth/me")
    def api_auth_me(request: Request) -> dict[str, Any]:
        return {"authenticated": verify_request_auth(config, request)}

    @router.get("/api/auth/api-key", dependencies=[Depends(auth_guard)])
    def api_get_api_key() -> dict[str, Any]:
        key = config.get_api_key()
        return {"enabled": bool(key), "api_key": key}

    @router.post("/api/auth/api-key/generate", dependencies=[Depends(auth_guard)])
    def api_generate_api_key() -> dict[str, Any]:
        key = config.generate_api_key()
        return {"ok": True, "enabled": True, "api_key": key}

    @router.put("/api/auth/api-key", dependencies=[Depends(auth_guard)])
    def api_set_api_key(body: ApiKeyUpdateRequest) -> dict[str, Any]:
        try:
            key = config.set_api_key(body.api_key)
            return {"ok": True, "enabled": bool(key), "api_key": key}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/auth/api-key", dependencies=[Depends(auth_guard)])
    def api_delete_api_key() -> dict[str, Any]:
        config.set_api_key("")
        return {"ok": True, "enabled": False, "api_key": ""}

    @router.post("/api/auth/password", dependencies=[Depends(auth_guard)])
    def api_change_password(body: PasswordChangeRequest, response: Response) -> dict[str, Any]:
        if not authenticate_password(config, body.current_password):
            raise HTTPException(status_code=400, detail="当前密码不正确")
        config.set_password(body.new_password)
        token = create_session_token(config)
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=7 * 24 * 3600,
        )
        return {"ok": True, "token": token}

    return router
