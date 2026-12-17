#!/usr/bin/env python3
# ---
# title: guard_source_header_edit
# description: Antigravity PreToolUse 훅 — 소스 헤더 YAML 필드와 [왜] [동작] [확인] [한계] 4절 삭제 및 훅 우회를 실행 전 거부
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-15'
# updated_date: '2026-12-17'
# ---
# [왜] 주석 정리 단계나 실수로 파일 머리 YAML 헤더와 [왜] [동작] [확인] [한계] 4절(source-header decision-1)이
#   삭제되는 것을 에이전트 판단에 맡기지 않고 도구 실행 전에 확정적으로 막아야 한다.
# [동작] PreToolUse JSON(toolCall.name·args)을 읽어 edit_file·write_file의 수정 전·후 헤더 사실 집합을 비교하고,
#   run_command의 `git commit --no-verify`·`-n` 및 `core.hooksPath` 우회를 차단하며 예외 시 거부(fail-closed)한다.
# [확인] tests/unit/test_guard_source_header_edit.py 단위 테스트로 판정 규칙과 배선을 검증한다.
# [한계] 셸 명령으로 파일 내용을 직접 수정하는 경로는 .githooks/pre-commit과 ci.yml source-header 잡이 보완한다.
"""소스 헤더와 4절 삭제를 막는 Antigravity PreToolUse 훅."""
from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SECTIONS = ("왜", "동작", "확인", "한계")
COMMENT_PREFIXES = ("//", "#", "--", ";")
FIELD_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:")
SECTION_RE = re.compile(r"^\[(" + "|".join(SECTIONS) + r")\]")
SHELL_SPLIT_RE = re.compile(r"&&|\|\||[;|&\n]")
ARG_TAKING_SHORT_FLAGS = set("mFcCtu")
MAIN_PUSH_REFS = frozenset({"main", "refs/heads/main"})


def _strip_prefix(line: str, prefix: str) -> str | None:
    stripped = line.strip()
    if not prefix:
        return stripped
    if stripped.startswith(prefix):
        return stripped[len(prefix) :].strip()
    return None


def _detect_prefix(line: str) -> str | None:
    stripped = line.strip()
    if stripped == "---":
        return ""
    for prefix in COMMENT_PREFIXES:
        if stripped.startswith(prefix) and stripped[len(prefix) :].strip() == "---":
            return prefix
    return None


def _extract_yaml_fields(lines: list[str], start: int, prefix: str) -> tuple[int | None, set[str]]:
    fields: set[str] = set()
    for idx in range(start + 1, len(lines)):
        body = _strip_prefix(lines[idx], prefix)
        if body is None:
            return None, fields
        if body == "---":
            return idx, fields
        match = FIELD_RE.match(body)
        if match:
            fields.add("field:" + match.group(1))
    return None, fields


def header_facts(text: str | None) -> frozenset[str]:
    """파일 머리 헤더에서 지우면 안 되는 사실(블록·필드 이름·4절 표식)을 모은다."""
    if not text:
        return frozenset()
    lines = text.splitlines()
    start = 1 if lines and lines[0].startswith("#!") else 0
    if start >= len(lines):
        return frozenset()
    prefix = _detect_prefix(lines[start])
    if prefix is None:
        return frozenset()

    end, facts = _extract_yaml_fields(lines, start, prefix)
    if end is None:
        return frozenset()
    facts.add("yaml-header")

    if prefix:
        for idx in range(end + 1, len(lines)):
            body = _strip_prefix(lines[idx], prefix)
            if body is None:
                break
            match = SECTION_RE.match(body)
            if match:
                facts.add("section:" + match.group(1))
    return frozenset(facts)


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


def _apply_edit(before: str, args: dict[str, Any]) -> str | None:
    edits = args.get("Edits") or [{"Target": args.get("Target"), "Replacement": args.get("Replacement", "")}]
    after = before
    for edit in edits:
        target = edit.get("Target")
        if not target or target not in after:
            return None
        after = after.replace(target, edit.get("Replacement") or "")
    return after


def _inside_repo(path: Path) -> bool:
    try:
        path.resolve().relative_to(REPO_ROOT)
    except ValueError:
        return False
    return True


def check_file_tool(name: str, args: dict[str, Any]) -> str | None:
    raw_path = args.get("Path")
    if not raw_path:
        return None
    path = Path(raw_path)
    if not _inside_repo(path):
        return None
    before = _read(path)
    if before is None:
        return None
    if name == "edit_file":
        after = _apply_edit(before, args)
        if after is None:
            return None
    elif args.get("Append"):
        after = before + (args.get("Content") or "")
    else:
        after = args.get("Content") or ""
    lost = sorted(header_facts(before) - header_facts(after))
    if not lost:
        return None
    return (
        f"{raw_path}: source-header 헤더 요소를 지우는 수정은 금지입니다 (사라지는 요소: {', '.join(lost)}). "
        "YAML 헤더 필드와 [왜] [동작] [확인] [한계] 4절은 내용만 고치고 줄은 남기세요 (source-header decision-1)."
    )


