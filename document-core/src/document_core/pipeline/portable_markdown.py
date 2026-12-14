# ---
# title: portable_markdown
# description: 포터블 마크다운(Portable Markdown, .pmd.md) 직렬화기 및 이식성·무결성 자동 검증기
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 일반 마크다운 문자열만 내보내면 호스트 절대 경로 유출, CRLF/NFD 불일치, 출처 메타데이터 누락,
#   미닫힘 펜스·수식으로 인해 GitHub·Obsidian·검색 증강 생성 파이프라인 간 이식성이 깨진다.
#   참고: CommonMark 0.31.2 · GitHub Flavored Markdown · RFC 3629(UTF-8) · YAML 1.2 · CWE-200(호스트 경로 노출 차단).
# [동작] 입력: CanonicalDocument → 처리: 표준 YAML 프론트매터 생성 + NFC/LF 정규화 + 페이지 앵커 조립 →
#   출력: .pmd.md 문자열 및 PortableMarkdownReport(6대 이식성 불변식 판정).
# [확인] document-core/tests/test_portable_markdown.py 및 tests/contract/test_openapi_and_pmd_contract.py에서 검증한다.
# [한계] 이미지 바이너리 인라인 임베딩은 추후 이미지 도메인(worker-image) 연동 시 선택 옵션으로 확장한다.
"""포터블 마크다운(Portable Markdown, .pmd.md) 직렬화기 및 6대 이식성 불변식 검증기."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

import yaml

from document_core.shared.text_normalization import normalize_line_endings, normalize_nfc
from media_contracts.document.v1.schemas import CanonicalDocument

__all__ = [
    "PMD_SCHEMA_VERSION",
    "PortableMarkdownReport",
    "render_portable_markdown",
    "validate_portable_markdown",
]

PMD_SCHEMA_VERSION: Final[str] = "pmd.v1"

_REQUIRED_FRONTMATTER_KEYS: Final[tuple[str, ...]] = (
    "pmd_version",
    "job_id",
    "source_filename",
    "source_sha256",
    "engine_version",
    "page_count",
    "pages_passed",
    "generated_at_utc",
)
_HOST_ABSOLUTE_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:file:///(?:Users|home|var|tmp|opt|etc)/|/(?:Users|home)/[^\s)\"'>]+|[A-Za-z]:\\[^\s)\"'>]+)"
)
_FENCE_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*```", re.MULTILINE)
_PAGE_ANCHOR_RE: Final[re.Pattern[str]] = re.compile(r"^<!--\s*page:(\d+)\s*-->$", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class PortableMarkdownReport:
    """포터블 마크다운 6대 이식성 불변식 검증 결과."""

    valid: bool
    violations: tuple[str, ...]
    page_anchors: tuple[int, ...]
    frontmatter_keys: tuple[str, ...]


def _escape_yaml_scalar(value: str) -> str:
    normalized = normalize_nfc(normalize_line_endings(value))
    safe = normalized.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()
    return f'"{safe}"'


def _balance_markdown_fences(body: str) -> str:
    """원문 PDF에 홀수 개 코드 펜스(```)가 들어있어도 PMD 불변식을 깨지 않도록 닫힘 펜스를 보정한다."""
    if (len(_FENCE_LINE_RE.findall(body)) % 2) != 0:
        return f"{body}\n```"
    return body


def render_portable_markdown(document: CanonicalDocument) -> str:  # ---- 1
    """CanonicalDocument를 YAML 프론트매터 포함 포터블 마크다운(.pmd.md)으로 직렬화한다."""
    pages_passed = sum(1 for page in document.pages if page.quality.passed)
    frontmatter_lines = [
        "---",
        f"pmd_version: {_escape_yaml_scalar(PMD_SCHEMA_VERSION)}",
        f"job_id: {_escape_yaml_scalar(document.job_id)}",
        f"source_filename: {_escape_yaml_scalar(document.source_filename)}",
        f"source_sha256: {_escape_yaml_scalar(document.source_sha256)}",
        f"engine_version: {_escape_yaml_scalar(document.engine_version)}",
        f"extractor: {_escape_yaml_scalar(document.extractor.value)}",
        f"vlm_backend: {_escape_yaml_scalar(document.vlm_backend.value)}",
        f"page_count: {document.page_count}",
        f"pages_passed: {pages_passed}",
        f"generated_at_utc: {_escape_yaml_scalar(document.generated_at_utc.isoformat())}",
        "---",
    ]
    body = normalize_nfc(normalize_line_endings(document.markdown)).strip()
    # 호스트 절대 경로가 우발적으로 본문에 남지 않도록 차단 정화한다.
    body = _HOST_ABSOLUTE_PATH_RE.sub("<redacted-host-path>", body)
    body = _balance_markdown_fences(body)
    return "\n".join(frontmatter_lines) + "\n\n" + body + "\n"


def _parse_frontmatter(text: str) -> tuple[dict[str, object] | None, str, str | None]:
    if not text.startswith("---\n"):
        return None, text, "YAML 프론트매터 시작('---')이 누락되었습니다."
    end_idx = text.find("\n---\n", 4)
    if end_idx == -1:
        return None, text, "YAML 프론트매터 종료('---')가 닫히지 않았습니다."
    raw_yaml = text[4:end_idx]
    body = text[end_idx + 5 :]
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        return None, body, f"YAML 프론트매터 파싱 실패: {exc}"
    if not isinstance(parsed, dict):
        return None, body, "YAML 프론트매터는 키-값 매핑이어야 합니다."
    return parsed, body, None


def _validate_frontmatter_section(content: str) -> tuple[str, tuple[str, ...], list[str]]:
    frontmatter, body, fm_error = _parse_frontmatter(content)
    if fm_error is not None or frontmatter is None:
        return body, (), [fm_error or "YAML 프론트매터가 비어 있습니다."]
    fm_keys = tuple(sorted(str(k) for k in frontmatter))
    missing = [
        f"필수 프론트매터 키 누락: {key}"
        for key in _REQUIRED_FRONTMATTER_KEYS
        if key not in frontmatter or frontmatter[key] in (None, "")
    ]
    return body, fm_keys, missing


def _validate_page_anchors(body: str) -> tuple[tuple[int, ...], list[str]]:
    anchors = tuple(int(match.group(1)) for match in _PAGE_ANCHOR_RE.finditer(body))
    if not anchors:
        return anchors, ["페이지 앵커(<!-- page:N -->)가 1개도 없습니다."]
    if list(anchors) != sorted(anchors) or len(anchors) != len(set(anchors)):
        return anchors, [f"페이지 앵커가 엄격히 단조 증가하지 않습니다: {anchors}"]
    return anchors, []


def validate_portable_markdown(content: str) -> PortableMarkdownReport:  # ---- 2
    """포터블 마크다운 문자열의 6대 이식성 불변식을 검사해 보고서를 반환한다."""
    violations: list[str] = []
    if "\r" in content:
        violations.append("CR/CRLF 개행이 포함되어 있습니다(LF 전용 규약 위반).")
    if content != normalize_nfc(content):
        violations.append("NFD 자모 분리 유니코드가 포함되어 있습니다(NFC 전용 규약 위반).")

    body, fm_keys, fm_violations = _validate_frontmatter_section(content)
    violations.extend(fm_violations)

    if _HOST_ABSOLUTE_PATH_RE.search(body):
        violations.append("본문에 호스트 절대 경로가 노출되어 있습니다(CWE-200 위반).")
    if (len(_FENCE_LINE_RE.findall(body)) % 2) != 0:
        violations.append("닫히지 않은 코드 펜스(```)가 존재합니다.")

    anchors, anchor_violations = _validate_page_anchors(body)
    violations.extend(anchor_violations)

    return PortableMarkdownReport(
        valid=not violations,
        violations=tuple(violations),
        page_anchors=anchors,
        frontmatter_keys=fm_keys,
    )


# ======== 노트 ========
# 1 포터블 마크다운 직렬화
#   설명: 출처 SHA-256·엔진 버전·품질 통과 페이지 수를 YAML 프론트매터에 고정하고 호스트 경로 노출을 차단해 어느 환경에서도 동일한 문서를 보장한다.
#   관련: docs/architecture/PORTABLE_MARKDOWN_SPEC.md, CWE-200
# 2 6대 이식성 불변식 검증
#   설명: LF 개행 · NFC 유니코드 · 필수 프론트매터 · 호스트 경로 부재 · 펜스 균형 · 단조 증가 페이지 앵커를 자동 검증한다.
