import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
export function AuthProvider({ children }: { children: React.ReactNode }) {
  const qc = useQueryClient();
  useEffect(() => {
    // dms:unauthorized(모든 401) → me만 무효화(제거/clear 아님). clear()는 관찰 중인 me를
    // pending으로 리셋해 RequireRole이 계속 loading을 띄우고 재요청→401→clear 무한 루프가 된다.
    // invalidate면 me가 error로 남아 RequireRole이 /login으로 이동(관찰자 언마운트)→루프 없음.
    // 교차사용자 캐시 누수는 useLogin의 qc.clear()(로그인 성공 시)가 막는다.
    // cancelRefetch:false(2026-12-10, dms-k8s 7434e1c5 #2 이식): 이 이벤트는 me 조회 **자신의** 401 응답 안에서도(request() 가
    // 던지기 직전) 쏜다. 기본값(true)이면 확인된 세션(me 데이터 있음)의 진행 중 me 조회를 조용히 취소하고 새로 묻는다 -- 그 401 이
    // 또 이벤트 → 또 취소 → … me 가 영영 error 로 정착하지 못해 /login 이동 없이 /me 만 무한히 두드린다(다른 탭 로그아웃·계정
    // 비활성화(account_disabled)·세션 비밀 회전·14일 무요청 만료를 화면을 연 채 맞은 경우). ssc 라이브 독립 검증(2026-12-10)은
    // 그보다 나쁜 증폭을 보였다: useMe 의 queryFn 이 신호를 fetch 에 넘기지 않아 취소된 /me 도 끝까지 가서 자기 401 이벤트를 또
    // 쏘고, 폴링은 오류에도 계속돼 폴링 401 마다 병렬 /me 사슬이 하나씩 늘었다(/jobs 15초에 35→177/s, 대시보드 12초에 96→398/s --
    // dms-api 파드 1개를 탭 하나가 압박). false 면 진행 중 조회에 합류해 그 401 이 error 로 정착하고 RequireRole 이 /login 으로
    // 보낸다 -- 취소가 없으니 사슬도 생기지 않는다(AuthContext.test 가 폴링 401 여러 번에 동시 /me 1개를 고정).
    const h = () => qc.invalidateQueries({ queryKey: ["auth", "me"] }, { cancelRefetch: false });
    window.addEventListener("dms:unauthorized", h);
    return () => window.removeEventListener("dms:unauthorized", h);
  }, [qc]);
  return <>{children}</>;
}
