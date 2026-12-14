# ---
# title: gateway_http_standards
# description: IETF RFC 9457(Problem Details)·RFC 8288(Link 헤더)·RFC 9110(ETag/If-None-Match/Last-Modified)·제로 트러스트 인증 도우미
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Roy Fielding REST 논문, 『RESTful Web API』, 『모던 API 아키텍처 설계 전략』 및 IETF 표준
#   (RFC 9110/9111/9457/8288)을 개별 라우트 핸들러에 중복 구현하면 누락과 불일치가 생긴다.
#   오류 형식·하이퍼미디어 링크·조건부 요청·인증 분리를 단일 표준 모듈로 캡슐화한다.
# [동작] ProblemDetail, ProblemDetailError, RFC 8288 Link 직렬화, RFC 9110 조건부 GET/날짜 포맷,
#   상수 시간(hmac.compare_digest) 역할 분리 API 인증 함수를 제공한다.
# [확인] gateway-fastapi/tests/test_documents_api_slice.py 및 tests/contract에서 검증한다.
# [한계] OAuth 2.0 / OIDC JWT 서명 검증은 앞단 API 게이트웨이 또는 추후 JWKS 검증 어댑터로 확장한다.
"""IETF HTTP/REST 표준(RFC 9110 · RFC 9111 · RFC 9457 · RFC 8288) 및 제로 트러스트 인증 도우미."""
from __future__ import annotations

import hashlib
import hmac
import math
import threading
import time
from collections import deque
from collections.abc import Sequence
from datetime import UTC, datetime
from email.utils import format_datetime
from typing import Final

from fastapi import Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from media_platform.features import is_feature_enabled
from media_platform.settings import AuthMode, PlatformSettings

__all__ = [
    "PROBLEM_JSON_MEDIA_TYPE",
    "PROBLEM_TYPE_BASE_URI",
    "HypermediaLink",
    "ProblemDetail",
    "ProblemDetailError",
    "SlidingWindowRateLimiter",
    "build_problem_response",
    "enforce_api_auth",
    "enforce_feature",
    "format_http_date",
    "format_link_header",
    "matches_if_none_match",
    "resolve_optional_principal",
    "resolve_rate_limit_identity",
]

PROBLEM_JSON_MEDIA_TYPE: Final[str] = "application/problem+json"
PROBLEM_TYPE_BASE_URI: Final[str] = "https://coralstay.dev/problems"


class HypermediaLink(BaseModel):  # ---- 1
    """리처드슨 성숙도 모델 Level 3(HATEOAS) 응답 본문 링크 객체."""

    model_config = ConfigDict(frozen=True)

    href: str
    method: str = "GET"
    type: str | None = None


class ProblemDetail(BaseModel):  # ---- 2
    """IETF RFC 9457 Problem Details for HTTP APIs 표준 오류 스키마."""

    model_config = ConfigDict(frozen=True)

    type: str
    title: str
    status: int
    detail: str
    instance: str
    error_code: str
    trace_id: str


