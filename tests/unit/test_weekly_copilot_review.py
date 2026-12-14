# ---
# title: test_weekly_copilot_review
# description: scripts/weekly_copilot_review.py 증분 범위 계산·제외 경로·절단·읽기 전용 실행·파일 기록 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 매주 월요일 GitHub Copilot 코드 리뷰 스크립트가 증분 커밋 경계, 순환 리뷰 제외, 패치 상한 절단, 읽기 전용 플래그, Fail-Closed 오류 처리, 마크다운 메타데이터 기록을 정확히 수행하는지 오프라인에서 보증한다.
# [동작] 임시 Git 저장소와 가짜 copilot 실행 파일을 만들어 최초 실행·변경 0건 건너뛰기·제외 경로 무시·후속 증분 실행·절단·full-snapshot·dry-run·실패 닫힘 시나리오를 검증한다.
# [확인] pytest -m unit tests/unit/test_weekly_copilot_review.py 및 ruff check로 검증한다.
# [한계] 실제 GitHub Copilot 원격 모델 응답 품질과 COPILOT_GITHUB_TOKEN 인증은 GitHub Actions workflow_dispatch 실행으로 보완 확인한다.
"""주간 GitHub Copilot 증분 코드 리뷰 스크립트 단위 테스트."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _git(repo: Path, *args: str) -> str:
    git_bin = shutil.which("git")
    assert git_bin is not None
    proc = subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "sample-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat: initial app")
    return repo


def _make_fake_copilot(tmp_path: Path, *, stdout_text: str = "", exit_code: int = 0) -> tuple[Path, Path]:
    args_log = tmp_path / "copilot_args.json"
    script = tmp_path / "fake_copilot.py"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        f"open({str(args_log)!r}, 'w', encoding='utf-8').write(json.dumps(sys.argv[1:]))\n"
        f"sys.stdout.write({stdout_text!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script, args_log


@pytest.mark.unit
def test_initial_and_incremental_review_lifecycle(tmp_path: Path) -> None:
    from scripts.weekly_copilot_review import main, parse_review_metadata

    repo = _init_repo(tmp_path)
    review_md = "## 1. 주간 변경 요약\n\n- 초기 앱 추가\n\n## 2. 주요 지적 사항 (심각도순: High / Medium / Low)\n\n- 특이 결함 없음"
    fake_copilot, args_log = _make_fake_copilot(tmp_path, stdout_text=review_md)
    summary_file = tmp_path / "summary.md"

    rc = main(
        [
            "--repo-root",
            str(repo),
            "--copilot-bin",
            str(fake_copilot),
            "--date",
            "2026-12-07",
            "--step-summary",
            str(summary_file),
        ]
    )
    assert rc == 0

    first_review = repo / "docs" / "reviews" / "weekly" / "2026-12-07.md"
    latest_file = repo / "docs" / "reviews" / "LATEST.md"
    assert first_review.is_file()
    assert latest_file.is_file()
    assert "license: AGPL-3.0-only" in first_review.read_text(encoding="utf-8")
    assert "weekly/2026-12-07.md" in latest_file.read_text(encoding="utf-8")
    assert "2026-12-07" in summary_file.read_text(encoding="utf-8")

    # 읽기 전용 플래그가 정확히 전달되었는지 확인
    captured_args = json.loads(args_log.read_text(encoding="utf-8"))
    assert "--silent" in captured_args
    assert "--allow-tool=read" in captured_args
    assert "--deny-tool=write" in captured_args
    assert "--deny-tool=shell" in captured_args
    assert "--deny-tool=url" in captured_args
    assert "--deny-tool=memory" in captured_args

    # 첫 리뷰 커밋 후 제외 경로만 변경하면 다음 실행은 건너뛰어야 한다
    _git(repo, "add", "docs/reviews")
    _git(repo, "commit", "-m", "chore(reviews): add first weekly review")
    (repo / "docs" / "reports").mkdir(parents=True)
    (repo / "docs" / "reports" / "VERIFICATION_REPORT.md").write_text("report\n", encoding="utf-8")
    (repo / "notes.bak").write_text("quarantined\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: update excluded paths only")

    args_log.unlink()
    rc_skip = main(
        [
            "--repo-root",
            str(repo),
            "--copilot-bin",
            str(fake_copilot),
            "--date",
            "2026-12-14",
        ]
    )
    assert rc_skip == 0
    assert not args_log.exists()
    assert not (repo / "docs" / "reviews" / "weekly" / "2026-12-14.md").exists()

    # 실제 코드 변경 커밋을 추가하면 직전 head_commit 이후 변경만 리뷰하고 LATEST.md에 2주차가 누적된다
    (repo / "src" / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b + 1\n", encoding="utf-8")
    _git(repo, "add", "src/app.py")
    _git(repo, "commit", "-m", "fix: adjust add logic")

    rc_second = main(
        [
            "--repo-root",
            str(repo),
            "--copilot-bin",
            str(fake_copilot),
            "--date",
            "2026-12-14",
            "--model",
            "gpt-5",
        ]
    )
    assert rc_second == 0
    second_review = repo / "docs" / "reviews" / "weekly" / "2026-12-14.md"
    assert second_review.is_file()
    meta = parse_review_metadata(second_review.read_text(encoding="utf-8"))
    assert meta is not None
    assert meta["changed_files_count"] == 1
    assert meta["model"] == "gpt-5"
    latest_text = latest_file.read_text(encoding="utf-8")
    assert latest_text.index("2026-12-14") < latest_text.index("2026-12-07")


@pytest.mark.unit
def test_truncation_dry_run_full_snapshot_and_fail_closed(tmp_path: Path) -> None:
    from scripts.weekly_copilot_review import main, parse_review_metadata, truncate_utf8_lines

    text = "\n".join(f"line-{idx}-한글내용" for idx in range(200))
    clipped, orig_bytes, truncated, omitted = truncate_utf8_lines(text, max_bytes=300)
    assert truncated is True
    assert orig_bytes > 300
    assert omitted > 0
    assert "생략되었습니다" in clipped

    repo = _init_repo(tmp_path)
    fake_ok, args_log = _make_fake_copilot(tmp_path, stdout_text="## 1. 주간 변경 요약\n\n- 확인")

    # dry-run은 Copilot을 호출하지 않고 파일도 쓰지 않는다
    assert main(["--repo-root", str(repo), "--copilot-bin", str(fake_ok), "--dry-run"]) == 0
    assert not args_log.exists()
    assert not (repo / "docs" / "reviews").exists()

    # full-snapshot 모드 + 아주 작은 상한으로 절단 메타데이터 검증
    assert (
        main(
            [
                "--repo-root",
                str(repo),
                "--copilot-bin",
                str(fake_ok),
                "--mode",
                "full-snapshot",
                "--max-diff-bytes",
                "40",
                "--date",
                "2026-12-14",
            ]
        )
        == 0
    )
    meta = parse_review_metadata((repo / "docs" / "reviews" / "weekly" / "2026-12-14.md").read_text(encoding="utf-8"))
    assert meta is not None
    assert meta["review_mode"] == "full-snapshot"
    assert meta["diff_truncated"] is True

    # 빈 출력 또는 비정상 종료는 Fail-Closed 예외를 발생시켜야 한다
    fake_empty, _ = _make_fake_copilot(tmp_path, stdout_text="   ", exit_code=0)
    with pytest.raises(RuntimeError, match="비어 있습니다"):
        main(["--repo-root", str(repo), "--copilot-bin", str(fake_empty), "--mode", "full-snapshot"])

    fake_fail, _ = _make_fake_copilot(tmp_path, stdout_text="", exit_code=2)
    with pytest.raises(RuntimeError, match="종료 코드 2"):
        main(["--repo-root", str(repo), "--copilot-bin", str(fake_fail), "--mode", "full-snapshot"])


@pytest.mark.unit
def test_dry_run_against_real_media_orchestrator_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.weekly_copilot_review import main

    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert os.path.isdir(_ROOT / ".git")
    rc = main(["--repo-root", str(_ROOT), "--mode", "full-snapshot", "--dry-run"])
    assert rc == 0
