# ---
# title: test_tech_stack_docs
# description: scripts/generate_tech_stack_docs.py 정본 검증·고정 퍼머링크 규격·로컬 경로 실존·마크다운 1:1 무결성 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-19'
# updated_date: '2026-12-19'
# ---
# [왜] 기술 스택·공식 문서·오픈소스 원리 퍼머링크 문서 생성기가 움직이는 브랜치 링크·줄 번호 누락·삭제된 코드 경로·수동 변조를 오프라인에서 확정 차단하는지 보증한다.
# [동작] 임시 디렉터리에 정상/오류 catalog.json 픽스처를 만들어 validate_catalog() 및 main(--check)의 통과·실패 분기를 pytest로 검증하고, 실제 저장소 정본의 --check 통과도 확인한다.
# [확인] pytest -m unit tests/unit/test_tech_stack_docs.py 및 ruff check로 검증한다.
# [한계] 외부 사이트 HTTP 200 실측은 오프라인 단위 테스트 범위 밖이며 --verify-links 명령으로 별도 확인한다.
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
                        "url": "https://github.com/fastapi/fastapi/blob/0.168.0/fastapi/dependencies/utils.py#L1-L40",
                        "principle": "Builds Dependant tree for FastAPI routes",
                    }
                ],
            }
        ],
    }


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
def test_validation_rejects_moving_ref_missing_lines_and_missing_local_path(tmp_path: Path) -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    (tmp_path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    tech_dir = tmp_path / "docs" / "tech-stack"
    tech_dir.mkdir(parents=True)

    bad_moving = copy.deepcopy(_sample_catalog())
    bad_moving["technologies"][0]["oss_ref"] = "main"
    bad_moving["technologies"][0]["oss_traces"][0]["url"] = (
        "https://github.com/fastapi/fastapi/blob/main/fastapi/dependencies/utils.py#L1-L20"
    )
    errs = tech_mod.validate_catalog(bad_moving, tmp_path, tech_dir)
    assert any("oss_ref" in e for e in errs)
    assert any("움직이는 브랜치" in e for e in errs)

    bad_lines = copy.deepcopy(_sample_catalog())
    bad_lines["technologies"][0]["oss_traces"][0]["url"] = (
        "https://github.com/fastapi/fastapi/blob/0.168.0/fastapi/dependencies/utils.py"
    )
    errs_lines = tech_mod.validate_catalog(bad_lines, tmp_path, tech_dir)
    assert any("줄 번호" in e for e in errs_lines)

    bad_path = copy.deepcopy(_sample_catalog())
    bad_path["technologies"][0]["used_in"][0]["path"] = "missing/file.py"
    errs_path = tech_mod.validate_catalog(bad_path, tmp_path, tech_dir)
    assert any("존재하지 않는 used_in" in e for e in errs_path)


@pytest.mark.unit
def test_committed_repository_catalog_passes_check() -> None:
    from scripts import generate_tech_stack_docs as tech_mod

    catalog_path = _ROOT / "docs" / "tech-stack" / "catalog.json"
    assert catalog_path.is_file(), f"정본 catalog.json이 누락되었습니다: {catalog_path}"
    assert tech_mod.main(["--check"]) == 0
