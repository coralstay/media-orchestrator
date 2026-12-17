# ---
# title: test_shared_job_state_canary_s08
# description: 카나리 분할 중 서로 다른 컨테이너 로컬 SQLite를 쓰는 두 인스턴스 간 공유 스토리지(GCS/Local) 작업 상태 폴백을 검증하는 S08 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-17'
# ---
# [왜] Cloud Run 카나리(1~50%) 중 신 리비전(로컬 /tmp SQLite A)에 제출한 작업을 구 리비전(로컬 /tmp SQLite B)이 조회할 때 404가 나는 S08 결함을 원천 방지하기 위함이다.
# [동작] 동일한 공유 StoragePort와 완전히 분리된 2개의 SQLite DB를 가진 FastAPI 앱 2대를 띄워, 앱 A에서 제출·완료한 작업·ETag·산출물을 앱 B가 정상 조회·다운로드하는지 검증한다.
# [확인] .venv/bin/pytest -v tests/unit/test_shared_job_state_canary_s08.py로 검증한다.
# [한계] Google Cloud Storage 실네트워크 대신 동일한 StoragePort 계약을 구현한 LocalFilesystemStorage로 결정적 검증을 수행한다.
"""S08 카나리 교차 리비전 공유 스토리지 작업 상태 폴백 테스트."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from document_worker.job_processor import DocumentJobProcessor
from gateway_fastapi.app import create_app
from gateway_fastapi.routes.documents import GatewayContainer
from media_platform.db.repository import DocumentJobRepository, create_db_engine, create_session_factory
from media_platform.settings import AuthMode, DispatchMode, PlatformSettings
from media_platform.storage import LocalFilesystemStorage

SAMPLE_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
    b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
    b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n"
    b"4 0 obj<< /Length 55 >>stream\nBT /F1 12 Tf 72 720 Td (Canary S08 Shared State OK) Tj ET\nendstream endobj\n"
    b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n"
    b"xref\n0 6\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n0000000241 00000 n \n0000000346 00000 n \n"
    b"trailer<< /Size 6 /Root 1 0 R >>\nstartxref\n416\n%%EOF\n"
)


class _SyncInProcessDispatcher:
    def __init__(
        self,
        settings: PlatformSettings,
        repo: DocumentJobRepository,
        storage: LocalFilesystemStorage,
    ) -> None:
        self._processor = DocumentJobProcessor(settings=settings, repo=repo, storage=storage)

    def enqueue_document_job(self, *, job_id: str, trace_id: str, queue: str) -> None:
        _ = queue
        self._processor.process_job(job_id=job_id, trace_id=trace_id)

    def healthcheck(self) -> bool:
        return True


def _make_client(db_path: Path, shared_storage: LocalFilesystemStorage) -> TestClient:
    settings = PlatformSettings(
        environment="production",
        database_url=f"sqlite:///{db_path}",
        dispatch_mode=DispatchMode.INLINE,
        auth_mode=AuthMode.OPTIONAL,
    )
    engine = create_db_engine(settings.database_url)
    repo = DocumentJobRepository(create_session_factory(engine))
    repo.ensure_schema()
    container = GatewayContainer(
        settings=settings,
        repo=repo,
        storage=shared_storage,
        dispatcher=_SyncInProcessDispatcher(settings=settings, repo=repo, storage=shared_storage),
    )
    return TestClient(create_app(container=container))


@pytest.mark.unit
def test_s08_cross_revision_canary_reads_job_and_artifact_from_shared_storage(tmp_path: Path) -> None:
    """리비전 A(신 카나리)가 기록한 작업을 별도 /tmp SQLite를 쓰는 리비전 B(구 스테이블)가 404 없이 조회·다운로드한다."""
    shared_storage = LocalFilesystemStorage(tmp_path / "shared_gcs_bucket")
    client_canary = _make_client(tmp_path / "revision_canary.db", shared_storage)
    client_stable = _make_client(tmp_path / "revision_stable.db", shared_storage)

    submit = client_canary.post(
        "/v1/documents/jobs",
        files={"file": ("canary_s08.pdf", SAMPLE_PDF, "application/pdf")},
    )
    assert submit.status_code == 202, submit.text
    job_payload = submit.json()
    job_id = job_payload["job_id"]
    assert job_payload["state"] == "succeeded"

    # 리비전 B(로컬 SQLite에 해당 job_id가 없음)가 공유 스토리지 폴백으로 200 OK 및 ETag 304 반환
    cross_get = client_stable.get(f"/v1/documents/jobs/{job_id}")
    assert cross_get.status_code == 200, cross_get.text
    assert cross_get.json()["job_id"] == job_id
    assert cross_get.json()["state"] == "succeeded"
    etag = cross_get.headers.get("ETag")
    assert etag

    not_modified = client_stable.get(f"/v1/documents/jobs/{job_id}", headers={"If-None-Match": etag})
    assert not_modified.status_code == 304

    # 산출물 다운로드 역시 리비전 B에서 404 없이 200 OK로 제공
    cross_art = client_stable.get(f"/v1/documents/jobs/{job_id}/artifacts/portable_markdown")
    assert cross_art.status_code == 200, cross_art.text
    assert "pmd.v1" in cross_art.text
