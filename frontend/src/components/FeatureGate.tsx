// ---
// title: frontend_feature_gate
// description: 서버 /v1/capabilities 응답 기반으로 환경·주체별 UI 기능 노출을 제어하는 선언적 FeatureGate 컴포넌트
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-15'
// updated_date: '2026-12-15'
// ---
// [왜] 단일 프론트엔드 번들에서 외부 공개 화면과 개발·권한 부여 사용자 화면을 안전하게 분기하려면
//   각 컴포넌트가 조건 분기를 흩뿌리지 않고 서버 단일 정본 capabilities 맵을 기준으로 선언적 게이트를 거쳐야 한다.
// [동작] FeatureGate는 features[feature]가 true일 때만 children을 렌더링하고, 비활성 시 fallback(기본 null)을 반환한다.
// [확인] frontend/src/__tests__/FeatureGate.test.tsx에서 운영 기본값·개발 프리뷰·주체별 분기를 검증한다.
// [한계] 프론트엔드 게이트는 UX 분기용이며, 실제 API 접근 보안은 백엔드 enforce_feature()가 강제한다.
import type { ReactNode } from "react";
import type { FeatureKey } from "../types/documentApi";

export const DEFAULT_PUBLIC_FEATURES: Readonly<Record<FeatureKey, boolean>> = {
  document_studio: true,
  job_history: true,
  admin_redrive: false,
  experimental_vlm_preview: false,
  dev_diagnostics_panel: false,
};

export interface FeatureGateProps {
  features: Readonly<Record<string, boolean>>;
  feature: FeatureKey;
  fallback?: ReactNode;
  children: ReactNode;
}

export function isPreviewEnvironment(environment: string | null | undefined): boolean {
  if (!environment) return false;
  const normalized = environment.trim().toLowerCase();
  return normalized !== "prod" && normalized !== "production";
}

export function FeatureGate({ features, feature, fallback = null, children }: FeatureGateProps) {
  if (!features[feature]) {
    return <>{fallback}</>;
  }
  return <>{children}</>;
}
