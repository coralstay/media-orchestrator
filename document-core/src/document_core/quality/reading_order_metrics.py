# ---
# title: reading_order_metrics
# description: 텍스트 정규화·편집 거리·앵커 표집·반복 환각 검출·수치 보존(RNSS) 및 읽기 순서 6대 지표 계산기
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 문서 엔진 출력에서 반복 환각·읽기 순서 붕괴·수치 누락을 자동 계측하기 위해
#   coralstay/doctree@dd5ffdc(src/doctree/pipeline/reading_order_metrics.py)의 순수 지표 함수를 적응 도입한다.
#   공개 저장소 이식 시 macOS 전용 vision_ocr 결합과 개인 전자책 워터마크 정규식은 제거하고 주입형 필터로 일반화했다.
# [동작] 입력: 텍스트·앵커 수열·수치 목록 → 처리: NFC 공백 제거 정규화, 편집 거리/유사도, 층화 앵커 표집,
#   반복 루프 검출, 수치 집합 유사도, 읽기 순서 6대 지표 계산 → 출력: 지표 사전·불리언·목록.
# [확인] document-core/tests 단위 테스트로 검증한다.
# [한계] 읽기 순서 단조성 판정은 단일 페이지 내 1차원 앵커 위치 순서를 기준으로 계산한다.
"""텍스트 정규화, 편집 거리, 층화 앵커 표집, 반복 루프 검출, 수치 보존 및 읽기 순서 지표."""
from __future__ import annotations

import bisect
import re
from collections.abc import Callable, Sequence
from difflib import SequenceMatcher
from typing import Final

from document_core.shared.text_normalization import is_running_header_or_footer, normalize_nfc

__all__ = [
    "compute_reading_order_metrics",
    "deplot_rnss",
    "edit_distance",
    "extract_anchors",
    "has_repetition_loop",
    "norm_compact",
    "normalize_compact",
    "select_stratified_anchors",
    "similarity",
]

_ANCHOR_RE: Final[re.Pattern[str]] = re.compile(
    r"\d+\.\d+|\d{2,}|[A-Za-z_][A-Za-z0-9_]{3,}|"
    r"\b(?:def|for|return|import|class|select|from|where|int|void|std|np|pd|df|plt)\b|"
    r"[가-힣]{3,}"
)


def normalize_compact(text: str) -> str:
    """공백을 제거하고 소문자 NFC로 정규화한 비교용 문자열을 반환한다."""
    return re.sub(r"\s+", "", normalize_nfc(text)).lower()


norm_compact = normalize_compact


def edit_distance(left: str, right: str) -> int:
    """두 문자열 사이의 레벤슈타인 편집 거리를 계산한다."""
    if len(left) < len(right):
        left, right = right, left
    prev = list(range(len(right) + 1))
    for i, ch_a in enumerate(left, 1):
        curr = [i]
        for j, ch_b in enumerate(right, 1):
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + (ch_a != ch_b)))
        prev = curr
    return prev[-1]


def similarity(left: str, right: str) -> float:
    """`0.0~1.0` 범위의 문자열 유사도를 반환한다."""
    if not left and not right:
        return 1.0
    return SequenceMatcher(None, left, right).ratio()


def extract_anchors(  # ---- 1
    text: str,
    *,
    noise_pattern: re.Pattern[str] | None = None,
    header_footer_filter: Callable[[str, int, int], bool] = is_running_header_or_footer,
) -> list[str]:
    """상하단 러닝 헤더/푸터와 선택적 노이즈 패턴을 제외한 고신뢰 어휘·숫자 앵커를 순서대로 추출한다."""
    raw_lines = text.splitlines()
    total_lines = len(raw_lines)
    body = "\n".join(
        line for idx, line in enumerate(raw_lines) if not header_footer_filter(line, idx, total_lines)
    )
    if noise_pattern is not None:
        body = noise_pattern.sub(" ", body)
    anchors: list[str] = []
    seen: set[str] = set()
    for match in _ANCHOR_RE.finditer(body):
        token = match.group(0)
        low = token.lower()
        if low not in seen:
            seen.add(low)
            anchors.append(token)
    return anchors


def select_stratified_anchors(anchors: Sequence[str], max_count: int = 45) -> list[str]:
    """문서 상·중·하 구간에서 균등 간격으로 최대 `max_count`개의 앵커를 표집한다."""
    total = len(anchors)
    if total <= max_count:
        return list(anchors)
    stride = total / max_count
    return [anchors[min(total - 1, int(i * stride))] for i in range(max_count)]


