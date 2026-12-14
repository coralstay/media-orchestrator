// ---
// title: frontend_use_document_job_polling
// description: 진행 중 도큐먼트 작업에 대해 1.5초 간격 조건부 GET(ETag/304) 및 429 Retry-After 폴링을 수행하는 React 커스텀 훅
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] App.tsx에 타이머·폴링·429 백오프 부수효과가 섞이면 컴포넌트 가독성이 떨어진다.
//   표준 React 관례(hooks/use*.ts)로 폴링 수명주기를 분리해 App.tsx를 선언적 조합으로 유지한다.
// [동작] 비종료 작업에 대해 1.5초 간격 조건부 폴링을 돌고, 종료 상태 도달 시 콜백을 호출한다.
// [확인] frontend/src/__tests__/App.test.tsx 및 npm run typecheck로 검증한다.
// [한계] 실시간 Server-Sent Events 대신 서버리스 Cloud Run(min=0)과 궁합이 좋은 조건부 GET 폴링을 사용한다.
import { useEffect, useRef } from "react";
import { ApiRequestError, pollDocumentJob } from "../lib/documentApiClient";
import { TERMINAL_STATES } from "../types/documentApi";
import type { DocumentJob } from "../types/documentApi";

const POLL_INTERVAL_MS = 1500;
const MAX_POLL_ATTEMPTS = 120;
const MAX_CONSECUTIVE_TRANSIENT_ERRORS = 3;

interface UseDocumentJobPollingOptions {
  activeJob: DocumentJob | null;
  apiKey: string;
  onJobUpdated: (job: DocumentJob) => void;
  onTerminalReached: (job: DocumentJob) => Promise<void>;
  onError: (message: string) => void;
}

export function useDocumentJobPolling({
  activeJob,
  apiKey,
  onJobUpdated,
  onTerminalReached,
  onError,
}: UseDocumentJobPollingOptions): void {
  const apiKeyRef = useRef(apiKey);
  apiKeyRef.current = apiKey;

  const jobId = activeJob?.job_id ?? null;
  const jobState = activeJob?.state ?? null;
  const etagRef = useRef<string | undefined>(activeJob?.etag);
  etagRef.current = activeJob?.etag;

  useEffect(() => {
    if (!jobId || !jobState || TERMINAL_STATES.has(jobState)) {
      return undefined;
    }
    let cancelled = false;
    let timerId: number | undefined;
    let attempts = 0;
    let transientErrors = 0;
    let controller = new AbortController();

    function scheduleTick(delayMs: number) {
      timerId = window.setTimeout(async () => {
        if (cancelled || !jobId) return;
        attempts += 1;
        if (attempts > MAX_POLL_ATTEMPTS) {
          onError("작업 상태 폴링 제한 시간을 초과했습니다. 잠시 후 목록을 새로고침해 확인해 주세요.");
          return;
        }
        controller = new AbortController();
        try {
          const updated = await pollDocumentJob(jobId, apiKeyRef.current, etagRef.current, controller.signal);
          if (cancelled) return;
          transientErrors = 0;
          if (updated) {
            etagRef.current = updated.etag;
            onJobUpdated(updated);
            if (TERMINAL_STATES.has(updated.state)) {
              await onTerminalReached(updated);
              return;
            }
          }
          scheduleTick(POLL_INTERVAL_MS);
        } catch (err) {
          if (cancelled || (err instanceof DOMException && err.name === "AbortError")) return;
          if (err instanceof ApiRequestError && err.status === 429) {
            scheduleTick(Math.max(1, err.retryAfterSeconds ?? 2) * 1000);
            return;
          }
          const isRetryable = !(err instanceof ApiRequestError) || err.status >= 500;
          if (isRetryable && transientErrors < MAX_CONSECUTIVE_TRANSIENT_ERRORS) {
            transientErrors += 1;
            scheduleTick(3000 * transientErrors);
            return;
          }
          onError(err instanceof Error ? err.message : "상태 조회 중 오류가 발생했습니다.");
        }
      }, delayMs);
    }

    scheduleTick(POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      controller.abort();
      if (timerId !== undefined) {
        window.clearTimeout(timerId);
      }
    };
  }, [jobId, jobState, onError, onJobUpdated, onTerminalReached]);
}
