import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider, QueryClient, focusManager } from "@tanstack/react-query";
import { MemoryRouter, useLocation } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse, delay } from "msw";
import { beforeAll, afterAll, afterEach, test, expect } from "vitest";
import { AppRouter } from "./router";
import { ME_RETRY_LIMIT } from "../features/auth/useAuth";
import { ApiError } from "../lib/api";
import { forgetTransportKey } from "../lib/passwordTransport";
import { makeServerKey, transportKeyHandler } from "../test/transportKey";

const server = setupServer();
beforeAll(() => server.listen());
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function renderAt(path: string, qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}><AppRouter /></MemoryRouter>
    </QueryClientProvider>,
  );
}

// /me 의 5xx·네트워크 오류는 useMe 가 ME_RETRY_LIMIT 번 더 묻고(0.5초·1초 뒤) 그래도 실패해야 오류 화면이 뜬다 -- 기본
// findBy 상한(1초)으로는 모자라 오류 화면을 기다리는 단언만 이 상한을 쓴다.
const ME_RETRY_WAIT = { timeout: 5000 };
const SESSION_CHECK_FAILED = "세션 확인에 실패했습니다 — 서버 오류이거나 네트워크 문제일 수 있습니다";

test("unauthenticated shows login", async () => {
  server.use(http.get("/api/auth/me", () => HttpResponse.json({ detail: "x" }, { status: 401 })));
  renderAt("/jobs");
  expect(await screen.findByRole("button", { name: "로그인" })).toBeInTheDocument();
});

test("user visiting admin route is redirected to /jobs", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "alice", role: "user" })),
    http.get("/api/user/requests", () => HttpResponse.json([])),
  );
  renderAt("/admin/dashboard");
  expect(await screen.findByRole("heading", { name: "전체 작업" })).toBeInTheDocument();
});

test("admin can open batches list", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/batches", () => HttpResponse.json([])),
  );
  renderAt("/admin/batches");
  expect(await screen.findByRole("heading", { name: "배치 작업" })).toBeInTheDocument();
});

// 사이드바 라벨 = h1 짝(navigation.ts 주석) -- 「배치 스케줄러」 세 곳이 같은 문자열이다.
test("admin can open batch schedules", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/batch-schedules", () => HttpResponse.json([])),
  );
  renderAt("/admin/batch-schedules");
  expect(await screen.findByRole("heading", { name: "배치 스케줄러" })).toBeInTheDocument();
  expect(await screen.findByText(/스케줄이 없습니다/)).toBeInTheDocument();
});

test("user visiting /admin/batch-schedules is redirected to /jobs", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "alice", role: "user" })),
    http.get("/api/user/requests", () => HttpResponse.json([])),
  );
  renderAt("/admin/batch-schedules");
  expect(await screen.findByRole("heading", { name: "전체 작업" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "배치 스케줄러" })).toBeNull();
});

test("admin can open audit log", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/audit-log", () => HttpResponse.json([])),
  );
  renderAt("/admin/audit");
  expect(await screen.findByRole("heading", { name: "감사 로그" })).toBeInTheDocument();
});

test("admin can open policies list", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/policies", () => HttpResponse.json([])),
  );
  renderAt("/admin/policies");
  expect(await screen.findByRole("heading", { name: "정책" })).toBeInTheDocument();
});

test("admin can open denylist", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/identity-denylist", () => HttpResponse.json([])),
  );
  renderAt("/admin/denylist");
  expect(await screen.findByRole("heading", { name: "denylist" })).toBeInTheDocument();
});

test("admin can open control state", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/control-state", () =>
      HttpResponse.json({ maintenance: 0, drain: 0, reason: null, changed_by: null, changed_at: null })),
  );
  renderAt("/admin/control");
  expect(await screen.findByRole("heading", { name: "컨트롤 상태" })).toBeInTheDocument();
});

// 슬라이스 37: /admin/scan·/scan-paths 라우트 제거(scan 은 단일 작업으로 흡수) --
// 미지 경로가 됐으므로 홈 리다이렉트로 귀결돼야 한다(catch-all 계약).
test("removed routes (/admin/scan, /scan-paths) fall through to home redirect", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/metrics/jobs", () => HttpResponse.json({ by_state: [] })),
    http.get("/api/admin/metrics/infra", () => HttpResponse.json({ components: [], job_image: { live: null, manifest: null } })),
    http.get("/api/admin/metrics/queue", () => HttpResponse.json({ queue: null, podgroups: null })),
    http.get("/api/admin/metrics/nodes", () => HttpResponse.json({ nodes: [] })),
    http.get("/api/user/requests", () => HttpResponse.json([])),
  );
  renderAt("/admin/scan");
  expect(await screen.findByRole("heading", { name: "대시보드" })).toBeInTheDocument();
});

