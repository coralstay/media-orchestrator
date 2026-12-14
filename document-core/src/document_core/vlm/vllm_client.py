# ---
# title: vllm_client
# description: vLLM OpenAI 호환 HTTP 추론 서버 클라이언트(멀티모달 PNG · 타임아웃 · Retry-After · 오류 분류)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 온프레미스·폐쇄망 및 구글 클라우드 GPU 서버에서 vLLM(CUDA · MIG · MPS)으로 서빙되는
#   오픈소스 비전 언어 모델(예: Qwen2.5-VL)을 안정적으로 호출하고, 429/503 과부하와 4xx 계약 오류를 정확히 구분한다.
#   참고: 『HTTP 완벽 가이드』, 『Building Secure and Reliable Systems』 Ch.17(재시도·타임아웃), OpenAI Chat Completions 규격.
# [동작] 입력: 프롬프트·선택적 페이지 PNG·타임아웃 → 처리: base64 데이터 URI 조립, httpx POST /v1/chat/completions,
#   HTTP 상태 코드별 일시/영구 오류 승격 및 토큰·지연 집계 → 출력: VlmCallResult.
# [확인] document-core/tests/test_vllm_client.py에서 로컬 모의 HTTP 서버로 200·429(Retry-After)·503·400·타임아웃을 검증한다.
# [한계] 스트리밍(SSE) 응답은 지원하지 않으며 단일 완료 JSON 응답만 파싱한다.
"""vLLM OpenAI 호환 HTTP 추론 서버 클라이언트 어댑터."""
from __future__ import annotations

import base64
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import httpx

from document_core.shared.errors import InferenceBoundaryError, PermanentDocumentError
from document_core.vlm.ports import VlmCallResult
from media_contracts.document.v1.schemas import ErrorCategory

__all__ = ["VllmCircuitBreaker", "VllmOpenAiClient"]

_TRANSIENT_HTTP_STATUSES: Final[frozenset[int]] = frozenset({408, 429, 500, 502, 503, 504})


def _parse_retry_after(raw_header: str | None) -> float | None:
    if not raw_header:
        return None
    try:
        parsed = float(raw_header.strip())
    except ValueError:
        return None
    return max(0.0, parsed)


def _encode_png_data_uri(image_path: Path) -> str:
    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _build_chat_payload(
    *,
    model: str,
    prompt: str,
    image: Path | None,
    temperature: float,
    max_tokens: int,
) -> dict[str, Any]:
    if image is None:
        content: Any = prompt
    else:
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": _encode_png_data_uri(image)}},
        ]
    return {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }


def _extract_choice_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise InferenceBoundaryError(
            "vLLM 응답 본문이 JSON 객체 형식이 아닙니다.",
            error_code="VLM_INVALID_JSON",
            category=ErrorCategory.TRANSIENT,
            stage="vlm",
        )
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise InferenceBoundaryError(
            "vLLM 응답에 choices 항목이 비어 있습니다.",
            error_code="VLM_EMPTY_CHOICES",
            category=ErrorCategory.TRANSIENT,
            stage="vlm",
        )
    message = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content)


class VllmCircuitBreaker:  # ---- 1
    """연속 일시 장애 시 vLLM 호출을 즉시 차단(Fail-Fast)하는 스레드 안전 회로 차단기."""

    def __init__(self, *, failure_threshold: int = 5, recovery_timeout_seconds: float = 30.0) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._recovery_timeout_seconds = max(0.1, recovery_timeout_seconds)
        self._consecutive_failures = 0
        self._opened_until = 0.0
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            if self._opened_until <= 0.0:
                return "closed"
            return "open" if time.monotonic() < self._opened_until else "half_open"

    def ensure_allowed(self) -> None:
        """회로가 열려 있으면 남은 쿨다운 시간과 함께 즉시 VLM_CIRCUIT_OPEN 오류를 발생시킨다."""
        with self._lock:
            now = time.monotonic()
            if self._opened_until > now:
                remaining = round(self._opened_until - now, 2)
                raise InferenceBoundaryError(
                    f"vLLM 회로 차단기가 열려 있습니다({remaining}초 후 재시도 가능).",
                    error_code="VLM_CIRCUIT_OPEN",
                    category=ErrorCategory.TRANSIENT,
                    stage="vlm",
                    retry_after_seconds=remaining,
                )

    def record_success(self) -> None:
        """호출 성공 시 실패 카운터를 초기화하고 회로를 닫는다."""
        with self._lock:
            self._consecutive_failures = 0
            self._opened_until = 0.0

    def record_transient_failure(self) -> None:
        """일시 장애 누적 시 임계치 도달 여부를 판정하고 회로를 개방한다."""
        with self._lock:
            self._consecutive_failures += 1
            if self._consecutive_failures >= self._failure_threshold:
                self._opened_until = time.monotonic() + self._recovery_timeout_seconds


