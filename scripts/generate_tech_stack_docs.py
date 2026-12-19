#!/usr/bin/env python3
# ---
# title: generate_tech_stack_docs
# description: 기술 스택·공식 문서 세부 절·오픈소스 원리 퍼머링크 단일 정본(docs/tech-stack/catalog.json)에서 마크다운 허브를 결정론적으로 생성하고 매니페스트 역방향 커버리지·정합성·링크를 검증하는 CLI
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 애플리케이션·데이터·프론트엔드·인프라·지속적 통합·지속적 배포 전 기술의 공식 문서 세부 절과 오픈소스 구현 원리 링크를 수기로 관리하면 앵커 불일치·브랜치 이동·라이선스 헤더 지목·신규 의존성 누락 같은 드리프트가 발생한다.
# [동작] docs/tech-stack/catalog.json을 단일 정본으로 읽어 스키마·로컬 파일 실존 및 경로 탈출 차단·릴리스 브랜치 금지·oss_repo/oss_ref 교차 일치·공식 문서 세부 절 비중복·매니페스트/워크플로 역방향 커버리지를 검증하고 GitHub 슬러그 규격에 맞춰 마크다운을 생성한다(--check 시 1:1 일치 검증, --verify-links 시 HTTP 200·HTML #앵커·오픈소스 코드 슬라이스 품질 실측).
# [확인] tests/unit/test_tech_stack_docs.py 단위 테스트, python3 scripts/generate_tech_stack_docs.py --check, source-header lint --strict . 및 --verify-links 실행으로 검증한다.
# [한계] --verify-links는 외부 사이트 속도 제한(HTTP 429)이나 클라이언트 자바스크립트 전용 동적 앵커(verify_fragment=false 예외 대상)에 영향을 받을 수 있으므로 풀 리퀘스트 필수 게이트에서는 오프라인 --check를 실행하고 온라인 실측은 별도 실행한다.
"""기술 스택 · 공식 문서 세부 절 · 오픈소스 구현 원리 퍼머링크 생성 및 검증 CLI."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TECH_DIR = REPO_ROOT / "docs" / "tech-stack"
DEFAULT_CATALOG = DEFAULT_TECH_DIR / "catalog.json"

FORBIDDEN_MOVING_REFS: frozenset[str] = frozenset(
    {
        "main",
        "master",
        "head",
        "develop",
        "development",
        "trunk",
        "latest",
        "canary",
        "next",
        "stable",
        "beta",
        "alpha",
        "edge",
        "nightly",
    }
)
MOVING_REF_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:release|branch|maint|hotfix|feature|dev|support)[/_-]", re.IGNORECASE),
    re.compile(r"(?:\.x|-x|_x)$", re.IGNORECASE),
    re.compile(r"^v?\d+$", re.IGNORECASE),
)
GITHUB_BLOB_RE = re.compile(
    r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/blob/(?P<ref>[^/]+)/(?P<path>[^#]+)(?:#L(?P<start>\d+)(?:-L(?P<end>\d+))?)?$"
)
GITHUB_REPO_RE = re.compile(r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git|/.*)?$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX_SHA_TOKEN_RE = re.compile(r"\b([0-9a-f]{7,40})\b")
VERSION_DIGIT_RE = re.compile(r"\d")
LICENSE_HEADER_RE = re.compile(
    r"(?:spdx-license-identifier|copyright\b|licensed under|apache license|mit license|gnu general public|all rights reserved|permission is hereby granted)",
    re.IGNORECASE,
)
COMMENT_START_RE = re.compile(r"^\s*(?:/\*|//|#|--)")
COMMENT_ONLY_LINE_RE = re.compile(r"^\s*(?://|#|/\*|\*|\*/|--|$)")
MIN_OSS_SPAN_LINES = 3

GRADLE_COORD_RE = re.compile(r"""["']([a-zA-Z0-9_.-]+:[a-zA-Z0-9_.-]+)(?::[^"']*)?["']""")
ACTION_USE_RE = re.compile(r"^\s*-?\s*uses:\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+)@([^\s#]+)")
TF_PROVIDER_RE = re.compile(r'source\s*=\s*"([a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+)"')
QUOTED_STR_RE = re.compile(r'"[^"]*"|\'[^\']*\'')
MANIFEST_KINDS: tuple[str, ...] = ("gradle", "python", "npm", "actions", "terraform_providers")

TOP_LEVEL_REQUIRED_KEYS: tuple[str, ...] = (
    "schema_version",
    "repo",
    "license",
    "updated_date",
    "overview_title",
    "overview_description",
)
TECH_REQUIRED_FIELDS: tuple[str, ...] = (
    "id",
    "domain",
    "name",
    "version",
    "category",
    "role",
    "official_doc_root",
    "oss_repo",
    "oss_ref",
)


def _tech_heading(tech: dict[str, Any]) -> str:
    return f"{tech['name']} (`{tech['version']}`)"


def _anchor_slug(text: str) -> str:
    """GitHub 마크다운(github-slugger) 헤딩 앵커 슬러그를 생성한다."""
    lowered = text.strip().lower()
    cleaned = re.sub(r"[^\w\s-]", "", lowered, flags=re.UNICODE)
    return cleaned.replace(" ", "-")


def _escape_cell(text: str) -> str:
    """마크다운 표 셀 안의 파이프·줄바꿈을 안전하게 이스케이프한다."""
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _normalize_github_repo(url: str) -> str:
    match = GITHUB_REPO_RE.match(url.strip())
    if not match:
        return ""
    return f"{match.group('owner')}/{match.group('repo')}".lower()


def _is_pinned_ref(ref: str) -> bool:
    """움직이는 브랜치·릴리스 브랜치가 아닌 40자 커밋 해시 또는 고정 버전 태그만 허용한다."""
    if not ref or ref.lower() in FORBIDDEN_MOVING_REFS:
        return False
    if SHA40_RE.match(ref):
        return True
    if any(pat.search(ref) for pat in MOVING_REF_PATTERNS):
        return False
    return bool(VERSION_DIGIT_RE.search(ref))


def _validate_domains(domains: Any) -> tuple[set[str], list[str]]:
    if not isinstance(domains, list) or not domains:
        return set(), ["domains 목록이 비어 있습니다."]
    domain_ids: set[str] = set()
    filenames: set[str] = set()
    errors: list[str] = []
    for dom in domains:
        did = str(dom.get("id", "")).strip()
        fname = str(dom.get("filename", "")).strip()
        if not (did and fname and dom.get("title") and dom.get("summary")):
            errors.append(f"domain 필수 필드 누락: {dom}")
            continue
        if did in domain_ids:
            errors.append(f"중복 domain id: {did}")
        if fname in filenames or not fname.endswith(".md") or fname == "README.md":
            errors.append(f"허용되지 않는 domain filename: {fname}")
        domain_ids.add(did)
        filenames.add(fname)
    return domain_ids, errors


def _validate_used_in_item(prefix: str, item: Any, resolved_root: Path, seen: set[str]) -> str | None:
    if not isinstance(item, dict):
        return f"{prefix}: used_in 항목 형식 오류 ({item})"
    rel_p = str(item.get("path", "")).strip()
    note = str(item.get("note", "")).strip()
    if not rel_p or not note:
        return f"{prefix}: used_in path/note 누락 ({item})"
    rel_path = Path(rel_p)
    if rel_path.is_absolute() or ".." in rel_path.parts:
        return f"{prefix}: 저장소 외부 또는 상위 경로 탈출 used_in 금지 ({rel_p})"
    if rel_p in seen:
        return f"{prefix}: 중복 used_in 경로 ({rel_p})"
    seen.add(rel_p)
    target = (resolved_root / rel_path).resolve()
    try:
        target.relative_to(resolved_root)
    except ValueError:
        return f"{prefix}: 저장소 루트를 벗어나는 used_in 경로 ({rel_p})"
    if not target.exists():
        return f"{prefix}: 저장소에 존재하지 않는 used_in 경로 ({rel_p})"
    if not target.is_file():
        return f"{prefix}: used_in 경로는 디렉터리가 아닌 실제 파일이어야 함 ({rel_p})"
    return None


def _validate_used_in(prefix: str, used_in: Any, repo_root: Path) -> list[str]:
    if not isinstance(used_in, list) or not used_in:
        return [f"{prefix}: used_in 항목이 최소 1개 이상 필요함"]
    resolved_root = repo_root.resolve()
    seen: set[str] = set()
    errors: list[str] = []
    for item in used_in:
        err = _validate_used_in_item(prefix, item, resolved_root, seen)
        if err:
            errors.append(err)
    return errors


def _validate_topics(prefix: str, official_doc_root: str, topics: Any) -> list[str]:
    if not isinstance(topics, list) or not topics:
        return [f"{prefix}: official_doc_topics 항목이 최소 1개 이상 필요함"]
    root_norm = official_doc_root.strip().rstrip("/")
    seen_urls: set[str] = set()
    errors: list[str] = []
    for topic in topics:
        url = str(topic.get("url", "")).strip()
        if not (topic.get("topic") and topic.get("principle") and url.startswith("https://")):
            errors.append(f"{prefix}: official_doc_topics 필드 오류 ({topic})")
            continue
        url_norm = url.rstrip("/")
        if root_norm and url_norm == root_norm:
            errors.append(f"{prefix}: 공식 문서 세부 절 주소가 루트 주소와 동일함 ({url})")
        if url_norm in seen_urls:
            errors.append(f"{prefix}: 중복 official_doc_topics 주소 ({url})")
        seen_urls.add(url_norm)
        if "verify_fragment" in topic and not isinstance(topic["verify_fragment"], bool):
            errors.append(f"{prefix}: verify_fragment는 불리언이어야 함 ({topic})")
    return errors


def _validate_single_trace(prefix: str, trace: dict[str, Any]) -> tuple[re.Match[str] | None, list[str]]:
    tr_url = str(trace.get("url", "")).strip()
    if not (trace.get("label") and trace.get("principle") and tr_url.startswith("https://")):
        return None, [f"{prefix}: oss_traces 필드 오류 ({trace})"]
    match = GITHUB_BLOB_RE.match(tr_url)
    if not match:
        return None, [f"{prefix}: oss_traces 주소는 고정 GitHub blob 퍼머링크 형식이어야 함 ({tr_url})"]
    errors: list[str] = []
    if not _is_pinned_ref(match.group("ref")):
        errors.append(f"{prefix}: 움직이는 브랜치 퍼머링크 금지 ({tr_url})")
    start_s, end_s = match.group("start"), match.group("end")
    if not start_s:
        errors.append(f"{prefix}: 오픈소스 퍼머링크에 줄 번호(#L...) 누락 ({tr_url})")
    else:
        start_n = int(start_s)
        end_n = int(end_s) if end_s else start_n
        if end_n < start_n:
            errors.append(f"{prefix}: 줄 범위 역전 ({tr_url})")
        elif end_n - start_n + 1 < MIN_OSS_SPAN_LINES:
            errors.append(
                f"{prefix}: 오픈소스 퍼머링크 줄 범위가 너무 짧음(최소 {MIN_OSS_SPAN_LINES}줄 필요, 요청 L{start_n}-L{end_n}: {tr_url})"
            )
    return match, errors


def _validate_traces(prefix: str, oss_repo: str, oss_ref: str, traces: Any) -> list[str]:
    if not isinstance(traces, list) or not traces:
        return [f"{prefix}: oss_traces 항목이 최소 1개 이상 필요함"]
    expected_repo = _normalize_github_repo(oss_repo)
    seen_urls: set[str] = set()
    matched_own_repo = False
    errors: list[str] = []
    for trace in traces:
        tr_url = str(trace.get("url", "")).strip()
        if tr_url in seen_urls:
            errors.append(f"{prefix}: 중복 oss_traces 주소 ({tr_url})")
        seen_urls.add(tr_url)
        match, trace_errors = _validate_single_trace(prefix, trace)
        errors.extend(trace_errors)
        if match and expected_repo:
            trace_repo = f"{match.group('owner')}/{match.group('repo')}".lower()
            if trace_repo == expected_repo:
                matched_own_repo = True
                if oss_ref and match.group("ref") != oss_ref:
                    errors.append(
                        f"{prefix}: oss_traces 기준({match.group('ref')})이 oss_ref({oss_ref})와 불일치 ({tr_url})"
                    )
    if expected_repo and not matched_own_repo:
        errors.append(f"{prefix}: oss_traces에 선언된 oss_repo({oss_repo}) 추적 링크가 없음")
    return errors


def _extract_pinned_ref_from_source(
    prefix: str,
    src: Any,
    resolved_root: Path,
    default_repo: str,
) -> tuple[str, str, str | None]:
    if not isinstance(src, dict):
        return "", "", f"{prefix}: pinned_ref_sources 항목 형식 오류 ({src})"
    rel_p = str(src.get("path", "")).strip()
    pattern = str(src.get("pattern", "")).strip()
    if not rel_p or not pattern:
        return "", "", f"{prefix}: pinned_ref_sources path/pattern 누락 ({src})"
    target = (resolved_root / rel_p).resolve()
    try:
        target.relative_to(resolved_root)
    except ValueError:
        return "", "", f"{prefix}: pinned_ref_sources 경로 탈출 금지 ({rel_p})"
    if not target.is_file():
        return "", "", f"{prefix}: pinned_ref_sources 파일 없음 ({rel_p})"
    matches = re.findall(pattern, target.read_text(encoding="utf-8"))
    unique = {str(m).strip() for m in matches if str(m).strip()}
    if not unique:
        return "", "", f"{prefix}: pinned_ref_sources 패턴 미발견 ({rel_p})"
    if len(unique) > 1:
        return "", "", f"{prefix}: pinned_ref_sources 내 서로 다른 커밋 해시 혼재 ({rel_p}: {sorted(unique)})"
    target_repo = str(src.get("repo", "")).strip().lower() or default_repo
    return target_repo, next(iter(unique)), None


def _collect_expected_pinned_refs(
    prefix: str,
    tech: dict[str, Any],
    repo_root: Path,
) -> tuple[dict[str, str], list[str]]:
    sources = tech.get("pinned_ref_sources")
    if not sources:
        return {}, []
    if not isinstance(sources, list):
        return {}, [f"{prefix}: pinned_ref_sources는 목록이어야 함"]
    resolved_root = repo_root.resolve()
    default_repo = _normalize_github_repo(str(tech.get("oss_repo", "")))
    expected: dict[str, str] = {}
    errors: list[str] = []
    for src in sources:
        target_repo, ref, err = _extract_pinned_ref_from_source(prefix, src, resolved_root, default_repo)
        if err:
            errors.append(err)
            continue
        prev = expected.get(target_repo)
        if prev and prev != ref:
            errors.append(f"{prefix}: {target_repo} 워크플로 고정 커밋 해시 상호 불일치 ({prev} vs {ref})")
        else:
            expected[target_repo] = ref
    return expected, errors


def _check_blob_urls_ref(
    prefix: str,
    field_name: str,
    items: Any,
    expected_refs: dict[str, str],
) -> list[str]:
    if not isinstance(items, list):
        return []
    errors: list[str] = []
    for item in items:
        url = str(item.get("url", "")).strip()
        match = GITHUB_BLOB_RE.match(url)
        if not match:
            continue
        url_repo = f"{match.group('owner')}/{match.group('repo')}".lower()
        exp_ref = expected_refs.get(url_repo)
        if exp_ref and match.group("ref") != exp_ref:
            errors.append(
                f"{prefix}: {field_name} 퍼머링크 해시({match.group('ref')})가 워크플로 고정 해시({exp_ref})와 불일치 ({url})"
            )
    return errors


def _validate_pinned_ref_sources(prefix: str, tech: dict[str, Any], repo_root: Path) -> list[str]:
    expected_refs, errors = _collect_expected_pinned_refs(prefix, tech, repo_root)
    if not expected_refs:
        return errors
    own_repo = _normalize_github_repo(str(tech.get("oss_repo", "")))
    own_expected = expected_refs.get(own_repo)
    if own_expected:
        if str(tech.get("oss_ref", "")).strip() != own_expected:
            errors.append(
                f"{prefix}: 워크플로 고정 커밋 해시({own_expected})가 oss_ref({tech.get('oss_ref')})와 불일치 (--sync-pinned-refs 실행 필요)"
            )
        ver_str = str(tech.get("version", ""))
        hex_hit = HEX_SHA_TOKEN_RE.search(ver_str)
        if hex_hit and SHA40_RE.match(own_expected) and not own_expected.startswith(hex_hit.group(1).lower()):
            errors.append(
                f"{prefix}: version 표기({ver_str})의 단축 해시({hex_hit.group(1)})가 워크플로 고정 해시({own_expected[:12]})와 불일치"
            )
    errors.extend(_check_blob_urls_ref(prefix, "official_doc_topics", tech.get("official_doc_topics"), expected_refs))
    errors.extend(_check_blob_urls_ref(prefix, "oss_traces", tech.get("oss_traces"), expected_refs))
    return errors


def _replace_blob_ref_for_repo(url: str, expected_refs: dict[str, str]) -> str:
    match = GITHUB_BLOB_RE.match(url)
    if not match:
        return url
    url_repo = f"{match.group('owner')}/{match.group('repo')}".lower()
    new_ref = expected_refs.get(url_repo)
    if not new_ref or match.group("ref") == new_ref:
        return url
    return url.replace(f"/blob/{match.group('ref')}/", f"/blob/{new_ref}/", 1)


def _sync_tech_pinned_refs(tech: dict[str, Any], repo_root: Path) -> tuple[int, list[str]]:
    tid = str(tech.get("id", "unknown"))
    expected_refs, errors = _collect_expected_pinned_refs(f"sync({tid})", tech, repo_root)
    if errors or not expected_refs:
        return 0, errors
    changes = 0
    own_repo = _normalize_github_repo(str(tech.get("oss_repo", "")))
    own_expected = expected_refs.get(own_repo)
    if own_expected and tech.get("oss_ref") != own_expected:
        tech["oss_ref"] = own_expected
        changes += 1
    if own_expected and SHA40_RE.match(own_expected):
        ver_str = str(tech.get("version", ""))
        hex_hit = HEX_SHA_TOKEN_RE.search(ver_str)
        if hex_hit and not own_expected.startswith(hex_hit.group(1).lower()):
            tech["version"] = ver_str.replace(hex_hit.group(1), own_expected[: len(hex_hit.group(1))], 1)
            changes += 1
    for field in ("official_doc_topics", "oss_traces"):
        for item in tech.get(field, []):
            old_url = str(item.get("url", ""))
            new_url = _replace_blob_ref_for_repo(old_url, expected_refs)
            if new_url != old_url:
                item["url"] = new_url
                changes += 1
    return changes, []


def sync_pinned_refs(catalog: dict[str, Any], repo_root: Path) -> tuple[int, list[str]]:
    """워크플로·설정 파일의 고정 커밋 해시를 읽어 catalog.json의 oss_ref·버전·퍼머링크를 동기화한다."""
    total_changes = 0
    all_errors: list[str] = []
    for tech in catalog.get("technologies", []):
        changes, errors = _sync_tech_pinned_refs(tech, repo_root)
        total_changes += changes
        all_errors.extend(errors)
    return total_changes, all_errors


def _validate_tech(
    idx: int,
    tech: dict[str, Any],
    domain_ids: set[str],
    tech_ids: set[str],
    repo_root: Path,
) -> list[str]:
    tid = str(tech.get("id", "")).strip()
    prefix = f"technologies[{idx}]({tid or 'unknown'})"
    errors = [f"{prefix}: 필수 필드 누락 ({f})" for f in TECH_REQUIRED_FIELDS if not str(tech.get(f, "")).strip()]
    if tid in tech_ids:
        errors.append(f"{prefix}: 중복 기술 id ({tid})")
    tech_ids.add(tid)
    if tech.get("domain") not in domain_ids:
        errors.append(f"{prefix}: 알 수 없는 domain ({tech.get('domain')})")
    errors.extend(
        f"{prefix}: {uf}는 https:// 주소여야 함 ({tech.get(uf)})"
        for uf in ("official_doc_root", "oss_repo")
        if str(tech.get(uf, "")).strip() and not str(tech.get(uf, "")).startswith("https://")
    )
    oss_ref = str(tech.get("oss_ref", "")).strip()
    if oss_ref and not _is_pinned_ref(oss_ref):
        errors.append(f"{prefix}: oss_ref는 고정 태그 또는 40자 커밋 해시여야 함 ({oss_ref})")
    errors.extend(_validate_used_in(prefix, tech.get("used_in"), repo_root))
    errors.extend(_validate_topics(prefix, str(tech.get("official_doc_root", "")), tech.get("official_doc_topics")))
    errors.extend(_validate_traces(prefix, str(tech.get("oss_repo", "")), oss_ref, tech.get("oss_traces")))
    errors.extend(_validate_pinned_ref_sources(prefix, tech, repo_root))
    return errors


def _validate_heading_slugs(technologies: list[dict[str, Any]]) -> list[str]:
    seen: dict[str, set[str]] = {}
    errors: list[str] = []
    for tech in technologies:
        dom = str(tech.get("domain", ""))
        slug = _anchor_slug(_tech_heading(tech))
        dom_seen = seen.setdefault(dom, set())
        if slug in dom_seen:
            errors.append(f"domain({dom}) 내 중복 헤딩 앵커 슬러그 충돌: #{slug} ({tech.get('id')})")
        dom_seen.add(slug)
    return errors


def _extract_gradle_coords(repo_root: Path, rel_paths: list[str]) -> tuple[set[str], list[str]]:
    coords: set[str] = set()
    errors: list[str] = []
    for rel in rel_paths:
        path = repo_root / rel
        if not path.is_file():
            errors.append(f"manifest_coverage gradle_files 경로 없음: {rel}")
            continue
        for match in GRADLE_COORD_RE.finditer(path.read_text(encoding="utf-8")):
            coords.add(match.group(1))
    return coords, errors


def _extract_toml_pkg_names(chunk: str) -> set[str]:
    pkgs: set[str] = set()
    for match in re.finditer(r"""["']([^"']+)["']""", chunk):
        spec = match.group(1).strip()
        if spec.startswith("{"):
            continue
        pkg = re.split(r"[><=~!\[\s;@]", spec, maxsplit=1)[0].strip().lower()
        if pkg:
            pkgs.add(pkg)
    return pkgs


def _parse_single_pyproject(path: Path) -> set[str]:
    deps: set[str] = set()
    section = ""
    in_list = False
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            in_list = False
            continue
        if section not in ("project", "project.optional-dependencies", "dependency-groups"):
            continue
        if not in_list:
            is_proj_deps = section == "project" and re.match(r"^dependencies\s*=\s*\[", line)
            is_group_deps = section != "project" and re.match(r"^[A-Za-z0-9_.-]+\s*=\s*\[", line)
            if not (is_proj_deps or is_group_deps):
                continue
            in_list = True
            rest = line.split("[", 1)[1]
        else:
            rest = line
        deps.update(_extract_toml_pkg_names(rest))
        if "]" in QUOTED_STR_RE.sub("", rest):
            in_list = False
    return deps


def _extract_pyproject_deps(repo_root: Path, rel_paths: list[str]) -> tuple[set[str], list[str]]:
    deps: set[str] = set()
    errors: list[str] = []
    for rel in rel_paths:
        path = repo_root / rel
        if not path.is_file():
            errors.append(f"manifest_coverage pyproject_files 경로 없음: {rel}")
            continue
        deps.update(_parse_single_pyproject(path))
    return deps, errors


def _extract_npm_deps(repo_root: Path, rel_paths: list[str]) -> tuple[set[str], list[str]]:
    deps: set[str] = set()
    errors: list[str] = []
    for rel in rel_paths:
        path = repo_root / rel
        if not path.is_file():
            errors.append(f"manifest_coverage package_json_files 경로 없음: {rel}")
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for sec in ("dependencies", "devDependencies"):
            deps.update(str(k) for k in data.get(sec, {}))
    return deps, errors


def _extract_workflow_actions(repo_root: Path, wf_dir_rel: str) -> tuple[set[str], list[str]]:
    if not wf_dir_rel:
        return set(), []
    wf_dir = repo_root / wf_dir_rel
    if not wf_dir.is_dir():
        return set(), [f"manifest_coverage workflow_dir 경로 없음: {wf_dir_rel}"]
    actions: set[str] = set()
    for wf in sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml")):
        for line in wf.read_text(encoding="utf-8").splitlines():
            match = ACTION_USE_RE.match(line)
            if match:
                actions.add(match.group(1))
    return actions, []


def _extract_terraform_providers(repo_root: Path, tf_dirs: list[str]) -> tuple[set[str], list[str]]:
    providers: set[str] = set()
    errors: list[str] = []
    for rel in tf_dirs:
        tf_dir = repo_root / rel
        if not tf_dir.is_dir():
            errors.append(f"manifest_coverage terraform_dirs 경로 없음: {rel}")
            continue
        for tf_file in sorted(tf_dir.glob("*.tf")):
            for match in TF_PROVIDER_RE.finditer(tf_file.read_text(encoding="utf-8")):
                providers.add(match.group(1))
    return providers, errors


def _collect_declared_tracks(technologies: list[dict[str, Any]]) -> dict[str, set[str]]:
    tracked: dict[str, set[str]] = {k: set() for k in MANIFEST_KINDS}
    for tech in technologies:
        raw_tracks = tech.get("tracks")
        if not isinstance(raw_tracks, dict):
            continue
        for kind in MANIFEST_KINDS:
            items = raw_tracks.get(kind, [])
            if isinstance(items, list):
                tracked[kind].update(
                    str(v).strip().lower() if kind == "python" else str(v).strip()
                    for v in items
                    if str(v).strip()
                )
    return tracked


def _validate_manifest_kind(kind: str, actual: set[str], tracked: set[str], ignored: set[str]) -> list[str]:
    errors: list[str] = []
    overlap = sorted(tracked & ignored)
    if overlap:
        errors.append(f"manifest_coverage({kind}): tracks와 ignore에 중복 등록됨: {overlap}")
    covered = tracked | ignored
    missing = sorted(actual - covered)
    if missing:
        errors.append(f"manifest_coverage({kind}): 실제 매니페스트 항목이 catalog.json에서 누락됨: {missing}")
    stale = sorted(covered - actual)
    if stale:
        errors.append(f"manifest_coverage({kind}): 저장소에서 제거된 항목이 catalog.json에 잔존함: {stale}")
    return errors


def _validate_manifest_coverage(catalog: dict[str, Any], repo_root: Path) -> list[str]:
    cfg = catalog.get("manifest_coverage")
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["manifest_coverage는 JSON 객체여야 합니다."]
    errors: list[str] = []
    actual_map: dict[str, set[str]] = {}
    extractors = (
        ("gradle", _extract_gradle_coords(repo_root, list(cfg.get("gradle_files", [])))),
        ("python", _extract_pyproject_deps(repo_root, list(cfg.get("pyproject_files", [])))),
        ("npm", _extract_npm_deps(repo_root, list(cfg.get("package_json_files", [])))),
        ("actions", _extract_workflow_actions(repo_root, str(cfg.get("workflow_dir", "")).strip())),
        ("terraform_providers", _extract_terraform_providers(repo_root, list(cfg.get("terraform_dirs", [])))),
    )
    for kind, (items, ext_errors) in extractors:
        actual_map[kind] = items
        errors.extend(ext_errors)

    tracked_map = _collect_declared_tracks(catalog["technologies"])
    ignore_cfg = cfg.get("ignore", {}) if isinstance(cfg.get("ignore"), dict) else {}
    for kind in MANIFEST_KINDS:
        raw_ign = ignore_cfg.get(kind, [])
        ignored = {
            str(v).strip().lower() if kind == "python" else str(v).strip()
            for v in raw_ign
            if str(v).strip()
        }
        errors.extend(_validate_manifest_kind(kind, actual_map[kind], tracked_map[kind], ignored))
    return errors


def validate_catalog(catalog: dict[str, Any], repo_root: Path, tech_dir: Path) -> list[str]:
    """정본 JSON의 스키마·로컬 파일 실존·고정 퍼머링크·매니페스트 커버리지를 오프라인 검증한다."""
    errors = [f"최상위 필수 필드 누락: {k}" for k in TOP_LEVEL_REQUIRED_KEYS if not catalog.get(k)]
    domain_ids, dom_errors = _validate_domains(catalog.get("domains"))
    errors.extend(dom_errors)
    errors.extend(
        f"related_docs 경로가 존재하지 않음: {rel.get('path', '')}"
        for rel in catalog.get("related_docs", [])
        if not str(rel.get("path", "")).strip() or not (tech_dir / str(rel.get("path", "")).strip()).resolve().exists()
    )
    technologies = catalog.get("technologies")
    if not isinstance(technologies, list) or not technologies:
        errors.append("technologies 목록이 비어 있습니다.")
        return errors
    tech_ids: set[str] = set()
    for idx, tech in enumerate(technologies):
        errors.extend(_validate_tech(idx, tech, domain_ids, tech_ids, repo_root))
    errors.extend(_validate_heading_slugs(technologies))
    errors.extend(_validate_manifest_coverage(catalog, repo_root))
    return errors


def _frontmatter(title: str, description: str, license_id: str, created_date: str, updated_date: str) -> str:
    safe_desc = description.replace("'", "''")
    return "\n".join(
        [
            "---",
            f"title: {title}",
            f"description: '{safe_desc}'",
            "authors: [coralstay]",
            f"license: {license_id}",
            "status: draft",
            f"created_date: '{created_date}'",
            f"updated_date: '{updated_date}'",
            "---",
        ]
    )


def render_overview(catalog: dict[str, Any]) -> str:
    """docs/tech-stack/README.md(1페이지 전체 기술 지도)를 렌더링한다."""
    repo = str(catalog["repo"])
    license_id = str(catalog["license"])
    created_date = str(catalog.get("created_date", catalog["updated_date"]))
    updated_date = str(catalog["updated_date"])
    domains: list[dict[str, Any]] = catalog["domains"]
    technologies: list[dict[str, Any]] = catalog["technologies"]

    total_topics = sum(len(t["official_doc_topics"]) for t in technologies)
    total_traces = sum(len(t["oss_traces"]) for t in technologies)
    domain_map = {d["id"]: d for d in domains}

    lines = [
        _frontmatter(
            str(catalog["overview_title"]),
            str(catalog["overview_description"]),
            license_id,
            created_date,
            updated_date,
        ),
        "",
        f"# {catalog['overview_title']}",
        "",
        f"이 디렉터리는 `{repo}` 저장소의 **애플리케이션 · 데이터 · 프론트엔드 · 인프라 · 지속적 통합(CI) · 지속적 배포(CD)** 전 기술 스택을 **우리 코드 → 공식 문서 루트 → 공식 문서 세부 절 → 오픈소스 구현 원리·예시(고정 커밋/태그 퍼머링크)** 4단계로 추적하는 단일 정본 허브입니다.",
        "",
        f"- **단일 정본 데이터**: [`catalog.json`](catalog.json) (총 **{len(technologies)}종 기술** · 공식 문서 세부 절 **{total_topics}건** · 오픈소스 고정 퍼머링크 **{total_traces}건**)",
        "- **자동 무결성 검증**: `python3 scripts/generate_tech_stack_docs.py --check` (로컬 코드 파일 실존 · 움직이는 브랜치 금지 · 매니페스트 역방향 커버리지 · GitHub 앵커 및 마크다운 1:1 일치 검증)",
        "- **외부 링크 실측 확인**: `python3 scripts/generate_tech_stack_docs.py --verify-links` (`HTTP 200` · HTML `#앵커` 실존 · 오픈소스 코드 슬라이스 품질 검증)",
        *[f"- **연계 문서**: [{rel['label']}]({rel['path']})" for rel in catalog.get("related_docs", [])],
        "",
        "---",
        "",
        "## 1. 영역별 상세 추적 문서",
        "",
        "| 영역 문서 | 포함 기술 수 | 다루는 범위 |",
        "| :--- | ---: | :--- |",
        *[
            f"| [{_escape_cell(dom['title'])}]({dom['filename']}) | "
            f"{sum(1 for t in technologies if t['domain'] == dom['id'])} | {_escape_cell(dom['summary'])} |"
            for dom in domains
        ],
        "",
        "---",
        "",
        "## 2. 전체 기술 스택 한눈에 보기",
        "",
        "| 영역 | 기술 | 버전 / 고정 기준 | 역할 요약 | 공식 문서 | 상세 추적 카드 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for dom in domains:
        dom_techs = [t for t in technologies if t["domain"] == dom["id"]]
        for tech in dom_techs:
            card_link = f"{dom['filename']}#{_anchor_slug(_tech_heading(tech))}"
            dom_short = domain_map[tech["domain"]]["title"]
            lines.append(
                f"| {_escape_cell(dom_short)} | **{_escape_cell(tech['name'])}** | `{_escape_cell(tech['version'])}` | "
                f"{_escape_cell(tech['role'])} | [공식 문서]({tech['official_doc_root']}) | [원리·오픈소스 추적]({card_link}) |"
            )

    lines.append("")
    return "\n".join(lines)


def _render_tech_card(tech: dict[str, Any]) -> list[str]:
    return [
        "",
        "---",
        "",
        f"## {tech['name']} (`{tech['version']}`)",
        "",
        f"- **분류 · 역할**: `{tech['category']}` — {tech['role']}",
        f"- **공식 문서 루트**: [{tech['official_doc_root']}]({tech['official_doc_root']})",
        f"- **오픈소스 저장소 (고정 기준 `{tech['oss_ref']}`)**: [{tech['oss_repo']}]({tech['oss_repo']})",
        "",
        "### 우리 저장소 사용 위치",
        "",
        "| 파일 경로 | 적용 내용 |",
        "| :--- | :--- |",
        *[f"| [`{item['path']}`](../../{item['path']}) | {_escape_cell(item['note'])} |" for item in tech["used_in"]],
        "",
        "### 공식 문서 세부 기술 절",
        "",
        "| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |",
        "| :--- | :--- | :--- |",
        *[
            f"| **{_escape_cell(topic['topic'])}** | [바로가기]({topic['url']}) | {_escape_cell(topic['principle'])} |"
            for topic in tech["official_doc_topics"]
        ],
        "",
        "### 오픈소스 구현 원리 · 예시 추적",
        "",
        "| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |",
        "| :--- | :--- | :--- |",
        *[
            f"| **{_escape_cell(trace['label'])}** | [소스 코드 보기]({trace['url']}) | {_escape_cell(trace['principle'])} |"
            for trace in tech["oss_traces"]
        ],
    ]


def render_domain_doc(catalog: dict[str, Any], domain: dict[str, Any]) -> str:
    """개별 영역의 상세 기술 추적 마크다운 문서를 렌더링한다."""
    repo = str(catalog["repo"])
    license_id = str(catalog["license"])
    created_date = str(catalog.get("created_date", catalog["updated_date"]))
    updated_date = str(catalog["updated_date"])
    dom_techs = [t for t in catalog["technologies"] if t["domain"] == domain["id"]]

    lines = [
        _frontmatter(
            f"{repo} 기술 스택 추적 — {domain['title']}",
            str(domain["summary"]),
            license_id,
            created_date,
            updated_date,
        ),
        "",
        f"# {domain['title']} (`{repo}`)",
        "",
        "> 상위 지도: [`docs/tech-stack/README.md`](README.md) · 단일 정본: [`catalog.json`](catalog.json)",
        "",
        f"{domain['summary']}",
        "",
        "## 목차",
        "",
        *[
            f"- [{tech['name']} (`{tech['version']}` — {tech['category']})](#{_anchor_slug(_tech_heading(tech))})"
            for tech in dom_techs
        ],
    ]
    for tech in dom_techs:
        lines.extend(_render_tech_card(tech))
    lines.append("")
    return "\n".join(lines)


def build_expected_files(catalog: dict[str, Any]) -> dict[str, str]:
    """정본으로부터 생성되어야 하는 전체 마크다운 파일 맵을 반환한다."""
    files: dict[str, str] = {"README.md": render_overview(catalog)}
    for dom in catalog["domains"]:
        files[str(dom["filename"])] = render_domain_doc(catalog, dom)
    return files


def _validate_oss_slice_content(url: str, lines: list[str], start_n: int, end_n: int) -> tuple[str, bool, str]:
    line_count = len(lines)
    if start_n < 1 or end_n > line_count:
        return url, False, f"줄 범위 초과(요청 L{start_n}-L{end_n}, 실제 {line_count}줄)"
    slice_lines = lines[start_n - 1 : end_n]
    if line_count >= MIN_OSS_SPAN_LINES and len(slice_lines) < MIN_OSS_SPAN_LINES:
        return url, False, f"오픈소스 코드 슬라이스가 너무 짧음(L{start_n}-L{end_n}, 최소 {MIN_OSS_SPAN_LINES}줄)"
    if slice_lines and COMMENT_START_RE.match(slice_lines[0]):
        head_text = "\n".join(slice_lines[:5])
        if LICENSE_HEADER_RE.search(head_text):
            return url, False, f"라이선스 헤더로 시작하는 퍼머링크(L{start_n}: {slice_lines[0].strip()[:60]})"
    if all(COMMENT_ONLY_LINE_RE.match(ln) for ln in slice_lines):
        return url, False, f"주석 또는 공백만 포함하는 퍼머링크(L{start_n}-L{end_n})"
    return url, True, f"200 OK (raw {line_count} lines, L{start_n}-L{end_n})"


_HOST_LOCKS_GUARD = threading.Lock()
_HOST_LOCKS: dict[str, threading.Lock] = {}


def _get_host_lock(host: str) -> threading.Lock:
    with _HOST_LOCKS_GUARD:
        lock = _HOST_LOCKS.get(host)
        if lock is None:
            lock = threading.Lock()
            _HOST_LOCKS[host] = lock
        return lock


def _request_headers(url: str) -> dict[str, str]:
    headers = {"User-Agent": "coralstay-tech-stack-verifier/1.0 (+https://github.com/coralstay)"}
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token and host in ("github.com", "raw.githubusercontent.com", "api.github.com"):
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _check_github_blob(url: str, match: re.Match[str], timeout: float) -> tuple[str, bool, str]:
    raw_url = (
        f"https://raw.githubusercontent.com/{match.group('owner')}/"
        f"{match.group('repo')}/{match.group('ref')}/{match.group('path')}"
    )
    headers = _request_headers(raw_url)
    host_lock = _get_host_lock("raw.githubusercontent.com")
    lines: list[str] | None = None
    for attempt in range(3):
        req = urllib.request.Request(raw_url, headers=headers, method="GET")
        try:
            with host_lock, urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                lines = resp.read().decode("utf-8", errors="replace").splitlines()
            break
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt < 2:
                time.sleep(_retry_delay_seconds(exc, attempt))
                continue
            return url, False, f"raw HTTP {exc.code}"
        except Exception as exc:
            return url, False, f"raw 오류: {exc}"
    if lines is None:
        return url, False, "raw 요청 실패"
    start_n = int(match.group("start") or 1)
    end_n = int(match.group("end") or start_n)
    return _validate_oss_slice_content(url, lines, start_n, end_n)


def _html_has_fragment(html: str, fragment: str) -> bool:
    variants = {fragment, urllib.parse.unquote(fragment)}
    for variant in variants:
        if not variant:
            continue
        esc = re.escape(variant)
        pat = rf"""(?:id|name)=["'](?:user-content-)?{esc}["']|href=["']#{esc}["']"""
        if re.search(pat, html, re.IGNORECASE):
            return True
    return False


