# ---
# title: worker_processor
# description: 스토리지 로드·격리 실행·산출물 업로드·재시도 정책·실패 재현 번들 생성을 조율하는 워커 유스케이스
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Celery 데코레이터에 비즈니스 로직을 섞으면 브로커 없이 단위 테스트를 돌릴 수 없다.
#   순수 유스케이스 클래스(DocumentJobProcessor)로 분리해 재시도 정책·실패 재현 번들·메트릭 기록을 100% 테스트 가능하게 만든다.
# [동작] 입력: job_id·trace_id·attempt_no → 처리: 원본 다운로드 → 격리 실행(필요 시 vLLM 세마포어) →
#   성공 시 4종 산출물 업로드+DB 커밋, 실패 시 일시 오류 재시도 판정 또는 실패 재현 번들 업로드+DLQ/REJECTED 전이.
# [확인] worker-document/tests/test_worker_processor.py에서 성공·일시 재시도·영구 DLQ·보안 차단+번들 생성을 검증한다.
# [한계] 실제 Celery retry 스케줄링 예외 호출은 tasks.py가 ProcessorOutcome을 해석해 수행한다.
"""도큐먼트 처리 워커 핵심 실행 유스케이스(DocumentJobProcessor)."""
from __future__ import annotations

import hashlib
import os
import random
import socket
import tempfile
import time
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from document_core.repro.failure_bundle import create_repro_bundle
from document_core.shared.errors import DocumentCoreError, PermanentDocumentError, TransientDocumentError
from document_worker.process_isolation import IsolatedExecutionResult, RedisConcurrencyLimiter, run_core_isolated
from media_contracts.document.v1 import (
    DocumentJobState,
    DocumentProcessingOptions,
    ErrorCategory,
    OutputFormat,
    PageQualitySummary,
    VlmBackend,
)
from media_platform.db.repository import ArtifactRecord, DocumentJobRepository
from media_platform.observability import get_logger, get_metrics, get_tracer
from media_platform.settings import DispatchMode, PlatformSettings
from media_platform.storage import StoragePort

__all__ = [
    "DocumentJobProcessor",
    "ProcessorOutcome",
    "compute_backoff_seconds",
]

_LOG = get_logger("worker.processor")
_TRACER = get_tracer("worker.processor")

_ARTIFACT_MEDIA_TYPES: dict[str, tuple[str, str]] = {
    "portable_markdown": ("document.pmd.md", "text/markdown; charset=utf-8"),
    "json": ("document.json", "application/json; charset=utf-8"),
    "chunks": ("chunks.jsonl", "application/x-ndjson; charset=utf-8"),
    "report": ("report.json", "application/json; charset=utf-8"),
}


@dataclass(frozen=True, slots=True)
class ProcessorOutcome:
    """단일 워커 실행 시도의 최종 판정 결과."""

    job_id: str
    final_state: DocumentJobState
    should_retry: bool = False
    retry_delay_seconds: float = 0.0
    error_code: str | None = None
    repro_bundle_key: str | None = None


def compute_backoff_seconds(  # ---- 1
    attempt_number: int,
    *,
    base_delay_seconds: float = 2.0,
    max_delay_seconds: float = 60.0,
    retry_after_seconds: float | None = None,
) -> float:
    """지수 백오프 + 균일 지터(또는 서버 Retry-After 존중)로 다음 재시도 대기 시간(초)을 계산한다."""
    if retry_after_seconds is not None and retry_after_seconds > 0:
        return round(min(max_delay_seconds, retry_after_seconds), 2)
    exp_delay = min(max_delay_seconds, base_delay_seconds * (2 ** max(0, attempt_number - 1)))
    jitter = random.uniform(0.0, min(1.0, exp_delay * 0.25))  # noqa: S311
    return round(exp_delay + jitter, 2)


def _peak_rss_mb_from_stages(stages: tuple[dict[str, Any], ...]) -> float:
    stage_peaks = [float(s.get("peak_rss_mb", 0.0)) for s in stages]
    local_rss = psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
    return round(max([local_rss, *stage_peaks]), 2)


@dataclass(frozen=True, slots=True)
class _FailureContext:
    job_id: str
    trace_id: str
    attempt_no: int
    error: DocumentCoreError
    options: DocumentProcessingOptions
    source_filename: str
    local_pdf: Path | None
    work_dir: Path
    duration_ms: float


