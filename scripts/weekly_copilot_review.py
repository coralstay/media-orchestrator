#!/usr/bin/env python3
# ---
# title: weekly_copilot_review
# description: 매주 월요일 Git 변경분을 증분 추출해 GitHub Copilot CLI 읽기 전용 코드 리뷰를 docs/reviews/ 마크다운 파일로 기록하는 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] GitHub 웹 화면이나 대화창에 흩어지는 코드 리뷰를 매주 월요일 저장소 내 버전 관리 파일(docs/reviews/)로 일관되게 축적하고, 직전 리뷰 이후 변경분만 증분 점검해 중복 리뷰와 요청 한도 낭비를 막는다.
# [동작] 직전 주간 리뷰 메타데이터 또는 최근 7일 커밋에서 기준 커밋을 찾고, 리뷰·리포트·참조·잠금·백업 경로를 제외한 변경분을 상한 크기 이내로 추려 @github/copilot 명령줄 도구를 읽기 전용으로 호출한 뒤 docs/reviews/weekly/YYYY-MM-DD.md와 docs/reviews/LATEST.md를 생성한다.
# [확인] tests/unit/test_weekly_copilot_review.py 단위 테스트, ruff check, source-header lint, .github/workflows/weekly-copilot-review.yml 실행으로 검증한다.
# [한계] 변경분이 상한(기본 65,000바이트, 전체 프롬프트 110,000바이트)을 넘으면 초과 패치가 절단되며(문서 메타데이터에 명시), 대규모 언어 모델 응답 특성상 오탐 가능성은 풀 리퀘스트 검토자가 최종 판정한다.
"""매주 월요일 증분 GitHub Copilot 코드 리뷰 생성 및 파일 기록 스크립트."""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
DEFAULT_LICENSE = "AGPL-3.0-only"
DEFAULT_MAX_DIFF_BYTES = 65_000
DEFAULT_MAX_STAT_BYTES = 10_000
DEFAULT_MAX_PROMPT_FILES = 100
MAX_ARG_SAFE_PROMPT_BYTES = 110_000
DEFAULT_LOOKBACK_DAYS = 7
DEFAULT_TIMEOUT_SECONDS = 600
META_COMMENT_RE = re.compile(r"<!--\s*copilot-review-meta:\s*(\{.*?\})\s*-->")

