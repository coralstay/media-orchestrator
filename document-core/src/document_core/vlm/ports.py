# ---
# title: vlm_ports
# description: 비전 언어 모델 추상 포트(VlmClient Protocol), 호출 결과(VlmCallResult) 및 Gemini 어댑터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 코어 2단 파이프라인이 특정 추론 서버나 SDK에 결합되지 않도록 PEP 544 포트를 정의하고,
#   coralstay/doctree@dd5ffdc(src/doctree/pipeline/vlm_client.py)의 VlmClient·GeminiVlmClient를 적응 도입한다.
# [동작] VlmCallResult 불변 결과 모델, VlmClient 프로토콜, 선택적 google-genai 지연 로드 GeminiVlmClient를 제공한다.
# [확인] document-core/tests 단위 테스트로 프로토콜 적합성과 API 키 누락 차단을 검증한다.
# [한계] 실제 Gemini 호출에는 선택 의존성 google-genai와 GEMINI_API_KEY 환경 변수가 필요하다.
"""비전 언어 모델 추상 프로토콜(VlmClient), 결과 모델(VlmCallResult) 및 Gemini 어댑터."""
from __future__ import annotations

import importlib
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from document_core.shared.errors import InferenceBoundaryError, PermanentDocumentError
from media_contracts.document.v1.schemas import ErrorCategory

__all__ = [
    "GeminiVlmClient",
    "VlmCallResult",
    "VlmClient",
]


@dataclass(frozen=True, slots=True)
class VlmCallResult:
    """단일 비전 언어 모델 호출 응답 및 토큰·지연·신뢰도 텔레메트리."""

    text: str
    tokens: int = 0
    prompt_tokens: int = 0
    candidate_tokens: int = 0
    thought_tokens: int = 0
    seconds: float = 0.0
    avg_logprobs: float = 0.0
    perplexity: float = 1.0
    confidence: float = 1.0


@runtime_checkable
class VlmClient(Protocol):  # ---- 1
    """비전 언어 모델 호출 추상 프로토콜(PEP 544)."""

    __slots__ = ()

    def call_prompt(
        self,
        prompt: str,
        *,
        image: Path | None = None,
        thinking_budget: int = 0,
    ) -> VlmCallResult:
        """프롬프트(및 선택적 페이지 이미지)로 모델을 호출해 텍스트와 사용량을 반환한다."""
        ...


def _load_gemini_modules(api_key: str | None) -> tuple[str, Any, Any]:
    """GEMINI_API_KEY 및 선택 패키지 `google-genai`를 검증하고 모듈을 지연 로드한다."""
    key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
    if not key:
        raise PermanentDocumentError(
            "GEMINI_API_KEY 환경 변수가 설정되어 있지 않습니다.",
            error_code="VLM_GEMINI_KEY_MISSING",
            stage="vlm",
        )
    try:
        genai_mod = importlib.import_module("google.genai")
        types_mod = importlib.import_module("google.genai.types")
    except ImportError as exc:
        raise PermanentDocumentError(
            "`google-genai` 선택 패키지가 설치되어 있지 않습니다.",
            error_code="VLM_GEMINI_SDK_MISSING",
            stage="vlm",
        ) from exc
    return key, genai_mod, types_mod


def _parse_gemini_response(response: Any, *, elapsed: float) -> VlmCallResult:
    """Gemini 응답 객체에서 토큰 사용량·로그 확률 기반 신뢰도를 추출해 VlmCallResult로 변환한다."""
    usage = getattr(response, "usage_metadata", None)
    prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    candidate_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    thought_tokens = int(getattr(usage, "thoughts_token_count", 0) or 0)
    total_tokens = int(getattr(usage, "total_token_count", prompt_tokens + candidate_tokens) or 0)

    candidates = getattr(response, "candidates", None) or ()
    avg_logprobs = float(getattr(candidates[0], "avg_logprobs", 0.0) or 0.0) if candidates else 0.0
    perplexity = round(math.exp(-avg_logprobs), 4) if avg_logprobs < 0.0 else 1.0
    confidence = round(math.exp(avg_logprobs), 4) if avg_logprobs < 0.0 else 1.0
    return VlmCallResult(
        text=str(getattr(response, "text", "") or ""),
        tokens=total_tokens,
        prompt_tokens=prompt_tokens,
        candidate_tokens=candidate_tokens,
        thought_tokens=thought_tokens,
        seconds=elapsed,
        avg_logprobs=avg_logprobs,
        perplexity=perplexity,
        confidence=confidence,
    )


@dataclass(slots=True)
class GeminiVlmClient:  # ---- 2
    """선택 의존성 `google-genai` 기반 Gemini 추론 클라이언트 어댑터."""

    model: str = "gemini-2.5-flash"
    api_key: str | None = field(default=None, repr=False)

    def call_prompt(
        self,
        prompt: str,
        *,
        image: Path | None = None,
        thinking_budget: int = 0,
    ) -> VlmCallResult:
        """`google-genai`를 지연 로드해 Gemini API를 호출하고 오류를 표준 예외로 승격한다."""
        key, genai_mod, types_mod = _load_gemini_modules(self.api_key)
        client = genai_mod.Client(api_key=key)
        contents: list[Any] = [prompt]
        if image is not None:
            contents.append(types_mod.Part.from_bytes(data=image.read_bytes(), mime_type="image/png"))

        config = types_mod.GenerateContentConfig(
            thinking_config=types_mod.ThinkingConfig(thinking_budget=thinking_budget)
        )
        started = time.perf_counter()
        try:
            response = client.models.generate_content(model=self.model, contents=contents, config=config)
        except Exception as exc:
            status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            is_permanent = isinstance(status_code, int) and status_code in {400, 401, 403, 404, 422}
            raise InferenceBoundaryError(
                f"Gemini 추론 호출 실패: {exc}",
                error_code="VLM_GEMINI_CLIENT_ERROR" if is_permanent else "VLM_GEMINI_CALL_FAILED",
                category=ErrorCategory.PERMANENT if is_permanent else ErrorCategory.TRANSIENT,
                stage="vlm",
            ) from exc
        return _parse_gemini_response(response, elapsed=time.perf_counter() - started)


# ======== 노트 ========
# 1 추론 백엔드 추상 포트
#   설명: vLLM·Gemini·Mock 클라이언트가 모두 이 프로토콜을 만족해 백엔드와 테스트에서 무중단 교체가 가능하다.
#   관련: THIRD_PARTY_NOTICES.md, PEP 544
# 2 지연 로드 어댑터
#   설명: 폐쇄망·vLLM 전용 배포에서 google-genai 미설치 상태에서도 패키지 import가 실패하지 않도록 지연 로딩을 유지한다.
