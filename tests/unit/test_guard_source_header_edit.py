# ---
# title: test_guard_source_header_edit
# description: source-header 3겹 보호(Antigravity PreToolUse 훅·git pre-commit 훅·ci.yml 잡) 단위·계약 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-15'
# updated_date: '2026-12-15'
# ---
# [왜] YAML 헤더와 [왜] [동작] [확인] [한계] 4절을 지키는 3겹 보호(에이전트 훅·pre-commit·ci.yml)가
#   회귀하지 않도록 판정 로직과 저장소 배선을 단위 테스트로 고정한다.
# [동작] decide()·main()의 헤더 삭제 차단·우회 명령 차단·예외 시 fail-closed 동작 및
#   .agents/hooks.json·.githooks/pre-commit·ci.yml·Makefile 배선을 단언한다.
# [확인] pytest -m unit tests/unit/test_guard_source_header_edit.py 실행으로 검증한다.
# [한계] 실제 git commit 훅 기동은 로컬에서 make hooks 활성화 후 적용된다.
"""source-header 3겹 보호 단위 테스트."""
from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import guard_source_header_edit as guard  # noqa: E402

SAMPLE_PY = """#!/usr/bin/env python3
# ---
# title: sample
# license: AGPL-3.0-only
# ---
# [왜] 이유
# [동작] 동작
# [확인] 확인
# [한계] 한계

print("ok")
"""


@pytest.mark.unit
def test_header_facts_and_file_tool_guard_decisions() -> None:
    facts = guard.header_facts(SAMPLE_PY)
    assert "yaml-header" in facts
    assert "field:license" in facts
    assert {f for f in facts if f.startswith("section:")} == {f"section:{s}" for s in guard.SECTIONS}

    with tempfile.TemporaryDirectory(dir=REPO_ROOT) as tmpdir:
        target_file = Path(tmpdir) / "sample.py"
        target_file.write_text(SAMPLE_PY, encoding="utf-8")

        deny_sec = guard.decide({
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": str(target_file), "Target": "# [한계] 한계\n", "Replacement": ""},
            }
        })
        assert deny_sec["decision"] == "deny"
        assert "section:한계" in deny_sec["reason"]

        allow_reword = guard.decide({
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": str(target_file), "Target": "# [한계] 한계", "Replacement": "# [한계] 갱신됨"},
            }
        })
        assert allow_reword == {}

        deny_overwrite = guard.decide({
            "toolCall": {
                "name": "write_file",
                "args": {"Path": str(target_file), "Content": "print('no header')\n"},
            }
        })
        assert deny_overwrite["decision"] == "deny"


@pytest.mark.unit
def test_command_guard_blocks_no_verify_and_hooks_path_override() -> None:
    assert guard.decide({"toolCall": {"name": "run_command", "args": {"CommandLine": "git commit --no-verify -m x"}}})["decision"] == "deny"
    assert guard.decide({"toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -nm x"}}})["decision"] == "deny"
    assert guard.decide({"toolCall": {"name": "run_command", "args": {"CommandLine": "git config core.hooksPath /dev/null"}}})["decision"] == "deny"
    assert guard.decide({"toolCall": {"name": "run_command", "args": {"CommandLine": "git config core.hooksPath .githooks"}}}) == {}
    assert guard.decide({"toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m 'normal'"}}}) == {}


@pytest.mark.unit
def test_main_fails_closed_on_invalid_json_and_three_layers_are_wired() -> None:
    out = io.StringIO()
    assert guard.main(io.StringIO("{not-json"), out) == 0
    assert json.loads(out.getvalue())["decision"] == "deny"

    hooks_json = json.loads((REPO_ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    matchers = {entry["matcher"] for entry in hooks_json["source-header-guard"]["PreToolUse"]}
    assert matchers == {"edit_file", "write_file", "run_command"}

    pre_commit = REPO_ROOT / ".githooks" / "pre-commit"
    assert pre_commit.is_file()
    assert bool(pre_commit.stat().st_mode & stat.S_IXUSR)
    env = {**os.environ, "SOURCE_HEADER_BIN": "/nonexistent/source-header"}
    proc = subprocess.run([sys.executable, str(pre_commit)], env=env, capture_output=True, text=True, check=False)  # noqa: S603
    assert proc.returncode == 1

    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "source-header:" in ci_text
    assert "lint --strict ." in ci_text
    assert "hooks:" in (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