test("admin can open accounts list", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/accounts", () => HttpResponse.json([])),
  );
  renderAt("/admin/accounts");
  expect(await screen.findByRole("heading", { name: "계정" })).toBeInTheDocument();
});

test("admin can open nodes dashboard", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/nodes", () => HttpResponse.json([])),
  );
  renderAt("/admin/nodes");
  expect(await screen.findByRole("heading", { name: "노드" })).toBeInTheDocument();
});

// 사이드바 라벨 = h1 짝(navigation.ts 주석) -- 「마운트 현황」(2026-11-23) 세 곳이 같은 문자열이다.
test("admin can open mounts overview", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/mounts", () => HttpResponse.json({
      generated_at: "2026-11-23T00:00:00Z", artifact_base: null, storages: [], nodes: [],
      summary: { node_count: 0, fresh_node_count: 0, storage_count: 0, problem_cells: 0, problem_nodes: 0 } })),
  );
  renderAt("/admin/mounts");
  expect(await screen.findByRole("heading", { name: "마운트 현황" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "마운트 현황" })).toBeInTheDocument();
  expect(await screen.findByText("보고한 노드가 없습니다")).toBeInTheDocument();
});

test("user visiting /admin/mounts is redirected to /jobs", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "alice", role: "user" })),
    http.get("/api/user/requests", () => HttpResponse.json([])),
  );
  renderAt("/admin/mounts");
  expect(await screen.findByRole("heading", { name: "전체 작업" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "마운트 현황" })).toBeNull();
});

test("admin can open builds screen", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/control-state", () =>
      HttpResponse.json({ maintenance: 0, drain: 0, reason: null, build_node_name: "dms-w1",
                          changed_by: null, changed_at: null })),
    http.get("/api/admin/builds", () => HttpResponse.json([])),
  );
  renderAt("/admin/builds");
  expect(await screen.findByRole("heading", { name: "빌드" })).toBeInTheDocument();
});

// 빌드 하위 페이지: /admin/builds 는 빌드하기(기본), /admin/builds/history 는 이력.
// 라우트 순서가 뒤집히면 "history" 가 :buildId 로 먹혀 상세 화면이 열린다
// (/admin/batches/new vs :batchId 와 같은 함정) -- 그래서 부재 단언을 함께 건다.
test("admin can open build history subpage", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/builds", () => HttpResponse.json([])),
  );
  renderAt("/admin/builds/history");
  expect(await screen.findByRole("heading", { name: "빌드 이력" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "빌드 history" })).not.toBeInTheDocument();
});

test("admin can open build detail", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/builds/b1", () =>
      HttpResponse.json({ build_id: "b1", repo_url: "u", git_ref: "main", commit_sha: "deadbeef",
                          images: ["dms"], node_name: "dms-w1", state: "Succeeded", reason_code: null,
                          tag: "b01234567", created_at: "2026-08-06T00:00:00Z",
                          finished_at: "2026-08-06T00:10:00Z" })),
    http.get("/api/admin/builds/b1/log", () => HttpResponse.json({ build_id: "b1", log: "ok\n" })),
  );
  renderAt("/admin/builds/b1");
  expect(await screen.findByRole("heading", { name: "빌드 b1" })).toBeInTheDocument();
});

// h1과 사이드바 라벨과 이 이름이 어긋나면 운영자가 링크와 화면을 짝지을 수 없다
// -- 세 곳이 같은 문자열이라는 것을 여기서 고정한다.
test("admin can open releases screen", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "admin", role: "admin" })),
    http.get("/api/admin/releases/targets", () =>
      HttpResponse.json({ registry_ok: true, targets: [] })),
    http.get("/api/admin/releases", () => HttpResponse.json({ current: {}, history: [] })),
  );
  renderAt("/admin/releases");
  expect(await screen.findByRole("heading", { name: "릴리스" })).toBeInTheDocument();
});