def has_repetition_loop(text: str) -> bool:
    """동일 줄 또는 구절이 4회 이상 연속 반복되는 환각 루프를 검출한다."""
    streak = 0
    prev = ""
    non_sep: list[str] = []
    separators = frozenset("-|:=#*_.·•…")
    for line in text.splitlines():
        compact = normalize_compact(re.sub(r"[.·•…]{4,}", " ", line))
        if not compact or set(compact) <= separators:
            continue
        non_sep.append(compact)
        if len(compact) < 12:
            continue
        streak = streak + 1 if compact == prev else 1
        prev = compact
        if streak >= 4:
            return True
    body = "".join(non_sep)
    return bool(re.search(r"(.{24,80}?)\1{3,}", body))


def _closest_number_index(ref: float, cands: Sequence[float], used: set[int]) -> tuple[int, float]:
    best_index = -1
    best_err = float("inf")
    for cand_index, candidate_value in enumerate(cands):
        if cand_index in used:
            continue
        err = abs(candidate_value - ref)
        if err < best_err:
            best_index, best_err = cand_index, err
    return best_index, best_err


def deplot_rnss(cand_numbers: Sequence[float], ref_numbers: Sequence[float]) -> dict[str, float]:
    """수치 집합 유사도(RNSS) 및 5% 오차 허용 적중률(RA@5%)을 계산한다."""
    if not ref_numbers and not cand_numbers:
        return {"rnss": 1.0, "ra_5pct": 1.0}
    if not ref_numbers or not cand_numbers:
        return {"rnss": 0.0, "ra_5pct": 0.0}
    used: set[int] = set()
    sim_sum = 0.0
    hits_5pct = 0
    for ref in ref_numbers:
        best_index, best_err = _closest_number_index(ref, cand_numbers, used)
        if best_index >= 0:
            used.add(best_index)
            rel_err = best_err / max(abs(ref), 1e-6)
            sim_sum += max(0.0, 1.0 - min(1.0, rel_err))
            hits_5pct += int(rel_err <= 0.05)
    denom = max(len(cand_numbers), len(ref_numbers))
    return {"rnss": round(sim_sum / denom, 4), "ra_5pct": round(hits_5pct / len(ref_numbers), 4)}


def _count_order_pairs(positions: Sequence[int]) -> tuple[int, int, int]:
    concordant = discordant = tied = 0
    for i in range(len(positions)):
        for j in range(i + 1, len(positions)):
            diff = positions[j] - positions[i]
            if abs(diff) <= 15:
                tied += 1
                concordant += 1
            elif diff > 15:
                concordant += 1
            else:
                discordant += 1
    return concordant, discordant, tied


def compute_reading_order_metrics(found_positions: Sequence[int]) -> dict[str, float]:  # ---- 2
    """앵커 위치 수열로부터 NID, Kendall tau_b, LIS, Footrule, ARD, Block Coherence 지표를 계산한다."""
    count = len(found_positions)
    if count < 2:
        return {
            "nid": 1.0,
            "kendall_tau_b": 1.0,
            "lis_score": 1.0,
            "footrule_sim": 1.0,
            "ard_sim": 1.0,
            "block_coherence": 1.0,
        }
    concordant_pairs, discordant_pairs, tied = _count_order_pairs(found_positions)
    total = count * (count - 1) // 2
    nid = concordant_pairs / total
    tau_b = max(0.0, min(1.0, ((((concordant_pairs - tied) - discordant_pairs) / max(1, total - tied)) + 1.0) / 2.0))

    tails: list[int] = []
    for position in found_positions:
        insert_index = bisect.bisect_right(tails, position + 15)
        if insert_index == len(tails):
            tails.append(position)
        else:
            tails[insert_index] = position

    ranks = [0] * count
    for rank_index, (_, original_index) in enumerate(
        sorted((position, index) for index, position in enumerate(found_positions))
    ):
        ranks[original_index] = rank_index
    footrule = max(0.0, 1.0 - sum(abs(i - ranks[i]) for i in range(count)) / max(1, (count * count) // 2))
    ard = max(0.0, 1.0 - 2.0 * (sum(abs(i - ranks[i]) / count for i in range(count)) / count))
    coherence = sum(1 for i in range(count - 1) if ranks[i + 1] >= ranks[i] - 1) / (count - 1)
    return {
        "nid": round(nid, 4),
        "kendall_tau_b": round(tau_b, 4),
        "lis_score": round(len(tails) / count, 4),
        "footrule_sim": round(footrule, 4),
        "ard_sim": round(ard, 4),
        "block_coherence": round(coherence, 4),
    }


# ======== 노트 ========
# 1 고신뢰 앵커 추출
#   설명: 러닝 헤더/푸터와 선택적 노이즈 패턴을 제거한 뒤 숫자·식별자·한글 용어를 최초 등장 순으로 중복 없이 수집한다.
#   관련: THIRD_PARTY_NOTICES.md
# 2 읽기 순서 6대 지표
#   설명: ±15자 근접 허용 오차를 두고 쌍별 단조성, 최장 증가 부분수열, 순위 거리 지표를 산출한다.
