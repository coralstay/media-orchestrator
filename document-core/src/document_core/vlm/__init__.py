# ---
# title: document_core_vlm
# description: 2단 비전 언어 모델 추론 포트·vLLM/Gemini/Mock 어댑터·프롬프트·파이프라인 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 비전 언어 모델 추론 구현(vLLM · Gemini · Mock)을 VlmClient 프로토콜 뒤로 숨겨
#   코어 파이프라인이 추론 서버 프로토콜이나 SDK 변경에 영향받지 않도록 한다.
# [동작] VlmClient, VlmCallResult, VllmOpenAiClient, GeminiVlmClient, MockVlmClient, run_two_stage_page를 제공한다.
# [확인] document-core/tests 단위·모의 HTTP 계약 테스트로 검증한다.
# [한계] 실제 GPU vLLM 모델 가중치 로딩은 별도 서빙 컨테이너(deploy/gpu/)가 담당한다.
"""2단 비전 언어 모델 포트, 추론 클라이언트 어댑터 및 파이프라인 패키지."""
from document_core.vlm.mock_client import MockVlmClient
from document_core.vlm.ports import GeminiVlmClient, VlmCallResult, VlmClient
from document_core.vlm.vllm_client import VllmCircuitBreaker, VllmOpenAiClient

__all__ = [
    "GeminiVlmClient",
    "MockVlmClient",
    "VllmCircuitBreaker",
    "VllmOpenAiClient",
    "VlmCallResult",
    "VlmClient",
]