def _retry_delay_seconds(exc: urllib.error.HTTPError, attempt: int = 0) -> float:
    header = exc.headers.get("Retry-After") if exc.headers else None
    if header and header.strip().isdigit():
        return max(1.0, min(8.0, float(header.strip())))
    return 2.0 if attempt == 0 else 5.0


def _try_http_method(
    url: str,
    method: str,
    headers: dict[str, str],
    timeout: float,
    fragment: str,
) -> tuple[str, tuple[str, bool, str] | None]:
    host_lock = _get_host_lock((urllib.parse.urlparse(url).hostname or "").lower())
    for attempt in range(3):
        req = urllib.request.Request(url, headers=headers, method=method)  # noqa: S310
        try:
            with host_lock, urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                code = int(resp.status)
                if not (200 <= code < 400):
                    return "done", (url, False, f"HTTP {code} ({method})")
                if fragment:
                    html = resp.read().decode("utf-8", errors="replace")
                    if not _html_has_fragment(html, fragment):
                        return "done", (url, False, f"HTML 내 #{fragment} 앵커 없음 (최종 URL: {resp.geturl()})")
                return "done", (url, True, f"{code} ({method})")
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt < 2:
                time.sleep(_retry_delay_seconds(exc, attempt))
                continue
            if method == "HEAD" and exc.code in (403, 405, 501):
                return "fallback", None
            return "done", (url, False, f"HTTP {exc.code}")
        except Exception as exc:
            if method == "HEAD":
                return "fallback", None
            return "done", (url, False, f"오류: {exc}")
    return "done", (url, False, "요청 실패")


