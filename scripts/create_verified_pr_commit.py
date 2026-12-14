#!/usr/bin/env python3
# ---
# title: create_verified_pr_commit
# description: GitHub GraphQL createCommitOnBranch로 서명 검증(Verified) 커밋을 원자적으로 생성해 대상 풀 리퀘스트 브랜치에 반영하는 도구
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-15'
# updated_date: '2026-12-15'
# ---
# [왜] main 브랜치에 커밋 서명 강제(required_signatures)가 걸려 있을 때 일반 git commit은 미서명 커밋을 만들어 병합을 막는다.
#   GitHub App 설치 토큰으로 GraphQL createCommitOnBranch를 호출하면 GitHub이 서버 측 서명(Verified) 커밋을 생성하고,
#   임시 스테이징 참조를 거쳐 대상 브랜치를 원자적으로 갱신해 열린 풀 리퀘스트가 자동 닫힘 없이 안전하게 갱신된다.
# [동작] git status --porcelain=v1 -z -uall로 허용 경로 내 추가·수정·삭제 파일만 수집·검증한 뒤
#   임시 참조(_staging/...) 생성 -> createCommitOnBranch 서명 커밋 생성 -> 대상 브랜치 참조 생성/갱신 -> 임시 참조 삭제 순으로 수행한다.
# [확인] tests/unit/test_create_verified_pr_commit.py 단위 테스트(모의 HTTP/GraphQL 서버·경로 주입 차단·정리 보장)와
#   ruff check, source-header lint로 검증한다.
# [한계] GraphQL 요청 페이로드 크기 한도 내 텍스트·리포트·설정 파일 커밋에 적합하며 대용량 바이너리 파일에는 사용하지 않는다.
"""GitHub GraphQL createCommitOnBranch 기반 서명 검증(Verified) 풀 리퀘스트 커밋 생성 도구."""
from __future__ import annotations

import argparse
import base64
import dataclasses
import json
import os
import re
import secrets
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
DEFAULT_API_URL = "https://api.github.com"
DEFAULT_GRAPHQL_URL = "https://api.github.com/graphql"
HTTP_TIMEOUT_SECONDS = 30

CREATE_COMMIT_MUTATION = """
mutation CreateVerifiedCommit($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) {
    commit {
      oid
      url
      signature {
        isValid
      }
    }
  }
}
"""


@dataclasses.dataclass(frozen=True)
class FileChanges:
    """허용 경로 내부에서 수집된 추가·수정 및 삭제 파일 목록."""

    additions: tuple[str, ...]
    deletions: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        return not self.additions and not self.deletions


@dataclasses.dataclass(frozen=True)
class CommitResult:
    """원자적 서명 커밋 생성 결과."""

    commit_created: bool
    commit_sha: str
    commit_verified: bool
    additions_count: int
    deletions_count: int


def _validate_https_url(url: str, *, allow_localhost_http: bool = False) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https" and parsed.netloc:
        return url.rstrip("/")
    if allow_localhost_http and parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}:
        return url.rstrip("/")
    msg = f"허용되지 않는 GitHub API URL입니다: {url}"
    raise ValueError(msg)


def _normalize_prefix(prefix: str) -> str:
    cleaned = prefix.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or ".." in cleaned.split("/"):
        msg = f"허용되지 않는 경로 접두사입니다: {prefix!r}"
        raise ValueError(msg)
    return cleaned


def _validate_rel_path(rel_path: str, allowed_prefixes: tuple[str, ...]) -> str:
    normalized = rel_path.replace("\\", "/")
    parts = normalized.split("/")
    if not normalized or normalized.startswith("/") or any(part in {"", ".", ".."} for part in parts):
        msg = f"안전하지 않은 상대 경로가 감지되었습니다: {rel_path!r}"
        raise ValueError(msg)
    for prefix in allowed_prefixes:
        bare = prefix.rstrip("/")
        if normalized == bare or normalized.startswith(f"{bare}/"):
            return normalized
    msg = f"허용 경로 외부 파일이 감지되었습니다: {rel_path!r}"
    raise ValueError(msg)


def _run_git(repo_root: Path, args: list[str]) -> bytes:
    git_bin = shutil.which("git")
    if not git_bin:
        msg = "git 실행 파일을 찾을 수 없습니다."
        raise RuntimeError(msg)
    proc = subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        msg = f"git {' '.join(args)} 실패 (종료 코드 {proc.returncode}): {err}"
        raise RuntimeError(msg)
    return proc.stdout


def collect_scoped_changes(repo_root: Path, allowed_prefixes: tuple[str, ...]) -> FileChanges:
    """git status --porcelain=v1 -z -uall로 허용 경로 내 변경 파일만 안전하게 수집한다."""
    raw = _run_git(repo_root, ["status", "--porcelain=v1", "-z", "-uall", "--", *allowed_prefixes])
    tokens = [tok.decode("utf-8") for tok in raw.split(b"\0") if tok]
    additions: list[str] = []
    deletions: list[str] = []
    idx = 0
    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        status = entry[:2]
        path_a = entry[3:]
        if status[0] in {"R", "C"} and idx < len(tokens):
            old_path = tokens[idx]
            idx += 1
            additions.append(_validate_rel_path(path_a, allowed_prefixes))
            if status[0] == "R":
                deletions.append(_validate_rel_path(old_path, allowed_prefixes))
            continue
        validated = _validate_rel_path(path_a, allowed_prefixes)
        if "D" in status:
            deletions.append(validated)
        else:
            additions.append(validated)
    return FileChanges(
        additions=tuple(sorted(set(additions))),
        deletions=tuple(sorted(set(deletions) - set(additions))),
    )