test("me 500 이면 / 는 오류 문구 + 재시도를 렌더하고 어디로도 리다이렉트하지 않는다", async () => {
  // §2.4-5: /api/auth/me 의 일시 500/네트워크 오류를 /login 으로 보내면 로그인된
  // 관리자가 "세션 만료"로 오독하고 재로그인한다 -- 오류 화면 + 재시도가 정직하다.
  server.use(http.get("/api/auth/me", () =>
    HttpResponse.json({ detail: "http_500" }, { status: 500 })));
  renderAt("/");
  expect(await screen.findByText(SESSION_CHECK_FAILED, {}, ME_RETRY_WAIT)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "다시 시도" })).toBeInTheDocument();
  // 리다이렉트 없음: /login 의 로그인 버튼도 /jobs 의 목록 헤딩도 렌더되지 않는다.
  expect(screen.queryByRole("button", { name: "로그인" })).toBeNull();
  expect(screen.queryByRole("heading", { name: "전체 작업" })).toBeNull();
});

test("me 401 이면 / 는 여전히 로그인으로 보낸다(오류 화면이 아니다)", async () => {
  // 401 은 "서버 오류"가 아니라 "세션 없음"이다 -- 여기서 오류 화면을 띄우면 문구가
  // 거짓말이 되고, dms:unauthorized -> me 무효화 -> 재조회 401 무한 루프까지 생긴다
  // (AuthContext 는 관찰자가 /login 이동으로 언마운트되어야 루프가 끊긴다).
  server.use(http.get("/api/auth/me", () =>
    HttpResponse.json({ detail: "not_authenticated" }, { status: 401 })));
  renderAt("/");
  expect(await screen.findByRole("button", { name: "로그인" })).toBeInTheDocument();
  expect(screen.queryByText(SESSION_CHECK_FAILED)).toBeNull();
});

// 2026-12-10(dms-k8s 7434e1c5 #2 이식): 보호 화면(RequireRole)도 Home 과 같은 규칙 -- /login 은 401 뿐이다. k8s 라이브에서 DB 전환
// ~35초 동안 /me 가 500 이었고 그 사이 열린 딥링크(/jobs/<id>·/admin/*)가 전부 안내 없는 로그인 폼으로 갔다(세션은 살아 있었다).
// ssc 도 같은 코드였다(d210 라이브 번들·브라우저 재현 -- dms-api 파드 1개라 릴리스 롤아웃 틈의 502/503 이 곧 이 튕김이다).
test("me 500 이면 보호 화면은 /login 대신 제자리에서 오류 + 다시 시도, 다시 시도가 성공하면 그 화면을 그린다", async () => {
  let meCalls = 0;
  let down = true;
  server.use(
    http.get("/api/auth/me", () => {
      meCalls += 1;
      return down
        ? HttpResponse.json({ detail: "http_500" }, { status: 500 })
        : HttpResponse.json({ actor: "admin", role: "admin" });
    }),
    http.get("/api/admin/identity-denylist", () => HttpResponse.json([])),
  );
  renderAt("/admin/denylist");
  expect(await screen.findByRole("alert", {}, ME_RETRY_WAIT)).toHaveTextContent(SESSION_CHECK_FAILED);
  // 짧은 재시도(5xx 한정)를 다 쓴 뒤에야 오류 화면이다 -- 첫 요청 + ME_RETRY_LIMIT 회.
  expect(meCalls).toBe(1 + ME_RETRY_LIMIT);
  // 리다이렉트 없음: 로그인 폼도, 역할 리다이렉트 목적지(/jobs)도 아니다.
  expect(screen.queryByRole("button", { name: "로그인" })).toBeNull();
  expect(screen.queryByRole("heading", { name: "전체 작업" })).toBeNull();

  down = false;
  await userEvent.click(screen.getByRole("button", { name: "다시 시도" }));
  // URL 이 그대로였으므로 다시 시도 한 번으로 원래 화면이 열린다.
  expect(await screen.findByRole("heading", { name: "denylist" })).toBeInTheDocument();
  expect(screen.queryByText(SESSION_CHECK_FAILED)).toBeNull();
});

test("me 네트워크 오류(연결 끊김)도 보호 화면에서 오류 + 다시 시도다(/login 아님)", async () => {
  server.use(http.get("/api/auth/me", () => HttpResponse.error()));
  renderAt("/jobs");
  expect(await screen.findByRole("alert", {}, ME_RETRY_WAIT)).toHaveTextContent(SESSION_CHECK_FAILED);
  expect(screen.getByRole("button", { name: "다시 시도" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "로그인" })).toBeNull();
});

test("me 401 이면 보호 화면 딥링크는 여전히 /login 이다(오류 화면이 아니다)", async () => {
  server.use(http.get("/api/auth/me", () =>
    HttpResponse.json({ detail: "not_authenticated" }, { status: 401 })));
  renderAt("/admin/denylist");
  expect(await screen.findByRole("button", { name: "로그인" })).toBeInTheDocument();
  expect(screen.queryByText(SESSION_CHECK_FAILED)).toBeNull();
  expect(screen.queryByRole("button", { name: "다시 시도" })).toBeNull();
});

