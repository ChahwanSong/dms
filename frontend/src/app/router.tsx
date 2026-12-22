import { Routes, Route, Navigate, useLocation } from "react-router-dom";
import { AuthProvider } from "./AuthContext";
import { AppShell } from "./AppShell";
import { ErrorBoundary } from "./ErrorBoundary";
import { RequireRole } from "./RequireRole";
import { useMe } from "../features/auth/useAuth";
import { Button } from "../components/ui/Button";
import { ApiError } from "../lib/api";
import { Login } from "../features/auth/Login";
import { JobsList } from "../features/jobs/JobsList";
import { SubmitJob } from "../features/jobs/SubmitJob";
import { RequestDetail } from "../features/jobs/RequestDetail";
import { StoragesList } from "../features/storages/StoragesList";
import { Dashboard } from "../features/dashboard/Dashboard";
import { BatchesList } from "../features/batches/BatchesList";
import { UsageAnalysis } from "../features/usage/UsageAnalysis";
import { StoragesPage } from "../features/usage/StoragesPage";
import { BreakdownPage } from "../features/usage/BreakdownPage";
import { BatchCreate } from "../features/batches/BatchCreate";
import { BatchDetail } from "../features/batches/BatchDetail";
import { BatchSchedulesPage } from "../features/batches/BatchSchedulesPage";
import { AuditLog } from "../features/audit/AuditLog";
import { SecurityPage } from "../features/security/SecurityPage";
import { MailSettingsPage } from "../features/mail/MailSettingsPage";
import { PortalSettingsPage } from "../features/portal/PortalSettingsPage";
import { PolicyPage } from "../features/policies/PolicyPage";
import { SyncPairsPage } from "../features/policies/SyncPairsPage";
import { POLICY_BASE_PATH, SYNC_PAIRS_PATH, policyToolPath } from "../features/policies/PolicyTabs";
import { POLICY_TOOLS } from "../features/policies/policyText";
import { DenylistList } from "../features/denylist/DenylistList";
import { ControlStatePage } from "../features/control/ControlStatePage";
import { ArtifactBasePage } from "../features/control/ArtifactBasePage";
import { AccountsList } from "../features/accounts/AccountsList";
import { NodesList } from "../features/nodes/NodesList";
import { K8sMountStatusPage } from "../features/mounts/k8sMountParts";
import { BuildForm } from "../features/builds/BuildForm";
import { BuildHistory } from "../features/builds/BuildHistory";
import { RegistryImages } from "../features/builds/RegistryImages";
import { BuildDetail } from "../features/builds/BuildDetail";
import { ReleasesPage } from "../features/releases/ReleasesPage";
import { K8sOverview } from "../features/k8s/K8sOverview";
import { ClustersPage } from "../features/k8s/ClustersPage";
import { StorageClassesPage } from "../features/k8s/StorageClassesPage";
import { VolumesPage } from "../features/k8s/VolumesPage";
import { AccessPage } from "../features/k8s/AccessPage";
import { SyncHistoryPage } from "../features/k8s/SyncHistoryPage";

