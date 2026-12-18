#!/usr/bin/env python3
# ---
# title: generate_tech_stack_docs
# description: 기술 스택·공식 문서 세부 절·오픈소스 원리 퍼머링크 단일 정본(docs/tech-stack/catalog.json)에서 마크다운 허브를 결정론적으로 생성하고 정합성과 링크를 검증하는 CLI
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 애플리케이션·데이터·프론트엔드·인프라·지속적 통합·지속적 배포 전 기술의 공식 문서 세부 절과 오픈소스 구현 원리 링크를 수기로 관리하면 코드 경로 불일치·브랜치 이동에 따른 줄 번호 깨짐·문서 드리프트가 발생한다.
# [동작] docs/tech-stack/catalog.json을 단일 정본으로 읽어 스키마·로컬 코드 경로 실존·고정 태그/커밋 해시 퍼머링크 규격을 검사한 뒤 docs/tech-stack/README.md 및 영역별 마크다운 문서를 생성하거나(--check 시 바이트 단위 일치 검증, --verify-links 시 HTTP 200 및 원격 파일 줄 범위 실측)한다.
# [확인] tests/unit/test_tech_stack_docs.py 단위 테스트, python3 scripts/generate_tech_stack_docs.py --check, source-header lint --strict . 및 --verify-links 실행으로 검증한다.
# [한계] --verify-links는 외부 사이트의 일시적 속도 제한(HTTP 429)이나 봇 차단(HTTP 403)에 영향을 받을 수 있으므로 풀 리퀘스트 필수 게이트에서는 오프라인 --check를 실행하고 온라인 실측은 수동·주기 점검으로 분리한다.
"""기술 스택 · 공식 문서 세부 절 · 오픈소스 구현 원리 퍼머링크 생성 및 검증 CLI."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TECH_DIR = REPO_ROOT / "docs" / "tech-stack"
DEFAULT_CATALOG = DEFAULT_TECH_DIR / "catalog.json"

FORBIDDEN_MOVING_REFS: frozenset[str] = frozenset(
    {"main", "master", "head", "develop", "development", "trunk", "latest", "canary", "next"}
)
GITHUB_BLOB_RE = re.compile(
    r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/blob/(?P<ref>[^/]+)/(?P<path>[^#]+)(?:#L(?P<start>\d+)(?:-L(?P<end>\d+))?)?$"
)
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
VERSION_DIGIT_RE = re.compile(r"\d")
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
    """GitHub 마크다운 헤딩 앵커 슬러그를 생성한다."""
    lowered = text.strip().lower()
    cleaned = re.sub(r"[^\w\s-]", "", lowered, flags=re.UNICODE)
    return re.sub(r"\s+", "-", cleaned)


def _escape_cell(text: str) -> str:
    """마크다운 표 셀 안의 파이프·줄바꿈을 안전하게 이스케이프한다."""
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _is_pinned_ref(ref: str) -> bool:
    """움직이는 브랜치가 아닌 40자 커밋 해시 또는 버전 숫자 포함 태그만 허용한다."""
    if not ref or ref.lower() in FORBIDDEN_MOVING_REFS:
        return False
    return bool(SHA40_RE.match(ref) or VERSION_DIGIT_RE.search(ref))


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


def _validate_used_in(prefix: str, used_in: Any, repo_root: Path) -> list[str]:
    if not isinstance(used_in, list) or not used_in:
        return [f"{prefix}: used_in 항목이 최소 1개 이상 필요함"]
    errors: list[str] = []
    for item in used_in:
        rel_p = str(item.get("path", "")).strip()
        note = str(item.get("note", "")).strip()
        if not rel_p or not note:
            errors.append(f"{prefix}: used_in path/note 누락 ({item})")
        elif not (repo_root / rel_p).exists():
            errors.append(f"{prefix}: 저장소에 존재하지 않는 used_in 경로 ({rel_p})")
    return errors


def _validate_topics(prefix: str, topics: Any) -> list[str]:
    if not isinstance(topics, list) or not topics:
        return [f"{prefix}: official_doc_topics 항목이 최소 1개 이상 필요함"]
    return [
        f"{prefix}: official_doc_topics 필드 오류 ({topic})"
        for topic in topics
        if not (topic.get("topic") and topic.get("principle") and str(topic.get("url", "")).startswith("https://"))
    ]


def _validate_single_trace(prefix: str, trace: dict[str, Any]) -> list[str]:
    tr_url = str(trace.get("url", "")).strip()
    if not (trace.get("label") and trace.get("principle") and tr_url.startswith("https://")):
        return [f"{prefix}: oss_traces 필드 오류 ({trace})"]
    match = GITHUB_BLOB_RE.match(tr_url)
    if not match:
        return [f"{prefix}: oss_traces 주소는 고정 GitHub blob 퍼머링크 형식이어야 함 ({tr_url})"]
    errors: list[str] = []
    if not _is_pinned_ref(match.group("ref")):
        errors.append(f"{prefix}: 움직이는 브랜치 퍼머링크 금지 ({tr_url})")
    start_s, end_s = match.group("start"), match.group("end")
    if not start_s:
        errors.append(f"{prefix}: 오픈소스 퍼머링크에 줄 번호(#L...) 누락 ({tr_url})")
    elif end_s and int(end_s) < int(start_s):
        errors.append(f"{prefix}: 줄 범위 역전 ({tr_url})")
    return errors


def _validate_traces(prefix: str, traces: Any) -> list[str]:
    if not isinstance(traces, list) or not traces:
        return [f"{prefix}: oss_traces 항목이 최소 1개 이상 필요함"]
    errors: list[str] = []
    for trace in traces:
        errors.extend(_validate_single_trace(prefix, trace))
    return errors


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
        errors.append(f"{prefix}: oss_ref는 태그 또는 40자 커밋 해시여야 함 ({oss_ref})")
    errors.extend(_validate_used_in(prefix, tech.get("used_in"), repo_root))
    errors.extend(_validate_topics(prefix, tech.get("official_doc_topics")))
    errors.extend(_validate_traces(prefix, tech.get("oss_traces")))
    return errors


def validate_catalog(catalog: dict[str, Any], repo_root: Path, tech_dir: Path) -> list[str]:
    """정본 JSON의 스키마·로컬 경로 실존·고정 퍼머링크 규격을 오프라인으로 검증한다."""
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
        "- **자동 무결성 검증**: `python3 scripts/generate_tech_stack_docs.py --check` (로컬 코드 경로 실존 · 움직이는 브랜치 링크 금지 · 마크다운 1:1 일치 검증)",
        "- **외부 링크 실측 확인**: `python3 scripts/generate_tech_stack_docs.py --verify-links` (`HTTP 200` 및 오픈소스 원격 파일 줄 범위 확인)",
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


def _check_github_blob(url: str, match: re.Match[str], headers: dict[str, str], timeout: float) -> tuple[str, bool, str]:
    raw_url = (
        f"https://raw.githubusercontent.com/{match.group('owner')}/"
        f"{match.group('repo')}/{match.group('ref')}/{match.group('path')}"
    )
    req = urllib.request.Request(raw_url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            line_count = len(resp.read().decode("utf-8", errors="replace").splitlines())
    except urllib.error.HTTPError as exc:
        return url, False, f"raw HTTP {exc.code}"
    except Exception as exc:
        return url, False, f"raw 오류: {exc}"
    start_n = int(match.group("start") or 1)
    end_n = int(match.group("end") or start_n)
    if start_n < 1 or end_n > line_count:
        return url, False, f"줄 범위 초과(요청 L{start_n}-L{end_n}, 실제 {line_count}줄)"
    return url, True, f"200 OK (raw {line_count} lines, L{start_n}-L{end_n})"


def _check_http_url(url: str, headers: dict[str, str], timeout: float) -> tuple[str, bool, str]:
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, headers=headers, method=method)  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                code = int(resp.status)
                return url, 200 <= code < 400, f"{code} ({method})"
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code in (403, 405, 501):
                continue
            return url, False, f"HTTP {exc.code}"
        except Exception as exc:
            if method == "HEAD":
                continue
            return url, False, f"오류: {exc}"
    return url, False, "요청 실패"


def _check_single_url(url: str, timeout: float = 15.0) -> tuple[str, bool, str]:
    """단일 HTTPS URL의 응답 상태 및 GitHub 퍼머링크 줄 범위를 실측한다."""
    if urllib.parse.urlparse(url).scheme != "https":
        return url, False, "HTTPS 스킴 아님"
    headers = {"User-Agent": "coralstay-tech-stack-verifier/1.0"}
    blob_match = GITHUB_BLOB_RE.match(url)
    if blob_match:
        return _check_github_blob(url, blob_match, headers, timeout)
    return _check_http_url(url, headers, timeout)


def verify_links(catalog: dict[str, Any], workers: int = 12) -> tuple[int, list[tuple[str, str]]]:
    """정본 내 모든 외부 공식 문서 및 오픈소스 퍼머링크를 병렬 실측한다."""
    urls: list[str] = []
    seen: set[str] = set()
    for tech in catalog["technologies"]:
        candidates = [
            tech["official_doc_root"],
            tech["oss_repo"],
            *(t["url"] for t in tech["official_doc_topics"]),
            *(tr["url"] for tr in tech["oss_traces"]),
        ]
        for candidate in candidates:
            if candidate not in seen:
                seen.add(candidate)
                urls.append(candidate)

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_check_single_url, urls))
    failures = [(url, detail) for url, ok, detail in results if not ok]
    return len(urls), failures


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="기술 스택 정본 기반 마크다운 허브 생성·검증 도구")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG, help="catalog.json 경로")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_TECH_DIR, help="마크다운 출력 디렉터리")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="저장소 루트 경로")
    parser.add_argument("--check", action="store_true", help="정본 검증 및 커밋된 마크다운 1:1 일치 검사")
    parser.add_argument("--verify-links", action="store_true", help="외부 공식 문서 HTTP 200 및 GitHub 퍼머링크 줄 범위 실측")
    args = parser.parse_args(argv)

    if not args.catalog.is_file():
        print(f"[tech-stack] FAIL: 정본 파일 없음 ({args.catalog})", file=sys.stderr)
        return 1

    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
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
        total, failures = verify_links(catalog)
        if failures:
            for url, detail in failures:
                print(f"[tech-stack] LINK FAIL: {url} -> {detail}", file=sys.stderr)
            print(f"[tech-stack] FAIL: {len(failures)}/{total} 링크 검증 실패", file=sys.stderr)
            return 1
        print(f"[tech-stack] LINKS PASS: {total}/{total} 외부 공식 문서 및 오픈소스 퍼머링크 실측 통과")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
