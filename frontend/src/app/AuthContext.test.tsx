import { render, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { setupServer } from "msw/node";
import { http, HttpResponse, delay } from "msw";
import { beforeAll, afterAll, afterEach, test, expect } from "vitest";
import { AuthProvider } from "./AuthContext";
import { useMe } from "../features/auth/useAuth";
import { apiGet } from "../lib/api";

const server = setupServer();
beforeAll(() => server.listen());
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

test("AuthProvider invalidates only the me query when a global 401 is dispatched", () => {
  const qc = new QueryClient();
  qc.setQueryData(["auth", "me"], { actor: "alice", role: "user" });
  qc.setQueryData(["requests"], [{}]);

  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <div />
      </AuthProvider>
    </QueryClientProvider>,
  );

  window.dispatchEvent(new CustomEvent("dms:unauthorized"));

  // me is invalidated (marked stale), not cleared/removed from cache.
  expect(qc.getQueryData(["auth", "me"])).toEqual({ actor: "alice", role: "user" });
  expect(qc.getQueryState(["auth", "me"])?.isInvalidated).toBe(true);
  // other cache entries (e.g. requests) are left untouched — full clear() is not called.
  expect(qc.getQueryData(["requests"])).toEqual([{}]);
});

// 세션 만료 증폭(2026-12-10, dms-k8s 7434e1c5 #2 이식 중 ssc 라이브 독립 검증으로 확인): 확인된 세션(me 데이터 있음)의 탭에서
// 모든 /api 가 401 이면, 무효화가 진행 중 me 조회를 취소(cancelRefetch 기본값 true)하고 새로 물었다. useMe 의 queryFn 은
// AbortSignal 을 fetch 에 넘기지 않아 취소된 /me 도 끝까지 가서 **자기** 401 이벤트를 쏘고, 폴링은 오류에도 계속돼 폴링 401
// 마다 병렬 /me 사슬이 하나씩 늘었다(라이브 브라우저 재현: /jobs 15초 35→177/s, 대시보드 12초 96→398/s). 이 시험은 me 관찰자를
// 일부러 마운트한 채(RequireRole 의 /login 이동이 관찰자를 걷기 전 구간을 늘려) 빠른 폴링 401 을 여러 번 맞힌다 -- /me 는 폴링
// 401 하나에 많아야 한 번이고 동시에 둘 이상 나가지 않아야 한다. 응답을 늦춰 회귀가 멈춤이 아니라 큰 호출 수로 드러나게 한다.
test("세션 만료: 폴링 조회가 여러 번 401 을 받아도 /me 는 폴링 401 하나에 많아야 한 번이고 동시 /me 는 1개다(사슬 증폭 없음)", async () => {
  let alive = true;
  let meCalls = 0;
  let meInflight = 0;
  let meMaxInflight = 0;
  let poll401 = 0;
  server.use(
    http.get("/api/auth/me", async () => {
      meCalls += 1;
      meInflight += 1;
      meMaxInflight = Math.max(meMaxInflight, meInflight);
      try {
        await delay(5);
        return alive
          ? HttpResponse.json({ actor: "alice", role: "user" })
          : HttpResponse.json({ detail: "not_authenticated" }, { status: 401 });
      } finally {
        meInflight -= 1;
      }
    }),
    http.get("/api/poll", async () => {
      await delay(5);
      poll401 += 1;
      return HttpResponse.json({ detail: "not_authenticated" }, { status: 401 });
    }),
  );
  function MeProbe() { useMe(); return null; }
  function Poller() {
    useQuery({ queryKey: ["poll"], queryFn: () => apiGet("/api/poll"),
               refetchInterval: 40, refetchIntervalInBackground: true });
    return null;
  }
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const tree = (polling: boolean) => (
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <MeProbe />
        {polling && <Poller />}
      </AuthProvider>
    </QueryClientProvider>
  );
  const view = render(tree(false));
  // 확인된 세션: me 데이터가 자리잡은 뒤에 만료시킨다(데이터가 있어야 취소 경로를 탄다 -- 첫 진입 401 은 합류라 안 보였다).
  await waitFor(() => expect(qc.getQueryState(["auth", "me"])?.status).toBe("success"));
  await waitFor(() => expect(qc.isFetching({ queryKey: ["auth", "me"] })).toBe(0));
  const before = meCalls;
  meMaxInflight = 0;

  alive = false;
  view.rerender(tree(true));
  await new Promise((resolve) => setTimeout(resolve, 600));
  // 리스너를 걷어 남은 응답이 새 /me 를 만들지 않게 한 뒤 센다.
  view.unmount();
  await new Promise((resolve) => setTimeout(resolve, 50));

  const meAfter = meCalls - before;
  const seen = `/me ${meAfter}회 · 폴링 401 ${poll401}회 · 동시 /me 최대 ${meMaxInflight}`;
  expect(poll401, seen).toBeGreaterThanOrEqual(3);          // 폴링 401 을 정말 여러 번 맞혔다
  expect(meAfter, seen).toBeGreaterThanOrEqual(1);          // 만료 뒤 me 를 다시 물었다(무효화가 죽지 않았다)
  expect(meAfter, seen).toBeLessThanOrEqual(poll401);       // 폴링 401 하나에 많아야 /me 하나
  expect(meMaxInflight, seen).toBe(1);                      // 병렬 사슬 없음
  qc.clear();
});