function Home() {
  const me = useMe();
  // isPending(RequireRole 과 같은 술어, 2026-11-04): useMe 의 5xx 재시도는 숨은 탭에서 일시정지한다(fetchStatus paused) -- 그때
  // isLoading 은 거짓이라 아래 「/jobs」로 빠져 관리자가 탭에 돌아와도 /admin/dashboard 가 아니라 /jobs 에 남았다.
  if (me.isPending) return <div className="p-6 text-muted">불러오는 중…</div>;
  // §2.4-5: 일시 500/네트워크 오류를 /login 으로 흘려보내면 로그인된 관리자가 "세션
  // 만료"로 오독하고 재로그인한다 -- 리다이렉트 없이 오류 문구 + 재시도를 렌더한다.
  // 단 401(세션 없음)은 진짜 "로그인 필요"라 기존 리다이렉트에 맡긴다: 여기서
  // 오류 화면을 띄우면 문구가 거짓말이 될 뿐 아니라, dms:unauthorized -> me 무효화
  // -> 재조회 401 무한 루프가 된다(AuthContext 는 관찰자가 /login 이동으로
  // 언마운트되어야 루프가 끊긴다 -- AuthContext.tsx 주석 참고).
  if (me.isError && !(me.error instanceof ApiError && me.error.status === 401)) {
    return (
      <div className="p-6 space-y-3">
        <p className="text-bad">세션 확인에 실패했습니다 — 서버 오류이거나 네트워크 문제일 수 있습니다</p>
        <Button onClick={() => me.refetch()}>다시 시도</Button>
      </div>
    );
  }
  // 세션 없음(401, 데이터 없음)은 /login 으로 바로 -- /jobs 를 거치면 RequireRole 이 state.from=/jobs 를 실어(2026-11-11 로그인 뒤
  // 복귀) 관리자가 로그인 뒤 대시보드가 아니라 /jobs 에 내렸다. from 없이 가면 로그인 뒤 「/」 → 역할별 첫 화면이다.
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
          {/* 마운트 현황(2026-11-23): 노드 × 스토리지 매트릭스. dms-k8s 판(K8sMountStatusPage -- 공용 MountStatusPage + 스토리지 종류·
              PV 수·k8s 호출 노드). dms-ssc 는 MountStatusPage 를 바로 쓴다. */}
          <Route path="/admin/storages/mounts" element={<RequireRole role="admin"><AppShell><K8sMountStatusPage /></AppShell></RequireRole>} />
          <Route path="/admin/dashboard" element={<RequireRole role="admin"><AppShell><Dashboard /></AppShell></RequireRole>} />
          <Route path="/admin/batches" element={<RequireRole role="admin"><AppShell><BatchesList /></AppShell></RequireRole>} />
          {/* 사용량 분석(2026-10-29 하위 메뉴): 경로별(기본) + 스토리지별 + 소속별(2026-10-30 2단계, 탭 UsageTabs). 평평한 라우트다
              -- 레이아웃 라우트를 두지 않으므로 ErrorBoundary key={pathname} 이 탭마다 다시 마운트한다(정리 결과 같은 상태는 경로별
              페이지가 소유). */}
          <Route path="/admin/usage" element={<RequireRole role="admin"><AppShell><UsageAnalysis /></AppShell></RequireRole>} />
          <Route path="/admin/usage/storages" element={<RequireRole role="admin"><AppShell><StoragesPage /></AppShell></RequireRole>} />
          <Route path="/admin/usage/breakdown" element={<RequireRole role="admin"><AppShell><BreakdownPage /></AppShell></RequireRole>} />
          <Route path="/admin/batches/new" element={<RequireRole role="admin"><AppShell><BatchCreate /></AppShell></RequireRole>} />
          <Route path="/admin/batches/:batchId" element={<RequireRole role="admin"><AppShell><BatchDetail /></AppShell></RequireRole>} />
          {/* 배치 스케줄러(2026-11-16): /admin/batches/:batchId 와 겹치지 않는 별도 정적 경로(서버 /api/admin/batch-schedules 와
              같은 이유 -- 순서 함정 없음). ?batch=<id> 는 배치 상세의 「스케줄 추가」가 그 배치를 고른 창을 연다. */}
          <Route path="/admin/batch-schedules" element={<RequireRole role="admin"><AppShell><BatchSchedulesPage /></AppShell></RequireRole>} />
          <Route path="/admin/audit" element={<RequireRole role="admin"><AppShell><AuditLog /></AppShell></RequireRole>} />
          <Route path="/admin/security" element={<RequireRole role="admin"><AppShell><SecurityPage /></AppShell></RequireRole>} />
          <Route path="/admin/mail" element={<RequireRole role="admin"><AppShell><MailSettingsPage /></AppShell></RequireRole>} />
          <Route path="/admin/portal" element={<RequireRole role="admin"><AppShell><PortalSettingsPage /></AppShell></RequireRole>} />
          {/* 정책(2026-12-22): 도구마다 한 화면 + 사용자 Sync 허용 쌍(탭 PolicyTabs). 개요가 없어 /admin/policies(사이드바·옛 링크)와
              모르는 하위 주소는 첫 도구 dsync 로 옮긴다(replace -- 뒤로 가기가 이동 화면에 걸리지 않게). 역할 판정은 옮긴 뒤 그 화면의
              RequireRole 이 한다. 정적 경로가 「/*」보다 구체적이라 순서와 무관하게 먼저 잡힌다. */}
          {POLICY_TOOLS.map((tool) => (
            <Route key={tool} path={policyToolPath(tool)}
                   element={<RequireRole role="admin"><AppShell><PolicyPage tool={tool} /></AppShell></RequireRole>} />
          ))}
          <Route path={SYNC_PAIRS_PATH} element={<RequireRole role="admin"><AppShell><SyncPairsPage /></AppShell></RequireRole>} />
          <Route path={`${POLICY_BASE_PATH}/*`} element={<Navigate to={policyToolPath(POLICY_TOOLS[0])} replace />} />
          <Route path="/admin/denylist" element={<RequireRole role="admin"><AppShell><DenylistList /></AppShell></RequireRole>} />
          <Route path="/admin/control" element={<RequireRole role="admin"><AppShell><ControlStatePage /></AppShell></RequireRole>} />
          <Route path="/admin/artifact-base" element={<RequireRole role="admin"><AppShell><ArtifactBasePage /></AppShell></RequireRole>} />
          <Route path="/admin/accounts" element={<RequireRole role="admin"><AppShell><AccountsList /></AppShell></RequireRole>} />
          <Route path="/admin/nodes" element={<RequireRole role="admin"><AppShell><NodesList /></AppShell></RequireRole>} />
          {/* k8s 연동(dms-k8s 설계 §7): 개요 + 하위 다섯(탭 K8sTabs — 클러스터는 2026-11-11 개요에서 분리). 정적 경로뿐이라 순서 함정은 없다. */}
          <Route path="/admin/k8s" element={<RequireRole role="admin"><AppShell><K8sOverview /></AppShell></RequireRole>} />
          <Route path="/admin/k8s/clusters" element={<RequireRole role="admin"><AppShell><ClustersPage /></AppShell></RequireRole>} />
          <Route path="/admin/k8s/storageclasses" element={<RequireRole role="admin"><AppShell><StorageClassesPage /></AppShell></RequireRole>} />
          <Route path="/admin/k8s/volumes" element={<RequireRole role="admin"><AppShell><VolumesPage /></AppShell></RequireRole>} />
          <Route path="/admin/k8s/access" element={<RequireRole role="admin"><AppShell><AccessPage /></AppShell></RequireRole>} />
          <Route path="/admin/k8s/history" element={<RequireRole role="admin"><AppShell><SyncHistoryPage /></AppShell></RequireRole>} />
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