// 로그인 뒤 복귀(2026-12-10, dms-k8s 73d29c1e 이식): 예전엔 로그인하면 늘 「/」(→ 역할별 첫 화면)라 공유받은 딥링크·세션 만료
// 직전 화면을 잃었다(RequireRole 의 replace 가 딥링크 기록을 /login 으로 바꿔 뒤로 가기로도 못 돌아갔다).
async function loginFlow(start: string, role: "admin" | "user") {
  const key = await makeServerKey();
  forgetTransportKey();
  let authed = false;
  let lastLoc = "";
  // 해시까지 본다 -- RequireRole 이 싣는 state.from 은 pathname+search+hash 다(결정값). 해시를 빠뜨리면 「#sec」 같은 화면 안
  // 위치(앵커)를 로그인 뒤에 잃는다.
  function LocSpy() { const l = useLocation(); lastLoc = l.pathname + l.search + l.hash; return null; }
  server.use(
    transportKeyHandler(key),
    http.get("/api/auth/me", () => authed
      ? HttpResponse.json({ actor: "u", role })
      : HttpResponse.json({ detail: "not_authenticated" }, { status: 401 })),
    http.post("/api/auth/login", () => { authed = true; return HttpResponse.json({ actor: "u", role }); }),
    http.get("/api/admin/identity-denylist", () => HttpResponse.json([])),
    // 로그인 화면·착지 화면의 나머지 조회들 -- 이 테스트들은 경로만 본다.
    http.get("/api/*", () => HttpResponse.json({ detail: "http_503" }, { status: 503 })),
  );
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[start]}><AppRouter /><LocSpy /></MemoryRouter>
    </QueryClientProvider>,
  );
  await userEvent.type(await screen.findByLabelText("사용자명"), "u");
  await userEvent.type(screen.getByLabelText("비밀번호"), "pw");
  await userEvent.click(screen.getByRole("button", { name: "로그인" }));
  return () => lastLoc;
}

test("me 401 딥링크 → 로그인 → 원래 화면(경로+쿼리+해시)으로 돌아간다", async () => {
  const loc = await loginFlow("/admin/denylist?q=x#sec", "admin");
  expect(await screen.findByRole("heading", { name: "denylist" })).toBeInTheDocument();
  expect(loc()).toBe("/admin/denylist?q=x#sec");
});

test("세션 없이 「/」로 들어온 관리자는 로그인 뒤 여전히 /admin/dashboard 다(/jobs 를 거쳐 from 이 실리지 않는다)", async () => {
  const loc = await loginFlow("/", "admin");
  await waitFor(() => expect(loc()).toBe("/admin/dashboard"));
});

test("확인된 세션이 있으면 me 재조회 500 은 보던 화면을 걷지 않는다(재조회 401 만 /login)", async () => {
  // 화면 이동·창 포커스의 백그라운드 재조회가 일시 500 이면 마지막으로 확인된 세션으로 화면을 그대로 둔다 -- 걷으면 작성 중이던
  // 입력이 사라진다(ssc 라이브: 배치 생성 1단계에서 탭 복귀 재조회 503 한 번에 /login, 작성 상태 소실). 인가는 서버가 요청마다
  // 다시 판정한다.
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  let meCalls = 0;
  let status = 200;
  server.use(
    http.get("/api/auth/me", async () => {
      meCalls += 1;
      // 401 응답을 조금 늦춘다 -- 무효화 루프가 회귀하면(아래 사례) 테스트가 멈추지 않고 findBy 상한에서 실패하게.
      if (status === 401) await delay(5);
      return status === 200
        ? HttpResponse.json({ actor: "admin", role: "admin" })
        : HttpResponse.json({ detail: status === 401 ? "not_authenticated" : "http_500" }, { status });
    }),
    http.get("/api/admin/identity-denylist", () => HttpResponse.json([])),
  );
  renderAt("/admin/denylist", qc);
  await screen.findByRole("heading", { name: "denylist" });
  // 화면 셸의 마운트 재조회가 끝난 뒤에 센다(진행 중 조회가 섞이면 호출 수가 흔들린다).
  await waitFor(() => expect(qc.isFetching({ queryKey: ["auth", "me"] })).toBe(0));

  status = 500;
  const before = meCalls;
  await qc.invalidateQueries({ queryKey: ["auth", "me"] });
  await waitFor(() => expect(qc.getQueryState(["auth", "me"])?.status).toBe("error"), ME_RETRY_WAIT);
  expect(meCalls).toBe(before + 1 + ME_RETRY_LIMIT);
  expect(screen.getByRole("heading", { name: "denylist" })).toBeInTheDocument();
  expect(screen.queryByText(SESSION_CHECK_FAILED)).toBeNull();
  expect(screen.queryByRole("button", { name: "로그인" })).toBeNull();

  // 세션이 정말 끝났으면(401) 데이터가 있어도 /login 이다.
  status = 401;
  await qc.invalidateQueries({ queryKey: ["auth", "me"] });
  expect(await screen.findByRole("button", { name: "로그인" })).toBeInTheDocument();
});

