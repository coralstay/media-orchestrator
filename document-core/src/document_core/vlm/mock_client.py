# ---
# title: mock_vlm_client
# description: 오프라인 단위·통합·부하 테스트용 결정론적 비전 언어 모델 테스트 대역(지연·장애 주입 지원)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] GPU 서버가 없는 로컬·CI 환경에서도 2단 비전 언어 모델 파이프라인, 재시도 정책,
#   1회 역추적, 실패 재현 번들을 100% 결정론적으로 검증해야 한다.
# [동작] 프롬프트 유형(Stage 1-B 평문 vs Stage 2 마크다운)을 인식해 힌트 원문을 보존한 응답을 반환하거나,
#   지정된 횟수만큼 일시 오류(TransientDocumentError)·영구 오류·지연을 주입한다.
# [확인] document-core/tests/test_document_core_pipeline.py에서 정상·재시도·실패 주입 경로를 검증한다.
# [한계] 실제 시각 레이아웃 인식은 수행하지 않으며 프롬프트 내 텍스트 힌트를 기준으로 결정론적 출력을 생성한다.
"""오프라인 검증·장애 주입용 결정론적 VlmClient 구현체."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from document_core.shared.errors import InferenceBoundaryError, PermanentDocumentError
from document_core.vlm.ports import VlmCallResult
from media_contracts.document.v1.schemas import ErrorCategory

__all__ = ["MockVlmClient"]

_STAGE2_BODY_RE = re.compile(r"\[전처리 정본 \(\.vlm\.txt\)\]\s*\n(.*)", re.DOTALL)
_HINT_BODY_RE = re.compile(r"\[참고[^\]]*\]\s*\n(.*)", re.DOTALL)


@dataclass(slots=True)
class MockVlmClient:
    """결정론적 응답 및 일시/영구 장애 주입을 지원하는 테스트용 VlmClient."""

    simulated_latency_seconds: float = 0.0
    fail_transient_times: int = 0
    always_fail_permanent: bool = False
    inject_repetition_loop: bool = False
    call_count: int = field(default=0, init=False)

    def _synthesize_text(self, prompt: str) -> str:
        if self.inject_repetition_loop:
            return "\n".join(["반복되는 비전 언어 모델 환각 문장 테스트 출력"] * 5)
        stage2_match = _STAGE2_BODY_RE.search(prompt)
        if stage2_match:
            raw_body = stage2_match.group(1)
            return re.split(r"\n\[(?:선택적 페이지 이미지|이전 마크다운 초안)", raw_body, maxsplit=1)[0].strip()
        hint_match = _HINT_BODY_RE.search(prompt)
        if hint_match:
            return hint_match.group(1).strip()
        return "문서 본문 추출 결과입니다."

    def call_prompt(
        self,
        prompt: str,
        *,
        image: Path | None = None,
        thinking_budget: int = 0,
    ) -> VlmCallResult:
        """설정된 장애 주입 조건을 확인한 뒤 결정론적 VlmCallResult를 반환한다."""
        _ = (image, thinking_budget)
        self.call_count += 1
        if self.simulated_latency_seconds > 0:
            time.sleep(self.simulated_latency_seconds)
        if self.always_fail_permanent:
            raise PermanentDocumentError(
                "모의 추론 클라이언트 영구 오류 주입",
                error_code="VLM_MOCK_PERMANENT",
                stage="vlm",
            )
        if self.call_count <= self.fail_transient_times:
            raise InferenceBoundaryError(
                f"모의 추론 서버 일시 과부하 주입 (attempt={self.call_count})",
                error_code="VLM_MOCK_503",
                category=ErrorCategory.TRANSIENT,
                stage="vlm",
                retry_after_seconds=0.1,
            )
        text = self._synthesize_text(prompt)
        tokens = max(1, len(text) // 4)
        return VlmCallResult(
            text=text,
            tokens=tokens,
            prompt_tokens=max(1, len(prompt) // 4),
            candidate_tokens=tokens,
            seconds=self.simulated_latency_seconds,
        )
