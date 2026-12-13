# ---
# title: test_architecture_fitness
# description: Python판 ArchUnit 아키텍처 피트니스 테스트(계층 의존 방향·Tarjan 순환 탐지·테스트 마커 감사·팬아웃 상한)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Java의 ArchUnit처럼 파이썬에서도 계층 간 금지 의존성(예: document-core가 FastAPI/SQLAlchemy/Celery를 import하거나
#   gateway-fastapi가 worker-document를 직접 import하는 위반), 순환 의존성(SCC), 테스트 계층 마커 누락을
#   코드 레벨에서 기계적으로 차단해 아키텍처 성숙도를 유지한다.
#   참고: 『만들면서 배우는 클린아키텍처』, 『소프트웨어 아키텍처 The Hard Parts』(Fitness Functions),
#   『Building Evolutionary Architectures』, engineering-baselines/arch-fitness.py.
# [동작] 모든 소스·테스트 파이썬 파일을 ast.parse로 스캔해 ARCH-01(계층 경계), ARCH-02(Tarjan SCC 순환 0건),
#   ARCH-03(모든 테스트 함수 층 마커 의무), ARCH-04(모듈 팬아웃 상한)를 단언한다.
# [확인] make test-arch (.venv/bin/pytest -m arch) 실행으로 검증한다.
# [한계] importlib.import_module 문자열 동적 임포트는 정적 AST 스캔 범위 밖이다.
"""Python판 ArchUnit — AST 기반 계층 의존성·순환 의존·테스트 계층 경계 피트니스 테스트."""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path
from typing import Final

import pytest

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

PACKAGE_ROOTS: Final[dict[str, Path]] = {
    "media_contracts": REPO_ROOT / "contracts/src/media_contracts",
    "document_core": REPO_ROOT / "document-core/src/document_core",
    "media_platform": REPO_ROOT / "platform/src/media_platform",
    "gateway_fastapi": REPO_ROOT / "gateway-fastapi/src/gateway_fastapi",
    "document_worker": REPO_ROOT / "worker-document/src/document_worker",
}

FORBIDDEN_DEPENDENCIES: Final[dict[str, frozenset[str]]] = {  # ---- 1
    "media_contracts": frozenset(
        {
            "document_core",
            "media_platform",
            "gateway_fastapi",
            "document_worker",
            "fastapi",
            "celery",
            "sqlalchemy",
            "redis",
            "minio",
            "google.cloud",
        }
    ),
    "document_core": frozenset(
        {
            "media_platform",
            "gateway_fastapi",
            "document_worker",
            "fastapi",
            "celery",
            "sqlalchemy",
            "redis",
            "minio",
            "alembic",
        }
    ),
    "media_platform": frozenset(
        {
            "document_core",
            "gateway_fastapi",
            "document_worker",
            "fastapi",
            "celery",
        }
    ),
    "gateway_fastapi": frozenset(
        {
            "document_worker",
            "document_core",
            "pymupdf",
            "fitz",
            "pypdf",
        }
    ),
    "document_worker": frozenset(
        {
            "gateway_fastapi",
            "fastapi",
            "uvicorn",
        }
    ),
}

VALID_LAYER_MARKERS: Final[frozenset[str]] = frozenset(
    {"unit", "arch", "slice", "contract", "integration", "e2e", "nfr", "mutation"}
)
MAX_INTERNAL_FANOUT: Final[int] = 12


