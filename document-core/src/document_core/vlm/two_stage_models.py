# ---
# title: two_stage_models
# description: 2단 분리 VLM 전사 파이프라인(Stage 1-B -> Stage 2 -> 1회 역추적)용 불변 옵션·결과·텔레메트리 데이터 모델
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 700줄이 넘는 파이프라인 실행 파일에서 데이터 구조와 텔레메트리 누적기를 분리하면
#   사람이 핵심 알고리즘 흐름과 입출력 계약을 각각 한눈에 읽고 타이핑하기 쉬워진다.
# [동작] ParagraphSpanMeta, TwoStagePageOptions, TwoStagePageResult, PageRunState, RunTelemetry를 정의한다.
# [확인] document-core/tests/test_document_core_pipeline.py 및 test_vlm_prompts_and_io.py로 검증한다.
# [한계] 순수 데이터 모델 모듈이며 네트워크·파일 입출력은 수행하지 않는다.
"""2단 분리 비전 언어 모델 파이프라인 데이터 모델 및 텔레메트리 누적기."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from document_core.quality.lexical_diff import LexicalDiffReport
from document_core.quality.verify_rules import AutoPageVerdict
from document_core.vlm.ports import VlmCallResult

__all__ = [
    "ConsultReason",
    "EscalationRecord",
    "PageRunState",
    "ParagraphContext",
    "ParagraphSpanMeta",
    "RunTelemetry",
    "TwoStagePageOptions",
    "TwoStagePageResult",
    "VisualConsultTrigger",
]


@dataclass(frozen=True, slots=True)
class ParagraphSpanMeta:  # ---- 1
    """문단 위치 및 단계 패스 식별 메타데이터."""

    stage_pass: str
    document_name: str
    page: int
    start_line: int
    end_line: int
    paragraph_index: int


@dataclass(frozen=True, slots=True)
class ParagraphContext:
    """문단이 속한 절 경로 및 앞뒤 프리뷰 문맥."""

    section_path: str
    paragraph_id: str
    preceding_preview: str
    target_preview: str


@dataclass(frozen=True, slots=True)
class ConsultReason:
    """시각 보조 참조가 유발된 코드·사유·해결 요약."""

    trigger_code: str
    ambiguity_detail: str
    resolution_summary: str


@dataclass(slots=True)
class VisualConsultTrigger:
    """Stage 2에서 페이지 이미지를 보조 참조하게 만든 문단 트리거 감사 기록."""

    timestamp: str
    stage_pass: str
    where: dict[str, Any]
    context: dict[str, str]
    why: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class EscalationRecord:
    """Stage 2 실패가 원문 오독으로 판명되어 Stage 1-B로 역추적한 기록."""

    timestamp: str
    where: dict[str, Any]
    context: dict[str, str]
    why: dict[str, str]
    resolved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class TwoStagePageOptions:
    """`run_two_stage_page` 실행 옵션 묶음."""

    document_name: str = "document"
    page: int = 1
    style: str = "strict"
    target_lang: str = "python"
    gold_text: str = ""
    gold_codes: tuple[str, ...] = ()
    allow_self_correct: bool = True
    allow_escalation: bool = True
    stage1_thinking_budget: int = 0
    stage2_thinking_budget: int = 0


@dataclass(slots=True)
class TwoStagePageResult:
    """단일 페이지 2단 비전 언어 모델 실행·검증·텔레메트리 결과."""

    vlm_txt: str
    markdown: str
    stage1_verdict: AutoPageVerdict
    stage2_verdict: AutoPageVerdict
    lexical_diff: LexicalDiffReport
    page_passed: bool
    stage1_self_corrected: bool = False
    stage2_self_corrected: bool = False
    escalated_to_stage1: bool = False
    visual_consulted: bool = False
    visual_consult_log: list[VisualConsultTrigger] = field(default_factory=list)
    escalation_log: list[EscalationRecord] = field(default_factory=list)
    api_calls: int = 0
    stage1_calls: int = 0
    stage2_calls: int = 0
    vision_calls: int = 0
    text_only_calls: int = 0
    total_tokens: int = 0
    stage1_tokens: int = 0
    stage2_tokens: int = 0
    total_thought_tokens: int = 0
    total_seconds: float = 0.0
    call_breakdown: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class PageRunState:  # ---- 2
    """단일 페이지 2단 실행 중 전이되는 형식화 상태 객체."""

    vlm_txt: str
    stage1_verdict: AutoPageVerdict
    markdown: str
    stage2_verdict: AutoPageVerdict
    lex_diff: LexicalDiffReport
    stage2_corrected: bool = False
    escalated: bool = False


@dataclass(slots=True)
class RunTelemetry:
    """단일 페이지 2단 실행 중 호출 횟수·토큰·지연·감사 로그 누적기."""

    visual_consult_log: list[VisualConsultTrigger] = field(default_factory=list)
    escalation_log: list[EscalationRecord] = field(default_factory=list)
    stage1_calls: int = 0
    stage2_calls: int = 0
    vision_calls: int = 0
    text_only_calls: int = 0
    stage1_tokens: int = 0
    stage2_tokens: int = 0
    total_thought_tokens: int = 0
    total_seconds: float = 0.0
    call_breakdown: list[dict[str, Any]] = field(default_factory=list)

    def record(self, stage: str, call_result: VlmCallResult, *, used_image: bool, note: str = "") -> None:
        if stage.startswith("stage1"):
            self.stage1_calls += 1
            self.stage1_tokens += call_result.tokens
        else:
            self.stage2_calls += 1
            self.stage2_tokens += call_result.tokens
        if used_image:
            self.vision_calls += 1
        else:
            self.text_only_calls += 1
        self.total_thought_tokens += call_result.thought_tokens
        self.total_seconds += call_result.seconds
        self.call_breakdown.append(
            {
                "stage": stage,
                "used_image": used_image,
                "tokens": call_result.tokens,
                "prompt_tokens": call_result.prompt_tokens,
                "candidate_tokens": call_result.candidate_tokens,
                "thought_tokens": call_result.thought_tokens,
                "seconds": round(call_result.seconds, 3),
                "avg_logprobs": call_result.avg_logprobs,
                "perplexity": call_result.perplexity,
                "confidence": call_result.confidence,
                "note": note,
            }
        )


# ======== 노트 ========
# 1 문단 위치 메타데이터
#   설명: 시각 보조 참조 트리거와 역추적 로그가 어느 페이지·줄 구간에서 발생했는지 정확히 기록한다.
#   관련: THIRD_PARTY_NOTICES.md
# 2 형식화 실행 상태 객체
#   설명: 비형식 딕셔너리 대신 슬롯 데이터클래스로 Stage 1-B -> Stage 2 -> 역추적 상태 전이를 추적한다.