test("확인된 세션에서 401 이 오면 me 재조회 한 번으로 /login 에 정착한다(무효화 루프 없음)", async () => {
  // dms:unauthorized 는 me 조회 자신의 401 안에서도 쏜다. AuthContext 의 무효화가 진행 중 me 조회를 취소하면(cancelRefetch 기본값)
  // 그 401 이 또 무효화 → 또 취소 … me 가 error 로 정착하지 못해 /login 이동 없이 /me 만 무한히 두드렸다(데이터가 있을 때만 --
  // 첫 진입 401 은 취소 대신 합류라 안 보였다). 응답을 늦춰 회귀가 멈춤이 아니라 실패로 드러나게 한다.
  let meCalls = 0;
  let alive = true;
  server.use(
    http.get("/api/auth/me", async () => {
      meCalls += 1;
      await delay(5);
      return alive
        ? HttpResponse.json({ actor: "admin", role: "admin" })
        : HttpResponse.json({ detail: "not_authenticated" }, { status: 401 });
    }),
    http.get("/api/admin/identity-denylist", () => HttpResponse.json([])),
  );
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderAt("/admin/denylist", qc);
  await screen.findByRole("heading", { name: "denylist" });
  // 화면 셸의 두 번째 me 관찰자(마운트 재조회)가 끝난 뒤에 센다 -- 진행 중 조회가 있으면 아래 401 이 거기 합류해 0회가 된다.
  await waitFor(() => expect(qc.isFetching({ queryKey: ["auth", "me"] })).toBe(0));
  const before = meCalls;

  // 다른 API 의 401 과 같은 신호(api.ts request() 가 401 마다 쏜다).
  alive = false;
  window.dispatchEvent(new CustomEvent("dms:unauthorized"));
  expect(await screen.findByRole("button", { name: "로그인" })).toBeInTheDocument();
  // 정착 창을 두고도 더 묻지 않는다 -- /login 엔 me 관찰자가 없다.
  await new Promise((resolve) => setTimeout(resolve, 200));
  expect(meCalls - before).toBe(1);
});

test("세션 만료(모든 /api 401): 목록 폴링의 401 → /me 한 번 → /login 에 정착하고 더 묻지 않는다(병렬 사슬 증폭 없음)", async () => {
  // ssc 라이브 독립 검증(2026-12-10)의 재현 그대로: 확인된 세션으로 /jobs 를 연 뒤 모든 /api GET 이 401 이면, 예전엔 폴링(3초) 401
  // 마다 진행 중 me 조회가 취소되고(신호 미전달이라 HTTP 는 끝까지 가서 자기 401 이벤트를 또 쏜다) 새 /me 가 더해져 동시 /me 가
  // 1씩 늘었다(15초에 35→177/s, 로그인 폼 없음). 지금은 첫 폴링 401 의 /me 한 번이 error 로 정착해 /login 으로 가고 폴링이 멈춘다.
  let alive = true;
  let meCalls = 0;
  let meInflight = 0;
  let meMaxInflight = 0;
  const gone = () => HttpResponse.json({ detail: "not_authenticated" }, { status: 401 });
  server.use(
    http.get("/api/auth/me", async () => {
      meCalls += 1;
      meInflight += 1;
      meMaxInflight = Math.max(meMaxInflight, meInflight);
      try {
        await delay(5);
        return alive ? HttpResponse.json({ actor: "alice", role: "user" }) : gone();
      } finally {
        meInflight -= 1;
      }
    }),
    http.get("/api/user/requests", async () => {
      await delay(5);
      return alive ? HttpResponse.json([]) : gone();
    }),
    http.get("/api/*", () => (alive ? HttpResponse.json({ detail: "http_503" }, { status: 503 }) : gone())),
  );
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderAt("/jobs", qc);
  await screen.findByRole("heading", { name: "전체 작업" });
  await waitFor(() => expect(qc.isFetching({ queryKey: ["auth", "me"] })).toBe(0));
  const before = meCalls;
  meMaxInflight = 0;

  alive = false;
  // 첫 목록 폴링(3초)이 401 을 받을 때까지 기다린다.
  expect(await screen.findByRole("button", { name: "로그인" }, { timeout: 8000 })).toBeInTheDocument();
  // /login 엔 me 관찰자가 없고 목록 폴링도 언마운트로 멈췄다 -- 정착 창을 두고도 더 묻지 않는다.
  await new Promise((resolve) => setTimeout(resolve, 300));
  expect(meCalls - before).toBe(1);
  expect(meMaxInflight).toBe(1);
}, 15_000);