def _encode_additions(repo_root: Path, additions: tuple[str, ...]) -> list[dict[str, str]]:
    encoded: list[dict[str, str]] = []
    root_resolved = repo_root.resolve()
    for rel_path in additions:
        file_path = repo_root / rel_path
        if file_path.is_symlink() or not file_path.is_file():
            msg = f"일반 파일이 아니거나 심볼릭 링크입니다: {rel_path}"
            raise ValueError(msg)
        if root_resolved not in file_path.resolve().parents:
            msg = f"저장소 루트 외부 경로입니다: {rel_path}"
            raise ValueError(msg)
        content_b64 = base64.b64encode(file_path.read_bytes()).decode("ascii")
        encoded.append({"path": rel_path, "contents": content_b64})
    return encoded


class GitHubApiClient:
    """표준 라이브러리 urllib 기반 최소 GitHub REST/GraphQL 클라이언트."""

    def __init__(
        self,
        *,
        token: str,
        api_url: str = DEFAULT_API_URL,
        graphql_url: str = DEFAULT_GRAPHQL_URL,
        allow_localhost_http: bool = False,
    ) -> None:
        if not token:
            msg = "GitHub API 인증 토큰(GH_TOKEN 또는 GITHUB_TOKEN)이 비어 있습니다."
            raise ValueError(msg)
        self._token = token
        self._api_url = _validate_https_url(api_url, allow_localhost_http=allow_localhost_http)
        self._graphql_url = _validate_https_url(graphql_url, allow_localhost_http=allow_localhost_http)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "coralstay-verified-pr-commit/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def rest(self, method: str, path: str, payload: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        url = f"{self._api_url}{path}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers(), method=method)  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:  # noqa: S310
                body = resp.read().decode("utf-8")
                return int(resp.status), json.loads(body) if body.strip() else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            if exc.code == 404 and method in {"GET", "DELETE"}:
                return 404, {"message": err_body}
            msg = f"GitHub REST {method} {path} 실패 (HTTP {exc.code}): {err_body}"
            raise RuntimeError(msg) from exc

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        body_bytes = json.dumps({"query": query, "variables": variables}).encode("utf-8")
        req = urllib.request.Request(  # noqa: S310
            self._graphql_url,
            data=body_bytes,
            headers=self._headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:  # noqa: S310
                parsed = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            msg = f"GitHub GraphQL 요청 실패 (HTTP {exc.code}): {err_body}"
            raise RuntimeError(msg) from exc
        if parsed.get("errors"):
            msg = f"GitHub GraphQL 오류: {json.dumps(parsed['errors'], ensure_ascii=False)}"
            raise RuntimeError(msg)
        return dict(parsed.get("data") or {})


def _build_staging_branch(target_branch: str, suffix: str) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", target_branch).strip("-")
    safe_suffix = re.sub(r"[^A-Za-z0-9_-]+", "", suffix) or secrets.token_hex(4)
    return f"_staging/{safe_name}-{safe_suffix}"


def _update_or_create_branch_ref(client: GitHubApiClient, repo: str, branch: str, commit_sha: str) -> None:
    encoded_branch = urllib.parse.quote(branch, safe="/")
    status, _ = client.rest("GET", f"/repos/{repo}/git/ref/heads/{encoded_branch}")
    if status == 404:
        client.rest("POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit_sha})
    else:
        client.rest("PATCH", f"/repos/{repo}/git/refs/heads/{encoded_branch}", {"sha": commit_sha, "force": True})


def create_verified_commit_on_branch(
    *,
    client: GitHubApiClient,
    repo_root: Path,
    repo: str,
    branch: str,
    base_sha: str,
    headline: str,
    changes: FileChanges,
    staging_suffix: str,
) -> CommitResult:
    """임시 스테이징 참조 -> createCommitOnBranch -> 대상 브랜치 원자적 갱신 -> 임시 참조 삭제."""
    if changes.is_empty:
        return CommitResult(False, "", False, 0, 0)

    staging_branch = _build_staging_branch(branch, staging_suffix)
    encoded_staging = urllib.parse.quote(staging_branch, safe="/")
    file_changes: dict[str, Any] = {}
    if changes.additions:
        file_changes["additions"] = _encode_additions(repo_root, changes.additions)
    if changes.deletions:
        file_changes["deletions"] = [{"path": p} for p in changes.deletions]

    client.rest("POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{staging_branch}", "sha": base_sha})
    try:
        data = client.graphql(
            CREATE_COMMIT_MUTATION,
            {
                "input": {
                    "branch": {"repositoryNameWithOwner": repo, "branchName": staging_branch},
                    "message": {"headline": headline},
                    "fileChanges": file_changes,
                    "expectedHeadOid": base_sha,
                }
            },
        )
        commit_info = (data.get("createCommitOnBranch") or {}).get("commit") or {}
        commit_sha = str(commit_info.get("oid") or "")
        if not SHA40_RE.match(commit_sha):
            msg = f"유효한 커밋 SHA를 받지 못했습니다: {commit_info!r}"
            raise RuntimeError(msg)
        is_verified = bool((commit_info.get("signature") or {}).get("isValid"))
        _update_or_create_branch_ref(client, repo, branch, commit_sha)
        return CommitResult(True, commit_sha, is_verified, len(changes.additions), len(changes.deletions))
    finally:
        client.rest("DELETE", f"/repos/{repo}/git/refs/heads/{encoded_staging}")


def _write_github_output(output_path: Path | None, result: CommitResult) -> None:
    if output_path is None:
        return
    with output_path.open("a", encoding="utf-8") as handle:
        handle.write(f"commit_created={'true' if result.commit_created else 'false'}\n")
        handle.write(f"commit_sha={result.commit_sha}\n")
        handle.write(f"commit_verified={'true' if result.commit_verified else 'false'}\n")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="GitHub GraphQL createCommitOnBranch 서명 커밋 생성기")
    parser.add_argument("--repo-root", default=".", help="Git 저장소 루트 경로")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""), help="owner/name 형식 저장소")
    parser.add_argument("--branch", required=True, help="대상 풀 리퀘스트 브랜치 이름")
    parser.add_argument("--headline", required=True, help="커밋 메시지 제목")
    parser.add_argument("--allowed-prefix", action="append", required=True, help="커밋을 허용할 상대 경로 접두사(반복 지정 가능)")
    parser.add_argument("--base-sha", default="", help="부모 커밋 SHA (비우면 현재 HEAD 사용)")
    parser.add_argument("--staging-suffix", default=os.environ.get("GITHUB_RUN_ID", ""), help="임시 스테이징 브랜치 접미사")
    parser.add_argument("--github-output", default="", help="GitHub Actions GITHUB_OUTPUT 경로")
    parser.add_argument("--dry-run", action="store_true", help="API 호출 없이 수집된 변경 파일 요약만 출력")
    return parser.parse_args(argv)


