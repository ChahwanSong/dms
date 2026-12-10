import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiGet, apiSend } from "../../lib/api";
import { postWithSealedPassword } from "../../lib/passwordTransport";
import { resetNavCollapsed } from "../../lib/navState";
import type { Me } from "../../lib/types";

// /me 만 짧게 재시도한다(2026-12-10, dms-k8s 7434e1c5 #2 이식 — 값은 k8s 그대로): 5xx·네트워크 오류는 최대 2회, 0.5초·1초
// 뒤에 -- 포탈 릴리스 롤아웃 틈(dms-api 파드 1개·preStop 없음이라 ingress 가 HTML 502/503 을 낸다)·DB 순단·연결 끊김 같은
// 한 번짜리 실패를 흡수하고, 그래도 실패하면 약 1.5초 안에 RequireRole·Home 의 「세션 확인에 실패했습니다 + 다시 시도」로
// 넘긴다(수십 초짜리 장애는 재시도로 버티지 않는다 -- 화면이 정직하게 말하고 사람이 다시 누른다).
// 네트워크 = ApiError 가 아닌 것(ssc request() 는 fetch 거부를 TypeError 그대로 던진다) 또는 응답 없음 status 0 -- 뒤의 것은
// k8s 73d29c1e 가 fetch 거부를 ApiError(0, network_error)로 바꾸며 더한 보정이라, 그 변환을 나중에 가져와도 재시도가 꺼지지 않게
// 미리 같은 술어를 쓴다(ssc 의 /me 는 지금 status 0 을 만들지 않는다).
// 4xx 는 재시도하지 않는다: 401(not_authenticated·account_disabled·invalid_token)은 진짜 「로그인 필요」이고(재시도는
// dms:unauthorized → me 무효화와 겹쳐 요청만 늘린다), 다른 4xx 도 다시 물어 답이 바뀌지 않는다. 전역 기본값(queryClient
// retry:false)은 그대로다 -- 화면 조회들은 자기 오류를 보인다.
export const ME_RETRY_LIMIT = 2;
export const meRetry = (failureCount: number, error: unknown): boolean =>
  !(error instanceof ApiError && error.status > 0 && error.status < 500) && failureCount < ME_RETRY_LIMIT;
export const meRetryDelay = (failureCount: number): number => 500 * 2 ** failureCount;

// queryFn 은 AbortSignal 을 fetch 에 넘기지 않는다(k8s 와 같다). TanStack 은 신호를 쓴 조회를 관찰자가 0 이 되는 순간 취소하고
// 되돌리는데(query-core removeObserver), 화면 이동마다 ErrorBoundary key={pathname} 로 RequireRole·AppShell 이 다시 마운트되며
// 관찰자가 잠깐 0 이 된다 -- 진행 중 /me 가 끊기고 다시 묻게 된다. 세션 만료 때 취소된 /me 가 끝까지 가서 자기 401 을 또 쏘던
// 증폭(2026-12-10 ssc 라이브 독립 검증)은 신호가 아니라 취소 자체를 없애 끊는다 -- AuthContext 의 cancelRefetch:false.
export const useMe = () =>
  useQuery({
    queryKey: ["auth", "me"], queryFn: () => apiGet<Me>("/api/auth/me"),
    retry: meRetry, retryDelay: meRetryDelay,
  });

// 비밀번호를 보내는 훅은 전부 postWithSealedPassword 를 쓴다(2026-09-07 전송 봉인)
// -- 평문 password 는 와이어에 실리지 않는다. 429 login_rate_limited 는 request()
// 가 ApiError 로 올리고 화면이 reasonText 로 보여준다(별도 처리 없음).
export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { username: string; password: string }) =>
      postWithSealedPassword<Me>("/api/auth/login", "login", b),
    // 사이드바 접힘 리셋(2026-09-30): 로그인 직후엔 메뉴가 전부 펼쳐진다(lib/navState).
    onSuccess: () => { qc.clear(); resetNavCollapsed(); },
  });
}

// 계정 셀프서비스(2026-08-20): 인증번호(4자리·5분 TTL) 발급 -> 검증 -> 완료.
// 이메일은 <아이디>@도메인 파생이라 서버가 계산해 돌려준다. stub 메일러(현행)
// 에선 stub_code 가 에코된다 -- 실메일 백엔드로 바뀌면 이 필드가 사라진다.
// delivery_uncertain(2026-10-01): 릴레이에 요청은 갔는데 응답을 못 받음 -- 서버는 코드를 저장했고 메일이 늦게
// 도착할 수 있다(오지 않으면 다시 요청).
export interface CodeIssued {
  email: string; expires_in_seconds: number; stub_code?: string; delivery_uncertain?: boolean;
}
export const useRequestCode = () =>
  useMutation({
    mutationFn: (b: { username: string; purpose: "signup" | "password_reset" }) =>
      apiSend<CodeIssued>("POST", "/api/auth/verification-codes", b),
  });

export const useSignup = () =>
  useMutation({
    mutationFn: (b: { username: string; password: string; code: string }) =>
      postWithSealedPassword<{ username: string }>("/api/auth/signup", "signup", b),
  });

export const usePasswordReset = () =>
  useMutation({
    mutationFn: (b: { username: string; password: string; code: string }) =>
      postWithSealedPassword<{ username: string }>(
        "/api/auth/password-reset", "password_reset", b),
  });

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => apiSend("POST", "/api/auth/logout"),
    onSettled: () => { qc.clear(); resetNavCollapsed(); },
  });
}