DEFAULT_EXCLUDE_PATHSPECS: tuple[str, ...] = (
    ":(exclude)docs/reviews/**",
    ":(exclude)docs/reports/**",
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


def _resolve_executable(name_or_path: str) -> str:
    """실행 파일 경로를 확인해 절대 경로로 반환한다."""
    candidate = Path(name_or_path)
    if candidate.is_file():
        return str(candidate.resolve())
    found = shutil.which(name_or_path)
    if found is None:
        raise FileNotFoundError(f"실행 파일을 찾을 수 없습니다: {name_or_path}")
    return found


def _run_git(repo_root: Path, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    """지정된 저장소에서 git 명령을 안전하게 실행한다."""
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
    """커밋 해시가 저장소 이력에 존재하는지 확인한다."""
    if not sha or sha == EMPTY_TREE_SHA:
        return sha == EMPTY_TREE_SHA
    proc = _run_git(repo_root, ["cat-file", "-e", f"{sha}^{{commit}}"], check=False)
    return proc.returncode == 0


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
    """docs/reviews/weekly/*.md에서 가장 최근 유효한 head_commit을 찾는다."""
    if not weekly_dir.is_dir():
        return None
    for path in sorted(weekly_dir.glob("*.md"), reverse=True):
        meta = parse_review_metadata(path.read_text(encoding="utf-8"))
        if not meta:
            continue
        head_sha = meta.get("head_commit")
        if isinstance(head_sha, str) and _commit_exists(repo_root, head_sha):
            return head_sha
    return None


def _resolve_lookback_base(repo_root: Path, *, now_utc: datetime, lookback_days: int) -> str | None:
    """최근 lookback_days 동안 커밋이 있을 때 비교 기준 커밋(또는 빈 트리)을 계산한다."""
    since_iso = (now_utc - timedelta(days=lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    proc = _run_git(repo_root, ["rev-list", "--reverse", f"--since={since_iso}", "HEAD"])
    commits = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not commits:
        return None
    oldest = commits[0]
    parent_proc = _run_git(repo_root, ["rev-parse", "--verify", f"{oldest}^"], check=False)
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
    if base_ref.strip():
        resolved = _run_git(repo_root, ["rev-parse", "--verify", f"{base_ref.strip()}^{{commit}}"]).stdout.strip()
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
    kept_bytes = len(clipped.encode("utf-8"))
    omitted_bytes = original_bytes - kept_bytes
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

    if base_commit == EMPTY_TREE_SHA:
        log_proc = _run_git(repo_root, ["log", "-n", "30", "--oneline", head_commit, *path_args])
    else:
        log_proc = _run_git(repo_root, ["log", "--oneline", f"{base_commit}..{head_commit}", *path_args])
    commit_lines = [line.strip() for line in log_proc.stdout.splitlines() if line.strip()]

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


def build_review_prompt(repo_name: str, packet: DiffPacket, instructions_text: str) -> str:
    """GitHub Copilot 명령줄 도구에 전달할 구조화된 코드 리뷰 프롬프트를 조립한다."""
    rubric = instructions_text.strip() or "정확성, 보안, 회귀 위험, 테스트 누락을 중심으로 리뷰하십시오."
    shown_files = packet.changed_files[:DEFAULT_MAX_PROMPT_FILES]
    omitted_files = len(packet.changed_files) - len(shown_files)
    file_lines = [f"- {path}" for path in shown_files]
    if omitted_files > 0:
        file_lines.append(f"- ... 외 {omitted_files}개 파일 생략")
    file_list = "\n".join(file_lines)
    stat_text, _, _, _ = truncate_utf8_lines(packet.diff_stat, DEFAULT_MAX_STAT_BYTES)
    prompt = (
        f"대상 저장소 `{repo_name}`의 주간 코드 리뷰를 수행하십시오.\n"
        "파일을 수정하거나 명령을 실행하지 말고, 제공된 변경분과 읽기 전용 저장소 문맥만 근거로 한국어 마크다운 리뷰 본문을 작성하십시오.\n\n"
        "## 저장소 리뷰 지침\n"
        f"{rubric}\n\n"
        "## 출력 형식 (아래 4개 섹션 유지)\n"
        "1. `## 1. 주간 변경 요약`\n"
        "2. `## 2. 주요 지적 사항 (심각도순: High / Medium / Low)` — 각 항목마다 파일 경로, 줄 위치(또는 함수명), 근거, 위험, 수정 방향, 확인 방법을 명시. 지적이 없으면 '특이 결함 없음'으로 표기.\n"
        "3. `## 3. 테스트·관측성·보안 점검`\n"
        "4. `## 4. 다음 주 우선 확인 항목`\n\n"
        "## 리뷰 대상 메타데이터\n"
        f"- 모드: `{packet.review_mode}`\n"
        f"- 비교 범위: `{packet.base_commit[:12]}..{packet.head_commit[:12]}`\n"
        f"- 커밋 수: {packet.commit_count}\n"
        f"- 변경 파일 수: {len(packet.changed_files)}\n"
        f"- 패치 절단 여부: {'예' if packet.diff_truncated else '아니오'}\n\n"
        "## 커밋 목록\n"
        f"```text\n{packet.commit_log or '(단일 스냅샷 또는 커밋 로그 없음)'}\n```\n\n"
        "## 변경 통계\n"
        f"```text\n{stat_text}\n```\n\n"
        "## 변경 파일 목록\n"
        f"{file_list}\n\n"
        "## 변경 패치 (git diff)\n"
        f"```diff\n{packet.patch_text}\n```\n"
    )
    safe_prompt, _, _, _ = truncate_utf8_lines(prompt, MAX_ARG_SAFE_PROMPT_BYTES)
    return safe_prompt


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
    if model.strip():
        cmd.extend(["--model", model.strip()])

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
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"GitHub Copilot 명령줄 실행 실패 (종료 코드 {proc.returncode}): {detail}")
    output = proc.stdout.strip()
    if not output:
        raise RuntimeError("GitHub Copilot 명령줄 출력이 비어 있습니다(Fail-Closed).")
    return output


def render_weekly_markdown(meta: ReviewMetadata, packet: DiffPacket, review_body: str, *, license_id: str) -> str:
    """source-header 규격을 만족하는 주간 리뷰 마크다운 문서를 렌더링한다."""
    meta_json = json.dumps(dataclasses.asdict(meta), ensure_ascii=False, sort_keys=True)
    truncated_label = f"예 ({meta.omitted_bytes}바이트 생략)" if meta.diff_truncated else "아니오"
    model_label = meta.model or "기본 모델"
    changed_list = "\n".join(f"- `{path}`" for path in packet.changed_files)
    return (
        "---\n"
        f"title: weekly-copilot-review-{meta.review_date}\n"
        f"description: '{meta.repo_name} 주간 GitHub Copilot 증분 코드 리뷰 기록 ({meta.review_date})'\n"
        "authors: [coralstay]\n"
        f"license: {license_id}\n"
        "status: draft\n"
        f"created_date: '{meta.review_date}'\n"
        f"updated_date: '{meta.review_date}'\n"
        "---\n\n"
        f"<!-- copilot-review-meta: {meta_json} -->\n\n"
        f"# 주간 GitHub Copilot 코드 리뷰 ({meta.review_date})\n\n"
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
    rows: list[str] = []
    latest_link = "(기록 없음)"
    for idx, path in enumerate(sorted(weekly_dir.glob("*.md"), reverse=True)):
        rel_link = f"./weekly/{path.name}"
        if idx == 0:
            latest_link = f"[`{path.name}`]({rel_link})"
        meta = parse_review_metadata(path.read_text(encoding="utf-8")) or {}
        base_short = str(meta.get("base_commit", ""))[:12] or "-"
        head_short = str(meta.get("head_commit", ""))[:12] or "-"
        files_count = meta.get("changed_files_count", "-")
        mode = meta.get("review_mode", "-")
        rows.append(f"| `{path.stem}` | `{mode}` | `{base_short}..{head_short}` | `{files_count}` | [`보기`]({rel_link}) |")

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


def _append_step_summary(summary_path: Path | None, content: str) -> None:
    """GitHub Actions 실행 요약 파일이 지정되면 내용을 추가한다."""
    if summary_path is None:
        return
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with summary_path.open("a", encoding="utf-8") as handle:
        handle.write(content.rstrip() + "\n")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="매주 월요일 증분 GitHub Copilot 코드 리뷰 생성기")
    parser.add_argument("--repo-root", type=Path, default=Path(), help="대상 Git 저장소 루트 경로")
    parser.add_argument("--reviews-dir", type=Path, default=Path("docs/reviews"), help="리뷰 파일 저장 디렉터리")
    parser.add_argument("--instructions", type=Path, default=Path(".github/copilot-instructions.md"), help="리뷰 지침 파일")
    parser.add_argument("--mode", choices=("incremental", "full-snapshot"), default="incremental", help="리뷰 범위 모드")
    parser.add_argument("--base-ref", default="", help="비교 기준 Git 참조 또는 커밋 해시")
    parser.add_argument("--lookback-days", type=int, default=DEFAULT_LOOKBACK_DAYS, help="최초 실행 시 조회 일수")
    parser.add_argument("--max-diff-bytes", type=int, default=DEFAULT_MAX_DIFF_BYTES, help="변경 패치 최대 UTF-8 바이트")
    parser.add_argument("--copilot-bin", default="copilot", help="GitHub Copilot 명령줄 실행 파일 경로")
    parser.add_argument("--model", default="", help="선택적 Copilot 모델 지정")
    parser.add_argument("--license", dest="license_id", default=DEFAULT_LICENSE, help="문서 YAML 헤더 license 값")
    parser.add_argument("--date", default="", help="리뷰 날짜 덮어쓰기 (YYYY-MM-DD, 기본 협정 세계시 오늘)")
    parser.add_argument("--step-summary", type=Path, default=None, help="GitHub Actions 요약 출력 파일 경로")
    parser.add_argument("--dry-run", action="store_true", help="Copilot 호출과 파일 쓰기 없이 변경 범위만 점검")
    return parser.parse_args(argv)


def _load_instructions(repo_root: Path, instructions_rel: Path) -> str:
    path = instructions_rel if instructions_rel.is_absolute() else repo_root / instructions_rel
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    repo_root = args.repo_root.resolve()
    reviews_dir = args.reviews_dir if args.reviews_dir.is_absolute() else repo_root / args.reviews_dir
    weekly_dir = reviews_dir / "weekly"
    now_utc = datetime.now(UTC)
    review_date = args.date.strip() or now_utc.strftime("%Y-%m-%d")
    repo_name = os.environ.get("GITHUB_REPOSITORY", repo_root.name)

    base_commit, head_commit = resolve_base_commit(
        repo_root,
        weekly_dir=weekly_dir,
        mode=args.mode,
        base_ref=args.base_ref,
        lookback_days=args.lookback_days,
        now_utc=now_utc,
    )
    if base_commit is None or base_commit == head_commit:
        msg = f"[weekly-copilot-review] 신규 코드 변경이 없어 리뷰를 건너뜁니다 (HEAD={head_commit[:12]})."
        print(msg)
        _append_step_summary(args.step_summary, f"## 주간 GitHub Copilot 코드 리뷰\n\n- {msg}\n")
        return 0

    packet = build_diff_packet(
        repo_root,
        base_commit=base_commit,
        head_commit=head_commit,
        review_mode=args.mode,
        max_diff_bytes=args.max_diff_bytes,
    )
    if packet is None:
        msg = (
            f"[weekly-copilot-review] 제외 경로 외 변경 파일이 0건이어서 리뷰를 건너뜁니다 "
            f"({base_commit[:12]}..{head_commit[:12]})."
        )
        print(msg)
        _append_step_summary(args.step_summary, f"## 주간 GitHub Copilot 코드 리뷰\n\n- {msg}\n")
        return 0

    instructions_text = _load_instructions(repo_root, args.instructions)
    prompt = build_review_prompt(repo_name, packet, instructions_text)
    if args.dry_run:
        print(
            f"[weekly-copilot-review] DRY-RUN: range={base_commit[:12]}..{head_commit[:12]} "
            f"files={len(packet.changed_files)} diff_bytes={packet.original_diff_bytes} "
            f"truncated={packet.diff_truncated} prompt_bytes={len(prompt.encode('utf-8'))}"
        )
        return 0

    review_body = invoke_copilot_review(
        repo_root,
        prompt,
        copilot_bin=args.copilot_bin,
        model=args.model,
    )
    meta = ReviewMetadata(
        repo_name=repo_name,
        review_date=review_date,
        reviewed_at_utc=now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        review_mode=args.mode,
        base_commit=base_commit,
        head_commit=head_commit,
        commit_count=packet.commit_count,
        changed_files_count=len(packet.changed_files),
        original_diff_bytes=packet.original_diff_bytes,
        diff_truncated=packet.diff_truncated,
        omitted_bytes=packet.omitted_bytes,
        model=args.model.strip(),
    )
    weekly_dir.mkdir(parents=True, exist_ok=True)
    weekly_file = weekly_dir / f"{review_date}.md"
    weekly_file.write_text(
        render_weekly_markdown(meta, packet, review_body, license_id=args.license_id),
        encoding="utf-8",
    )
    latest_file = reviews_dir / "LATEST.md"
    latest_file.write_text(
        render_latest_index(repo_name, weekly_dir, review_date=review_date, license_id=args.license_id),
        encoding="utf-8",
    )
    print(f"[weekly-copilot-review] 생성 완료: {weekly_file}")
    _append_step_summary(
        args.step_summary,
        f"## 주간 GitHub Copilot 코드 리뷰 ({review_date})\n\n"
        f"- 비교 범위: `{base_commit[:12]}..{head_commit[:12]}` (`{len(packet.changed_files)}`개 파일)\n"
        f"- 기록 파일: `docs/reviews/weekly/{review_date}.md`\n\n"
        f"{review_body}\n",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
