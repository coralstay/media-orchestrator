// ---
// title: frontend_job_history_list
// description: 최근 제출된 도큐먼트 작업 목록을 표시하고 클릭 시 상세 결과를 조회하는 컴포넌트
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 이전 업로드 작업의 상태와 산출물을 페이지를 새로고침하지 않고 바로 다시 열어볼 수 있게 한다.
// [동작] 최근 DocumentJob 배열을 목록으로 렌더링하고, 선택·새로고침 이벤트를 상위로 전달한다.
// [확인] frontend/src/__tests__/App.test.tsx에서 렌더링을 검증한다.
// [한계] 최근 10건 요약만 표시하며 전체 페이지네이션 탐색은 REST API Link 헤더를 사용한다.
import type { DocumentJob } from "../types/documentApi";

interface JobHistoryListProps {
  jobs: DocumentJob[];
  activeJobId: string | null;
  onSelect: (job: DocumentJob) => void;
  onRefresh: () => void;
}

export function JobHistoryList({ jobs, activeJobId, onSelect, onRefresh }: JobHistoryListProps) {
  return (
    <section className="card" aria-label="최근 작업 목록">
      <div className="panel-header">
        <h2>3. 최근 작업 이력</h2>
        <button type="button" className="btn-secondary" onClick={onRefresh}>
          목록 새로고침
        </button>
      </div>
      {jobs.length === 0 ? (
        <p className="muted">표시할 작업 이력이 없습니다.</p>
      ) : (
        <ul className="job-list">
          {jobs.map((item) => (
            <li key={item.job_id}>
              <button
                type="button"
                className={`job-row ${item.job_id === activeJobId ? "job-row-active" : ""}`}
                onClick={() => onSelect(item)}
              >
                <span className="job-filename">{item.source_filename}</span>
                <span className={`badge badge-${item.state}`}>{item.state}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
