# ---
# title: test_create_verified_pr_commit
# description: scripts/create_verified_pr_commit.py 허용 경로 수집·경로 탈출 차단·원자적 GraphQL 서명 커밋·임시 참조 정리 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-15'
# updated_date: '2026-12-15'
# ---
# [왜] 주간 자동 풀 리퀘스트가 required_signatures(커밋 서명 강제)와 열린 풀 리퀘스트 자동 닫힘 위험 없이
#   허용된 디렉터리 파일만 원자적으로 커밋하는지 오프라인 단위 테스트로 보증한다.
# [동작] 임시 Git 저장소와 메모리 모의 GitHub 클라이언트를 이용해 파일 수집(추가·수정·삭제),
#   경로 탈출 차단, 신규/기존 브랜치 원자적 갱신, 오류 발생 시 임시 _staging 참조 삭제를 검증한다.
# [확인] pytest -v -m unit tests/unit/test_create_verified_pr_commit.py 및 ruff check로 검증한다.
# [한계] 실제 GitHub 서버 측 GPG 서명(Verified 배지) 부여는 원격 GitHub App 실행으로 병행 검증한다.
"""GitHub GraphQL createCommitOnBranch 서명 커밋 생성기 단위 테스트."""
from __future__ import annotations

import base64
import io
import json
import shutil
import subprocess
import sys
import unittest.mock as mock
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

NEW_COMMIT_SHA = "1" * 40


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


def _init_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "docs" / "reviews").mkdir(parents=True)
    (repo / "docs" / "reviews" / "LATEST.md").write_text("old\n", encoding="utf-8")
    (repo / "docs" / "reviews" / "obsolete.md").write_text("remove\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return repo, _git(repo, "rev-parse", "HEAD")


class _FakeGitHubClient:
    def __init__(self, *, existing_branch: bool = False, fail_graphql: bool = False) -> None:
        self.existing_branch = existing_branch
        self.fail_graphql = fail_graphql
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def rest(self, method: str, path: str, payload: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        self.calls.append((method, path, payload))
        if method == "GET" and path.endswith("/git/ref/heads/chore/weekly-copilot-review"):
            return (200, {"ref": "refs/heads/chore/weekly-copilot-review"}) if self.existing_branch else (404, {})
        if method == "POST":
            return 201, {"ref": (payload or {}).get("ref", "")}
        if method == "PATCH":
            return 200, {"object": {"sha": (payload or {}).get("sha", "")}}
        return 204, {}

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("GRAPHQL", query.strip().splitlines()[0], variables))
        if self.fail_graphql:
            msg = "GitHub GraphQL 오류: simulated failure"
            raise RuntimeError(msg)
        return {"createCommitOnBranch": {"commit": {"oid": NEW_COMMIT_SHA, "signature": {"isValid": True}}}}


class _FakeHttpResponse:
    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.status = status
        self._raw = io.BytesIO(json.dumps(body).encode("utf-8"))

    def read(self) -> bytes:
        return self._raw.read()

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


@pytest.mark.unit
def test_collect_scoped_changes_dry_run_and_validation(tmp_path: Path) -> None:
    from scripts.create_verified_pr_commit import GitHubApiClient, collect_scoped_changes, main

    repo, _ = _init_repo(tmp_path)
    gh_out = tmp_path / "empty_out.txt"
    assert (
        main(
            [
                "--repo-root",
                str(repo),
                "--repo",
                "coralstay/media-orchestrator",
                "--branch",
                "chore/weekly-copilot-review",
                "--headline",
                "chore: test",
                "--allowed-prefix",
                "docs/reviews/",
                "--github-output",
                str(gh_out),
            ]
        )
        == 0
    )
    assert "commit_created=false" in gh_out.read_text(encoding="utf-8")

    # 허용 경로 밖 변경(src/app.py)은 무시하고 허용 경로(docs/reviews/) 변경만 수집해야 한다
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "docs" / "reviews" / "LATEST.md").write_text("updated\n", encoding="utf-8")
    (repo / "docs" / "reviews" / "weekly").mkdir(parents=True)
    (repo / "docs" / "reviews" / "weekly" / "2026-12-15.md").write_text("# review\n", encoding="utf-8")
    (repo / "docs" / "reviews" / "obsolete.md").unlink()

    changes = collect_scoped_changes(repo, ("docs/reviews/",))
    assert changes.additions == ("docs/reviews/LATEST.md", "docs/reviews/weekly/2026-12-15.md")
    assert changes.deletions == ("docs/reviews/obsolete.md",)

    assert (
        main(
            [
                "--repo-root",
                str(repo),
                "--repo",
                "coralstay/media-orchestrator",
                "--branch",
                "chore/weekly-copilot-review",
                "--headline",
                "chore: dry run",
                "--allowed-prefix",
                "docs/reviews/",
                "--dry-run",
            ]
        )
        == 0
    )

    with pytest.raises(ValueError, match="--repo"):
        main(["--repo-root", str(repo), "--repo", "bad", "--branch", "chore/x", "--headline", "m", "--allowed-prefix", "docs/"])
    with pytest.raises(ValueError, match="경로 접두사"):
        main(["--repo-root", str(repo), "--repo", "a/b", "--branch", "chore/x", "--headline", "m", "--allowed-prefix", "../etc"])
    with pytest.raises(ValueError, match="GitHub API URL"):
        GitHubApiClient(token="tok", api_url="http://evil.example.com")


