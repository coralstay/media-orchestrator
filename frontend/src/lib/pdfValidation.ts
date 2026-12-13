// ---
// title: frontend_pdf_validation
// description: 브라우저 업로드 직전 PDF 전용 확장자·크기·%PDF- 매직 바이트를 선검증하는 순수 모듈
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 비-PDF 파일이나 빈 파일·초대용량 파일을 서버까지 전송하기 전에 브라우저에서 즉시 차단해 대역폭과 Cloud Run 비용을 아낀다.
// [동작] 확장자(.pdf)·파일 크기(1B~100MiB)·선두 1024바이트 내 %PDF- 매직 시그니처를 검사해 한국어 오류 메시지를 반환한다.
// [확인] frontend/src/__tests__/pdfValidation.test.ts 단위 테스트로 검증한다.
// [한계] 최종 보안 검사(악성 PDF 태그·압축 폭탄)는 백엔드 Stage 0 preflight.py가 신뢰 경계로 수행한다.

export const MAX_PDF_BYTES = 100 * 1024 * 1024;

export interface PdfValidationResult {
  valid: boolean;
  reason: string | null;
}

function readPrefixBytes(file: File, limit: number): Promise<Uint8Array> {
  const slice = file.slice(0, limit);
  if (typeof slice.arrayBuffer === "function") {
    return slice.arrayBuffer().then((buf) => new Uint8Array(buf));
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.onerror = () => reject(reader.error ?? new Error("파일 읽기 실패"));
    reader.readAsArrayBuffer(slice);
  });
}

function containsPdfMagicHeader(bytes: Uint8Array): boolean {
  const signature = [0x25, 0x50, 0x44, 0x46, 0x2d]; // %PDF-
  for (let i = 0; i <= bytes.length - signature.length; i += 1) {
    let matched = true;
    for (let j = 0; j < signature.length; j += 1) {
      if (bytes[i + j] !== signature[j]) {
        matched = false;
        break;
      }
    }
    if (matched) {
      return true;
    }
  }
  return false;
}

export function validatePdfMetadata(file: File): PdfValidationResult {
  const lowered = file.name.trim().toLowerCase();
  if (!lowered.endsWith(".pdf")) {
    return { valid: false, reason: "PDF 파일(.pdf)만 업로드할 수 있습니다." };
  }
  if (file.size <= 0) {
    return { valid: false, reason: "빈 파일(0 바이트)은 업로드할 수 없습니다." };
  }
  if (file.size > MAX_PDF_BYTES) {
    return { valid: false, reason: "파일 크기가 허용 상한(100 MiB)을 초과했습니다." };
  }
  return { valid: true, reason: null };
}

export async function validatePdfFile(file: File): Promise<PdfValidationResult> {
  const metaResult = validatePdfMetadata(file);
  if (!metaResult.valid) {
    return metaResult;
  }
  const head = await readPrefixBytes(file, 1024);
  if (!containsPdfMagicHeader(head)) {
    return {
      valid: false,
      reason: "유효한 PDF 시그니처(%PDF-)가 없는 파일입니다. 확장자만 바꾼 파일은 업로드할 수 없습니다.",
    };
  }
  return { valid: true, reason: null };
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KiB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}