test("보호 화면 「다시 시도」 중에도 오류 패널·버튼 노드가 남아 키보드 포커스를 잃지 않는다", async () => {
  // 데이터 없는 me 의 재조회는 status 를 pending 으로 되돌린다 -- 그냥 두면 「불러오는 중…」으로 바뀌며 버튼이 언마운트돼 포커스가
  // body 로 떨어진다(k8s 리뷰 1차). 누른 재시도가 도는 동안은 같은 버튼(aria-disabled)을 두고, 다시 실패하면 그 버튼으로 돌아온다.
  let meCalls = 0;
  server.use(http.get("/api/auth/me", () => {
    meCalls += 1;
    return HttpResponse.json({ detail: "http_500" }, { status: 500 });
  }));
  renderAt("/admin/denylist");
  const btn = await screen.findByRole("button", { name: "다시 시도" }, ME_RETRY_WAIT);
  const alert1 = screen.getByRole("alert");
  btn.focus();
  const before = meCalls;
  await userEvent.keyboard("{Enter}");
  expect(screen.queryByText("불러오는 중…")).toBeNull();
  expect(screen.getByRole("button", { name: "다시 확인하는 중…" })).toBe(btn);
  expect(btn).toHaveAttribute("aria-disabled", "true");
  expect(document.activeElement).toBe(btn);
  // 재시도 중 다시 눌러도 조회를 겹쳐 시작하지 않는다.
  await userEvent.keyboard("{Enter}");
  const again = await screen.findByRole("button", { name: "다시 시도" }, ME_RETRY_WAIT);
  expect(again).toBe(btn);
  expect(again).not.toHaveAttribute("aria-disabled");
  expect(document.activeElement).toBe(again);
  expect(meCalls - before).toBe(1 + ME_RETRY_LIMIT);
  // 다시 실패하면 alert 문단은 **새 노드**라 스크린리더가 다시 읽는다(같은 노드·같은 문구는 라이브 영역이 다시 알리지 않는다 --
  // 2026-12-10 교차 리뷰). 버튼은 같은 노드 그대로(위 — 포커스 유지).
  expect(screen.getByRole("alert")).not.toBe(alert1);
  expect(screen.getByRole("alert")).toHaveTextContent(SESSION_CHECK_FAILED);
});

test("확인된 세션의 me 재조회가 5xx 로 실패한 채(직전 데이터 있음) 「/」 로 가면 패널 없이 역할 화면으로 보낸다", async () => {
  // 2026-12-10 교차 리뷰: RequireRole 은 직전 데이터가 있으면 재조회 실패에도 화면을 유지한다 -- 그 상태(status error + data)로
  // 브레드크럼 HOME(「/」)을 누르면 Home 이 데이터를 두고도 「세션 확인에 실패했습니다」를 그렸다(이 이식 전엔 RequireRole 이
  // 5xx 한 번에 /login 으로 보내 닿지 않던 상태). Home 도 데이터가 있으면 역할대로 보낸다 -- 도착한 화면은 RequireRole 이 유지한다.
  let lastPath = "";
  function PathSpy() { lastPath = useLocation().pathname; return null; }
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ detail: "http_500" }, { status: 500 })),
    http.get("/api/*", () => HttpResponse.json({ detail: "http_503" }, { status: 503 })),
  );
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  qc.setQueryData(["auth", "me"], { actor: "admin", role: "admin" });
  // 재조회 실패를 만든다 -- 데이터는 남고 상태는 error 다(TanStack 은 데이터가 있으면 pending 으로 되돌리지 않는다).
  await qc.fetchQuery({
    queryKey: ["auth", "me"], staleTime: 0, retry: false,
    queryFn: () => Promise.reject(new ApiError(500, "http_500", "http_500")),
  }).catch(() => undefined);
  expect(qc.getQueryState(["auth", "me"])?.status).toBe("error");
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/"]}><AppRouter /><PathSpy /></MemoryRouter>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(lastPath).toBe("/admin/dashboard"));
  expect(screen.queryByText(SESSION_CHECK_FAILED)).toBeNull();
  expect(screen.queryByRole("button", { name: "로그인" })).toBeNull();
});

