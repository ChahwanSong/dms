import { useState } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useMe } from "../features/auth/useAuth";
import { Button } from "../components/ui/Button";
import { ApiError } from "../lib/api";

// 보호 화면 진입 규칙(2026-12-10, dms-k8s 7434e1c5 #2 이식 -- Home(router.tsx)의 §2.4-5 규칙을 모든 보호 화면에): /login 으로
// 보내는 것은 **401 뿐**이다(not_authenticated·account_disabled·invalid_token -- api.ts request() 가 401 에서만 dms:unauthorized
// 를 쏜다). 5xx·네트워크 오류에 /login 으로 보내면 세션이 살아 있는 사용자가 「로그아웃됐다」로 오독하고 다시 로그인한다(ssc
// d210 라이브 재현: /me 503 한 번에 배치 상세 딥링크가 안내 없는 로그인 폼으로, 배치 생성 중 탭 복귀 재조회 503 한 번에 작성
// 상태 소실 -- dms-api 파드 1개라 포탈 릴리스 롤아웃 틈·DB 순단이 곧 이 튕김이다). 그런 오류는 이 자리(URL 그대로)에 오류 문구 +
// 다시 시도를 그린다. 401 에서 오류 화면을 띄우면 문구가 거짓말이 되고 dms:unauthorized → me 무효화 → 재조회 401 루프가 된다
// (AuthContext.tsx) -- 401 은 리다이렉트로 관찰자를 언마운트한다.
export function RequireRole({ role, children }: { role?: "admin"; children: React.ReactNode }) {
  const me = useMe();
  // /login 으로 보낼 때 원래 주소를 state.from 에 싣는다(2026-12-10, dms-k8s 73d29c1e 이식) -- 로그인 성공 뒤 그 화면으로
  // 돌아간다(navigation.loginReturnPath). replace 라 딥링크 기록 항목이 /login 으로 바뀌므로 뒤로 가기로는 돌아갈 수 없었다.
  const loc = useLocation();
  const toLogin = <Navigate to="/login" replace state={{ from: loc.pathname + loc.search + loc.hash }} />;
  // 사용자가 누른 「다시 시도」가 도는 동안은 오류 패널을 그대로 둔다. 데이터 없는 쿼리의 재조회는 status 를 pending·error 를 null
  // 로 되돌려(TanStack fetchState) 그냥 두면 「불러오는 중…」으로 바뀌며 버튼이 언마운트되고 키보드 포커스가 body 로 떨어진다 --
  // 같은 버튼 노드를 남겨 포커스를 지킨다(그래서 disabled 가 아니라 aria-disabled: disabled 버튼은 포커스를 놓는다).
  const [retrying, setRetrying] = useState(false);
  // isPending = 아직 데이터도 오류도 없음: 첫 조회와 그 재시도 대기(useMe 의 5xx 재시도) + 오프라인·숨은 탭 일시정지(networkMode
  // online -- 연결이 돌아오면 이어서 조회한다). 예전 isLoading 은 일시정지에서 거짓이라 아래 「데이터 없음 → /login」으로 샜다.
  if (me.isPending && !retrying) return <div className="p-6 text-muted">불러오는 중…</div>;
  if (me.isError && me.error instanceof ApiError && me.error.status === 401) return toLogin;
  // 데이터가 있는데 재조회(창 포커스·화면 이동 재마운트)만 실패한 경우는 화면을 그대로 둔다 -- 마지막으로 확인된 세션이고, 화면을
  // 걷으면 작성 중이던 입력이 사라진다. 인가는 서버가 요청마다 다시 판정한다(화면 조회들은 자기 오류를 보이고, 낡은 me 의 역할·
  // can_run_as_root 는 표시용이라 제출 때 서버가 다시 판정해 403 이다).
  if ((me.isError || retrying) && me.data === undefined) {
    return (
      <SessionCheckFailed retrying={retrying} attempt={me.errorUpdateCount}
                          onRetry={() => { setRetrying(true); void me.refetch().finally(() => setRetrying(false)); }} />
    );
  }
  if (!me.data) return toLogin;
  if (role === "admin" && me.data.role !== "admin") return <Navigate to="/jobs" replace />;
  return <>{children}</>;
}

// 세션 확인 실패 패널 -- 보호 화면(RequireRole)과 Home(router.tsx)이 같이 쓴다(2026-12-10 T2 리뷰: Home 은 me.refetch() 만 해서
// 누르면 「불러오는 중…」으로 바뀌며 버튼이 언마운트돼 포커스가 body 로 떨어졌고, role=alert 도 없었다). retrying 동안은 같은
// 버튼 노드를 aria-disabled 로 남기고(위 주석) 겹친 클릭은 무시한다 -- retrying 상태는 부모가 쥔다(부모가 「불러오는 중…」 대신
// 이 패널을 고르는 데 쓴다). attempt(= me.errorUpdateCount — 최종 실패마다 1 씩 는다)를 alert 문단의 key 로 써서 다시 실패할
// 때마다 문단을 새로 마운트한다: 같은 노드·같은 문구면 라이브 영역이 다시 알리지 않아, 포커스된 버튼 이름만 바뀌는 재실패를
// 스크린리더가 놓쳤다(2026-12-10 교차 리뷰). 버튼은 key 밖이라 같은 노드 그대로다(포커스 유지).
export function SessionCheckFailed({ retrying, attempt, onRetry }: { retrying: boolean; attempt: number; onRetry: () => void }) {
  return (
    <div className="p-6 space-y-3">
      <p key={attempt} role="alert" className="text-bad">세션 확인에 실패했습니다 — 서버 오류이거나 네트워크 문제일 수 있습니다</p>
      <Button aria-disabled={retrying || undefined} className="aria-disabled:opacity-50"
              onClick={() => { if (!retrying) onRetry(); }}>
        {retrying ? "다시 확인하는 중…" : "다시 시도"}
      </Button>
    </div>
  );
}
