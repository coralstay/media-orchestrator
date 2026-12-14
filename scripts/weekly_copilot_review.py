#!/usr/bin/env python3
# ---
# title: weekly_copilot_review
# description: 매주 월요일 Git 변경분을 증분 추출해 GitHub Copilot CLI 읽기 전용 코드 리뷰를 docs/reviews/ 마크다운 파일로 기록·검증하는 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] GitHub 웹 화면이나 대화창에 흩어지는 코드 리뷰를 매주 월요일 저장소 내 버전 관리 파일(docs/reviews/)로 일관되게 축적하고, 직전 리뷰 이후 변경분만 증분 점검해 중복 리뷰·요청 한도 낭비·기존 리뷰 덮어쓰기·입력 옵션 주입을 막는다.
# [동작] 직전 주간 리뷰 메타데이터 또는 최근 7일 커밋에서 기준 커밋을 찾고, 제외 경로를 뺀 변경분을 상한 크기 이내로 추려 @github/copilot 명령줄 도구를 읽기 전용으로 호출한 뒤 docs/reviews/weekly/YYYY-MM-DD[-N].md와 LATEST.md를 기록하며 --check 모드로 문서 헤더·메타데이터 무결성을 검증한다.
# [확인] tests/unit/test_weekly_copilot_review.py, tests/architecture/test_ci_cd_pipeline_contract.py, ruff check, actionlint, source-header lint로 검증한다.
# [한계] 변경분이 상한(기본 65,000바이트, 전체 프롬프트 110,000바이트)을 넘으면 초과 패치가 절단되며(문서 메타데이터에 명시), 대규모 언어 모델 응답 특성상 오탐 가능성은 풀 리퀘스트 검토자가 최종 판정한다.
"""매주 월요일 증분 GitHub Copilot 코드 리뷰 생성·검증 스크립트."""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
DEFAULT_LICENSE = "AGPL-3.0-only"
DEFAULT_MAX_DIFF_BYTES = 65_000
DEFAULT_MAX_STAT_BYTES = 10_000
DEFAULT_MAX_PROMPT_FILES = 100
MAX_ARG_SAFE_PROMPT_BYTES = 110_000
DEFAULT_LOOKBACK_DAYS = 7
DEFAULT_TIMEOUT_SECONDS = 600

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
WEEKLY_FILENAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-(\d+))?\.md$")
FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
META_COMMENT_RE = re.compile(r"<!--\s*copilot-review-meta:\s*(\{.*?\})\s*-->")

REQUIRED_FRONTMATTER_KEYS: frozenset[str] = frozenset(
    {"title", "description", "authors", "license", "status", "created_date", "updated_date"}
)
REQUIRED_META_KEYS: frozenset[str] = frozenset(
    {
        "repo_name",
        "review_date",
        "reviewed_at_utc",
        "review_mode",
        "base_commit",
        "head_commit",
        "commit_count",
        "changed_files_count",
        "original_diff_bytes",
        "diff_truncated",
        "omitted_bytes",
    }
)

DEFAULT_EXCLUDE_PATHSPECS: tuple[str, ...] = (
    ":(exclude)docs/reviews/**",
    ":(exclude)docs/reports/**",
    ":(exclude)docs/ops-reports/**",
    ":(exclude)references/**",
    ":(exclude,glob)**/*.bak",
    ":(exclude,glob)**/*.bak/**",
    ":(exclude)uv.lock",
    ":(exclude,glob)**/package-lock.json",
    ":(exclude,glob)**/pnpm-lock.yaml",
    ":(exclude,glob)**/yarn.lock",
    ":(exclude,glob)**/*_pb2.py",
    ":(exclude,glob)**/*_pb2_grpc.py",
    ":(exclude,glob)**/*.min.js",
    ":(exclude,glob)**/*.min.css",
)


@dataclasses.dataclass(frozen=True)
class DiffPacket:
    """증분 리뷰에 전달할 Git 변경분 요약 및 패치 패킷."""

    base_commit: str
    head_commit: str
    review_mode: str
    commit_log: str
    commit_count: int
    changed_files: tuple[str, ...]
    diff_stat: str
    patch_text: str
    original_diff_bytes: int
    diff_truncated: bool
    omitted_bytes: int


