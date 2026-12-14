// ---
// title: frontend_job_result_panel
// description: 선택된 문서 작업의 처리 상태·텔레메트리·포터블 마크다운 미리보기·4종 산출물·실패 재현 번들 표시 패널
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 작업 상태 표시, 성공 산출물 미리보기/복사/다운로드, 보안 차단 시 실패 재현 번들 안내를 한곳에 모은다.
// [동작] DocumentJob과 포터블 마크다운 본문을 받아 상태 배지, 지표, 4종 다운로드 버튼, 오류 원인을 렌더링한다.
// [확인] frontend/src/__tests__/App.test.tsx에서 성공 PMD 렌더링 및 다운로드 동작을 검증한다.
// [한계] 대용량 문서의 마크다운 구문 강조(Syntax Highlight) 없이 안전한 원문 `<pre>`로 표시해 XSS 위험을 제거한다.
import { useEffect, useRef, useState } from "react";
import { downloadBinaryEndpoint } from "../lib/documentApiClient";
import { TERMINAL_STATES } from "../types/documentApi";
import type { DocumentJob, OutputFormat } from "../types/documentApi";

interface JobResultPanelProps {
  job: DocumentJob | null;
  pmdText: string | null;
  apiKey: string;
  onError: (message: string) => void;
}

const ARTIFACT_BUTTONS: ReadonlyArray<{ format: OutputFormat; label: string; filename: string; key: keyof DocumentJob["artifacts"] }> = [
  { format: "portable_markdown", label: "document.pmd.md", filename: "document.pmd.md", key: "portable_markdown" },
  { format: "json", label: "document.json", filename: "document.json", key: "json_document" },
  { format: "chunks", label: "chunks.jsonl", filename: "chunks.jsonl", key: "chunks" },
  { format: "report", label: "report.json", filename: "report.json", key: "report" },
];

export function JobResultPanel({ job, pmdText, apiKey, onError }: JobResultPanelProps) {
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | undefined>(undefined);

  useEffect(() => {
    setCopied(false);
    return () => {
      if (copyTimerRef.current !== undefined) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, [job?.job_id]);

  if (!job) {
    return (
      <section className="card" aria-label="변환 결과">
        <h2>2. 변환 결과 및 포터블 마크다운</h2>
        <p className="muted">PDF 파일을 업로드하면 처리 상태와 포터블 마크다운(`.pmd.md`) 결과가 여기에 표시됩니다.</p>
      </section>
    );
  }

  async function handleCopyPmd() {
    if (!pmdText) return;
    try {
      await navigator.clipboard.writeText(pmdText);
      setCopied(true);
      if (copyTimerRef.current !== undefined) {
        window.clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = window.setTimeout(() => setCopied(false), 1800);
    } catch {
      onError("클립보드 복사에 실패했습니다.");
    }
  }

  async function handleDownload(url: string, filename: string) {
    try {
      await downloadBinaryEndpoint(url, filename, apiKey);
    } catch (err) {
      onError(err instanceof Error ? err.message : "다운로드에 실패했습니다.");
    }
  }

  return (
    <section className="card" aria-label="변환 결과">
      <div className="panel-header">
        <h2>2. 작업 결과</h2>
        <span className={`badge badge-${job.state}`}>{job.state}</span>
      </div>

      <dl className="meta-grid">
        <div>
          <dt>작업 ID</dt>
          <dd><code>{job.job_id}</code></dd>
        </div>
        <div>
          <dt>파일명</dt>
          <dd>{job.source_filename}</dd>
        </div>
        <div>
          <dt>페이지 통과</dt>
          <dd>{job.page_count !== null ? `${job.pages_passed ?? 0} / ${job.page_count}` : "처리 중"}</dd>
        </div>
        <div>
          <dt>처리 시간 / 피크 메모리</dt>
          <dd>
            {job.total_duration_ms !== null ? `${Math.round(job.total_duration_ms)} ms` : "-"}
            {" / "}
            {job.peak_rss_mb !== null ? `${job.peak_rss_mb.toFixed(1)} MiB` : "-"}
          </dd>
        </div>
      </dl>

      {!TERMINAL_STATES.has(job.state) && (
        <p className="muted">문서를 처리 중입니다. 완료될 때까지 1.5초 간격으로 상태를 자동 갱신합니다.</p>
      )}

      {(job.state === "rejected" || job.state === "dead_letter") && (
        <div className="alert alert-error" role="alert">
          <strong>[{job.error_code ?? "ERROR"}]</strong> {job.error_message ?? "문서 처리가 중단되었습니다."}
          {job.has_repro_bundle && (
            <div className="repro-box">
              {job.repro_replay_command && <code>{job.repro_replay_command}</code>}
              <button
                type="button"
                className="btn-secondary"
                onClick={() =>
                  void handleDownload(
                    job.links.repro_bundle?.href ?? `/v1/documents/jobs/${encodeURIComponent(job.job_id)}/repro-bundle`,
                    `${job.job_id}_repro_bundle.tar.gz`,
                  )
                }
              >
                실패 재현 번들(.tar.gz) 다운로드
              </button>
            </div>
          )}
        </div>
      )}

      {job.state === "succeeded" && (
        <>
          <div className="artifact-bar">
            {ARTIFACT_BUTTONS.filter((item) => job.artifacts[item.key]).map((item) => (
              <button
                key={item.format}
                type="button"
                className="btn-secondary"
                onClick={() =>
                  void handleDownload(
                    job.links[`artifact_${item.format}`]?.href ??
                      `/v1/documents/jobs/${encodeURIComponent(job.job_id)}/artifacts/${item.format}`,
                    `${job.job_id}_${item.filename}`,
                  )
                }
              >
                {item.label}
              </button>
            ))}
            {pmdText && (
              <button type="button" className="btn-secondary" onClick={() => void handleCopyPmd()}>
                {copied ? "복사 완료" : "PMD 본문 복사"}
              </button>
            )}
          </div>

          <div className="pmd-preview">
            <div className="pmd-preview-header">Portable Markdown (pmd.v1)</div>
            <pre>
              {!job.artifacts.portable_markdown
                ? "이 작업에는 포터블 마크다운 산출물이 포함되지 않았습니다."
                : (pmdText ?? "포터블 마크다운을 불러오는 중...")}
            </pre>
          </div>
        </>
      )}
    </section>
  );
}
