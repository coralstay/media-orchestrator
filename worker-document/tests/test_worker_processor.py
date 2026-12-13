# ---
# title: test_worker_processor
# description: 워커 하위 프로세스 격리·포터블 마크다운 산출물·보안 차단 실패번들·일시 오류 재시도 L3 슬라이스 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] RabbitMQ/PostgreSQL 컨테이너 없이도 DocumentJobProcessor의 하위 프로세스 격리 실행,
#   포터블 마크다운(.pmd.md) 업로드, 악성 PDF 차단 시 실패 재현 번들 자동 생성·재현, 일시 오류 재시도 정책을 검증한다.
# [동작] SQLite + LocalFilesystemStorage 환경에서 실제 PDF와 악성 PDF로 DocumentJobProcessor.process_job을 실행한다.
# [확인] make test-slice (.venv/bin/pytest -m slice) 실행으로 검증한다.
# [한계] 실제 RabbitMQ 재시도 큐 라우팅과 Redis 분산 세마포어 경합은 L5 통합·L6 E2E 테스트에서 검증한다.
"""worker-document 격리 프로세서 및 재시도·실패번들 L3 슬라이스 테스트."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pymupdf
import pytest

from document_core.pipeline.portable_markdown import validate_portable_markdown
from document_core.repro.failure_bundle import replay_repro_bundle
from document_worker.job_processor import DocumentJobProcessor, compute_backoff_seconds
from media_contracts.document.v1 import DocumentJobState, DocumentProcessingOptions, VlmBackend
from media_platform.db.repository import DocumentJobRepository, NewDocumentJob, create_db_engine, create_session_factory
from media_platform.settings import PlatformSettings
from media_platform.storage import LocalFilesystemStorage


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), text, fontsize=11)
    data = bytes(doc.tobytes())
    doc.close()
    return data


def _setup_processor(tmp_path: Path, *, max_retries: int = 2) -> tuple[DocumentJobProcessor, DocumentJobRepository, LocalFilesystemStorage]:
    settings = PlatformSettings(
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'worker.db'}",
        local_storage_dir=tmp_path / "storage",
        worker_max_retries=max_retries,
        worker_retry_base_delay_seconds=0.5,
    )
    repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
    repo.ensure_schema()
    storage = LocalFilesystemStorage(settings.local_storage_dir)
    processor = DocumentJobProcessor(settings=settings, repo=repo, storage=storage)
    return processor, repo, storage


@pytest.mark.slice
def test_worker_processor_isolated_success_uploads_valid_pmd_artifacts(tmp_path: Path) -> None:
    processor, repo, storage = _setup_processor(tmp_path)
    pdf_bytes = _make_pdf_bytes("Chapter 1. Portable Markdown\nDocument worker produces verified PMD artifacts 99.9.")
    job_id = "doc_worker_ok"
    key = f"documents/{job_id}/input/sample.pdf"
    storage.put_bytes(key, pdf_bytes)
    repo.create_job(
        NewDocumentJob(
            job_id=job_id,
            trace_id="trace-ok-1",
            source_filename="sample.pdf",
            source_sha256=hashlib.sha256(pdf_bytes).hexdigest(),
            source_size_bytes=len(pdf_bytes),
            input_storage_key=key,
            options=DocumentProcessingOptions(vlm_backend=VlmBackend.NONE),
            initial_state=DocumentJobState.QUEUED,
        )
    )

    outcome = processor.process_job(job_id=job_id, trace_id="trace-ok-1")
    assert outcome.final_state == DocumentJobState.SUCCEEDED
    assert not outcome.should_retry

    row = repo.get_job(job_id)
    assert row is not None
    assert row.state == DocumentJobState.SUCCEEDED.value
    artifact_map = row.artifact_by_format()
    from media_contracts.document.v1 import OutputFormat

    assert OutputFormat.PORTABLE_MARKDOWN in artifact_map
    assert OutputFormat.JSON in artifact_map
    assert OutputFormat.CHUNKS in artifact_map
    assert OutputFormat.REPORT in artifact_map

    pmd_text = storage.get_bytes(artifact_map[OutputFormat.PORTABLE_MARKDOWN].storage_key).decode("utf-8")
    pmd_report = validate_portable_markdown(pmd_text)
    assert pmd_report.valid, f"포터블 마크다운 위반: {pmd_report.violations}"

    # 멱등 중복 전달 시 무해한 즉시 반환 확인
    dup = processor.process_job(job_id=job_id, trace_id="trace-ok-dup")
    assert dup.final_state == DocumentJobState.SUCCEEDED


@pytest.mark.slice
def test_worker_processor_security_block_creates_replayable_repro_bundle(tmp_path: Path) -> None:
    processor, repo, storage = _setup_processor(tmp_path)
    malicious = b"%PDF-1.7\n<< /S /Java#53cript >>\n%%EOF\n"
    job_id = "doc_worker_sec"
    key = f"documents/{job_id}/input/malicious.pdf"
    storage.put_bytes(key, malicious)
    repo.create_job(
        NewDocumentJob(
            job_id=job_id,
            trace_id="trace-sec-1",
            source_filename="malicious.pdf",
            source_sha256=hashlib.sha256(malicious).hexdigest(),
            source_size_bytes=len(malicious),
            input_storage_key=key,
            options=DocumentProcessingOptions(),
            initial_state=DocumentJobState.QUEUED,
        )
    )

    outcome = processor.process_job(job_id=job_id, trace_id="trace-sec-1")
    assert outcome.final_state == DocumentJobState.REJECTED
    assert not outcome.should_retry
    assert outcome.error_code == "DOC_DANGEROUS_PDF_TAGS"
    assert outcome.repro_bundle_key is not None

    # 스토리지에서 내려받은 실패 재현 번들이 코어 CLI에서 100% 동일 오류로 재현되는지 검증
    local_bundle = tmp_path / "downloaded_repro.tar.gz"
    local_bundle.write_bytes(storage.get_bytes(outcome.repro_bundle_key))
    replayed = replay_repro_bundle(local_bundle)
    assert replayed.reproduced
    assert replayed.replayed_error_code == "DOC_DANGEROUS_PDF_TAGS"


@pytest.mark.unit
def test_backoff_respects_retry_after_and_caps_exponential_delay() -> None:
    assert compute_backoff_seconds(1, retry_after_seconds=7.5) == 7.5
    assert compute_backoff_seconds(1, retry_after_seconds=999.0, max_delay_seconds=60.0) == 60.0
    d1 = compute_backoff_seconds(1, base_delay_seconds=2.0)
    d3 = compute_backoff_seconds(3, base_delay_seconds=2.0)
    assert 2.0 <= d1 <= 2.6
    assert 8.0 <= d3 <= 9.1


@pytest.mark.unit
def test_celery_app_declares_durable_dlx_dlq_and_safe_ack_policy() -> None:
    from document_worker.celery_app import DOCUMENT_DLX, DOCUMENT_EXCHANGE, create_celery_app

    app = create_celery_app(PlatformSettings(environment="test"))
    queue_map = {q.name: q for q in app.conf.task_queues}
    assert set(queue_map) == {"document.ingest", "document.vlm", "document.dlq"}
    assert queue_map["document.ingest"].queue_arguments["x-dead-letter-exchange"] == DOCUMENT_DLX.name
    assert queue_map["document.vlm"].queue_arguments["x-dead-letter-routing-key"] == "document.dlq"
    assert app.conf.task_default_exchange == DOCUMENT_EXCHANGE.name
    assert app.conf.task_acks_late is True
    assert app.conf.task_reject_on_worker_lost is True
    assert app.conf.worker_prefetch_multiplier == 1


@pytest.mark.slice
def test_subprocess_runner_and_isolation_error_reconstruction(tmp_path: Path) -> None:
    import json

    from document_core.shared.errors import PermanentDocumentError, SecurityRejectedError, TransientDocumentError
    from document_worker.process_isolation import RedisConcurrencyLimiter, _rebuild_core_error
    from document_worker.subprocess_runner import main as runner_main
    from media_contracts.document.v1 import ErrorCategory

    # 오류 3분류 복원 검증
    sec_err = _rebuild_core_error({"error_category": ErrorCategory.SECURITY_BLOCKED.value, "error_code": "SEC_1"})
    assert isinstance(sec_err, SecurityRejectedError)
    tr_err = _rebuild_core_error(
        {"error_category": ErrorCategory.TRANSIENT.value, "error_code": "TR_1", "retry_after_seconds": 3.0}
    )
    assert isinstance(tr_err, TransientDocumentError)
    perm_err = _rebuild_core_error({"error_category": ErrorCategory.PERMANENT.value, "error_code": "PM_1"})
    assert isinstance(perm_err, PermanentDocumentError)

    # Redis 비활성 시 로컬 세마포어 포화 차단(VLM_CONCURRENCY_EXHAUSTED) 및 반납 재획득 검증
    limiter = RedisConcurrencyLimiter(redis_url=None, max_concurrency=1)
    with limiter.acquire(wait_timeout_seconds=0.2):
        with pytest.raises(TransientDocumentError) as sat_exc, limiter.acquire(wait_timeout_seconds=0.05):
            pass
        assert sat_exc.value.error_code == "VLM_CONCURRENCY_EXHAUSTED"
    reacquired = False
    with limiter.acquire(wait_timeout_seconds=0.2):
        reacquired = True
    assert reacquired

    # subprocess_runner 직접 실행(정상 PDF + 악성 PDF) 검증
    pdf_path = tmp_path / "direct.pdf"
    pdf_path.write_bytes(_make_pdf_bytes("Direct Runner Verification 123"))
    req_path = tmp_path / "req.json"
    res_path = tmp_path / "res.json"
    req_path.write_text(
        json.dumps(
            {
                "pdf_path": str(pdf_path),
                "output_dir": str(tmp_path / "out"),
                "job_id": "doc_runner_1",
                "source_filename": "direct.pdf",
                "options": DocumentProcessingOptions(vlm_backend=VlmBackend.NONE).model_dump(mode="json"),
                "vllm_base_url": "",
                "vllm_api_key": "",
            }
        ),
        encoding="utf-8",
    )
    assert runner_main([str(req_path), str(res_path)]) == 0
    payload = json.loads(res_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert Path(payload["artifacts"]["portable_markdown"]).exists()
    assert runner_main([]) == 2

    bad_pdf = tmp_path / "bad.pdf"
    bad_pdf.write_bytes(b"%PDF-1.7\n<< /JavaScript (alert(1)) >>\n%%EOF\n")
    req_bad = tmp_path / "req_bad.json"
    res_bad = tmp_path / "res_bad.json"
    req_bad.write_text(
        json.dumps(
            {
                "pdf_path": str(bad_pdf),
                "output_dir": str(tmp_path / "out_bad"),
                "job_id": "doc_runner_bad",
                "source_filename": "bad.pdf",
                "options": DocumentProcessingOptions(vlm_backend=VlmBackend.NONE).model_dump(mode="json"),
                "vllm_base_url": "",
                "vllm_api_key": "",
            }
        ),
        encoding="utf-8",
    )
    assert runner_main([str(req_bad), str(res_bad)]) == 1
    bad_payload = json.loads(res_bad.read_text(encoding="utf-8"))
    assert bad_payload["ok"] is False
    assert bad_payload["error_category"] == ErrorCategory.SECURITY_BLOCKED.value


@pytest.mark.slice
def test_inline_job_runner_cli_executes_and_validates_args(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from document_worker.inline_job_runner import main as inline_main
    from media_platform.settings import get_settings

    assert inline_main([]) == 2

    db_url = f"sqlite:///{tmp_path / 'inline.db'}"
    storage_dir = tmp_path / "inline_storage"
    repo = DocumentJobRepository(create_session_factory(create_db_engine(db_url)))
    repo.ensure_schema()
    storage = LocalFilesystemStorage(storage_dir)

    pdf_bytes = _make_pdf_bytes("Inline Runner Portable Markdown Verification 777")
    job_id = "doc_inline_cli"
    key = f"documents/{job_id}/input/inline.pdf"
    storage.put_bytes(key, pdf_bytes)
    repo.create_job(
        NewDocumentJob(
            job_id=job_id,
            trace_id="trace-inline-cli",
            source_filename="inline.pdf",
            source_sha256=hashlib.sha256(pdf_bytes).hexdigest(),
            source_size_bytes=len(pdf_bytes),
            input_storage_key=key,
            options=DocumentProcessingOptions(vlm_backend=VlmBackend.NONE),
            initial_state=DocumentJobState.QUEUED,
        )
    )

    monkeypatch.setenv("MEDIA_ORCH_ENVIRONMENT", "test")
    monkeypatch.setenv("MEDIA_ORCH_DATABASE_URL", db_url)
    monkeypatch.setenv("MEDIA_ORCH_STORAGE_BACKEND", "local")
    monkeypatch.setenv("MEDIA_ORCH_LOCAL_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()
    try:
        assert inline_main([job_id, "trace-inline-cli"]) == 0
    finally:
        get_settings.cache_clear()

    done = repo.get_job(job_id)
    assert done is not None
    assert done.state == DocumentJobState.SUCCEEDED.value


@pytest.mark.unit
def test_celery_task_process_document_handles_success_retry_and_dlq_reject(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from celery.exceptions import Reject

    from document_worker import tasks as worker_tasks
    from document_worker.job_processor import ProcessorOutcome
    from media_platform.settings import get_settings

    # 1) _get_processor 지연 초기화 검증
    monkeypatch.setattr(worker_tasks, "_PROCESSOR", None)
    monkeypatch.setenv("MEDIA_ORCH_ENVIRONMENT", "test")
    monkeypatch.setenv("MEDIA_ORCH_DATABASE_URL", f"sqlite:///{tmp_path / 'tasks.db'}")
    monkeypatch.setenv("MEDIA_ORCH_STORAGE_BACKEND", "local")
    monkeypatch.setenv("MEDIA_ORCH_LOCAL_STORAGE_DIR", str(tmp_path / "tasks_storage"))
    get_settings.cache_clear()
    try:
        proc1 = worker_tasks._get_processor()
        proc2 = worker_tasks._get_processor()
        assert proc1 is proc2
    finally:
        get_settings.cache_clear()
        monkeypatch.setattr(worker_tasks, "_PROCESSOR", None)

    class _StubProcessor:
        def __init__(self, outcome: ProcessorOutcome) -> None:
            self._outcome = outcome

        def process_job(self, *, job_id: str, trace_id: str) -> ProcessorOutcome:
            _ = (job_id, trace_id)
            return self._outcome

    # 2) 정상 완료 반환
    monkeypatch.setattr(
        worker_tasks,
        "_get_processor",
        lambda: _StubProcessor(
            ProcessorOutcome(job_id="doc_ok", final_state=DocumentJobState.SUCCEEDED)
        ),
    )
    ok_res = worker_tasks.process_document.run(job_id="doc_ok", trace_id="tr-1")
    assert ok_res == {"job_id": "doc_ok", "final_state": "succeeded", "error_code": None, "repro_bundle_key": None}

    # 3) 일시 오류 -> countdown 재시도 위임
    retry_calls: list[float] = []

    class _RetryTriggeredError(RuntimeError):
        pass

    def _fake_retry(*, countdown: float) -> Exception:
        retry_calls.append(countdown)
        return _RetryTriggeredError("retry")

    monkeypatch.setattr(
        worker_tasks,
        "_get_processor",
        lambda: _StubProcessor(
            ProcessorOutcome(
                job_id="doc_retry",
                final_state=DocumentJobState.RETRYING,
                should_retry=True,
                retry_delay_seconds=4.5,
                error_code="VLM_TIMEOUT",
            )
        ),
    )
    monkeypatch.setattr(worker_tasks.process_document, "retry", _fake_retry)
    with pytest.raises(_RetryTriggeredError):
        worker_tasks.process_document.run(job_id="doc_retry", trace_id="tr-2")
    assert retry_calls == [4.5]

    # 4) 영구 오류 DEAD_LETTER -> Reject(requeue=False)
    monkeypatch.setattr(
        worker_tasks,
        "_get_processor",
        lambda: _StubProcessor(
            ProcessorOutcome(
                job_id="doc_dlq",
                final_state=DocumentJobState.DEAD_LETTER,
                error_code="DOC_CORRUPTED",
            )
        ),
    )
    with pytest.raises(Reject) as rej_exc:
        worker_tasks.process_document.run(job_id="doc_dlq", trace_id="tr-3")
    assert rej_exc.value.requeue is False
