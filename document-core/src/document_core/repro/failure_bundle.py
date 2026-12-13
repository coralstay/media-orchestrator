# ---
# title: repro_bundle
# description: 운영 장애를 TarSlip 방어 tar.gz 실패 재현 번들로 원자적 패키징하고 오프라인에서 재실행하는 엔진
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 크라우드웍스 백엔드 핵심 업무("운영에서 나온 실패 케이스를 재현 가능한 형태로 코어 팀에 전달")를
#   수동 로그 복사가 아니라 표준 아카이브(manifest.json + 원본 입력 + 재현 명령)로 자동화한다.
#   참고: 『실용주의 프로그래머』(재현 가능한 버그 리포트), CWE-22(TarSlip 경로 탈출 차단).
# [동작] 입력: 실패 예외·원본 PDF 경로·옵션·추적 ID → 처리: manifest.json 및 원본 입력을 tar.gz로 원자적 저장 →
#   오프라인 재현 시 TarSlip 안전 검사 후 DocumentPipeline.process를 동일 옵션으로 재실행해 일치 여부를 판정한다.
# [확인] document-core/tests/test_repro_bundle.py에서 생성·조회·TarSlip 차단·결정론적 재현을 검증한다.
# [한계] 외부 vLLM 서버 과부하 같은 일시적 인프라 장애는 오프라인 재현 시 MockVlmClient로 대체 실행해야 한다.
"""운영 실패 재현 번들(repro_bundle.tar.gz) 생성·조회·오프라인 재현 엔진."""
from __future__ import annotations

import io
import tarfile
import tempfile
import traceback
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from document_core import ENGINE_VERSION
from document_core.pipeline.orchestrator import DocumentPipeline
from document_core.shared.atomic_io import atomic_write_bytes, compute_sha256
from document_core.shared.errors import DocumentCoreError, SecurityRejectedError
from document_core.vlm.ports import VlmClient
from media_contracts.document.v1.schemas import (
    DocumentProcessingOptions,
    ErrorCategory,
    FailureReproManifest,
)

__all__ = [
    "ReplayOutcome",
    "create_repro_bundle",
    "inspect_repro_bundle",
    "replay_repro_bundle",
]

_MAX_BUNDLE_INPUT_BYTES = 25 * 1024 * 1024
_ALLOWED_ARCHIVE_FILES = frozenset({"manifest.json", "input.pdf"})


@dataclass(frozen=True, slots=True)
class ReplayOutcome:
    """실패 번들 오프라인 재현 실행 결과."""

    manifest: FailureReproManifest
    reproduced: bool
    replayed_error_code: str | None = None
    replayed_error_message: str | None = None
    replayed_succeeded: bool = False


def _format_stack_excerpt(exc: BaseException, max_chars: int = 2000) -> str:
    formatted = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return formatted[-max_chars:]


def _classify_exception(exc: BaseException) -> tuple[ErrorCategory, str, str, int | None]:
    if isinstance(exc, DocumentCoreError):
        return exc.category, exc.error_code, exc.stage, exc.page_number
    return ErrorCategory.PERMANENT, f"UNHANDLED_{type(exc).__name__.upper()}", "unknown", None


def _validate_archive_member_safe(member: tarfile.TarInfo) -> str:  # ---- 1
    if member.issym() or member.islnk() or not member.isfile():
        raise SecurityRejectedError(
            f"실패 번들에 비정규 아카이브 항목이 포함되어 있습니다: {member.name}",
            error_code="REPRO_UNSAFE_MEMBER_TYPE",
            stage="repro",
        )
    posix = PurePosixPath(member.name)
    if posix.is_absolute() or ".." in posix.parts or member.name not in _ALLOWED_ARCHIVE_FILES:
        raise SecurityRejectedError(
            f"실패 번들 경로 탈출 또는 비허용 항목을 차단했습니다: {member.name}",
            error_code="REPRO_TARSLIP_BLOCKED",
            stage="repro",
        )
    return member.name


def _add_tar_bytes(archive: tarfile.TarFile, name: str, payload: bytes) -> None:
    """메모리 바이트를 정규 파일 항목으로 tar 아카이브에 기록한다."""
    info = tarfile.TarInfo(name=name)
    info.size = len(payload)
    archive.addfile(info, io.BytesIO(payload))


def _read_bounded_input_pdf(
    input_pdf_path: Path | None,
    *,
    max_attach_bytes: int,
) -> tuple[str, bytes | None]:
    """정규 파일이며 상한 이하인 원본 PDF의 SHA-256과 바이트를 안전하게 읽는다."""
    if input_pdf_path is None or not input_pdf_path.is_file() or input_pdf_path.is_symlink():
        return "", None
    sha256 = compute_sha256(input_pdf_path)
    raw_input = input_pdf_path.read_bytes() if input_pdf_path.stat().st_size <= max_attach_bytes else None
    return sha256, raw_input


