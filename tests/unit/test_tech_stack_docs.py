# ---
# title: test_tech_stack_docs
# description: scripts/generate_tech_stack_docs.py 정본 검증·GitHub 앵커 슬러그·경로 탈출 차단·릴리스 브랜치 금지·매니페스트 역방향 커버리지·코드 슬라이스 품질 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 기술 스택·공식 문서·오픈소스 원리 퍼머링크 생성기가 움직이는 릴리스 브랜치·경로 탈출·중복 세부 절·oss_repo 불일치·신규 의존성 누락·GitHub 앵커 깨짐·라이선스 헤더 지목을 오프라인에서 확정 차단하는지 보증한다.
# [동작] 임시 디렉터리에 정상/적대적 변조 catalog.json 및 매니페스트 픽스처를 만들어 validate_catalog(), _anchor_slug(), _validate_oss_slice_content(), _html_has_fragment() 및 실제 저장소 --check를 pytest로 검증한다.
# [확인] pytest -m unit tests/unit/test_tech_stack_docs.py 및 ruff check로 검증한다.
# [한계] 외부 사이트 실제 HTTP 통신 검증은 오프라인 단위 테스트 범위 밖이며 --verify-links 명령으로 별도 확인한다.
"""media-orchestrator 기술 스택 · 공식 문서 · 오픈소스 원리 추적 생성기 단위 테스트."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _sample_catalog() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "repo": "sample-repo",
        "license": "AGPL-3.0-only",
        "created_date": "2026-12-19",
        "updated_date": "2026-12-19",
        "overview_title": "Sample Tech Stack Hub",
        "overview_description": "Sample description",
        "related_docs": [],
        "domains": [
            {
                "id": "01-core",
                "filename": "01-core.md",
                "title": "01. Core",
                "summary": "Core summary",
            }
        ],
        "technologies": [
            {
                "id": "fastapi",
                "domain": "01-core",
                "name": "FastAPI",
                "version": "0.168.0",
                "category": "Web Framework",
                "role": "Async HTTP gateway",
                "official_doc_root": "https://fastapi.tiangolo.com/",
                "oss_repo": "https://github.com/fastapi/fastapi",
                "oss_ref": "0.168.0",
                "used_in": [{"path": "app.py", "note": "FastAPI app"}],
                "official_doc_topics": [
                    {
                        "topic": "Dependencies",
                        "url": "https://fastapi.tiangolo.com/tutorial/dependencies/",
                        "principle": "Recursive dependency injection graph resolution",
                    }
                ],
                "oss_traces": [
                    {
                        "label": "dependencies/utils.py",
                        "url": "https://github.com/fastapi/fastapi/blob/0.168.0/fastapi/dependencies/utils.py#L10-L40",
                        "principle": "Builds Dependant tree for FastAPI routes",
                    }
                ],
            }
        ],
    }


@pytest.mark.unit
def test_github_anchor_slug_preserves_double_hyphens() -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    heading = "Pydantic & Pydantic Settings (`2.14.4 · 2.16.4`)"
    assert tech_mod._anchor_slug(heading) == "pydantic--pydantic-settings-2144--2164"


@pytest.mark.unit
def test_generate_and_check_roundtrip_and_tamper_detection(tmp_path: Path) -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    (tmp_path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    tech_dir = tmp_path / "docs" / "tech-stack"
    tech_dir.mkdir(parents=True)
    catalog_path = tech_dir / "catalog.json"
    catalog_path.write_text(json.dumps(_sample_catalog(), ensure_ascii=False, indent=2), encoding="utf-8")

    assert tech_mod.main(["--catalog", str(catalog_path), "--out-dir", str(tech_dir), "--repo-root", str(tmp_path)]) == 0
    assert (tech_dir / "README.md").is_file()
    assert (tech_dir / "01-core.md").is_file()
    assert (
        tech_mod.main(
            ["--catalog", str(catalog_path), "--out-dir", str(tech_dir), "--repo-root", str(tmp_path), "--check"]
        )
        == 0
    )

    (tech_dir / "01-core.md").write_text("tampered\n", encoding="utf-8")
    assert (
        tech_mod.main(
            ["--catalog", str(catalog_path), "--out-dir", str(tech_dir), "--repo-root", str(tmp_path), "--check"]
        )
        == 1
    )


@pytest.mark.unit
def test_validation_rejects_moving_and_release_refs_and_short_spans(tmp_path: Path) -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    assert tech_mod._is_pinned_ref("REL_17_2")
    assert tech_mod._is_pinned_ref("RELEASE.2025-10-15T17-29-55Z")
    assert tech_mod._is_pinned_ref("v37.0")
    assert tech_mod._is_pinned_ref("a" * 40)
    for bad_ref in ("main", "master", "latest", "release/v2", "release-2.x", "2.x", "v2", "branch-1"):
        assert not tech_mod._is_pinned_ref(bad_ref)

    (tmp_path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    tech_dir = tmp_path / "docs" / "tech-stack"
    tech_dir.mkdir(parents=True)

    bad_moving = copy.deepcopy(_sample_catalog())
    bad_moving["technologies"][0]["oss_ref"] = "release-2.x"
    bad_moving["technologies"][0]["oss_traces"][0]["url"] = (
        "https://github.com/fastapi/fastapi/blob/release-2.x/fastapi/dependencies/utils.py#L10-L20"
    )
    errs = tech_mod.validate_catalog(bad_moving, tmp_path, tech_dir)
    assert any("oss_ref" in e for e in errs)
    assert any("움직이는 브랜치" in e for e in errs)

    bad_short = copy.deepcopy(_sample_catalog())
    bad_short["technologies"][0]["oss_traces"][0]["url"] = (
        "https://github.com/fastapi/fastapi/blob/0.168.0/fastapi/dependencies/utils.py#L10-L10"
    )
    assert any("줄 범위가 너무 짧음" in e for e in tech_mod.validate_catalog(bad_short, tmp_path, tech_dir))


@pytest.mark.unit
def test_validation_rejects_path_traversal_dir_dup_topic_and_repo_mismatch(tmp_path: Path) -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    (tmp_path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "subdir").mkdir()
    tech_dir = tmp_path / "docs" / "tech-stack"
    tech_dir.mkdir(parents=True)

    bad_trav = copy.deepcopy(_sample_catalog())
    bad_trav["technologies"][0]["used_in"][0]["path"] = "../../etc/hosts"
    assert any("탈출" in e for e in tech_mod.validate_catalog(bad_trav, tmp_path, tech_dir))

    bad_dir = copy.deepcopy(_sample_catalog())
    bad_dir["technologies"][0]["used_in"][0]["path"] = "subdir"
    assert any("실제 파일" in e for e in tech_mod.validate_catalog(bad_dir, tmp_path, tech_dir))

    bad_topic = copy.deepcopy(_sample_catalog())
    bad_topic["technologies"][0]["official_doc_topics"][0]["url"] = bad_topic["technologies"][0]["official_doc_root"]
    assert any("루트 주소와 동일" in e for e in tech_mod.validate_catalog(bad_topic, tmp_path, tech_dir))

    bad_repo = copy.deepcopy(_sample_catalog())
    bad_repo["technologies"][0]["oss_traces"][0]["url"] = (
        "https://github.com/other/repo/blob/v1.0.0/src/main.py#L10-L20"
    )
    assert any("선언된 oss_repo" in e for e in tech_mod.validate_catalog(bad_repo, tmp_path, tech_dir))

    bad_ref = copy.deepcopy(_sample_catalog())
    bad_ref["technologies"][0]["oss_traces"][0]["url"] = (
        "https://github.com/fastapi/fastapi/blob/0.100.0/fastapi/dependencies/utils.py#L10-L40"
    )
    assert any("oss_ref" in e and "불일치" in e for e in tech_mod.validate_catalog(bad_ref, tmp_path, tech_dir))


@pytest.mark.unit
def test_manifest_reverse_coverage_catches_missing_and_stale_entries(tmp_path: Path) -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    (tmp_path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies = ["uvicorn[standard]>=0.34.0", "fastapi>=0.115.0", "undoc-pkg>=1.0"]\n',
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"react": "^19.1.0"}}), encoding="utf-8")
    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "ci.yml").write_text("steps:\n  - uses: actions/checkout@v4\n", encoding="utf-8")
    tf_dir = tmp_path / "deploy" / "gcp"
    tf_dir.mkdir(parents=True)
    (tf_dir / "main.tf").write_text('provider { source = "hashicorp/google" }\n', encoding="utf-8")
    tech_dir = tmp_path / "docs" / "tech-stack"
    tech_dir.mkdir(parents=True)

    cat = _sample_catalog()
    cat["manifest_coverage"] = {
        "pyproject_files": ["pyproject.toml"],
        "package_json_files": ["package.json"],
        "workflow_dir": ".github/workflows",
        "terraform_dirs": ["deploy/gcp"],
        "ignore": {"actions": ["actions/checkout"]},
    }
    cat["technologies"][0]["tracks"] = {
        "python": ["uvicorn", "fastapi", "stale-pkg"],
        "npm": ["react"],
        "terraform_providers": ["hashicorp/google"],
    }
    errs = tech_mod.validate_catalog(cat, tmp_path, tech_dir)
    assert any("undoc-pkg" in e and "누락" in e for e in errs)
    assert any("stale-pkg" in e and "잔존" in e for e in errs)

    cat["technologies"][0]["tracks"]["python"] = ["uvicorn", "fastapi", "undoc-pkg"]
    assert tech_mod.validate_catalog(cat, tmp_path, tech_dir) == []


@pytest.mark.unit
def test_oss_slice_quality_and_html_fragment_checks() -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    lines = [
        "# SPDX-License-Identifier: Apache-2.0",
        "# Copyright contributors",
        "import os",
        "def build_app():",
        "    return 42",
        "    ",
    ]
    _, ok_lic, msg_lic = tech_mod._validate_oss_slice_content("https://example/a", lines, 1, 4)
    assert not ok_lic
    assert "라이선스 헤더" in msg_lic

    _, ok_good, _ = tech_mod._validate_oss_slice_content("https://example/a", lines, 3, 5)
    assert ok_good

    doc_lines = ["/**", " * Skips locked rows.", " */", "def skip_locked(): return True"]
    _, ok_jdoc, _ = tech_mod._validate_oss_slice_content("https://example/b", doc_lines, 1, 4)
    assert ok_jdoc

    html = '<h2 id="user-content-extensions">Ext</h2><dt id="psutil.Process.memory_info">mem</dt>'
    assert tech_mod._html_has_fragment(html, "extensions")
    assert tech_mod._html_has_fragment(html, "psutil.Process.memory_info")
    assert not tech_mod._html_has_fragment(html, "nonexistent-anchor")


@pytest.mark.unit
def test_pinned_ref_sources_catches_drift_and_sync_flag_repairs_it(tmp_path: Path) -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    old_sha = "a" * 40
    new_sha = "b" * 40
    (tmp_path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "ci.yml").write_text(f"repository: fastapi/fastapi\nref: {new_sha}\n", encoding="utf-8")
    tech_dir = tmp_path / "docs" / "tech-stack"
    tech_dir.mkdir(parents=True)

    cat = _sample_catalog()
    tech = cat["technologies"][0]
    tech["version"] = f"pinned SHA {old_sha[:12]}"
    tech["oss_ref"] = old_sha
    tech["official_doc_topics"][0]["url"] = f"https://github.com/fastapi/fastapi/blob/{old_sha}/README.md"
    tech["oss_traces"][0]["url"] = f"https://github.com/fastapi/fastapi/blob/{old_sha}/fastapi/app.py#L10-L20"
    tech["pinned_ref_sources"] = [
        {
            "path": ".github/workflows/ci.yml",
            "pattern": r"repository:\s*fastapi/fastapi\s*\n\s*ref:\s*([0-9a-f]{40})",
        }
    ]
    errs = tech_mod.validate_catalog(cat, tmp_path, tech_dir)
    assert any("oss_ref" in e and "불일치" in e for e in errs)
    assert any("단축 해시" in e for e in errs)
    assert any("official_doc_topics" in e and "불일치" in e for e in errs)
    assert any("oss_traces" in e and "불일치" in e for e in errs)

    catalog_path = tech_dir / "catalog.json"
    catalog_path.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")
    rc = tech_mod.main(
        [
            "--catalog",
            str(catalog_path),
            "--out-dir",
            str(tech_dir),
            "--repo-root",
            str(tmp_path),
            "--sync-pinned-refs",
        ]
    )
    assert rc == 0
    synced = json.loads(catalog_path.read_text(encoding="utf-8"))
    assert synced["technologies"][0]["oss_ref"] == new_sha
    assert new_sha[:12] in synced["technologies"][0]["version"]
    assert new_sha in synced["technologies"][0]["oss_traces"][0]["url"]
    assert tech_mod.validate_catalog(synced, tmp_path, tech_dir) == []


@pytest.mark.unit
def test_partition_link_failures_separates_rate_limit_warnings_from_hard_errors() -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    mixed = [
        ("https://docs.vllm.ai/en/latest/", "HTTP 429"),
        ("https://example.org/broken", "HTTP 404"),
        ("https://example.org/doc#missing", "HTML 내 #missing 앵커 없음"),
    ]
    hard_strict, warned_strict = tech_mod._partition_link_failures(mixed, warn_on_rate_limit=False)
    assert len(hard_strict) == 3
    assert warned_strict == []

    hard_warn, warned = tech_mod._partition_link_failures(mixed, warn_on_rate_limit=True)
    assert len(warned) == 1
    assert len(hard_warn) == 2


@pytest.mark.unit
def test_committed_repository_catalog_passes_check() -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    catalog_path = _ROOT / "docs" / "tech-stack" / "catalog.json"
    assert catalog_path.is_file(), f"정본 catalog.json이 누락되었습니다: {catalog_path}"
    assert tech_mod.main(["--check"]) == 0