class ProblemDetailError(Exception):
    """RFC 9457 `application/problem+json` 응답을 생성하기 위한 도메인 HTTP 예외."""

    def __init__(
        self,
        *,
        status_code: int,
        title: str,
        error_code: str,
        detail: str,
        trace_id: str = "",
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.title = title
        self.error_code = error_code
        self.detail = detail
        self.trace_id = trace_id
        self.headers = dict(headers or {})


def build_problem_response(
    *,
    request: Request,
    status_code: int,
    title: str,
    error_code: str,
    detail: str,
    trace_id: str = "",
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """IETF RFC 9457 규격의 `application/problem+json` 응답 객체를 생성한다."""
    resolved_trace = trace_id or getattr(request.state, "trace_id", "")
    slug = error_code.lower().replace("_", "-")
    body = ProblemDetail(
        type=f"{PROBLEM_TYPE_BASE_URI}/{slug}",
        title=title,
        status=status_code,
        detail=detail,
        instance=str(request.url.path),
        error_code=error_code,
        trace_id=resolved_trace,
    )
    resp_headers = dict(headers or {})
    if resolved_trace:
        resp_headers["X-Trace-Id"] = resolved_trace
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(),
        media_type=PROBLEM_JSON_MEDIA_TYPE,
        headers=resp_headers,
    )


def format_link_header(links: Sequence[tuple[str, str, str | None]]) -> str:  # ---- 3
    """RFC 8288 Web Linking 형식(`<uri>; rel="...", ...`)으로 HTTP `Link` 헤더 값을 직렬화한다."""
    parts: list[str] = []
    for href, rel, media_type in links:
        entry = f'<{href}>; rel="{rel}"'
        if media_type:
            entry += f'; type="{media_type}"'
        parts.append(entry)
    return ", ".join(parts)


def format_http_date(dt: datetime) -> str:
    """RFC 9110 §5.6.7 IMF-fixdate 형식으로 `Last-Modified` 헤더 문자열을 생성한다."""
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return format_datetime(aware.astimezone(UTC), usegmt=True)


def matches_if_none_match(if_none_match: str | None, current_etag: str) -> bool:
    """RFC 9110 §13.1.2 약한 비교 규칙으로 `If-None-Match`와 현재 `ETag` 일치 여부를 판정한다."""
    if not if_none_match:
        return False
    stripped = if_none_match.strip()
    if stripped == "*":
        return True
    normalized_current = current_etag.removeprefix("W/")
    for candidate in stripped.split(","):
        token = candidate.strip()
        if not token:
            continue
        if token.removeprefix("W/") == normalized_current:
            return True
    return False


def _extract_presented_credential(request: Request) -> str:
    api_key = (request.headers.get("X-API-Key") or "").strip()
    if api_key:
        return api_key
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _constant_time_in(token: str, allowed: Sequence[str]) -> bool:
    return any(hmac.compare_digest(token, secret) for secret in allowed)


def _authorize_presented_role(
    *,
    is_admin: bool,
    is_client: bool,
    key_fingerprint: str,
    required_role: str,
    trace_id: str,
) -> str:
    """검증된 키 역할과 요구 권한(`client` vs `admin`)을 대조해 감사 추적 가능한 주체 식별자를 반환한다."""
    if required_role == "admin":
        if is_admin:
            return f"admin:{key_fingerprint}"
        if is_client:
            raise ProblemDetailError(
                status_code=status.HTTP_403_FORBIDDEN,
                title="Insufficient Scope",
                error_code="AUTH_ADMIN_ROLE_REQUIRED",
                detail="이 작업(예: DLQ 재투입)은 운영 관리자(admin) 권한이 필요합니다.",
                trace_id=trace_id,
            )
    elif is_client:
        role_prefix = "admin" if is_admin else "client"
        return f"{role_prefix}:{key_fingerprint}"

    raise ProblemDetailError(
        status_code=status.HTTP_401_UNAUTHORIZED,
        title="Invalid Credentials",
        error_code="AUTH_INVALID_CREDENTIALS",
        detail="유효하지 않은 API 자격 증명입니다.",
        trace_id=trace_id,
        headers={"WWW-Authenticate": 'Bearer realm="media-orchestrator", error="invalid_token"'},
    )


def enforce_api_auth(  # ---- 4
    request: Request,
    settings: PlatformSettings,
    *,
    required_role: str,
) -> str:
    """제로 트러스트 역할 분리 인증을 검증한다(`client` vs `admin`)."""
    client_keys = settings.parsed_client_keys()
    admin_keys = settings.parsed_admin_keys()
    if not (settings.auth_mode == AuthMode.REQUIRED or bool(client_keys or admin_keys)):
        return "anonymous-dev"

    presented = _extract_presented_credential(request)
    trace_id = getattr(request.state, "trace_id", "")
    if not presented:
        raise ProblemDetailError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            title="Authentication Required",
            error_code="AUTH_MISSING_CREDENTIALS",
            detail="X-API-Key 또는 Authorization: Bearer 자격 증명이 필요합니다.",
            trace_id=trace_id,
            headers={"WWW-Authenticate": 'Bearer realm="media-orchestrator"'},
        )

    is_admin = _constant_time_in(presented, admin_keys)
    is_client = is_admin or _constant_time_in(presented, client_keys)
    key_fingerprint = hashlib.sha256(presented.encode("utf-8")).hexdigest()[:8]
    return _authorize_presented_role(
        is_admin=is_admin,
        is_client=is_client,
        key_fingerprint=key_fingerprint,
        required_role=required_role,
        trace_id=trace_id,
    )


def resolve_optional_principal(request: Request, settings: PlatformSettings) -> tuple[str, str]:
    """인증 선택 엔드포인트(/v1/capabilities)에서 접속 주체와 역할을 안전하게 판별한다."""
    client_keys = settings.parsed_client_keys()
    admin_keys = settings.parsed_admin_keys()
    presented = _extract_presented_credential(request)
    if not presented:
        if settings.auth_mode == AuthMode.OPTIONAL and not (client_keys or admin_keys):
            return "anonymous-dev", "developer"
        return "anonymous", "anonymous"

    is_admin = _constant_time_in(presented, admin_keys)
    is_client = is_admin or _constant_time_in(presented, client_keys)
    key_fingerprint = hashlib.sha256(presented.encode("utf-8")).hexdigest()[:8]
    if is_admin:
        return f"admin:{key_fingerprint}", "admin"
    if is_client:
        return f"client:{key_fingerprint}", "client"

    trace_id = getattr(request.state, "trace_id", "")
    raise ProblemDetailError(
        status_code=status.HTTP_401_UNAUTHORIZED,
        title="Invalid Credentials",
        error_code="AUTH_INVALID_CREDENTIALS",
        detail="유효하지 않은 API 자격 증명입니다.",
        trace_id=trace_id,
        headers={"WWW-Authenticate": 'Bearer realm="media-orchestrator", error="invalid_token"'},
    )