def _validate_inputs(args: argparse.Namespace) -> tuple[Path, str, str, tuple[str, ...]]:
    repo_root = Path(args.repo_root).resolve()
    repo = str(args.repo).strip()
    branch = str(args.branch).strip()
    if not REPO_NAME_RE.match(repo):
        msg = f"유효하지 않은 --repo 형식입니다(owner/name 필요): {repo!r}"
        raise ValueError(msg)
    if not BRANCH_NAME_RE.match(branch) or branch.startswith("/") or ".." in branch:
        msg = f"유효하지 않은 --branch 이름입니다: {branch!r}"
        raise ValueError(msg)
    if not str(args.headline).strip():
        msg = "--headline 커밋 메시지가 비어 있습니다."
        raise ValueError(msg)
    prefixes = tuple(_normalize_prefix(p) for p in args.allowed_prefix)
    return repo_root, repo, branch, prefixes


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    repo_root, repo, branch, prefixes = _validate_inputs(args)
    changes = collect_scoped_changes(repo_root, prefixes)
    output_path = Path(args.github_output) if args.github_output else None
    if changes.is_empty:
        print(f"[verified-commit] 변경 파일 없음 (prefixes={list(prefixes)})")
        _write_github_output(output_path, CommitResult(False, "", False, 0, 0))
        return 0

    base_sha = args.base_sha.strip() or _run_git(repo_root, ["rev-parse", "HEAD"]).decode("utf-8").strip()
    if not SHA40_RE.match(base_sha):
        msg = f"유효하지 않은 base SHA입니다: {base_sha!r}"
        raise ValueError(msg)

    if args.dry_run:
        summary = {
            "repo": repo,
            "branch": branch,
            "base_sha": base_sha,
            "headline": args.headline.strip(),
            "additions": list(changes.additions),
            "deletions": list(changes.deletions),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        _write_github_output(output_path, CommitResult(False, "", False, len(changes.additions), len(changes.deletions)))
        return 0

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    api_url = os.environ.get("GITHUB_API_URL", DEFAULT_API_URL)
    graphql_url = os.environ.get("GITHUB_GRAPHQL_URL", DEFAULT_GRAPHQL_URL)
    client = GitHubApiClient(token=token, api_url=api_url, graphql_url=graphql_url)
    result = create_verified_commit_on_branch(
        client=client,
        repo_root=repo_root,
        repo=repo,
        branch=branch,
        base_sha=base_sha,
        headline=args.headline.strip(),
        changes=changes,
        staging_suffix=str(args.staging_suffix).strip(),
    )
    _write_github_output(output_path, result)
    print(
        f"[verified-commit] 완료: branch={branch} sha={result.commit_sha[:12]} "
        f"verified={result.commit_verified} +{result.additions_count}/-{result.deletions_count}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