class DocumentJobProcessor:  # ---- 2
    """Celery와 분리된 도큐먼트 작업 실행·오류 분류·실패 재현 번들 오케스트레이터."""

    def __init__(
        self,
        *,
        settings: PlatformSettings,
        repo: DocumentJobRepository,
        storage: StoragePort,
        vlm_limiter: RedisConcurrencyLimiter | None = None,
        worker_hostname: str | None = None,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._storage = storage
        use_local_limiter = settings.environment == "test" or settings.dispatch_mode == DispatchMode.INLINE
        self._vlm_limiter = vlm_limiter or RedisConcurrencyLimiter(
            redis_url=None if use_local_limiter else settings.redis_url,
            max_concurrency=settings.vllm_max_concurrency,
            lease_ttl_seconds=max(120, settings.worker_subprocess_timeout_seconds + 60),
        )
        self._hostname = worker_hostname or socket.gethostname()

    def _upload_artifacts(self, job_id: str, exec_result: IsolatedExecutionResult) -> list[ArtifactRecord]:
        uploaded: list[ArtifactRecord] = []
        for fmt_key, (filename, content_type) in _ARTIFACT_MEDIA_TYPES.items():
            local_path = exec_result.artifact_paths.get(fmt_key)
            if local_path is not None and local_path.is_file():
                payload = local_path.read_bytes()
                obj_key = f"documents/{job_id}/artifacts/{filename}"
                self._storage.put_bytes(obj_key, payload, content_type=content_type)
                uploaded.append(
                    ArtifactRecord(
                        output_format=OutputFormat(fmt_key),
                        storage_key=obj_key,
                        media_type=content_type,
                        sha256=hashlib.sha256(payload).hexdigest(),
                        size_bytes=len(payload),
                    )
                )
        return uploaded

    def _record_stage_metrics(self, stages: tuple[dict[str, Any], ...], peak_rss_mb: float) -> None:
        metrics = get_metrics()
        for stage in stages:
            metrics.stage_duration_seconds.labels(stage=str(stage.get("stage", "unknown"))).observe(
                float(stage.get("duration_ms", 0.0)) / 1000.0
            )
        metrics.worker_peak_rss_mb.set(peak_rss_mb)

    def _schedule_retry(self, ctx: _FailureContext, *, peak_rss_mb: float) -> ProcessorOutcome:
        """일시 오류에 지수 백오프 대기를 계산하고 작업을 RETRYING 상태로 전이한다."""
        error = ctx.error
        delay = compute_backoff_seconds(
            ctx.attempt_no,
            base_delay_seconds=self._settings.worker_retry_base_delay_seconds,
            retry_after_seconds=error.retry_after_seconds,
        )
        self._repo.finish_attempt(
            ctx.job_id,
            ctx.attempt_no,
            status="retrying",
            duration_ms=ctx.duration_ms,
            peak_rss_mb=peak_rss_mb,
            error_category=error.category,
            error_code=error.error_code,
            error_message=error.message,
        )
        self._repo.transition_state(
            ctx.job_id,
            DocumentJobState.RETRYING,
            error_category=error.category,
            error_code=error.error_code,
            error_message=error.message,
        )
        get_metrics().retries.labels(error_code=error.error_code).inc()
        _LOG.warning(
            "document_job_retrying",
            job_id=ctx.job_id,
            trace_id=ctx.trace_id,
            attempt=ctx.attempt_no,
            error_code=error.error_code,
            delay_seconds=delay,
        )
        return ProcessorOutcome(
            job_id=ctx.job_id,
            final_state=DocumentJobState.RETRYING,
            should_retry=True,
            retry_delay_seconds=delay,
            error_code=error.error_code,
        )

    def _upload_repro_bundle(self, ctx: _FailureContext) -> str:
        """실패 재현 번들(.tar.gz)을 생성해 스토리지에 업로드하고 DB에 기록한다."""
        bundle_archive = ctx.work_dir / f"{ctx.job_id}_repro_bundle.tar.gz"
        bundle_path, manifest = create_repro_bundle(
            bundle_archive,
            job_id=ctx.job_id,
            error=ctx.error,
            options=ctx.options,
            source_filename=ctx.source_filename,
            input_pdf_path=ctx.local_pdf,
            trace_id=ctx.trace_id,
        )
        repro_key = f"documents/{ctx.job_id}/repro/{bundle_path.name}"
        self._storage.put_bytes(repro_key, bundle_path.read_bytes(), content_type="application/gzip")
        self._repo.record_repro_bundle(
            job_id=ctx.job_id,
            storage_key=repro_key,
            failed_stage=manifest.failed_stage,
            error_category=manifest.error_category,
            error_code=manifest.error_code,
        )
        return repro_key

    def _finalize_terminal_failure(self, ctx: _FailureContext, *, peak_rss_mb: float) -> ProcessorOutcome:
        """재시도 불가(보안 차단·영구 오류) 실패를 번들 업로드와 함께 종료 상태로 기록한다."""
        error = ctx.error
        target_state = (
            DocumentJobState.REJECTED
            if error.category == ErrorCategory.SECURITY_BLOCKED
            else DocumentJobState.DEAD_LETTER
        )
        repro_key = self._upload_repro_bundle(ctx)
        self._repo.finish_attempt(
            ctx.job_id,
            ctx.attempt_no,
            status=target_state.value,
            duration_ms=ctx.duration_ms,
            peak_rss_mb=peak_rss_mb,
            error_category=error.category,
            error_code=error.error_code,
            error_message=error.message,
        )
        self._repo.transition_state(
            ctx.job_id,
            target_state,
            error_category=error.category,
            error_code=error.error_code,
            error_message=error.message,
        )
        metrics = get_metrics()
        metrics.jobs_completed.labels(final_state=target_state.value, error_category=error.category.value).inc()
        if error.category == ErrorCategory.SECURITY_BLOCKED:
            metrics.security_blocks.labels(error_code=error.error_code).inc()
        else:
            metrics.dlq_messages.labels(error_code=error.error_code).inc()
        _LOG.error(
            "document_job_terminal_failure",
            job_id=ctx.job_id,
            trace_id=ctx.trace_id,
            final_state=target_state.value,
            error_code=error.error_code,
            repro_key=repro_key,
        )
        return ProcessorOutcome(
            job_id=ctx.job_id,
            final_state=target_state,
            should_retry=False,
            error_code=error.error_code,
            repro_bundle_key=repro_key,
        )

    def _handle_failure(self, ctx: _FailureContext) -> ProcessorOutcome:
        """오류 성격과 시도 횟수에 따라 재시도 예약 또는 최종 실패(번들 생성)로 분기한다."""
        peak_rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
        if ctx.error.is_retryable and ctx.attempt_no <= self._settings.worker_max_retries:
            return self._schedule_retry(ctx, peak_rss_mb=peak_rss_mb)
        return self._finalize_terminal_failure(ctx, peak_rss_mb=peak_rss_mb)

    def _run_isolated_core(
        self,
        *,
        local_pdf: Path,
        work_dir: Path,
        job_id: str,
        source_filename: str,
        options: DocumentProcessingOptions,
    ) -> IsolatedExecutionResult:
        """필요 시 VLM 동시성 세마포어를 획득한 뒤 격리 하위 프로세스에서 코어를 실행한다."""
        limiter_ctx = self._vlm_limiter.acquire() if options.vlm_backend == VlmBackend.VLLM else nullcontext()
        with limiter_ctx:
            return run_core_isolated(
                pdf_path=local_pdf,
                work_dir=work_dir,
                job_id=job_id,
                source_filename=source_filename,
                options=options,
                timeout_seconds=self._settings.worker_subprocess_timeout_seconds,
                vllm_base_url=self._settings.vllm_base_url,
                vllm_api_key=self._settings.vllm_api_key,
            )

    def _complete_job_success(
        self,
        *,
        job_id: str,
        trace_id: str,
        attempt_no: int,
        exec_result: IsolatedExecutionResult,
        elapsed_ms: float,
    ) -> ProcessorOutcome:
        """산출물 4종 업로드·DB 성공 커밋·Prometheus 지표 기록을 일괄 마무리한다."""
        artifact_records = self._upload_artifacts(job_id, exec_result)
        peak_rss_mb = _peak_rss_mb_from_stages(exec_result.stages)
        pages = [PageQualitySummary.model_validate(page) for page in exec_result.pages]

        self._repo.record_success(
            job_id,
            engine_version=exec_result.engine_version,
            pages=pages,
            artifacts=artifact_records,
            total_duration_ms=elapsed_ms,
            peak_rss_mb=peak_rss_mb,
        )
        self._repo.finish_attempt(
            job_id,
            attempt_no,
            status="succeeded",
            duration_ms=elapsed_ms,
            peak_rss_mb=peak_rss_mb,
        )
        self._record_stage_metrics(exec_result.stages, peak_rss_mb)
        get_metrics().jobs_completed.labels(final_state="succeeded", error_category="none").inc()
        _LOG.info(
            "document_job_succeeded",
            job_id=job_id,
            trace_id=trace_id,
            pages=len(pages),
            duration_ms=round(elapsed_ms, 2),
            peak_rss_mb=peak_rss_mb,
        )
        return ProcessorOutcome(job_id=job_id, final_state=DocumentJobState.SUCCEEDED)

    def _execute_claimed_job(
        self,
        *,
        job_id: str,
        trace_id: str,
        attempt_no: int,
        row: Any,
        started: float,
    ) -> ProcessorOutcome:
        """선점된 작업을 임시 격리 디렉터리에서 실행하고 성공·실패 결과를 기록한다."""
        options = row.to_processing_options()
        with (
            _TRACER.start_as_current_span("document_worker.process_job") as span,
            tempfile.TemporaryDirectory(prefix=f"worker_{job_id}_") as tmp_dir,
        ):
            span.set_attribute("document.job_id", job_id)
            span.set_attribute("document.trace_id", trace_id)
            work_dir = Path(tmp_dir)
            local_pdf = work_dir / "input.pdf"
            try:
                local_pdf.write_bytes(self._storage.get_bytes(row.input_storage_key))
                exec_result = self._run_isolated_core(
                    local_pdf=local_pdf,
                    work_dir=work_dir,
                    job_id=job_id,
                    source_filename=row.source_filename,
                    options=options,
                )
                return self._complete_job_success(
                    job_id=job_id,
                    trace_id=trace_id,
                    attempt_no=attempt_no,
                    exec_result=exec_result,
                    elapsed_ms=(time.perf_counter() - started) * 1000.0,
                )
            except DocumentCoreError as exc:
                failure_err: DocumentCoreError = exc
            except FileNotFoundError as exc:
                failure_err = PermanentDocumentError(
                    f"원본 PDF 객체를 스토리지에서 찾을 수 없습니다: {exc}",
                    error_code="WORKER_STORAGE_BLOB_MISSING",
                    stage="worker_io",
                )
            except Exception as exc:
                failure_err = TransientDocumentError(
                    f"워커 실행 중 예상치 못한 인프라 오류가 발생했습니다: {exc}",
                    error_code="WORKER_UNEXPECTED_INFRA_ERROR",
                    stage="worker_runtime",
                )
            return self._handle_failure(
                _FailureContext(
                    job_id=job_id,
                    trace_id=trace_id,
                    attempt_no=attempt_no,
                    error=failure_err,
                    options=options,
                    source_filename=row.source_filename,
                    local_pdf=local_pdf if local_pdf.is_file() else None,
                    work_dir=work_dir,
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                )
            )

    def process_job(self, *, job_id: str, trace_id: str) -> ProcessorOutcome:
        """단일 도큐먼트 작업을 원자 선점 → 다운로드 → 격리 실행 → 성공/실패 영속화 순서로 처리한다."""
        metrics = get_metrics()
        claim = self._repo.claim_job_for_execution(job_id, worker_hostname=self._hostname)
        if not claim.claimed:
            _LOG.info(
                "document_job_claim_skipped",
                job_id=job_id,
                trace_id=trace_id,
                state=claim.row.state,
                reason=claim.skip_reason,
            )
            return ProcessorOutcome(job_id=job_id, final_state=DocumentJobState(claim.row.state))

        if claim.row.queue_wait_ms is not None:
            metrics.queue_wait_seconds.observe(claim.row.queue_wait_ms / 1000.0)

        started = time.perf_counter()
        metrics.in_flight_jobs.inc()
        try:
            return self._execute_claimed_job(
                job_id=job_id,
                trace_id=trace_id,
                attempt_no=claim.attempt_number,
                row=claim.row,
                started=started,
            )
        finally:
            metrics.in_flight_jobs.dec()


# ======== 노트 ========
# 1 지수 백오프 + 지터
#   설명: 다수 작업이 동시에 vLLM 429/503을 맞을 때 동일 시점에 재폭주하는 Thundering Herd를 지터로 분산한다.
#   관련: 『Building Secure and Reliable Systems』 Ch.17
# 2 멱등 중복 실행 방어
#   설명: 브로커 최소 1회 전달(at-least-once) 특성으로 이미 SUCCEEDED인 작업 메시지가 재전달돼도 즉시 무해하게 종료한다.
#   관련: 『데이터 중심 어플리케이션 설계』 Ch.11