@dataclass(slots=True)
class VllmOpenAiClient:  # ---- 2
    """vLLM OpenAI 호환 `/v1/chat/completions` 엔드포인트용 VlmClient 구현체."""

    base_url: str = "http://localhost:8000"
    model: str = "Qwen/Qwen2.5-VL-7B-Instruct"
    api_key: str | None = field(default=None, repr=False)
    timeout_seconds: float = 60.0
    connect_timeout_seconds: float = 5.0
    temperature: float = 0.0
    max_tokens: int = 4096
    transport: httpx.BaseTransport | None = field(default=None, repr=False)
    circuit_breaker: VllmCircuitBreaker | None = field(default=None, repr=False)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _raise_for_http_error(self, response: httpx.Response) -> None:  # ---- 3
        status = response.status_code
        snippet = response.text[:240].strip()
        if status in _TRANSIENT_HTTP_STATUSES:
            raise InferenceBoundaryError(
                f"vLLM 추론 서버 일시 오류(HTTP {status}): {snippet}",
                error_code=f"VLM_HTTP_{status}",
                category=ErrorCategory.TRANSIENT,
                stage="vlm",
                retry_after_seconds=_parse_retry_after(response.headers.get("Retry-After")),
            )
        raise PermanentDocumentError(
            f"vLLM 추론 요청 거부(HTTP {status}): {snippet}",
            error_code=f"VLM_HTTP_{status}",
            stage="vlm",
        )

    def _send_http_request(self, endpoint: str, payload: dict[str, Any]) -> tuple[httpx.Response, float]:
        timeout = httpx.Timeout(
            connect=self.connect_timeout_seconds,
            read=self.timeout_seconds,
            write=self.timeout_seconds,
            pool=self.connect_timeout_seconds,
        )
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout, transport=self.transport) as client:
                response = client.post(endpoint, json=payload, headers=self._headers())
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            if self.circuit_breaker is not None:
                self.circuit_breaker.record_transient_failure()
            raise InferenceBoundaryError(
                f"vLLM 추론 서버 연결·타임아웃 실패: {exc}",
                error_code="VLM_NETWORK_TIMEOUT",
                category=ErrorCategory.TRANSIENT,
                stage="vlm",
            ) from exc
        return response, time.perf_counter() - started

    def _parse_chat_completion(self, response: httpx.Response, *, elapsed: float) -> VlmCallResult:
        """vLLM 응답 JSON에서 본문과 토큰 사용량을 파싱해 VlmCallResult로 반환한다."""
        try:
            body = response.json()
        except ValueError as exc:
            if self.circuit_breaker is not None:
                self.circuit_breaker.record_transient_failure()
            raise InferenceBoundaryError(
                f"vLLM 응답 JSON 파싱 실패: {exc}",
                error_code="VLM_INVALID_JSON",
                category=ErrorCategory.TRANSIENT,
                stage="vlm",
            ) from exc

        try:
            text = _extract_choice_text(body)
        except InferenceBoundaryError:
            if self.circuit_breaker is not None:
                self.circuit_breaker.record_transient_failure()
            raise
        if self.circuit_breaker is not None:
            self.circuit_breaker.record_success()
        raw_usage = body.get("usage") if isinstance(body, dict) else None
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
        completion_tokens = int(usage.get("completion_tokens", 0) or 0)
        total_tokens = int(usage.get("total_tokens", prompt_tokens + completion_tokens) or 0)
        return VlmCallResult(
            text=text,
            tokens=total_tokens,
            prompt_tokens=prompt_tokens,
            candidate_tokens=completion_tokens,
            seconds=elapsed,
        )

    def call_prompt(
        self,
        prompt: str,
        *,
        image: Path | None = None,
        thinking_budget: int = 0,
    ) -> VlmCallResult:
        """vLLM 서버에 단일 채팅 완성 요청을 보내고 VlmCallResult로 정규화해 반환한다."""
        _ = thinking_budget
        if self.circuit_breaker is not None:
            self.circuit_breaker.ensure_allowed()

        base = self.base_url.rstrip("/").removesuffix("/v1")
        endpoint = f"{base}/v1/chat/completions"
        payload = _build_chat_payload(
            model=self.model,
            prompt=prompt,
            image=image,
            temperature=self.temperature,
            max_tokens=self.max_tokens,
        )
        response, elapsed = self._send_http_request(endpoint, payload)
        if response.status_code >= 400:
            if self.circuit_breaker is not None and response.status_code in _TRANSIENT_HTTP_STATUSES:
                self.circuit_breaker.record_transient_failure()
            self._raise_for_http_error(response)
        return self._parse_chat_completion(response, elapsed=elapsed)


# ======== 노트 ========
# 1 회로 차단기(Circuit Breaker)
#   설명: GPU 추론 서버가 연속 장애 상태일 때 워커 스레드가 60초 타임아웃마다 묶이는 연쇄 장애를 즉시 차단(VLM_CIRCUIT_OPEN)한다.
# 2 테스트 가능한 httpx 전송 계층 주입
#   설명: transport 필드로 httpx.MockTransport를 주입할 수 있어 실제 GPU 없이도 모든 HTTP 오류·타임아웃 경로를 단위 검증한다.
#   관련: 『유닛 테스팅 단위 테스트』 Ch.5
# 3 상태 코드별 일시/영구 오류 분리
#   설명: 429(과부하)·5xx는 Retry-After와 함께 Transient로 승격해 지수 백오프 재시도하고, 400/401/404는 Permanent로 즉시 실패 격리한다.
#   관련: 『HTTP 완벽 가이드』, 『Building Secure and Reliable Systems』 Ch.17