def _check_http_url(
    url: str,
    headers: dict[str, str],
    timeout: float,
    check_fragment: bool = True,
) -> tuple[str, bool, str]:
    parsed = urllib.parse.urlparse(url)
    fragment = parsed.fragment if check_fragment else ""
    methods: tuple[str, ...] = ("GET",) if fragment else ("HEAD", "GET")
    for method in methods:
        status, result = _try_http_method(url, method, headers, timeout, fragment)
        if status == "done" and result is not None:
            return result
    return url, False, "요청 실패"


def _check_single_target(target: tuple[str, bool], timeout: float = 15.0) -> tuple[str, bool, str]:
    """단일 HTTPS URL의 응답 상태, HTML #앵커 및 GitHub 퍼머링크 코드 슬라이스를 실측한다."""
    url, check_fragment = target
    if urllib.parse.urlparse(url).scheme != "https":
        return url, False, "HTTPS 스킴 아님"
    blob_match = GITHUB_BLOB_RE.match(url)
    if blob_match and blob_match.group("start"):
        return _check_github_blob(url, blob_match, timeout)
    return _check_http_url(url, _request_headers(url), timeout, check_fragment=check_fragment)


def verify_links(catalog: dict[str, Any], workers: int = 12) -> tuple[int, list[tuple[str, str]]]:
    """정본 내 모든 외부 공식 문서 및 오픈소스 퍼머링크를 병렬 실측한다."""
    targets: dict[str, bool] = {}
    for tech in catalog["technologies"]:
        targets.setdefault(tech["official_doc_root"], True)
        targets.setdefault(tech["oss_repo"], True)
        for topic in tech["official_doc_topics"]:
            flag = bool(topic.get("verify_fragment", True))
            targets[topic["url"]] = targets.get(topic["url"], False) or flag
        for trace in tech["oss_traces"]:
            targets.setdefault(trace["url"], True)

    target_list = list(targets.items())
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_check_single_target, target_list))
    failures = [(url, detail) for url, ok, detail in results if not ok]
    return len(target_list), failures