def enforce_feature(
    request: Request,
    settings: PlatformSettings,
    feature_key: str,
    *,
    required_role: str = "client",
) -> str:
    """서버 측 엔드포인트 경계에서 인증과 피처 플래그·주체 기능 권한을 동시에 강제한다."""
    principal = enforce_api_auth(request, settings, required_role=required_role)
    role = "developer" if principal == "anonymous-dev" else principal.split(":", 1)[0]
    if not is_feature_enabled(settings, feature_key, principal=principal, role=role):
        trace_id = getattr(request.state, "trace_id", "")
        raise ProblemDetailError(
            status_code=status.HTTP_403_FORBIDDEN,
            title="Feature Not Enabled",
            error_code="FEATURE_NOT_ENABLED",
            detail=f"현재 환경 또는 계정에 기능 '{feature_key}' 권한이 활성화되어 있지 않습니다.",
            trace_id=trace_id,
        )
    return principal


def resolve_rate_limit_identity(request: Request, settings: PlatformSettings | None = None) -> str:
    """검증된 API 키 해시 또는 신뢰 프록시 우측 끝 IP로 속도 제한 식별자를 산출한다."""
    credential = _extract_presented_credential(request)
    if credential:
        if settings is None:
            return f"key:{hashlib.sha256(credential.encode('utf-8')).hexdigest()[:16]}"
        known_keys = settings.parsed_admin_keys() + settings.parsed_client_keys()
        if known_keys and _constant_time_in(credential, known_keys):
            return f"key:{hashlib.sha256(credential.encode('utf-8')).hexdigest()[:16]}"

    forwarded_parts = [part.strip() for part in (request.headers.get("X-Forwarded-For") or "").split(",") if part.strip()]
    if forwarded_parts:
        # 맨 왼쪽 값은 클라이언트가 임의 위조 가능하므로 앞단 신뢰 프록시가 추가한 우측 끝 주소를 사용한다.
        return f"ip:{forwarded_parts[-1]}"
    host = request.client.host if request.client else "unknown"
    return f"ip:{host}"


class SlidingWindowRateLimiter:
    """스레드 안전 60초 슬라이딩 윈도우 요청 속도 제한기(OWASP API4 과도한 자원 소비 방어)."""

    def __init__(self, *, max_requests: int, window_seconds: float = 60.0, max_identities: int = 10000) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._max_identities = max_identities
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    @property
    def max_requests(self) -> int:
        return self._max_requests

    def check(self, identity: str, *, now: float | None = None) -> tuple[bool, int, int]:
        """허용 여부, 남은 요청 수, 재시도 대기 초(Retry-After)를 반환한다."""
        ts = time.monotonic() if now is None else now
        cutoff = ts - self._window_seconds
        with self._lock:
            if len(self._buckets) >= self._max_identities and identity not in self._buckets:
                self._evict_stale(cutoff)
            bucket = self._buckets.setdefault(identity, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._max_requests:
                retry_after = max(1, math.ceil(self._window_seconds - (ts - bucket[0])))
                return False, 0, retry_after
            bucket.append(ts)
            return True, max(0, self._max_requests - len(bucket)), 0

    def _evict_stale(self, cutoff: float) -> None:
        stale = [key for key, q in self._buckets.items() if not q or q[-1] <= cutoff]
        for key in stale:
            self._buckets.pop(key, None)
        if len(self._buckets) >= self._max_identities:
            # 전체 초기화(clear) 대신 가장 오래된 25% 항목만 축출해 스푸핑 홍수 공격으로 정상 사용자 제한이 풀리지 않게 막는다.
            drop_count = max(1, self._max_identities // 4)
            oldest = sorted(self._buckets.items(), key=lambda item: item[1][-1] if item[1] else 0.0)[:drop_count]
            for key, _ in oldest:
                self._buckets.pop(key, None)


# ======== 노트 ========
# 1 리처드슨 성숙도 모델 Level 3 하이퍼미디어
#   설명: 클라이언트가 URL 패턴을 하드코딩하지 않고 응답의 links와 Link 헤더를 따라 상태 전이·산출물 조회를 수행한다.
#   관련: 『RESTful Web API』, Roy Fielding Dissertation Ch.5
# 2 IETF RFC 9457 Problem Details
#   설명: 모든 4xx/5xx 오류를 application/problem+json 표준 7필드(type, title, status, detail, instance, error_code, trace_id)로 통일한다.
#   관련: references/official-docs/standards/rfc9457-problem-details.txt
# 3 RFC 8288 Web Linking
#   설명: 응답 본문 파싱 없이 HTTP 계층(프록시·브라우저·SDK)이 self/next/prev/up/item 관계를 탐색할 수 있게 Link 헤더를 제공한다.
# 4 제로 트러스트 역할 분리 + 상수 시간 비교
#   설명: 일반 클라이언트 키로 관리자 전용 /redrive를 호출하면 403 Forbidden으로 차단하며, hmac.compare_digest로 타이밍 공격을 방지한다.
#   관련: 『모던 API 아키텍처 설계 전략』 Ch.5
