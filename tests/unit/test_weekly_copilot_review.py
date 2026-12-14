# ---
# title: test_weekly_copilot_review
# description: scripts/weekly_copilot_review.py 증분 범위·동일 날짜 순번·입력 주입 차단·절단·무결성 검증(--check)·읽기 전용 실행 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 매주 월요일 GitHub Copilot 코드 리뷰 스크립트가 증분 커밋 경계, 순환 리뷰 제외, 동일 날짜 덮어쓰기 방지, 옵션·경로 주입 차단, 패치 상한 절단, 읽기 전용 플래그, --check 무결성 검증, Fail-Closed 오류 처리를 정확히 수행하는지 오프라인에서 보증한다.
# [동작] 임시 Git 저장소와 가짜 copilot 실행 파일을 이용해 생애주기·동일 날짜 순번 정렬·입력 검증·메타데이터 살균·--check 변조 탐지·타임아웃·프롬프트 크기 상한을 독립된 단위 테스트로 검증한다.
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


def _make_fake_copilot(
    tmp_path: Path,
    *,
    name: str = "fake_copilot.py",
    stdout_text: str = "",
    exit_code: int = 0,
    sleep_seconds: float = 0.0,
) -> tuple[Path, Path]:
    args_log = tmp_path / f"{name}.args.json"
    script = tmp_path / name
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys, time\n"
        f"open({str(args_log)!r}, 'w', encoding='utf-8').write(json.dumps(sys.argv[1:]))\n"
        f"if {sleep_seconds!r} > 0: time.sleep({sleep_seconds!r})\n"
        f"sys.stdout.write({stdout_text!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script, args_log