@dataclasses.dataclass(frozen=True)
class ReviewMetadata:
    """주간 리뷰 마크다운 문서에 기록되는 기계 판독 메타데이터."""

    repo_name: str
    review_date: str
    reviewed_at_utc: str
    review_mode: str
    base_commit: str
    head_commit: str
    commit_count: int
    changed_files_count: int
    original_diff_bytes: int
    diff_truncated: bool
    omitted_bytes: int
    model: str


@dataclasses.dataclass(frozen=True)
class RunConfig:
    """명령줄 인자를 검증해 정규화한 실행 설정."""

    repo_root: Path
    reviews_dir: Path
    instructions_path: Path
    mode: str
    base_ref: str
    lookback_days: int
    max_diff_bytes: int
    timeout_seconds: int
    copilot_bin: str
    model: str
    license_id: str
    review_date: str
    step_summary: Path | None
    github_output: Path | None
    dry_run: bool
    check_only: bool


# ---------------------------------------------------------------------------
# 입력 검증 및 안전한 경로·파일명 규칙
# ---------------------------------------------------------------------------


def validate_review_date(raw_date: str) -> str:
    """YYYY-MM-DD 형식의 유효한 달력 날짜인지 검증한다(경로 순회 차단)."""
    cleaned = raw_date.strip()
    if not DATE_RE.match(cleaned):
        raise ValueError(f"날짜 형식은 YYYY-MM-DD여야 합니다: {raw_date!r}")
    date.fromisoformat(cleaned)
    return cleaned


def validate_non_option_value(field_name: str, value: str) -> str:
    """외부 명령에 전달되는 값이 '-'로 시작하는 옵션 주입인지 차단한다."""
    cleaned = value.strip()
    if cleaned.startswith("-"):
        raise ValueError(f"{field_name} 값은 '-'로 시작할 수 없습니다: {value!r}")
    return cleaned


def _validate_positive_int(field_name: str, value: int) -> int:
    if value <= 0:
        raise ValueError(f"{field_name} 값은 1 이상이어야 합니다: {value}")
    return value


def review_file_sort_key(path: Path) -> tuple[str, int, str]:
    """YYYY-MM-DD.md와 YYYY-MM-DD-N.md를 날짜·순번 오름차순으로 정렬하기 위한 키를 반환한다."""
    match = WEEKLY_FILENAME_RE.match(path.name)
    if match is None:
        return ("", 0, path.name)
    date_part = match.group(1)
    seq_part = int(match.group(2)) if match.group(2) else 1
    return (date_part, seq_part, path.name)


def list_weekly_review_files(weekly_dir: Path) -> list[Path]:
    """docs/reviews/weekly/ 아래 유효한 주간 리뷰 파일을 최신순으로 반환한다."""
    if not weekly_dir.is_dir():
        return []
    files = [path for path in weekly_dir.glob("*.md") if WEEKLY_FILENAME_RE.match(path.name)]
    return sorted(files, key=review_file_sort_key, reverse=True)


def allocate_weekly_review_path(weekly_dir: Path, review_date: str) -> Path:
    """같은 날짜의 기존 리뷰 파일을 덮어쓰지 않도록 신규 파일 경로를 할당한다."""
    first = weekly_dir / f"{review_date}.md"
    if not first.exists():
        return first
    seq = 2
    while True:
        candidate = weekly_dir / f"{review_date}-{seq}.md"
        if not candidate.exists():
            return candidate
        seq += 1


# ---------------------------------------------------------------------------
# Git 및 외부 명령 실행
# ---------------------------------------------------------------------------


def _resolve_executable(name_or_path: str) -> str:
    candidate = Path(name_or_path)
    if candidate.is_file():
        return str(candidate.resolve())
    found = shutil.which(name_or_path)
    if found is None:
        raise FileNotFoundError(f"실행 파일을 찾을 수 없습니다: {name_or_path}")
    return found