def create_repro_bundle(  # ---- 2
    output_archive: Path,
    *,
    job_id: str,
    error: BaseException,
    options: DocumentProcessingOptions,
    source_filename: str,
    input_pdf_path: Path | None = None,
    trace_id: str = "",
    max_attach_bytes: int = _MAX_BUNDLE_INPUT_BYTES,
) -> tuple[Path, FailureReproManifest]:
    """실패 원인과 옵션·원본 PDF를 묶은 tar.gz 재현 번들을 원자적으로 생성한다."""
    category, error_code, stage, failed_page = _classify_exception(error)
    sha256, raw_input = _read_bounded_input_pdf(input_pdf_path, max_attach_bytes=max_attach_bytes)
    manifest = FailureReproManifest(
        job_id=job_id,
        trace_id=trace_id,
        engine_version=ENGINE_VERSION,
        source_filename=source_filename,
        source_sha256=sha256,
        failed_stage=stage,
        failed_page=failed_page,
        error_category=category,
        error_code=error_code,
        error_message=str(error)[:1000] or type(error).__name__,
        stack_excerpt=_format_stack_excerpt(error),
        options=options,
        replay_command=f"doc-repro replay {output_archive.name}",
    )

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        _add_tar_bytes(archive, "manifest.json", manifest.model_dump_json(indent=2).encode("utf-8"))
        if raw_input is not None:
            _add_tar_bytes(archive, "input.pdf", raw_input)
    return atomic_write_bytes(output_archive, buffer.getvalue()), manifest


def inspect_repro_bundle(archive_path: Path) -> FailureReproManifest:
    """실패 재현 번들에서 안전 검사를 거쳐 FailureReproManifest를 읽어 반환한다."""
    with tarfile.open(archive_path, mode="r:gz") as archive:
        manifest_member: tarfile.TarInfo | None = None
        for member in archive.getmembers():
            safe_name = _validate_archive_member_safe(member)
            if safe_name == "manifest.json":
                manifest_member = member
        if manifest_member is None:
            raise SecurityRejectedError(
                "실패 번들에 manifest.json이 누락되었습니다.",
                error_code="REPRO_MANIFEST_MISSING",
                stage="repro",
            )
        extracted = archive.extractfile(manifest_member)
        if extracted is None:
            raise SecurityRejectedError(
                "manifest.json을 읽을 수 없습니다.",
                error_code="REPRO_MANIFEST_UNREADABLE",
                stage="repro",
            )
        return FailureReproManifest.model_validate_json(extracted.read().decode("utf-8"))


def _extract_bundle_input_pdf(archive_path: Path, target_path: Path) -> bool:
    """TarSlip 검증을 통과한 번들 내 input.pdf를 임시 경로에 추출하고 존재 여부를 반환한다."""
    with tarfile.open(archive_path, mode="r:gz") as archive:
        for member in archive.getmembers():
            if _validate_archive_member_safe(member) == "input.pdf":
                extracted = archive.extractfile(member)
                if extracted is not None:
                    target_path.write_bytes(extracted.read())
                    return True
    return False


def replay_repro_bundle(
    archive_path: Path,
    *,
    vlm_client: VlmClient | None = None,
) -> ReplayOutcome:
    """실패 번들을 격리 임시 디렉터리에 안전 해제하고 동일 옵션으로 파이프라인을 재실행한다."""
    manifest = inspect_repro_bundle(archive_path)
    with tempfile.TemporaryDirectory(prefix=f"repro_{manifest.job_id}_") as tmp_dir:
        input_path = Path(tmp_dir) / "input.pdf"
        if not _extract_bundle_input_pdf(archive_path, input_path):
            return ReplayOutcome(
                manifest=manifest,
                reproduced=False,
                replayed_error_code="REPRO_INPUT_NOT_ATTACHED",
                replayed_error_message="번들에 원본 input.pdf가 첨부되어 있지 않습니다.",
            )

        pipeline = DocumentPipeline(vlm_client=vlm_client)
        try:
            pipeline.process(
                input_path,
                job_id=f"repro-{manifest.job_id}",
                options=manifest.options,
                source_filename=manifest.source_filename,
            )
        except DocumentCoreError as exc:
            return ReplayOutcome(
                manifest=manifest,
                reproduced=(exc.error_code == manifest.error_code),
                replayed_error_code=exc.error_code,
                replayed_error_message=exc.message,
                replayed_succeeded=False,
            )
        except Exception as exc:
            code = f"UNHANDLED_{type(exc).__name__.upper()}"
            return ReplayOutcome(
                manifest=manifest,
                reproduced=(code == manifest.error_code),
                replayed_error_code=code,
                replayed_error_message=str(exc),
                replayed_succeeded=False,
            )
        return ReplayOutcome(manifest=manifest, reproduced=False, replayed_succeeded=True)


# ======== 노트 ========
# 1 TarSlip 및 심볼릭 링크 아카이브 공격 차단
#   설명: 허용 파일 화이트리스트(manifest.json, input.pdf)와 정규 파일 검사로 경로 탈출(CWE-22) 및 링크 탈출(CWE-59)을 원천 봉쇄한다.
#   관련: CWE-22, CWE-59
# 2 원자적 재현 번들 생성
#   설명: 메모리 버퍼에서 tar.gz를 완성한 뒤 atomic_write_bytes로 기록해 부분 손상 아카이브가 남지 않는다.