test("숨은 탭에서 me 5xx 재시도가 일시정지돼도 / 는 기다렸다가 관리자를 /admin/dashboard 로 보낸다(/jobs 로 새지 않는다)", async () => {
  // 재시도는 탭이 숨으면 일시정지한다(fetchStatus paused) -- 그때 isLoading 은 거짓이라 Home 이 데이터 없이 /jobs 로 빠졌다(k8s
  // 리뷰 1차). isPending 은 일시정지에서도 참이다.
  let lastPath = "";
  function PathSpy() { lastPath = useLocation().pathname; return null; }
  let meCalls = 0;
  server.use(
    http.get("/api/auth/me", () => {
      meCalls += 1;
      return meCalls === 1
        ? HttpResponse.json({ detail: "http_500" }, { status: 500 })
        : HttpResponse.json({ actor: "admin", role: "admin" });
    }),
    // 착지한 대시보드의 조회들 -- 이 테스트는 경로만 본다.
    http.get("/api/*", () => HttpResponse.json({ detail: "http_503" }, { status: 503 })),
  );
  focusManager.setFocused(false);
  try {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/"]}><AppRouter /><PathSpy /></MemoryRouter>
      </QueryClientProvider>,
    );
    // 첫 실패 + 재시도 대기(0.5초)가 지나 일시정지된 동안 / 에 머문다.
    await new Promise((resolve) => setTimeout(resolve, 900));
    expect(meCalls).toBe(1);
    expect(lastPath).toBe("/");
    focusManager.setFocused(true);
    await waitFor(() => expect(lastPath).toBe("/admin/dashboard"), ME_RETRY_WAIT);
  } finally {
    focusManager.setFocused(undefined);
  }
});

test("숨은 탭에서 me 5xx 재시도가 일시정지돼도 보호 화면 딥링크는 기다렸다가 그 화면을 그린다(/login 으로 새지 않는다)", async () => {
  // 위 Home 판의 보호 화면(RequireRole) 짝(2026-12-10 T2 리뷰): 가운데 클릭으로 연 /admin/* 딥링크처럼 숨은 탭에서 /me 가 5xx 를
  // 한 번 내면 재시도가 일시정지한다(status pending·fetchStatus paused). 대기 판정이 isLoading 이면 그때 거짓이라 「데이터 없음」
  // 으로 빠져 /login(state.from 포함)으로 샜다 -- 이 이식이 막으려는 「5xx 에 /login 튕김」 그대로다. isPending 은 일시정지에서도 참.
  let meCalls = 0;
  server.use(
    http.get("/api/auth/me", () => {
      meCalls += 1;
      return meCalls === 1
        ? HttpResponse.json({ detail: "http_500" }, { status: 500 })
        : HttpResponse.json({ actor: "admin", role: "admin" });
    }),
    http.get("/api/admin/identity-denylist", () => HttpResponse.json([])),
    // 새어 간 로그인 화면의 조회들(회귀 때만) -- 이 테스트는 화면만 본다.
    http.get("/api/*", () => HttpResponse.json({ detail: "http_503" }, { status: 503 })),
  );
  focusManager.setFocused(false);
  try {
    renderAt("/admin/denylist");
    // 첫 실패 + 재시도 대기(0.5초)가 지나 일시정지된 동안 제자리에서 기다린다.
    await new Promise((resolve) => setTimeout(resolve, 900));
    expect(meCalls).toBe(1);
    expect(screen.queryByRole("button", { name: "로그인" })).toBeNull();
    expect(screen.queryByText(SESSION_CHECK_FAILED)).toBeNull();
    expect(screen.getByText("불러오는 중…")).toBeInTheDocument();
    focusManager.setFocused(true);
    expect(await screen.findByRole("heading", { name: "denylist" }, ME_RETRY_WAIT)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "로그인" })).toBeNull();
  } finally {
    focusManager.setFocused(undefined);
  }
});