@pytest.mark.unit
def test_atomic_staging_verified_commit_for_new_and_existing_branch_and_cleanup(tmp_path: Path) -> None:
    from scripts.create_verified_pr_commit import (
        GitHubApiClient,
        collect_scoped_changes,
        create_verified_commit_on_branch,
    )

    repo, base_sha = _init_repo(tmp_path)
    (repo / "docs" / "reviews" / "LATEST.md").write_text("new-index\n", encoding="utf-8")
    changes = collect_scoped_changes(repo, ("docs/reviews/",))

    # 1) 신규 브랜치 생성 (404 -> POST) + GraphQL base64 검증 + staging 삭제 확인
    client_new = _FakeGitHubClient(existing_branch=False)
    res = create_verified_commit_on_branch(
        client=client_new,  # type: ignore[arg-type]
        repo_root=repo,
        repo="coralstay/media-orchestrator",
        branch="chore/weekly-copilot-review",
        base_sha=base_sha,
        headline="chore(reviews): verified test",
        changes=changes,
        staging_suffix="run123",
    )
    assert res.commit_created is True
    assert res.commit_sha == NEW_COMMIT_SHA
    assert res.commit_verified is True
    methods = [(m, p) for m, p, _ in client_new.calls]
    assert methods[0] == ("POST", "/repos/coralstay/media-orchestrator/git/refs")
    assert methods[1][0] == "GRAPHQL"
    assert methods[2] == ("GET", "/repos/coralstay/media-orchestrator/git/ref/heads/chore/weekly-copilot-review")
    assert methods[3] == ("POST", "/repos/coralstay/media-orchestrator/git/refs")
    assert methods[4][0] == "DELETE" and "_staging/" in methods[4][1]
    gql_vars = (client_new.calls[1][2] or {})["input"]
    encoded = gql_vars["fileChanges"]["additions"][0]["contents"]
    assert base64.b64decode(encoded).decode("utf-8") == "new-index\n"

    # 2) 기존 열린 PR 브랜치 원자적 갱신 (200 -> PATCH force=True, main 리셋 없음)
    client_existing = _FakeGitHubClient(existing_branch=True)
    res2 = create_verified_commit_on_branch(
        client=client_existing,  # type: ignore[arg-type]
        repo_root=repo,
        repo="coralstay/media-orchestrator",
        branch="chore/weekly-copilot-review",
        base_sha=base_sha,
        headline="chore(reviews): update existing pr",
        changes=changes,
        staging_suffix="run456",
    )
    assert res2.commit_verified is True
    patch_calls = [c for c in client_existing.calls if c[0] == "PATCH"]
    assert len(patch_calls) == 1
    assert patch_calls[0][2] == {"sha": NEW_COMMIT_SHA, "force": True}

    # 3) GraphQL 실패 시에도 임시 _staging 브랜치는 반드시 삭제되어야 한다
    client_fail = _FakeGitHubClient(fail_graphql=True)
    with pytest.raises(RuntimeError, match="GraphQL 오류"):
        create_verified_commit_on_branch(
            client=client_fail,  # type: ignore[arg-type]
            repo_root=repo,
            repo="coralstay/media-orchestrator",
            branch="chore/weekly-copilot-review",
            base_sha=base_sha,
            headline="chore(reviews): fail",
            changes=changes,
            staging_suffix="run789",
        )
    delete_calls = [c for c in client_fail.calls if c[0] == "DELETE"]
    assert len(delete_calls) == 1
    assert "_staging/" in delete_calls[0][1]

    # 4) 실제 GitHubApiClient의 HTTPS 헤더·GraphQL 응답 파싱 검증 (소켓 없이 모의 urlopen)
    api_client = GitHubApiClient(token="ghs_fake_unit_token")
    with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(200, {"data": {"ok": True}})) as patched:
        data = api_client.graphql("query { viewer { login } }", {})
    assert data == {"ok": True}
    sent_req = patched.call_args.args[0]
    assert sent_req.get_header("Authorization") == "Bearer ghs_fake_unit_token"