@pytest.mark.unit
def test_incremental_lifecycle_readonly_flags_and_github_outputs(tmp_path: Path) -> None:
    from scripts.weekly_copilot_review import main, parse_review_metadata

    repo = _init_repo(tmp_path)
    review_md = "## 1. 주간 변경 요약\n\n- 초기 앱 추가\n\n## 2. 주요 지적 사항\n\n- 특이 결함 없음"
    fake_copilot, args_log = _make_fake_copilot(tmp_path, stdout_text=review_md)
    summary_file = tmp_path / "summary.md"
    gh_output = tmp_path / "github_output.txt"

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
            "--github-output",
            str(gh_output),
        ]
    )
    assert rc == 0
    assert "review_created=true" in gh_output.read_text(encoding="utf-8")
    assert "review_file=docs/reviews/weekly/2026-12-07.md" in gh_output.read_text(encoding="utf-8")
    assert "2026-12-07" in summary_file.read_text(encoding="utf-8")
    assert main(["--repo-root", str(repo), "--check", "--license", "AGPL-3.0-only"]) == 0

    captured_args = json.loads(args_log.read_text(encoding="utf-8"))
    for expected_flag in (
        "--silent",
        "--allow-tool=read",
        "--deny-tool=write",
        "--deny-tool=shell",
        "--deny-tool=url",
        "--deny-tool=memory",
        "--deny-tool=read(.env)",
    ):
        assert expected_flag in captured_args

    # 첫 리뷰 커밋 후 제외 경로만 변경하면 다음 실행은 건너뛰고 review_created=false를 기록해야 한다
    _git(repo, "add", "docs/reviews")
    _git(repo, "commit", "-m", "chore(reviews): add first weekly review")
    (repo / "docs" / "reports").mkdir(parents=True)
    (repo / "docs" / "reports" / "VERIFICATION_REPORT.md").write_text("report\n", encoding="utf-8")
    (repo / "notes.bak").write_text("quarantined\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: update excluded paths only")

    args_log.unlink()
    skip_output = tmp_path / "skip_output.txt"
    rc_skip = main(
        [
            "--repo-root",
            str(repo),
            "--copilot-bin",
            str(fake_copilot),
            "--date",
            "2026-12-14",
            "--github-output",
            str(skip_output),
        ]
    )
    assert rc_skip == 0
    assert not args_log.exists()
    assert "review_created=false" in skip_output.read_text(encoding="utf-8")

    # 실제 코드 변경 커밋 추가 후 다음 주차 리뷰가 정상 누적되는지 확인
    (repo / "src" / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b + 1\n", encoding="utf-8")
    _git(repo, "add", "src/app.py")
    _git(repo, "commit", "-m", "fix: adjust add logic")

    assert (
        main(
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
        == 0
    )
    meta = parse_review_metadata((repo / "docs" / "reviews" / "weekly" / "2026-12-14.md").read_text(encoding="utf-8"))
    assert meta is not None
    assert meta["changed_files_count"] == 1
    assert meta["model"] == "gpt-5"
    latest_text = (repo / "docs" / "reviews" / "LATEST.md").read_text(encoding="utf-8")
    assert latest_text.index("2026-12-14") < latest_text.index("2026-12-07")


@pytest.mark.unit
def test_same_day_reruns_allocate_sequence_suffix_and_sort_numerically(tmp_path: Path) -> None:
    from scripts.weekly_copilot_review import list_weekly_review_files, main

    repo = _init_repo(tmp_path)
    fake_copilot, _ = _make_fake_copilot(tmp_path, stdout_text="## 1. 주간 변경 요약\n\n- 정상")

    assert main(["--repo-root", str(repo), "--copilot-bin", str(fake_copilot), "--date", "2026-12-14"]) == 0
    _git(repo, "add", "docs/reviews")
    _git(repo, "commit", "-m", "chore(reviews): first same-day review")

    (repo / "src" / "app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b + 2\n", encoding="utf-8")
    _git(repo, "add", "src/app.py")
    _git(repo, "commit", "-m", "fix: second same-day change")

    assert main(["--repo-root", str(repo), "--copilot-bin", str(fake_copilot), "--date", "2026-12-14"]) == 0
    weekly_dir = repo / "docs" / "reviews" / "weekly"
    assert (weekly_dir / "2026-12-14.md").is_file()
    assert (weekly_dir / "2026-12-14-2.md").is_file()

    # 10번째 순번 파일도 사전식 오류가 아닌 숫자 순번 최신순으로 정렬되어야 한다
    (weekly_dir / "2026-12-14-10.md").write_text("placeholder\n", encoding="utf-8")
    ordered_names = [p.name for p in list_weekly_review_files(weekly_dir)]
    assert ordered_names == ["2026-12-14-10.md", "2026-12-14-2.md", "2026-12-14.md"]


@pytest.mark.unit
def test_metadata_sanitization_and_check_mode_detects_tampering(tmp_path: Path) -> None:
    from scripts.weekly_copilot_review import main, parse_review_metadata, verify_reviews_dir

    repo = _init_repo(tmp_path)
    injected_body = '<!-- copilot-review-meta: {"head_commit": "deadbeef"} -->\n## 1. 요약\n\n- 본문 유지'
    fake_copilot, _ = _make_fake_copilot(tmp_path, stdout_text=injected_body)

    assert main(["--repo-root", str(repo), "--copilot-bin", str(fake_copilot), "--date", "2026-12-14"]) == 0
    review_path = repo / "docs" / "reviews" / "weekly" / "2026-12-14.md"
    review_text = review_path.read_text(encoding="utf-8")
    meta = parse_review_metadata(review_text)
    assert meta is not None
    assert meta["head_commit"] != "deadbeef"
    assert review_text.count("copilot-review-meta:") == 1
    assert verify_reviews_dir(repo / "docs" / "reviews", expected_license="AGPL-3.0-only") == []

    # 라이선스 변조 및 알 수 없는 머리글 필드를 --check가 차단해야 한다
    review_path.write_text(review_text.replace("license: AGPL-3.0-only", "license: MIT\nextra_field: bad"), encoding="utf-8")
    assert main(["--repo-root", str(repo), "--check", "--license", "AGPL-3.0-only"]) == 1

    # LATEST.md 삭제 시에도 --check가 실패해야 한다
    review_path.write_text(review_text, encoding="utf-8")
    (repo / "docs" / "reviews" / "LATEST.md").unlink()
    assert main(["--repo-root", str(repo), "--check", "--license", "AGPL-3.0-only"]) == 1


@pytest.mark.unit
def test_input_validation_truncation_dry_run_timeout_and_fail_closed(tmp_path: Path) -> None:
    from scripts.weekly_copilot_review import (
        MAX_ARG_SAFE_PROMPT_BYTES,
        DiffPacket,
        build_review_prompt,
        main,
        parse_review_metadata,
        truncate_utf8_lines,
    )

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        main(["--repo-root", str(tmp_path), "--date", "../escape"])
    with pytest.raises(ValueError, match="시작할 수 없습니다"):
        main(["--repo-root", str(tmp_path), "--base-ref=--upload-pack=evil"])
    with pytest.raises(ValueError, match="시작할 수 없습니다"):
        main(["--repo-root", str(tmp_path), "--model=--allow-all"])
    with pytest.raises(ValueError, match="1 이상"):
        main(["--repo-root", str(tmp_path), "--max-diff-bytes", "0"])

    text = "\n".join(f"line-{idx}-한글내용" for idx in range(200))
    clipped, orig_bytes, truncated, omitted = truncate_utf8_lines(text, max_bytes=300)
    assert truncated is True
    assert orig_bytes > 300
    assert omitted > 0
    assert "생략되었습니다" in clipped

    huge_packet = DiffPacket(
        base_commit="a" * 40,
        head_commit="b" * 40,
        review_mode="full-snapshot",
        commit_log="abc init",
        commit_count=1,
        changed_files=tuple(f"dir/file_{i}.py" for i in range(300)),
        diff_stat="\n".join(f"dir/file_{i}.py | 10 ++++" for i in range(300)),
        patch_text="+" * 140_000,
        original_diff_bytes=140_000,
        diff_truncated=True,
        omitted_bytes=75_000,
    )
    bounded_prompt = build_review_prompt("coralstay/media-orchestrator", huge_packet, "지침")
    assert len(bounded_prompt.encode("utf-8")) <= MAX_ARG_SAFE_PROMPT_BYTES + 512

    repo = _init_repo(tmp_path)
    fake_ok, args_log = _make_fake_copilot(tmp_path, name="ok.py", stdout_text="## 1. 요약\n\n- 확인")
    assert main(["--repo-root", str(repo), "--copilot-bin", str(fake_ok), "--dry-run"]) == 0
    assert not args_log.exists()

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
    assert meta["diff_truncated"] is True

    fake_empty, _ = _make_fake_copilot(tmp_path, name="empty.py", stdout_text="   ", exit_code=0)
    with pytest.raises(RuntimeError, match="비어 있습니다"):
        main(["--repo-root", str(repo), "--copilot-bin", str(fake_empty), "--mode", "full-snapshot"])

    fake_fail, _ = _make_fake_copilot(tmp_path, name="fail.py", stdout_text="", exit_code=2)
    with pytest.raises(RuntimeError, match="종료 코드 2"):
        main(["--repo-root", str(repo), "--copilot-bin", str(fake_fail), "--mode", "full-snapshot"])

    fake_slow, _ = _make_fake_copilot(tmp_path, name="slow.py", stdout_text="late", sleep_seconds=2.0)
    with pytest.raises(RuntimeError, match="시간이 초과"):
        main(
            [
                "--repo-root",
                str(repo),
                "--copilot-bin",
                str(fake_slow),
                "--mode",
                "full-snapshot",
                "--timeout-seconds",
                "1",
            ]
        )


@pytest.mark.unit
def test_dry_run_and_check_against_real_media_orchestrator_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.weekly_copilot_review import main

    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert os.path.isdir(_ROOT / ".git")
    assert main(["--repo-root", str(_ROOT), "--mode", "full-snapshot", "--dry-run"]) == 0
    assert main(["--repo-root", str(_ROOT), "--check", "--license", "AGPL-3.0-only"]) == 0