def _verify_generated_files(out_dir: Path, expected: dict[str, str]) -> list[str]:
    mismatches: list[str] = []
    for fname, content in expected.items():
        target = out_dir / fname
        if not target.is_file():
            mismatches.append(f"누락된 생성 문서: {target}")
        elif target.read_text(encoding="utf-8") != content:
            mismatches.append(f"정본과 불일치: {target}")
    if out_dir.is_dir():
        mismatches.extend(
            f"정본에 없는 잉여 마크다운 파일: {existing}"
            for existing in sorted(out_dir.glob("*.md"))
            if existing.name not in expected
        )
    return mismatches


def _sync_or_check_files(out_dir: Path, expected: dict[str, str], tech_count: int, check_only: bool) -> int:
    if check_only:
        mismatches = _verify_generated_files(out_dir, expected)
        if mismatches:
            for item in mismatches:
                print(f"[tech-stack] FAIL: {item}", file=sys.stderr)
            return 1
        print(f"[tech-stack] PASS: {tech_count}종 기술 · {len(expected)}개 문서 정본 1:1 일치 및 오프라인 계약 통과")
        return 0
    out_dir.mkdir(parents=True, exist_ok=True)
    for fname, content in expected.items():
        (out_dir / fname).write_text(content, encoding="utf-8")
    print(f"[tech-stack] GENERATED: {len(expected)}개 문서 ({tech_count}종 기술)")
    return 0


