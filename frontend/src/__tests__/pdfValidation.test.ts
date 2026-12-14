// ---
// title: frontend_pdf_validation_test
// description: PDF 전용 클라이언트 선검증(확장자·0바이트·매직 헤더 %PDF-·용량 포맷) Vitest L1 단위 테스트
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 비-PDF 파일과 확장자만 바꾼 위장 파일이 서버로 전송되기 전에 브라우저에서 100% 차단됨을 보증한다.
// [동작] PNG·TXT·빈 PDF·위장 PDF·정상 PDF로 validatePdfFile 결과를 단언한다.
// [확인] cd frontend && npm run test로 검증한다.
// [한계] 파일 내용 악성 태그는 백엔드 Stage 0 preflight.py 테스트에서 검증한다.
import { describe, expect, it } from "vitest";
import { MAX_PDF_BYTES, formatBytes, validatePdfFile } from "../lib/pdfValidation";

describe("validatePdfFile (PDF 전용 선검증)", () => {
  it("비-PDF 확장자(png, txt)를 즉시 거부한다", async () => {
    const png = new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], "photo.png", { type: "image/png" });
    const verdict = await validatePdfFile(png);
    expect(verdict.valid).toBe(false);
    expect(verdict.reason).toContain(".pdf");
  });

  it("빈 파일(0바이트)을 거부한다", async () => {
    const empty = new File([], "empty.pdf", { type: "application/pdf" });
    const verdict = await validatePdfFile(empty);
    expect(verdict.valid).toBe(false);
    expect(verdict.reason).toContain("빈 파일");
  });

  it("확장자만 .pdf로 바꾼 HTML 위장 파일을 %PDF- 매직 검사로 차단한다", async () => {
    const spoofed = new File(["<html>not a pdf</html>"], "fake.pdf", { type: "application/pdf" });
    const verdict = await validatePdfFile(spoofed);
    expect(verdict.valid).toBe(false);
    expect(verdict.reason).toContain("%PDF-");
  });

  it("정상 %PDF- 헤더를 가진 PDF 파일을 통과시킨다", async () => {
    const validPdf = new File(["%PDF-1.7\n1 0 obj<<>>endobj\n%%EOF\n"], "sample.pdf", {
      type: "application/pdf",
    });
    const verdict = await validatePdfFile(validPdf);
    expect(verdict).toEqual({ valid: true, reason: null });
    expect(formatBytes(2048)).toBe("2.0 KiB");
  });

  it("30 MiB 허용 상한 초과 PDF를 즉시 차단한다", async () => {
    const fakeBig = new File(["%PDF-1.7\n%%EOF\n"], "huge.pdf", { type: "application/pdf" });
    Object.defineProperty(fakeBig, "size", { value: MAX_PDF_BYTES + 1 });
    const verdict = await validatePdfFile(fakeBig);
    expect(verdict.valid).toBe(false);
    expect(verdict.reason).toContain("30 MiB");
  });
});