def _run_git(repo_root: Path, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    git_bin = _resolve_executable("git")
    return subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def _commit_exists(repo_root: Path, sha: str) -> bool:
    if not sha or sha == EMPTY_TREE_SHA:
        return sha == EMPTY_TREE_SHA
    proc = _run_git(repo_root, ["cat-file", "-e", f"{sha}^{{commit}}"], check=False)
    return proc.returncode == 0


# ---------------------------------------------------------------------------
# 증분 기준 커밋 계산 및 변경 패킷 생성
# ---------------------------------------------------------------------------


def parse_review_metadata(markdown_text: str) -> dict[str, object] | None:
    """리뷰 마크다운 본문에서 기계 판독 메타데이터 JSON 주석을 추출한다."""
    match = META_COMMENT_RE.search(markdown_text)
    if match is None:
        return None
    try:
        parsed = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def find_last_reviewed_commit(repo_root: Path, weekly_dir: Path) -> str | None:
    """docs/reviews/weekly/*.md에서 최신순으로 가장 최근 유효한 head_commit을 찾는다."""
    for path in list_weekly_review_files(weekly_dir):
        meta = parse_review_metadata(path.read_text(encoding="utf-8"))
        if not meta:
            continue
        head_sha = meta.get("head_commit")
        if isinstance(head_sha, str) and _commit_exists(repo_root, head_sha):
            return head_sha
    return None


def _resolve_lookback_base(repo_root: Path, *, now_utc: datetime, lookback_days: int) -> str | None:
    since_iso = (now_utc - timedelta(days=lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    proc = _run_git(repo_root, ["rev-list", "--reverse", f"--since={since_iso}", "HEAD"])
    commits = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not commits:
        return None
    parent_proc = _run_git(repo_root, ["rev-parse", "--verify", f"{commits[0]}^"], check=False)
    if parent_proc.returncode == 0:
        return parent_proc.stdout.strip()
    return EMPTY_TREE_SHA


def resolve_base_commit(
    repo_root: Path,
    *,
    weekly_dir: Path,
    mode: str,
    base_ref: str,
    lookback_days: int,
    now_utc: datetime,
) -> tuple[str | None, str]:
    """리뷰 모드와 기존 기록에 따라 (base_commit, head_commit)을 결정한다."""
    head_commit = _run_git(repo_root, ["rev-parse", "--verify", "HEAD^{commit}"]).stdout.strip()
    if base_ref:
        resolved = _run_git(repo_root, ["rev-parse", "--verify", f"{base_ref}^{{commit}}"]).stdout.strip()
        return resolved, head_commit
    if mode == "full-snapshot":
        return EMPTY_TREE_SHA, head_commit
    last_commit = find_last_reviewed_commit(repo_root, weekly_dir)
    if last_commit is not None:
        return last_commit, head_commit
    return _resolve_lookback_base(repo_root, now_utc=now_utc, lookback_days=lookback_days), head_commit


def truncate_utf8_lines(text: str, max_bytes: int) -> tuple[str, int, bool, int]:
    """UTF-8 바이트 상한 이내로 줄 단위를 유지하며 텍스트를 절단한다."""
    raw = text.encode("utf-8")
    original_bytes = len(raw)
    if original_bytes <= max_bytes:
        return text, original_bytes, False, 0
    clipped = raw[:max_bytes].decode("utf-8", errors="ignore")
    last_newline = clipped.rfind("\n")
    if last_newline > 0:
        clipped = clipped[:last_newline]
    omitted_bytes = original_bytes - len(clipped.encode("utf-8"))
    notice = (
        f"\n\n[주의: 전체 변경분 {original_bytes}바이트 중 상한({max_bytes}바이트)을 초과한 "
        f"{omitted_bytes}바이트가 생략되었습니다. 생략 구간은 --stat 및 파일 목록을 함께 확인하십시오.]\n"
    )
    return clipped + notice, original_bytes, True, omitted_bytes


def build_diff_packet(
    repo_root: Path,
    *,
    base_commit: str,
    head_commit: str,
    review_mode: str,
    max_diff_bytes: int,
    exclude_pathspecs: tuple[str, ...] = DEFAULT_EXCLUDE_PATHSPECS,
) -> DiffPacket | None:
    """제외 경로를 제외한 변경분 패킷을 만든다. 변경 파일이 없으면 None을 반환한다."""
    path_args = ["--", ".", *exclude_pathspecs]
    names_proc = _run_git(repo_root, ["diff", "--name-only", base_commit, head_commit, *path_args])
    changed_files = tuple(line.strip() for line in names_proc.stdout.splitlines() if line.strip())
    if not changed_files:
        return None

    stat_proc = _run_git(repo_root, ["diff", "--stat", base_commit, head_commit, *path_args])
    patch_proc = _run_git(repo_root, ["diff", "--unified=3", base_commit, head_commit, *path_args])
    log_args = (
        ["log", "-n", "30", "--oneline", head_commit, *path_args]
        if base_commit == EMPTY_TREE_SHA
        else ["log", "--oneline", f"{base_commit}..{head_commit}", *path_args]
    )
    commit_lines = [line.strip() for line in _run_git(repo_root, log_args).stdout.splitlines() if line.strip()]
    patch_text, original_bytes, truncated, omitted_bytes = truncate_utf8_lines(patch_proc.stdout, max_diff_bytes)

    return DiffPacket(
        base_commit=base_commit,
        head_commit=head_commit,
        review_mode=review_mode,
        commit_log="\n".join(commit_lines),
        commit_count=len(commit_lines),
        changed_files=changed_files,
        diff_stat=stat_proc.stdout.strip(),
        patch_text=patch_text,
        original_diff_bytes=original_bytes,
        diff_truncated=truncated,
        omitted_bytes=omitted_bytes,
    )


# ---------------------------------------------------------------------------
# Copilot 읽기 전용 호출 및 문서 렌더링
# ---------------------------------------------------------------------------


def build_review_prompt(repo_name: str, packet: DiffPacket, instructions_text: str) -> str:
    """GitHub Copilot 명령줄 도구에 전달할 구조화된 코드 리뷰 프롬프트를 조립한다."""
    rubric = instructions_text.strip() or "정확성, 보안, 회귀 위험, 테스트 누락을 중심으로 리뷰하십시오."
    shown_files = packet.changed_files[:DEFAULT_MAX_PROMPT_FILES]
    omitted_files = len(packet.changed_files) - len(shown_files)
    file_lines = [f"- {path}" for path in shown_files]
    if omitted_files > 0:
        file_lines.append(f"- ... 외 {omitted_files}개 파일 생략")
    stat_text, _, _, _ = truncate_utf8_lines(packet.diff_stat, DEFAULT_MAX_STAT_BYTES)

    sections = [
        f"대상 저장소 `{repo_name}`의 주간 코드 리뷰를 수행하십시오.",
        "파일을 수정하거나 명령을 실행하지 말고, 제공된 변경분과 읽기 전용 저장소 문맥만 근거로 한국어 마크다운 리뷰 본문을 작성하십시오.",
        "",
        "## 저장소 리뷰 지침",
        rubric,
        "",
        "## 출력 형식 (아래 4개 섹션 유지)",
        "1. `## 1. 주간 변경 요약`",
        "2. `## 2. 주요 지적 사항 (심각도순: High / Medium / Low)` — 각 항목마다 파일 경로, 줄 위치(또는 함수명), 근거, 위험, 수정 방향, 확인 방법을 명시. 지적이 없으면 '특이 결함 없음'으로 표기.",
        "3. `## 3. 테스트·관측성·보안 점검`",
        "4. `## 4. 다음 주 우선 확인 항목`",
        "",
        "## 리뷰 대상 메타데이터",
        f"- 모드: `{packet.review_mode}`",
        f"- 비교 범위: `{packet.base_commit[:12]}..{packet.head_commit[:12]}`",
        f"- 커밋 수: {packet.commit_count}",
        f"- 변경 파일 수: {len(packet.changed_files)}",
        f"- 패치 절단 여부: {'예' if packet.diff_truncated else '아니오'}",
        "",
        "## 커밋 목록",
        f"```text\n{packet.commit_log or '(단일 스냅샷 또는 커밋 로그 없음)'}\n```",
        "",
        "## 변경 통계",
        f"```text\n{stat_text}\n```",
        "",
        "## 변경 파일 목록",
        "\n".join(file_lines),
        "",
        "## 변경 패치 (git diff)",
        f"```diff\n{packet.patch_text}\n```",
    ]
    safe_prompt, _, _, _ = truncate_utf8_lines("\n".join(sections) + "\n", MAX_ARG_SAFE_PROMPT_BYTES)
    return safe_prompt


def sanitize_review_body(raw_output: str) -> str:
    """모델 응답에 메타데이터 주석 표식이 섞여 들어오면 제거해 메타데이터 충돌을 막는다."""
    cleaned = META_COMMENT_RE.sub("", raw_output).strip()
    if not cleaned:
        raise RuntimeError("GitHub Copilot 명령줄 출력이 비어 있습니다(Fail-Closed).")
    return cleaned


def invoke_copilot_review(
    repo_root: Path,
    prompt: str,
    *,
    copilot_bin: str = "copilot",
    model: str = "",
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    """@github/copilot 명령줄 도구를 읽기 전용·비대화형 모드로 실행해 리뷰 마크다운을 반환한다."""
    resolved_bin = _resolve_executable(copilot_bin)
    cmd = [
        resolved_bin,
        "--prompt",
        prompt,
        "--silent",
        "--allow-tool=read",
        "--deny-tool=write",
        "--deny-tool=shell",
        "--deny-tool=url",
        "--deny-tool=memory",
        "--deny-tool=read(.env)",
    ]
    if model:
        cmd.extend(["--model", model])

    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"GitHub Copilot 명령줄 실행 시간이 초과되었습니다 ({timeout_seconds}초).") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"GitHub Copilot 명령줄 실행 실패 (종료 코드 {proc.returncode}): {detail}")
    return sanitize_review_body(proc.stdout)


def render_weekly_markdown(
    meta: ReviewMetadata,
    packet: DiffPacket,
    review_body: str,
    *,
    doc_stem: str,
    license_id: str,
) -> str:
    """source-header 규격을 만족하는 주간 리뷰 마크다운 문서를 렌더링한다."""
    meta_json = json.dumps(dataclasses.asdict(meta), ensure_ascii=False, sort_keys=True)
    truncated_label = f"예 ({meta.omitted_bytes}바이트 생략)" if meta.diff_truncated else "아니오"
    model_label = meta.model or "기본 모델"
    changed_list = "\n".join(f"- `{path}`" for path in packet.changed_files)
    return (
        "---\n"
        f"title: weekly-copilot-review-{doc_stem}\n"
        f"description: '{meta.repo_name} 주간 GitHub Copilot 증분 코드 리뷰 기록 ({doc_stem})'\n"
        "authors: [coralstay]\n"
        f"license: {license_id}\n"
        "status: draft\n"
        f"created_date: '{meta.review_date}'\n"
        f"updated_date: '{meta.review_date}'\n"
        "---\n\n"
        f"<!-- copilot-review-meta: {meta_json} -->\n\n"
        f"# 주간 GitHub Copilot 코드 리뷰 ({doc_stem})\n\n"
        f"- **저장소**: `{meta.repo_name}`\n"
        f"- **리뷰 모드**: `{meta.review_mode}`\n"
        f"- **비교 범위**: `{meta.base_commit[:12]}..{meta.head_commit[:12]}`\n"
        f"- **생성 시각 (협정 세계시)**: `{meta.reviewed_at_utc}`\n"
        f"- **커밋 수 / 변경 파일 수**: `{meta.commit_count}`건 / `{meta.changed_files_count}`개\n"
        f"- **원본 변경분 크기 / 절단 여부**: `{meta.original_diff_bytes}`바이트 / {truncated_label}\n"
        f"- **사용 모델**: `{model_label}`\n\n"
        "---\n\n"
        f"{review_body.strip()}\n\n"
        "---\n\n"
        "## 참고: 리뷰 대상 변경 파일 목록\n\n"
        f"{changed_list}\n"
    )


def render_latest_index(repo_name: str, weekly_dir: Path, *, review_date: str, license_id: str) -> str:
    """docs/reviews/weekly/*.md 목록을 최신순 표로 정리한 LATEST.md를 생성한다."""
    weekly_files = list_weekly_review_files(weekly_dir)
    latest_link = f"[`{weekly_files[0].name}`](./weekly/{weekly_files[0].name})" if weekly_files else "(기록 없음)"
    rows: list[str] = []
    for path in weekly_files:
        meta = parse_review_metadata(path.read_text(encoding="utf-8")) or {}
        base_short = str(meta.get("base_commit", ""))[:12] or "-"
        head_short = str(meta.get("head_commit", ""))[:12] or "-"
        files_count = meta.get("changed_files_count", "-")
        mode = meta.get("review_mode", "-")
        rows.append(
            f"| `{path.stem}` | `{mode}` | `{base_short}..{head_short}` | `{files_count}` | [`보기`](./weekly/{path.name}) |"
        )

    table = "\n".join(rows) if rows else "| - | - | - | - | - |"
    return (
        "---\n"
        "title: latest-weekly-copilot-review\n"
        f"description: '{repo_name} 최신 주간 GitHub Copilot 코드 리뷰 인덱스'\n"
        "authors: [coralstay]\n"
        f"license: {license_id}\n"
        "status: draft\n"
        f"created_date: '{review_date}'\n"
        f"updated_date: '{review_date}'\n"
        "---\n\n"
        f"# 최신 주간 GitHub Copilot 코드 리뷰 ({repo_name})\n\n"
        f"- **최신 리뷰 문서**: {latest_link}\n"
        f"- **갱신 날짜**: `{review_date}`\n\n"
        "| 주차 날짜 | 모드 | 비교 범위 | 변경 파일 수 | 문서 |\n"
        "| :--- | :--- | :--- | ---: | :--- |\n"
        f"{table}\n"
    )


# ---------------------------------------------------------------------------
# 생성 문서 무결성 검증 (--check)
# ---------------------------------------------------------------------------


def _extract_frontmatter_fields(markdown_text: str) -> dict[str, str] | None:
    match = FRONTMATTER_RE.match(markdown_text)
    if match is None:
        return None
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, raw_value = line.split(":", 1)
        fields[key.strip()] = raw_value.strip().strip("'\"")
    return fields


def _validate_frontmatter(path: Path, text: str, expected_license: str) -> list[str]:
    fields = _extract_frontmatter_fields(text)
    if fields is None:
        return [f"{path.name}: YAML 머리글이 누락되었습니다."]
    errors: list[str] = []
    missing = REQUIRED_FRONTMATTER_KEYS - set(fields)
    unknown = set(fields) - REQUIRED_FRONTMATTER_KEYS
    if missing:
        errors.append(f"{path.name}: 필수 머리글 필드 누락 {sorted(missing)}")
    if unknown:
        errors.append(f"{path.name}: 허용되지 않은 머리글 필드 {sorted(unknown)}")
    if expected_license and fields.get("license") != expected_license:
        errors.append(f"{path.name}: license 불일치 ({fields.get('license')} != {expected_license})")
    return errors


def verify_reviews_dir(reviews_dir: Path, *, expected_license: str = "") -> list[str]:
    """docs/reviews/ 아래 모든 주간 리뷰 문서와 LATEST.md의 구조·메타데이터 무결성을 검사한다."""
    errors: list[str] = []
    weekly_dir = reviews_dir / "weekly"
    weekly_files = list_weekly_review_files(weekly_dir)

    for path in weekly_files:
        text = path.read_text(encoding="utf-8")
        errors.extend(_validate_frontmatter(path, text, expected_license))
        meta = parse_review_metadata(text)
        if meta is None:
            errors.append(f"{path.name}: copilot-review-meta JSON 주석이 누락되었거나 손상되었습니다.")
            continue
        missing_meta = REQUIRED_META_KEYS - set(meta)
        if missing_meta:
            errors.append(f"{path.name}: 메타데이터 필수 키 누락 {sorted(missing_meta)}")

    latest_path = reviews_dir / "LATEST.md"
    if weekly_files:
        if not latest_path.is_file():
            errors.append("LATEST.md: 주간 리뷰 파일이 존재하지만 LATEST.md가 없습니다.")
        else:
            latest_text = latest_path.read_text(encoding="utf-8")
            errors.extend(_validate_frontmatter(latest_path, latest_text, expected_license))
            if f"./weekly/{weekly_files[0].name}" not in latest_text:
                errors.append(f"LATEST.md: 최신 리뷰 파일({weekly_files[0].name}) 링크가 누락되었습니다.")
    return errors


# ---------------------------------------------------------------------------
# GitHub Actions 출력 및 CLI 진입점
# ---------------------------------------------------------------------------


def _append_file(path: Path | None, content: str) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(content.rstrip() + "\n")


def _write_github_outputs(output_path: Path | None, values: dict[str, str]) -> None:
    if output_path is None:
        return
    lines = [f"{key}={value}" for key, value in values.items()]
    _append_file(output_path, "\n".join(lines))


def _parse_config(argv: list[str] | None, *, now_utc: datetime) -> RunConfig:
    parser = argparse.ArgumentParser(description="매주 월요일 증분 GitHub Copilot 코드 리뷰 생성·검증기")
    parser.add_argument("--repo-root", type=Path, default=Path(), help="대상 Git 저장소 루트 경로")
    parser.add_argument("--reviews-dir", type=Path, default=Path("docs/reviews"), help="리뷰 파일 저장 디렉터리")
    parser.add_argument("--instructions", type=Path, default=Path(".github/copilot-instructions.md"), help="리뷰 지침 파일")
    parser.add_argument("--mode", choices=("incremental", "full-snapshot"), default="incremental", help="리뷰 범위 모드")
    parser.add_argument("--base-ref", default="", help="비교 기준 Git 참조 또는 커밋 해시")
    parser.add_argument("--lookback-days", type=int, default=DEFAULT_LOOKBACK_DAYS, help="최초 실행 시 조회 일수")
    parser.add_argument("--max-diff-bytes", type=int, default=DEFAULT_MAX_DIFF_BYTES, help="변경 패치 최대 UTF-8 바이트")
    parser.add_argument("--timeout-seconds", type=int, default=DEFAULT_TIMEOUT_SECONDS, help="Copilot 호출 제한 시간(초)")
    parser.add_argument("--copilot-bin", default="copilot", help="GitHub Copilot 명령줄 실행 파일 경로")
    parser.add_argument("--model", default="", help="선택적 Copilot 모델 지정")
    parser.add_argument("--license", dest="license_id", default=DEFAULT_LICENSE, help="문서 YAML 헤더 license 값")
    parser.add_argument("--date", default="", help="리뷰 날짜 덮어쓰기 (YYYY-MM-DD, 기본 협정 세계시 오늘)")
    parser.add_argument("--step-summary", type=Path, default=None, help="GitHub Actions 요약 출력 파일 경로")
    parser.add_argument("--github-output", type=Path, default=None, help="GitHub Actions 출력 변수 파일 경로")
    parser.add_argument("--dry-run", action="store_true", help="Copilot 호출과 파일 쓰기 없이 변경 범위만 점검")
    parser.add_argument("--check", action="store_true", help="docs/reviews/ 기존 리뷰 파일 무결성만 검증")
    args = parser.parse_args(argv)

    repo_root = args.repo_root.resolve()
    reviews_dir = args.reviews_dir if args.reviews_dir.is_absolute() else repo_root / args.reviews_dir
    instructions_path = args.instructions if args.instructions.is_absolute() else repo_root / args.instructions
    review_date = validate_review_date(args.date) if args.date.strip() else now_utc.strftime("%Y-%m-%d")

    return RunConfig(
        repo_root=repo_root,
        reviews_dir=reviews_dir,
        instructions_path=instructions_path,
        mode=args.mode,
        base_ref=validate_non_option_value("--base-ref", args.base_ref),
        lookback_days=_validate_positive_int("--lookback-days", args.lookback_days),
        max_diff_bytes=_validate_positive_int("--max-diff-bytes", args.max_diff_bytes),
        timeout_seconds=_validate_positive_int("--timeout-seconds", args.timeout_seconds),
        copilot_bin=args.copilot_bin,
        model=validate_non_option_value("--model", args.model),
        license_id=args.license_id.strip(),
        review_date=review_date,
        step_summary=args.step_summary,
        github_output=args.github_output,
        dry_run=args.dry_run,
        check_only=args.check,
    )


def _record_skip(config: RunConfig, message: str) -> int:
    print(message)
    _append_file(config.step_summary, f"## 주간 GitHub Copilot 코드 리뷰\n\n- {message}\n")
    _write_github_outputs(config.github_output, {"review_created": "false", "review_file": ""})
    return 0


def _write_review_files(
    config: RunConfig,
    *,
    repo_name: str,
    now_utc: datetime,
    packet: DiffPacket,
    review_body: str,
) -> Path:
    weekly_dir = config.reviews_dir / "weekly"
    weekly_dir.mkdir(parents=True, exist_ok=True)
    weekly_file = allocate_weekly_review_path(weekly_dir, config.review_date)
    meta = ReviewMetadata(
        repo_name=repo_name,
        review_date=config.review_date,
        reviewed_at_utc=now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        review_mode=config.mode,
        base_commit=packet.base_commit,
        head_commit=packet.head_commit,
        commit_count=packet.commit_count,
        changed_files_count=len(packet.changed_files),
        original_diff_bytes=packet.original_diff_bytes,
        diff_truncated=packet.diff_truncated,
        omitted_bytes=packet.omitted_bytes,
        model=config.model,
    )
    weekly_file.write_text(
        render_weekly_markdown(meta, packet, review_body, doc_stem=weekly_file.stem, license_id=config.license_id),
        encoding="utf-8",
    )
    latest_file = config.reviews_dir / "LATEST.md"
    latest_file.write_text(
        render_latest_index(repo_name, weekly_dir, review_date=config.review_date, license_id=config.license_id),
        encoding="utf-8",
    )
    return weekly_file


def _run_check(config: RunConfig) -> int:
    errors = verify_reviews_dir(config.reviews_dir, expected_license=config.license_id)
    if errors:
        for err in errors:
            print(f"[weekly-copilot-review] CHECK FAIL: {err}", file=sys.stderr)
        return 1
    print(f"[weekly-copilot-review] CHECK PASS: {config.reviews_dir}")
    return 0


def main(argv: list[str] | None = None) -> int:
    now_utc = datetime.now(UTC)
    config = _parse_config(argv, now_utc=now_utc)
    if config.check_only:
        return _run_check(config)

    weekly_dir = config.reviews_dir / "weekly"
    repo_name = os.environ.get("GITHUB_REPOSITORY", config.repo_root.name)
    base_commit, head_commit = resolve_base_commit(
        config.repo_root,
        weekly_dir=weekly_dir,
        mode=config.mode,
        base_ref=config.base_ref,
        lookback_days=config.lookback_days,
        now_utc=now_utc,
    )
    if base_commit is None or base_commit == head_commit:
        return _record_skip(
            config,
            f"[weekly-copilot-review] 신규 코드 변경이 없어 리뷰를 건너뜁니다 (HEAD={head_commit[:12]}).",
        )

    packet = build_diff_packet(
        config.repo_root,
        base_commit=base_commit,
        head_commit=head_commit,
        review_mode=config.mode,
        max_diff_bytes=config.max_diff_bytes,
    )
    if packet is None:
        return _record_skip(
            config,
            f"[weekly-copilot-review] 제외 경로 외 변경 파일이 0건이어서 리뷰를 건너뜁니다 "
            f"({base_commit[:12]}..{head_commit[:12]}).",
        )

    instructions_text = config.instructions_path.read_text(encoding="utf-8") if config.instructions_path.is_file() else ""
    prompt = build_review_prompt(repo_name, packet, instructions_text)
    if config.dry_run:
        print(
            f"[weekly-copilot-review] DRY-RUN: range={base_commit[:12]}..{head_commit[:12]} "
            f"files={len(packet.changed_files)} diff_bytes={packet.original_diff_bytes} "
            f"truncated={packet.diff_truncated} prompt_bytes={len(prompt.encode('utf-8'))}"
        )
        return 0

    review_body = invoke_copilot_review(
        config.repo_root,
        prompt,
        copilot_bin=config.copilot_bin,
        model=config.model,
        timeout_seconds=config.timeout_seconds,
    )
    weekly_file = _write_review_files(config, repo_name=repo_name, now_utc=now_utc, packet=packet, review_body=review_body)
    rel_file = weekly_file.relative_to(config.repo_root).as_posix()
    print(f"[weekly-copilot-review] 생성 완료: {weekly_file}")
    _write_github_outputs(
        config.github_output,
        {
            "review_created": "true",
            "review_file": rel_file,
            "review_range": f"{base_commit[:12]}..{head_commit[:12]}",
            "changed_files_count": str(len(packet.changed_files)),
        },
    )
    _append_file(
        config.step_summary,
        f"## 주간 GitHub Copilot 코드 리뷰 ({weekly_file.stem})\n\n"
        f"- 비교 범위: `{base_commit[:12]}..{head_commit[:12]}` (`{len(packet.changed_files)}`개 파일)\n"
        f"- 기록 파일: `{rel_file}`\n\n"
        f"{review_body}\n",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