def _apply_pinned_ref_sync(catalog: dict[str, Any], catalog_path: Path, repo_root: Path) -> int:
    changes, sync_errors = sync_pinned_refs(catalog, repo_root)
    if sync_errors:
        for err in sync_errors:
            print(f"[tech-stack] SYNC ERROR: {err}", file=sys.stderr)
        return 1
    if changes:
        catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[tech-stack] SYNCED: 워크플로 고정 커밋 해시 {changes}건 동기화 ({catalog_path})")
    return 0


def _partition_link_failures(
    failures: list[tuple[str, str]],
    warn_on_rate_limit: bool,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    if not warn_on_rate_limit:
        return failures, []
    hard: list[tuple[str, str]] = []
    warned: list[tuple[str, str]] = []
    for url, detail in failures:
        if "HTTP 429" in detail:
            warned.append((url, detail))
        else:
            hard.append((url, detail))
    return hard, warned


def _run_verify_links(catalog: dict[str, Any], warn_on_rate_limit: bool) -> int:
    total, failures = verify_links(catalog)
    hard_failures, rate_limited = _partition_link_failures(failures, warn_on_rate_limit)
    for url, detail in rate_limited:
        print(f"[tech-stack] LINK WARN (rate-limited): {url} -> {detail}")
    if hard_failures:
        for url, detail in hard_failures:
            print(f"[tech-stack] LINK FAIL: {url} -> {detail}", file=sys.stderr)
        print(f"[tech-stack] FAIL: {len(hard_failures)}/{total} 링크 검증 실패", file=sys.stderr)
        return 1
    suffix = f" (외부 속도 제한 경고 {len(rate_limited)}건)" if rate_limited else ""
    print(f"[tech-stack] LINKS PASS: {total - len(rate_limited)}/{total} 외부 공식 문서·HTML 앵커 및 오픈소스 코드 슬라이스 실측 통과{suffix}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="기술 스택 정본 기반 마크다운 허브 생성·검증 도구")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG, help="catalog.json 경로")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_TECH_DIR, help="마크다운 출력 디렉터리")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="저장소 루트 경로")
    parser.add_argument("--check", action="store_true", help="정본 검증 및 커밋된 마크다운 1:1 일치 검사")
    parser.add_argument(
        "--sync-pinned-refs",
        action="store_true",
        help="워크플로·설정 파일의 고정 커밋 해시를 catalog.json에 자동 동기화한 뒤 문서를 재생성",
    )
    parser.add_argument("--verify-links", action="store_true", help="외부 공식 문서 HTTP 200·HTML #앵커 및 오픈소스 코드 슬라이스 실측")
    parser.add_argument(
        "--warn-on-rate-limit",
        action="store_true",
        help="재시도 후에도 남는 외부 HTTP 429 속도 제한은 경고로 기록하고 404·앵커 누락·코드 슬라이스 결함만 실패 처리",
    )
    args = parser.parse_args(argv)

    if not args.catalog.is_file():
        print(f"[tech-stack] FAIL: 정본 파일 없음 ({args.catalog})", file=sys.stderr)
        return 1

    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    if args.sync_pinned_refs and _apply_pinned_ref_sync(catalog, args.catalog, args.repo_root) != 0:
        return 1
    errors = validate_catalog(catalog, args.repo_root, args.out_dir)
    if errors:
        for err in errors:
            print(f"[tech-stack] ERROR: {err}", file=sys.stderr)
        return 1

    expected = build_expected_files(catalog)
    rc = _sync_or_check_files(args.out_dir, expected, len(catalog["technologies"]), args.check)
    if rc != 0:
        return rc

    if args.verify_links:
        return _run_verify_links(catalog, args.warn_on_rate_limit)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
