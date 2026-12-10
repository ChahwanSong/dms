import { useState } from "react";
import { Routes, Route, Navigate, useLocation } from "react-router-dom";
import { AuthProvider } from "./AuthContext";
import { AppShell } from "./AppShell";
import { ErrorBoundary } from "./ErrorBoundary";
import { RequireRole, SessionCheckFailed } from "./RequireRole";
import { useMe } from "../features/auth/useAuth";
import { ApiError } from "../lib/api";
import { Login } from "../features/auth/Login";
import { JobsList } from "../features/jobs/JobsList";
import { SubmitJob } from "../features/jobs/SubmitJob";
import { RequestDetail } from "../features/jobs/RequestDetail";
import { StoragesList } from "../features/storages/StoragesList";
import { Dashboard } from "../features/dashboard/Dashboard";
import { BatchesList } from "../features/batches/BatchesList";
import { UsageAnalysis } from "../features/usage/UsageAnalysis";
import { BatchCreate } from "../features/batches/BatchCreate";
import { BatchDetail } from "../features/batches/BatchDetail";
import { BatchSchedulesPage } from "../features/batches/BatchSchedulesPage";
import { AuditLog } from "../features/audit/AuditLog";
import { MailSettingsPage } from "../features/mail/MailSettingsPage";
import { PortalSettingsPage } from "../features/portal/PortalSettingsPage";
import { PoliciesList } from "../features/policies/PoliciesList";
import { DenylistList } from "../features/denylist/DenylistList";
import { ControlStatePage } from "../features/control/ControlStatePage";
import { ArtifactBasePage } from "../features/control/ArtifactBasePage";
import { AccountsList } from "../features/accounts/AccountsList";
import { NodesList } from "../features/nodes/NodesList";
import { MountsPage } from "../features/mounts/MountsPage";
import { BuildForm } from "../features/builds/BuildForm";
import { BuildHistory } from "../features/builds/BuildHistory";
import { RegistryImages } from "../features/builds/RegistryImages";
import { BuildDetail } from "../features/builds/BuildDetail";
import { ReleasesPage } from "../features/releases/ReleasesPage";

function Home() {
  const me = useMe();
  // 누른 「다시 시도」가 도는 동안 패널을 그대로 둔다(RequireRole 과 같은 패턴·같은 패널, 2026-12-10 T2 리뷰 -- 예전엔
  // 「불러오는 중…」으로 바뀌며 버튼이 언마운트돼 포커스가 body 로 떨어졌다. useMe 재시도로 그 공백이 약 1.5초다).
  const [retrying, setRetrying] = useState(false);
  // isPending(RequireRole 과 같은 술어, 2026-12-10 dms-k8s 7434e1c5 #2 이식): useMe 의 5xx 재시도는 숨은 탭에서 일시정지한다
  // (fetchStatus paused) -- 그때 isLoading 은 거짓이라 아래 「/jobs」로 빠져 관리자가 탭에 돌아와도 /admin/dashboard 가 아니라
  // /jobs 에 남았다.
  if (me.isPending && !retrying) return <div className="p-6 text-muted">불러오는 중…</div>;
  // §2.4-5: 일시 500/네트워크 오류를 /login 으로 흘려보내면 로그인된 관리자가 "세션
  // 만료"로 오독하고 재로그인한다 -- 리다이렉트 없이 오류 문구 + 재시도를 렌더한다.
  // 단 401(세션 없음)은 진짜 "로그인 필요"라 기존 리다이렉트에 맡긴다: 여기서
  // 오류 화면을 띄우면 문구가 거짓말이 될 뿐 아니라, dms:unauthorized -> me 무효화
  // -> 재조회 401 무한 루프가 된다(AuthContext 는 관찰자가 /login 이동으로
  // 언마운트되어야 루프가 끊긴다 -- AuthContext.tsx 주석 참고).
  // 세션 없음(401)은 /login 으로 바로(2026-12-10, dms-k8s 73d29c1e 이식 — 직전 데이터가 남아 있어도) -- /jobs 를 거치면
  // RequireRole 이 state.from=/jobs 를 실어(로그인 뒤 복귀) 관리자가 로그인 뒤 대시보드가 아니라 /jobs 에 내렸다. from 없이 가면
  // 로그인 뒤 「/」 → 역할별 첫 화면이다.
  const unauthorized = me.isError && me.error instanceof ApiError && me.error.status === 401;
  if (unauthorized) return <Navigate to="/login" replace />;
  // 패널은 데이터가 없을 때만(RequireRole 과 같은 술어 — 2026-12-10 교차 리뷰): 확인된 세션의 재조회만 5xx 로 실패한 상태(status
  // error + 직전 데이터)에서 브레드크럼 HOME 을 누르면 데이터를 두고도 패널을 그렸다. 데이터가 있으면 아래 역할 이동 — 도착한 화면은
  // RequireRole 이 직전 데이터로 유지한다.
  if ((me.isError || retrying) && me.data === undefined) {
    return (
      <SessionCheckFailed retrying={retrying} attempt={me.errorUpdateCount}
                          onRetry={() => { setRetrying(true); void me.refetch().finally(() => setRetrying(false)); }} />
    );
  }
  if (me.data === undefined) return <Navigate to="/login" replace />;
  if (me.data.role === "admin") return <Navigate to="/admin/dashboard" replace />;
  return <Navigate to="/jobs" replace />;
}