def _skips_hooks(tokens: list[str]) -> bool:
    if "git" not in tokens:
        return False
    after_git = tokens[tokens.index("git") + 1 :]
    if "commit" not in after_git:
        return False
    for arg in after_git[after_git.index("commit") + 1 :]:
        if arg == "--no-verify":
            return True
        if arg.startswith("-") and not arg.startswith("--"):
            for flag in arg[1:]:
                if flag == "n":
                    return True
                if flag in ARG_TAKING_SHORT_FLAGS:
                    break
    return False


def _targets_main_branch(push_args: list[str]) -> bool:
    for tok in push_args:
        if tok.startswith("-"):
            continue
        dst = tok.split(":", 1)[1] if ":" in tok else tok
        if dst in MAIN_PUSH_REFS:
            return True
    return False


def _check_git_push_tokens(tokens: list[str]) -> str | None:
    if "git" not in tokens:
        return None
    after_git = tokens[tokens.index("git") + 1 :]
    if "push" not in after_git:
        return None
    push_idx = after_git.index("push")
    pre_push_args = after_git[:push_idx]
    push_args = after_git[push_idx + 1 :]
    if "--no-verify" in push_args:
        return "git push --no-verify 는 금지입니다. .githooks/pre-push 공개·비밀 검증을 통과시켜 푸시하세요."
    if any("credential.helper" in tok for tok in pre_push_args) or any(
        tok.startswith(("https://", "http://")) for tok in push_args
    ):
        return (
            "HTTPS 우회 푸시는 금지입니다. enclave-ssh-queue 클릭 승인을 거치는 SSH(origin, git@github.com:...)로만 푸시하세요."
        )
    if _targets_main_branch(push_args):
        return "main 브랜치 직접 푸시는 금지입니다. 단기 브랜치(feat/*)로 푸시 후 풀 리퀘스트를 사용하세요."
    return None


def _check_prod_workflow_tokens(tokens: list[str]) -> str | None:
    if len(tokens) < 3 or tokens[0] != "gh" or tokens[1] != "workflow" or tokens[2] != "run":
        return None
    joined = " ".join(tokens[3:])
    if re.search(r"\bdeploy_env=prod\b", joined):
        return "운영 배포(deploy_env=prod)는 사람 승인 경계입니다. GitHub Actions UI 또는 사람 확인 후 실행하세요."
    if re.search(r"\baction=(?:advance|promote)\b", joined):
        return "운영 카나리 승격(advance/promote)은 사람 승인 경계입니다. GitHub Environment(production) 승인을 거치세요."
    return None


def check_command(command: str) -> str | None:
    if "hooksPath" in command and not re.search(r"core\.hooksPath\s+\.githooks\b", command):
        return "core.hooksPath 를 .githooks 밖으로 바꾸는 명령은 금지입니다 (pre-commit·pre-push 훅 보호)."
    for segment in SHELL_SPLIT_RE.split(command):
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = segment.split()
        if _skips_hooks(tokens):
            return "git commit --no-verify / -n 은 금지입니다. source-header pre-commit 훅을 통과시켜 커밋하세요."
        push_err = _check_git_push_tokens(tokens)
        if push_err:
            return push_err
        wf_err = _check_prod_workflow_tokens(tokens)
        if wf_err:
            return wf_err
    return None


def decide(payload: dict[str, Any]) -> dict[str, str]:
    call = payload.get("toolCall") or {}
    name = call.get("name")
    args = call.get("args") or {}
    if name in ("edit_file", "write_file"):
        reason = check_file_tool(name, args)
    elif name == "run_command":
        reason = check_command(args.get("CommandLine") or "")
    else:
        reason = None
    if reason:
        return {"decision": "deny", "reason": reason}
    return {}


def main(stdin: Any = None, stdout: Any = None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    try:
        result = decide(json.loads(stdin.read() or "{}"))
    except Exception as exc:
        result = {"decision": "deny", "reason": f"guard_source_header_edit 판정 오류로 거부합니다: {exc!r}"}  # ---- 1
    stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())


# ======== 노트 ========
# 1 판정 오류는 거부
#   설명: Antigravity 저장소 훅은 비정상 종료·잘못된 출력이면 허용(fail open)하므로, 판정 중 예외는
#     종료 코드 0과 명시적 deny로 돌려준다.
#   개념: 실패 시 닫힘(fail-closed)