test("「/」의 「다시 시도」도 도는 동안 오류 패널·버튼 노드가 남아 키보드 포커스를 잃지 않는다", async () => {
  // Home 판(2026-12-10 T2 리뷰 nit 반영): 예전엔 me.refetch() 만 해서 데이터 없는 me 가 pending 으로 돌아가 「불러오는 중…」으로
  // 바뀌며 버튼이 언마운트됐다 -- useMe 재시도(5xx 2회)로 그 공백이 약 1.5초다. 보호 화면(RequireRole)과 같은 패널을 쓴다.
  let meCalls = 0;
  server.use(http.get("/api/auth/me", () => {
    meCalls += 1;
    return HttpResponse.json({ detail: "http_500" }, { status: 500 });
  }));
  renderAt("/");
  expect(await screen.findByRole("alert", {}, ME_RETRY_WAIT)).toHaveTextContent(SESSION_CHECK_FAILED);
  const alert1 = screen.getByRole("alert");
  const btn = screen.getByRole("button", { name: "다시 시도" });
  btn.focus();
  const before = meCalls;
  await userEvent.keyboard("{Enter}");
  expect(screen.queryByText("불러오는 중…")).toBeNull();
  expect(screen.getByRole("button", { name: "다시 확인하는 중…" })).toBe(btn);
  expect(btn).toHaveAttribute("aria-disabled", "true");
  expect(document.activeElement).toBe(btn);
  // 재시도 중 다시 눌러도 조회를 겹쳐 시작하지 않는다.
  await userEvent.keyboard("{Enter}");
  const again = await screen.findByRole("button", { name: "다시 시도" }, ME_RETRY_WAIT);
  expect(again).toBe(btn);
  expect(again).not.toHaveAttribute("aria-disabled");
  expect(document.activeElement).toBe(again);
  expect(meCalls - before).toBe(1 + ME_RETRY_LIMIT);
  expect(screen.queryByRole("button", { name: "로그인" })).toBeNull();
  expect(screen.getByRole("alert")).not.toBe(alert1);  // 다시 실패 = 새 alert 노드(스크린리더가 다시 읽는다)
});

test("user visiting /admin/policies is redirected to /jobs", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json({ actor: "alice", role: "user" })),
    http.get("/api/user/requests", () => HttpResponse.json([])),
  );
  renderAt("/admin/policies");
  expect(await screen.findByRole("heading", { name: "전체 작업" })).toBeInTheDocument();
});

// 이 두 테스트는 router.innerBoundary.test.tsx로 옮겼다 -- RequestDetail의
// `transitions[transitions.length - 1]` 무방어 접근을 크래시 재료로 썼는데, M5에서
// 그 자리에 방어 코드를 넣으면서 이 재료가 사라졌다. 경계 배선 자체를 검증하는
// 테스트는 이제 RequestDetail을 vi.mock으로 "던지는 컴포넌트"로 바꿔치기한
// 전용 파일에서 돈다(이 파일과 같이 두면 vi.mock이 파일 전체에 적용돼 다른
// 라우팅 테스트가 실제 RequestDetail을 못 쓰게 된다).

test("로그아웃 클릭은 즉시 로그인 화면으로 이동한다 -- me 재조회 루프 없이", async () => {
  // 슬라이스 29(§2.2 🔴): qc.clear() 는 관찰자 타이머까지 죽여 "자동 재조회로 401 을
  // 보게 되는" 통로가 없다 -- 명시 nav 가 유일한 전환 수단이다. me 호출 횟수 불변
  // 단언이 루프 부재 증명이다: /login 은 쿼리 관찰자가 0(Login 은 mutation 뿐)이라
  // dms:unauthorized -> me 무효화 -> 재조회 401 루프(슬라이스 26 계열)가 발화할
  // 재료 자체가 없어야 한다.
  let meCalls = 0;
  let alive = true;
  server.use(
    http.get("/api/auth/me", () => {
      meCalls += 1;
      return alive
        ? HttpResponse.json({ actor: "admin", role: "admin" })
        : HttpResponse.json({ detail: "not_authenticated" }, { status: 401 });
    }),
    http.post("/api/auth/logout", () => {
      alive = false;
      return new HttpResponse(null, { status: 204 });
    }),
    http.get("/api/admin/identity-denylist", () => HttpResponse.json([])),
  );
  renderAt("/admin/denylist");
  await screen.findByRole("heading", { name: "denylist" });
  const callsBeforeLogout = meCalls;

  await userEvent.click(screen.getByRole("button", { name: "로그아웃" }));

  // 클릭 즉시(하드 내비게이션 없이) 로그인 화면 -- 이것이 이번 수정의 계약이다.
  expect(await screen.findByRole("button", { name: "로그인" })).toBeInTheDocument();
  // 루프 부재: 정착 창을 두고도 me 재조회가 한 번도 안 일어난다.
  await new Promise((r) => setTimeout(r, 150));
  expect(meCalls).toBe(callsBeforeLogout);
});