def _iter_module_imports(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    return imported


def _module_name_from_path(pkg_name: str, pkg_root: Path, py_file: Path) -> str:
    rel = py_file.relative_to(pkg_root).with_suffix("")
    parts = [pkg_name, *(p for p in rel.parts if p != "__init__")]
    return ".".join(parts)


def _tarjan_strongly_connected_components(graph: dict[str, set[str]]) -> list[list[str]]:  # ---- 2
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def strongconnect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for neighbor in sorted(graph.get(node, ())):
            if neighbor not in indices:
                strongconnect(neighbor)
                lowlink[node] = min(lowlink[node], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[node] = min(lowlink[node], indices[neighbor])

        if lowlink[node] == indices[node]:
            scc: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                scc.append(member)
                if member == node:
                    break
            components.append(scc)

    for node in sorted(graph):
        if node not in indices:
            strongconnect(node)
    return components


@pytest.mark.arch
def test_arch_01_layer_dependency_boundaries() -> None:
    """ARCH-01: 5개 패키지가 클린 아키텍처 단방향 의존 규칙을 위반하지 않음을 검증한다."""
    violations: list[str] = []
    for pkg_name, pkg_root in PACKAGE_ROOTS.items():
        forbidden = FORBIDDEN_DEPENDENCIES[pkg_name]
        for py_file in sorted(pkg_root.rglob("*.py")):
            for mod in sorted(_iter_module_imports(py_file)):
                top = mod.split(".", 1)[0]
                if top in forbidden:
                    rel = py_file.relative_to(REPO_ROOT)
                    violations.append(f"{rel} ({pkg_name}) -> forbidden import '{mod}'")
    assert not violations, "아키텍처 계층 경계 위반:\n" + "\n".join(violations)


@pytest.mark.arch
def test_arch_02_zero_circular_module_dependencies() -> None:
    """ARCH-02: Tarjan 강한 연결 요소(SCC)로 내부 모듈 간 순환 의존성 0건을 강제한다."""
    graph: dict[str, set[str]] = defaultdict(set)
    known_modules: set[str] = set()

    for pkg_name, pkg_root in PACKAGE_ROOTS.items():
        for py_file in sorted(pkg_root.rglob("*.py")):
            known_modules.add(_module_name_from_path(pkg_name, pkg_root, py_file))

    for pkg_name, pkg_root in PACKAGE_ROOTS.items():
        for py_file in sorted(pkg_root.rglob("*.py")):
            src_mod = _module_name_from_path(pkg_name, pkg_root, py_file)
            graph.setdefault(src_mod, set())
            for imported in _iter_module_imports(py_file):
                if imported in known_modules and imported != src_mod:
                    graph[src_mod].add(imported)

    cycles = [sorted(scc) for scc in _tarjan_strongly_connected_components(graph) if len(scc) > 1]
    assert not cycles, f"모듈 순환 의존성 발견: {cycles}"


def _extract_pytest_markers(decorators: list[ast.expr]) -> set[str]:
    found: set[str] = set()
    for dec in decorators:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Attribute)
            and target.value.attr == "mark"
        ):
            found.add(target.attr)
    return found


@pytest.mark.arch
def test_arch_03_every_test_function_has_explicit_layer_marker() -> None:  # ---- 3
    """ARCH-03: 모든 테스트 함수에 9계층 테스트 피라미드 마커가 명시적으로 붙어 있는지 감사한다."""
    test_roots = [
        REPO_ROOT / "contracts/tests",
        REPO_ROOT / "document-core/tests",
        REPO_ROOT / "platform/tests",
        REPO_ROOT / "gateway-fastapi/tests",
        REPO_ROOT / "worker-document/tests",
        REPO_ROOT / "tests",
    ]
    missing: list[str] = []
    for root in test_roots:
        if not root.is_dir():
            continue
        for test_file in sorted(root.rglob("test_*.py")):
            tree = ast.parse(test_file.read_text(encoding="utf-8"), filename=str(test_file))
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                    markers = _extract_pytest_markers(node.decorator_list)
                    if not (markers & VALID_LAYER_MARKERS):
                        missing.append(f"{test_file.relative_to(REPO_ROOT)}::{node.name}")
    assert not missing, "테스트 계층 마커(@pytest.mark.unit|arch|slice|contract|integration|e2e) 누락:\n" + "\n".join(
        missing
    )


@pytest.mark.arch
def test_arch_04_internal_module_fanout_budget() -> None:
    """ARCH-04: 개별 모듈의 내부 팬아웃(결합도)이 상한(12)을 넘지 않도록 제한한다."""
    internal_prefixes = tuple(PACKAGE_ROOTS.keys())
    over_budget: list[str] = []
    for pkg_name, pkg_root in PACKAGE_ROOTS.items():
        for py_file in sorted(pkg_root.rglob("*.py")):
            internal_imports = {
                mod for mod in _iter_module_imports(py_file) if mod.split(".", 1)[0] in internal_prefixes
            }
            if len(internal_imports) > MAX_INTERNAL_FANOUT:
                rel = py_file.relative_to(REPO_ROOT)
                over_budget.append(f"{rel} ({pkg_name}): fanout={len(internal_imports)} > {MAX_INTERNAL_FANOUT}")
    assert not over_budget, "모듈 결합도(팬아웃) 상한 초과:\n" + "\n".join(over_budget)


# ======== 노트 ========
# 1 클린 아키텍처 금지 의존성 표
#   설명: Java ArchUnit의 layeredArchitecture() 규칙을 파이썬 AST로 구현해 코어·계약·플랫폼·게이트웨이·워커 간 경계 침범을 CI에서 즉시 차단한다.
#   관련: docs/architecture/PYTHON_TESTING_AND_ARCHITECTURE_FITNESS.md
# 2 Tarjan 강한 연결 요소(SCC) 알고리즘
#   설명: 2개 이상 모듈이 서로를 순환 참조하는 고리를 O(V+E) 선형 시간에 전수 탐지한다.
# 3 테스트 계층 마커 감사기
#   설명: 가계부 프로젝트의 test_layers_test와 같은 목적으로 무거운 통합 테스트가 빠른 단위 테스트 층에 섞이는 드리프트를 막는다.