export function AppRouter() {
  // AppRouter는 main.tsx에서 <BrowserRouter><AppRouter /></BrowserRouter>로
  // 마운트되고(테스트는 MemoryRouter) -- useLocation은 Router 컨텍스트 안에서만
  // 쓸 수 있는데, AppRouter 자체가 그 컨텍스트의 자식이므로 여기서 바로 쓸 수 있다.
  const { pathname } = useLocation();
  return (
    <AuthProvider>
      {/* key가 없으면 location이 바뀌어도(뒤로가기, 주소창 편집) 이미 잡힌 에러
          상태가 그대로 남아 "다시 시도"를 누르기 전까지 계속 같은 폴백만 보여준다
          -- AppShell의 안쪽 경계와 같은 이유로 여기도 key={pathname}이 필요하다. */}
      <ErrorBoundary key={pathname}>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/" element={<Home />} />
          <Route path="/jobs" element={<RequireRole><AppShell><JobsList /></AppShell></RequireRole>} />
          <Route path="/jobs/new" element={<RequireRole><AppShell><SubmitJob /></AppShell></RequireRole>} />
          <Route path="/jobs/:requestId" element={<RequireRole><AppShell><RequestDetail /></AppShell></RequireRole>} />
          <Route path="/admin/storages" element={<RequireRole role="admin"><AppShell><StoragesList /></AppShell></RequireRole>} />
          <Route path="/admin/dashboard" element={<RequireRole role="admin"><AppShell><Dashboard /></AppShell></RequireRole>} />
          <Route path="/admin/batches" element={<RequireRole role="admin"><AppShell><BatchesList /></AppShell></RequireRole>} />
          <Route path="/admin/usage" element={<RequireRole role="admin"><AppShell><UsageAnalysis /></AppShell></RequireRole>} />
          <Route path="/admin/batches/new" element={<RequireRole role="admin"><AppShell><BatchCreate /></AppShell></RequireRole>} />
          <Route path="/admin/batches/:batchId" element={<RequireRole role="admin"><AppShell><BatchDetail /></AppShell></RequireRole>} />
          <Route path="/admin/batch-schedules" element={<RequireRole role="admin"><AppShell><BatchSchedulesPage /></AppShell></RequireRole>} />
          <Route path="/admin/audit" element={<RequireRole role="admin"><AppShell><AuditLog /></AppShell></RequireRole>} />
          <Route path="/admin/mail" element={<RequireRole role="admin"><AppShell><MailSettingsPage /></AppShell></RequireRole>} />
          <Route path="/admin/portal" element={<RequireRole role="admin"><AppShell><PortalSettingsPage /></AppShell></RequireRole>} />
          <Route path="/admin/policies" element={<RequireRole role="admin"><AppShell><PoliciesList /></AppShell></RequireRole>} />
          <Route path="/admin/denylist" element={<RequireRole role="admin"><AppShell><DenylistList /></AppShell></RequireRole>} />
          <Route path="/admin/control" element={<RequireRole role="admin"><AppShell><ControlStatePage /></AppShell></RequireRole>} />
          <Route path="/admin/artifact-base" element={<RequireRole role="admin"><AppShell><ArtifactBasePage /></AppShell></RequireRole>} />
          <Route path="/admin/accounts" element={<RequireRole role="admin"><AppShell><AccountsList /></AppShell></RequireRole>} />
          <Route path="/admin/nodes" element={<RequireRole role="admin"><AppShell><NodesList /></AppShell></RequireRole>} />
          <Route path="/admin/mounts" element={<RequireRole role="admin"><AppShell><MountsPage /></AppShell></RequireRole>} />
          {/* 빌드는 하위 페이지 셋: 기본(/admin/builds)이 빌드하기, /history 가 이력,
              /images 가 이미지 관리. 「history」·「images」는 :buildId 패턴에도
              매칭되므로 **먼저** 와야 한다(/admin/batches/new vs :batchId 와 같은
              함정 — navigation.ts 도 같은 순서). */}
          <Route path="/admin/builds" element={<RequireRole role="admin"><AppShell><BuildForm /></AppShell></RequireRole>} />
          <Route path="/admin/builds/history" element={<RequireRole role="admin"><AppShell><BuildHistory /></AppShell></RequireRole>} />
          <Route path="/admin/builds/images" element={<RequireRole role="admin"><AppShell><RegistryImages /></AppShell></RequireRole>} />
          <Route path="/admin/builds/:buildId" element={<RequireRole role="admin"><AppShell><BuildDetail /></AppShell></RequireRole>} />
          <Route path="/admin/releases" element={<RequireRole role="admin"><AppShell><ReleasesPage /></AppShell></RequireRole>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </ErrorBoundary>
    </AuthProvider>
  );
}
