// ---
// title: frontend_app
// description: PDF 업로드·조건부 폴링(ETag/304)·포터블 마크다운 조회·서비스 준비 상태를 조율하는 루트 컴포넌트
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 백엔드 REST 계약과 3개 화면 컴포넌트(업로드·결과·이력) 사이의 상태와 폴링 수명주기를 한곳에서 명확히 관리한다.
// [동작] /readyz 상태 확인, PDF 제출, 1.5초 간격 조건부 GET 폴링(429 Retry-After 존중), 완료 시 .pmd.md 자동 로드를 수행한다.
// [확인] frontend/src/__tests__/App.test.tsx에서 전체 사용자 흐름을 검증한다.
// [한계] API 키는 브라우저 탭 세션 메모리(React state)에만 보관해 새로고침 시 초기화된다.
import { useCallback, useEffect, useState } from "react";
import { JobHistoryList } from "./components/JobHistoryList";
import { JobResultPanel } from "./components/JobResultPanel";
import { PdfUploadCard } from "./components/PdfUploadCard";
import {
  ApiRequestError,
  fetchArtifactText,
  fetchReadiness,
  listRecentJobs,
  pollDocumentJob,
  submitPdfJob,
} from "./lib/documentApiClient";
import { TERMINAL_STATES } from "./types/documentApi";
import type { DocumentJob, ExtractorBackend, ReadinessStatus } from "./types/documentApi";

export function App() {
  const [apiKey, setApiKey] = useState("");
  const [readiness, setReadiness] = useState<ReadinessStatus | null>(null);
  const [activeJob, setActiveJob] = useState<DocumentJob | null>(null);
  const [pmdText, setPmdText] = useState<string | null>(null);
  const [recentJobs, setRecentJobs] = useState<DocumentJob[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [globalError, setGlobalError] = useState<string | null>(null);

  useEffect(() => {
    void fetchReadiness()
      .then(setReadiness)
      .catch(() => setReadiness({ ready: false, database: false, storage: false }));
  }, []);

  const refreshHistory = useCallback(async () => {
    try {
      const list = await listRecentJobs(apiKey, 10);
      setRecentJobs(list.items);
    } catch {
      // 인증 키 미입력(401) 상태에서는 이력 오류 배너를 띄우지 않고 조용히 대기한다.
    }
  }, [apiKey]);

  const loadPortableMarkdown = useCallback(
    async (job: DocumentJob) => {
      if (job.state !== "succeeded" || !job.artifacts.portable_markdown) {
        setPmdText(null);
        return;
      }
      try {
        const text = await fetchArtifactText(job.job_id, "portable_markdown", apiKey);
        setPmdText(text);
      } catch (err) {
        setGlobalError(err instanceof Error ? err.message : "산출물 조회에 실패했습니다.");
      }
    },
    [apiKey],
  );

  // 진행 중 작업에 대해 1.5초 간격 조건부 GET(ETag/304) 폴링 수행
  useEffect(() => {
    if (!activeJob || TERMINAL_STATES.has(activeJob.state)) {
      return undefined;
    }
    let cancelled = false;
    let timerId: number | undefined;

    async function tick(delayMs: number) {
      timerId = window.setTimeout(async () => {
        if (cancelled || !activeJob) return;
        try {
          const updated = await pollDocumentJob(activeJob.job_id, apiKey, activeJob.etag);
          if (cancelled) return;
          if (updated) {
            setActiveJob(updated);
            if (TERMINAL_STATES.has(updated.state)) {
              await loadPortableMarkdown(updated);
              await refreshHistory();
              return;
            }
          }
          void tick(1500);
        } catch (err) {
          if (cancelled) return;
          if (err instanceof ApiRequestError && err.status === 429) {
            void tick((err.retryAfterSeconds ?? 2) * 1000);
            return;
          }
          setGlobalError(err instanceof Error ? err.message : "상태 조회 중 오류가 발생했습니다.");
        }
      }, delayMs);
    }

    void tick(1500);
    return () => {
      cancelled = true;
      if (timerId !== undefined) {
        window.clearTimeout(timerId);
      }
    };
  }, [activeJob, apiKey, loadPortableMarkdown, refreshHistory]);

  async function handleSubmitPdf(
    file: File,
    extractor: ExtractorBackend,
    rejectDangerousPdf: boolean,
  ) {
    setGlobalError(null);
    setPmdText(null);
    setSubmitting(true);
    try {
      const created = await submitPdfJob({ file, apiKey, extractor, rejectDangerousPdf });
      setActiveJob(created);
      if (TERMINAL_STATES.has(created.state)) {
        await loadPortableMarkdown(created);
      }
      await refreshHistory();
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : "PDF 업로드에 실패했습니다.");
    } finally {
      setSubmitting(false);
    }
  }

  function handleSelectHistoryJob(job: DocumentJob) {
    setGlobalError(null);
    setActiveJob(job);
    void loadPortableMarkdown(job);
  }

  return (
    <div className="page-shell">
      <header className="top-bar">
        <div>
          <h1>Media Orchestrator</h1>
          <p className="muted">PDF 문서 → 포터블 마크다운(`pmd.v1`) 변환 스튜디오</p>
        </div>
        <div className="top-bar-actions">
          <span className={`badge ${readiness?.ready ? "badge-succeeded" : "badge-queued"}`}>
            {readiness?.ready ? "시스템 정상 (DB · Storage)" : "상태 확인 중"}
          </span>
          <a href="/docs" className="btn-secondary">
            Swagger API 문서
          </a>
        </div>
      </header>

      {globalError && (
        <div className="alert alert-error" role="alert">
          {globalError}
        </div>
      )}

      <main className="main-grid">
        <PdfUploadCard
          apiKey={apiKey}
          onApiKeyChange={setApiKey}
          submitting={submitting}
          onSubmitPdf={handleSubmitPdf}
        />
        <JobResultPanel
          job={activeJob}
          pmdText={pmdText}
          apiKey={apiKey}
          onError={setGlobalError}
        />
      </main>

      <JobHistoryList
        jobs={recentJobs}
        activeJobId={activeJob?.job_id ?? null}
        onSelect={handleSelectHistoryJob}
        onRefresh={() => void refreshHistory()}
      />
    </div>
  );
}
