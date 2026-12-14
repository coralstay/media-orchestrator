// ---
// title: frontend_pdf_upload_card
// description: PDF 전용 드래그앤드롭 파일 선택·추출기 옵션·API 키 입력 카드 컴포넌트
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 파일 선택·드래그앤드롭·PDF 선검증·업로드 옵션 UI를 독립 컴포넌트로 분리해 App.tsx 가독성을 유지한다.
// [동작] accept="application/pdf,.pdf"와 validatePdfFile()로 비-PDF 파일을 즉시 거부하고, 유효 PDF만 onSubmit으로 전달한다.
// [확인] frontend/src/__tests__/App.test.tsx에서 비-PDF 차단 및 정상 업로드 호출을 검증한다.
// [한계] 다중 파일 일괄 업로드 큐는 추후 확장 범위이며 현재 단일 PDF 제출에 집중한다.
import { useRef, useState } from "react";
import type { ChangeEvent, DragEvent, FormEvent } from "react";
import { formatBytes, validatePdfFile } from "../lib/pdfValidation";
import type { ExtractorBackend } from "../types/documentApi";

interface PdfUploadCardProps {
  apiKey: string;
  onApiKeyChange: (nextKey: string) => void;
  submitting: boolean;
  onSubmitPdf: (file: File, extractor: ExtractorBackend, rejectDangerousPdf: boolean) => Promise<void>;
}

export function PdfUploadCard({
  apiKey,
  onApiKeyChange,
  submitting,
  onSubmitPdf,
}: PdfUploadCardProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const selectionSeqRef = useRef(0);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [extractor, setExtractor] = useState<ExtractorBackend>("pymupdf");
  const [rejectDangerousPdf, setRejectDangerousPdf] = useState(true);

  async function inspectAndSelect(file: File | undefined) {
    const seq = ++selectionSeqRef.current;
    setValidationError(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    try {
      const verdict = await validatePdfFile(file);
      if (seq !== selectionSeqRef.current) return;
      if (!verdict.valid) {
        setSelectedFile(null);
        setValidationError(verdict.reason);
        return;
      }
      setSelectedFile(file);
    } catch {
      if (seq !== selectionSeqRef.current) return;
      setSelectedFile(null);
      setValidationError("선택한 파일을 읽지 못했습니다. 파일 권한과 손상 여부를 확인해 주세요.");
    }
  }

  function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const picked = event.target.files?.[0];
    event.target.value = "";
    void inspectAndSelect(picked);
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setIsDragging(false);
    void inspectAndSelect(event.dataTransfer.files?.[0]);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedFile) {
      setValidationError("먼저 유효한 PDF 파일을 선택해 주세요.");
      return;
    }
    await onSubmitPdf(selectedFile, extractor, rejectDangerousPdf);
  }

  return (
    <section className="card" aria-label="PDF 업로드">
      <h2>1. PDF 문서 업로드</h2>
      <form onSubmit={(e) => void handleSubmit(e)} className="upload-form">
        <label className="field">
          <span>API 인증 키 (X-API-Key, 운영 환경 필수)</span>
          <input
            type="password"
            value={apiKey}
            onChange={(e) => onApiKeyChange(e.target.value)}
            placeholder="Secret Manager 클라이언트 키 입력 (로컬 개발 시 생략 가능)"
            autoComplete="off"
          />
        </label>

        <input
          ref={inputRef}
          type="file"
          accept="application/pdf,.pdf"
          aria-label="PDF 파일 선택"
          className="visually-hidden"
          onChange={handleFileInputChange}
        />

        <div
          className={`dropzone ${isDragging ? "dropzone-active" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setIsDragging(true);
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              setIsDragging(false);
            }
          }}
          onDrop={handleDrop}
          onClick={() => inputRef.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              inputRef.current?.click();
            }
          }}
        >
          {selectedFile ? (
            <div className="selected-file">
              <strong>{selectedFile.name}</strong>
              <span className="muted">{formatBytes(selectedFile.size)} · PDF 매직 헤더 확인 완료</span>
            </div>
          ) : (
            <div className="dropzone-placeholder">
              <strong>PDF 파일을 여기에 끌어다 놓거나 클릭해 선택하세요</strong>
              <span className="muted">.pdf 전용 · 최대 30 MiB · %PDF- 시그니처 사전 검증</span>
            </div>
          )}
        </div>

        {validationError && (
          <p className="alert alert-error" role="alert">
            {validationError}
          </p>
        )}

        <div className="options-row">
          <label className="field-inline">
            <span>텍스트 추출기</span>
            <select
              value={extractor}
              onChange={(e) => setExtractor(e.target.value as ExtractorBackend)}
              disabled={submitting}
            >
              <option value="pymupdf">PyMuPDF (권장 · 고속)</option>
              <option value="pypdf">pypdf (순수 Python 폴백)</option>
            </select>
          </label>

          <label className="checkbox-inline">
            <input
              type="checkbox"
              checked={rejectDangerousPdf}
              onChange={(e) => setRejectDangerousPdf(e.target.checked)}
              disabled={submitting}
            />
            <span>악성 PDF 태그(/JavaScript · /Launch) 차단</span>
          </label>
        </div>

        <button type="submit" className="btn-primary" disabled={!selectedFile || submitting}>
          {submitting ? "업로드 및 처리 중..." : "포터블 마크다운(.pmd.md)으로 변환"}
        </button>
      </form>
    </section>
  );
}
