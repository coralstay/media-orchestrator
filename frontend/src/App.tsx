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
// [한계] API 키는 브라우저 탭 sessionStorage에만 보관해 탭을 닫으면 자동 삭제된다.
import { useCallback, useEffect, useRef, useState } from "react";
import { DEFAULT_PUBLIC_FEATURES, FeatureGate, isPreviewEnvironment } from "./components/FeatureGate";
import { JobHistoryList } from "./components/JobHistoryList";
import { JobResultPanel } from "./components/JobResultPanel";
import { PdfUploadCard } from "./components/PdfUploadCard";
import { useDocumentJobPolling } from "./hooks/useDocumentJobPolling";
import {
  fetchArtifactText,
  fetchCapabilities,
  fetchReadiness,
  listRecentJobs,
  submitPdfJob,
} from "./lib/documentApiClient";
import { TERMINAL_STATES } from "./types/documentApi";
import type { CapabilitiesSnapshot, DocumentJob, ExtractorBackend, ReadinessStatus } from "./types/documentApi";

const SESSION_API_KEY_STORAGE = "media_orch_api_key";

function loadSessionApiKey(): string {
  try {
    return window.sessionStorage.getItem(SESSION_API_KEY_STORAGE) ?? "";
  } catch {
    return "";
  }
}

export function App() {
  const [apiKey, setApiKey] = useState(loadSessionApiKey);
  const [readiness, setReadiness] = useState<ReadinessStatus | null>(null);
  const [capabilities, setCapabilities] = useState<CapabilitiesSnapshot | null>(null);
  const [activeJob, setActiveJob] = useState<DocumentJob | null>(null);
  const [pmdText, setPmdText] = useState<string | null>(null);
  const [recentJobs, setRecentJobs] = useState<DocumentJob[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [globalError, setGlobalError] = useState<string | null>(null);
  const pmdAbortRef = useRef<AbortController | null>(null);
  const latestPmdJobIdRef = useRef<string | null>(null);

  const handleApiKeyChange = useCallback((nextKey: string) => {
    setApiKey(nextKey);
    try {
      if (nextKey) {
        window.sessionStorage.setItem(SESSION_API_KEY_STORAGE, nextKey);
      } else {
        window.sessionStorage.removeItem(SESSION_API_KEY_STORAGE);
      }
    } catch {
      // sessionStorage가 차단된 프라이빗 모드에서도 메모리 상태로 정상 동작한다.
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void fetchReadiness(controller.signal)
      .then(setReadiness)
      .catch((err) => {
        if (!(err instanceof DOMException && err.name === "AbortError")) {
          setReadiness({ ready: false, database: false, storage: false });
        }
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void fetchCapabilities(apiKey, controller.signal).then((snapshot) => {
      if (!controller.signal.aborted) {
        setCapabilities(snapshot);
      }
    });
    return () => controller.abort();
  }, [apiKey]);

  const refreshHistory = useCallback(
    async (reportError = false) => {
      try {
        const list = await listRecentJobs(apiKey, 10);
        setRecentJobs(list.items);
      } catch (err) {
        if (reportError) {
          setGlobalError(err instanceof Error ? err.message : "작업 목록 조회에 실패했습니다.");
        }
      }
    },
    [apiKey],
  );

  const loadPortableMarkdown = useCallback(
    async (job: DocumentJob) => {
      pmdAbortRef.current?.abort();
      latestPmdJobIdRef.current = job.job_id;
      if (job.state !== "succeeded" || !job.artifacts.portable_markdown) {
        setPmdText(null);
        return;
      }
      const controller = new AbortController();
      pmdAbortRef.current = controller;
      setPmdText(null);
      try {
        const text = await fetchArtifactText(job.job_id, "portable_markdown", apiKey, controller.signal);
        if (latestPmdJobIdRef.current === job.job_id) {
          setPmdText(text);
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setGlobalError(err instanceof Error ? err.message : "산출물 조회에 실패했습니다.");
      }
    },
    [apiKey],
  );

  useEffect(() => () => pmdAbortRef.current?.abort(), []);

  const handleTerminalJob = useCallback(
    async (job: DocumentJob) => {
      await loadPortableMarkdown(job);
      await refreshHistory(false);
    },
    [loadPortableMarkdown, refreshHistory],
  );

  useDocumentJobPolling({
    activeJob,
    apiKey,
    onJobUpdated: setActiveJob,
    onTerminalReached: handleTerminalJob,
    onError: setGlobalError,
  });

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
      await refreshHistory(false);
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : "PDF 업로드에 실패했습니다.");
    } finally {
      setSubmitting(false);
    }
  }

  function handleSelectHistoryJob(job: DocumentJob) {
    setGlobalError(null);
    setPmdText(null);
    setActiveJob(job);
    void loadPortableMarkdown(job);
  }

  const readinessClass =
    readiness === null ? "badge-queued" : readiness.ready ? "badge-succeeded" : "badge-rejected";
  const readinessLabel =
    readiness === null
      ? "상태 확인 중"
      : readiness.ready
        ? "시스템 정상 (DB · Storage)"
        : "시스템 점검 필요 (DB · Storage 오류)";

  const activeFeatures: Readonly<Record<string, boolean>> = capabilities?.features ?? DEFAULT_PUBLIC_FEATURES;
  const showPreviewBanner = isPreviewEnvironment(capabilities?.environment);

  return (
    <div className="page-shell">
      <header className="top-bar">
        <div>
          <h1>Media Orchestrator</h1>
          <p className="muted">PDF 문서 → 포터블 마크다운(`pmd.v1`) 변환 스튜디오</p>
        </div>
        <div className="top-bar-actions">
          {showPreviewBanner && (
            <span className="badge badge-queued" data-testid="dev-preview-badge">
              DEV PREVIEW ({capabilities?.environment})
            </span>
          )}
          <span className={`badge ${readinessClass}`}>{readinessLabel}</span>
          <a href="/docs" className="btn-secondary">
            Swagger API 문서
          </a>
        </div>
      </header>

      <FeatureGate features={activeFeatures} feature="dev_diagnostics_panel">
        <section className="alert" data-testid="dev-diagnostics-panel" aria-label="개발자 프리뷰 진단">
          <strong>개발·권한 전용 미리보기 활성</strong> — 주체: <code>{capabilities?.principal ?? "developer"}</code> (
          <code>{capabilities?.role ?? "developer"}</code>), 환경: <code>{capabilities?.environment ?? "development"}</code>
        </section>
      </FeatureGate>

      {globalError && (
        <div className="alert alert-error" role="alert">
          {globalError}
        </div>
      )}

      <main className="main-grid">
        <PdfUploadCard
          apiKey={apiKey}
          onApiKeyChange={handleApiKeyChange}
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

      <FeatureGate features={activeFeatures} feature="job_history">
        <JobHistoryList
          jobs={recentJobs}
          activeJobId={activeJob?.job_id ?? null}
          onSelect={handleSelectHistoryJob}
          onRefresh={() => void refreshHistory(true)}
        />
      </FeatureGate>
    </div>
  );
}
