import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation, useNavigationType } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { beforeAll, beforeEach, afterAll, afterEach, test, expect } from "vitest";
import { Login } from "./Login";
import { forgetTransportKey } from "../../lib/passwordTransport";
import { isSealed, makeServerKey, openSealed, transportKeyHandler, type TestServerKey } from "../../test/transportKey";

const server = setupServer();
// 비밀번호를 보내는 폼은 전부 먼저 서버 키를 받아 봉인한다(2026-09-07) -- 핸들러가
// 없으면 키 조회가 네트워크 오류로 죽어 모든 제출 테스트가 "네트워크" 문구로 빗나간다.
let serverKey: TestServerKey;
beforeAll(async () => { server.listen(); serverKey = await makeServerKey(); });
beforeEach(() => {
  forgetTransportKey();
  // 안내 문구의 도메인은 서버 설정(GET /api/auth/mail-info, 2026-10-01)에서 온다.
  server.use(transportKeyHandler(serverKey),
             http.get("/api/auth/mail-info", () => HttpResponse.json({ email_domain: "samsung.com", delivery: "stub" })));
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

function renderLogin() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter><Login /></MemoryRouter>
    </QueryClientProvider>,
  );
}

test("submits credentials and shows error on 401", async () => {
  server.use(http.post("/api/auth/login",
    () => HttpResponse.json({ detail: "invalid_credentials" }, { status: 401 })));
  renderLogin();
  await userEvent.type(screen.getByLabelText("사용자명"), "alice");
  await userEvent.type(screen.getByLabelText("비밀번호"), "bad");
  await userEvent.click(screen.getByRole("button", { name: "로그인" }));
  expect(await screen.findByText("사용자명 또는 비밀번호가 올바르지 않습니다")).toBeInTheDocument();
});

test("네트워크 단절은 일반 한국어 문구를 보인다 -- 영어 원문 노출 금지", async () => {
  // fetch 는 네트워크 단절 시 TypeError("Failed to fetch") 로 reject 된다 --
  // ApiError 무가드 캐스트는 그 영어 원문을 사용자에게 그대로 노출했다.
  server.use(http.post("/api/auth/login", () => HttpResponse.error()));
  renderLogin();
  await userEvent.type(screen.getByLabelText("사용자명"), "alice");
  await userEvent.type(screen.getByLabelText("비밀번호"), "pw");
  await userEvent.click(screen.getByRole("button", { name: "로그인" }));
  expect(await screen.findByText("로그인 요청에 실패했습니다 — 네트워크 상태를 확인하세요"))
    .toBeInTheDocument();
  expect(screen.queryByText(/Failed to fetch/i)).not.toBeInTheDocument();
});

test("타이틀은 「로그인」이고 탭으로 계정 생성·비밀번호 변경을 오간다", async () => {
  renderLogin();
  // 구 "DMS 로그인" 아님(사용자 결정 2026-08-20)
  expect(screen.getByRole("heading", { name: "로그인" })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("tab", { name: "계정 생성" }));
  expect(screen.getByRole("heading", { name: "계정 생성" })).toBeInTheDocument();
  expect(screen.getByLabelText("회사 아이디")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("tab", { name: "비밀번호 변경" }));
  expect(screen.getByRole("heading", { name: "비밀번호 변경" })).toBeInTheDocument();
  expect(screen.getByLabelText("새 비밀번호")).toBeInTheDocument();
});

test("계정 생성 흐름: 인증번호 발급(stub 에코 안내) → 생성 → 로그인 탭 복귀", async () => {
  const bodies: unknown[] = [];
  server.use(
    http.post("/api/auth/verification-codes", async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json({ email: "cocoa.song@samsung.com",
                                 expires_in_seconds: 300, stub_code: "1234" });
    }),
    http.post("/api/auth/signup", async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json({ username: "cocoa.song" }, { status: 201 });
    }),
  );
  renderLogin();
  await userEvent.click(screen.getByRole("tab", { name: "계정 생성" }));
  await userEvent.type(screen.getByLabelText("회사 아이디"), "cocoa.song");
  // 파생 이메일을 입력 중에도 미리 보여준다
  expect(screen.getByText(/cocoa\.song@samsung\.com 로 전송됩니다/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "인증번호 받기" }));
  expect(await screen.findByText(/인증번호를 보냈습니다 \(유효 5분\)/)).toBeInTheDocument();
  // stub 메일러 안내(사내 메일 연동 전 임시)
  expect(screen.getByText(/개발용 안내: 인증번호 1234/)).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("인증번호"), "1234");
  await userEvent.type(screen.getByLabelText("비밀번호"), "pw1");
  await userEvent.click(screen.getByRole("button", { name: "계정 생성" }));
  // 성공 시 로그인 탭으로 복귀 + 안내
  expect(await screen.findByText("계정이 생성됐습니다 — 로그인하세요")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "로그인" })).toBeInTheDocument();
  expect(bodies[0]).toEqual({ username: "cocoa.song", purpose: "signup" });
  // 비밀번호는 봉인돼 실린다 -- 평문 password 필드는 와이어에 없다.
  const signupBody = bodies[1] as { username: string; code: string; password?: string; password_enc: unknown };
  expect(signupBody.username).toBe("cocoa.song");
  expect(signupBody.code).toBe("1234");
  expect(signupBody.password).toBeUndefined();
  expect(isSealed(signupBody.password_enc)).toBe(true);
  expect(await openSealed(serverKey, signupBody.password_enc as never, "signup", "cocoa.song")).toBe("pw1");
});

test("로그인 429(감속)는 한국어 문구로 보인다", async () => {
  server.use(http.post("/api/auth/login",
    () => HttpResponse.json({ detail: "login_rate_limited" }, { status: 429, headers: { "Retry-After": "42" } })));
  renderLogin();
  await userEvent.type(screen.getByLabelText("사용자명"), "alice");
  await userEvent.type(screen.getByLabelText("비밀번호"), "pw");
  await userEvent.click(screen.getByRole("button", { name: "로그인" }));
  expect(await screen.findByText("로그인 시도가 너무 많습니다 — 1분 뒤 다시 시도하세요")).toBeInTheDocument();
});

test("로그인 본문은 봉인된 비밀번호를 싣는다", async () => {
  let body: { username: string; password?: string; password_enc: unknown } | null = null;
  server.use(http.post("/api/auth/login", async ({ request }) => {
    body = await request.json() as typeof body;
    return HttpResponse.json({ actor: "alice", role: "user" });
  }));
  renderLogin();
  await userEvent.type(screen.getByLabelText("사용자명"), "alice");
  await userEvent.type(screen.getByLabelText("비밀번호"), "s3cret");
  await userEvent.click(screen.getByRole("button", { name: "로그인" }));
  await waitFor(() => expect(body).not.toBeNull());
  expect(body!.password).toBeUndefined();
  expect(await openSealed(serverKey, body!.password_enc as never, "login", "alice")).toBe("s3cret");
});

test("비밀번호 변경: 잘못된 인증번호는 한국어 사유로 거부된다", async () => {
  server.use(
    http.post("/api/auth/verification-codes", () =>
      HttpResponse.json({ email: "a.b@samsung.com", expires_in_seconds: 300, stub_code: "1234" })),
    http.post("/api/auth/password-reset", () =>
      HttpResponse.json({ detail: "verification_invalid" }, { status: 422 })),
  );
  renderLogin();
  await userEvent.click(screen.getByRole("tab", { name: "비밀번호 변경" }));
  await userEvent.type(screen.getByLabelText("회사 아이디"), "a.b");
  await userEvent.click(screen.getByRole("button", { name: "인증번호 받기" }));
  await screen.findByText(/인증번호를 보냈습니다/);
  await userEvent.type(screen.getByLabelText("인증번호"), "9999");
  await userEvent.type(screen.getByLabelText("새 비밀번호"), "new");
  await userEvent.click(screen.getByRole("button", { name: "비밀번호 변경" }));
  expect(await screen.findByText("인증번호가 일치하지 않습니다")).toBeInTheDocument();
});

test("navigates to / on successful login", async () => {
  server.use(http.post("/api/auth/login",
    () => HttpResponse.json({ actor: "alice", role: "user" })));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={["/login"]}>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/" element={<h1>홈</h1>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await userEvent.type(screen.getByLabelText("사용자명"), "alice");
  await userEvent.type(screen.getByLabelText("비밀번호"), "good");
  await userEvent.click(screen.getByRole("button", { name: "로그인" }));
  expect(await screen.findByRole("heading", { name: "홈" })).toBeInTheDocument();
});

// 로그인 뒤 복귀(2026-12-10, dms-k8s 73d29c1e 이식): RequireRole 이 401 로 보낼 때 실은 원래 주소(state.from)로 돌아간다 -- 예전엔
// 늘 「/」라 딥링크를 잃었다. 봉인 전송(postWithSealedPassword)은 그대로다 -- 바뀐 것은 성공 뒤 이동뿐.
function renderLoginWithState(state: unknown) {
  const bodies: { password?: unknown; password_enc?: unknown }[] = [];
  server.use(http.post("/api/auth/login", async ({ request }) => {
    bodies.push(await request.json() as { password?: unknown; password_enc?: unknown });
    return HttpResponse.json({ actor: "alice", role: "user" });
  }));
  // 마지막 이동의 종류(POP·PUSH·REPLACE) -- 성공 뒤 이동은 replace 여야 뒤로 가기가 로그인 화면으로 돌아오지 않는다.
  const nav = { type: "" as string, loc: "" };
  function NavSpy() {
    const l = useLocation();
    nav.type = useNavigationType();
    nav.loc = l.pathname + l.search + l.hash;
    return null;
  }
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[{ pathname: "/login", state }]}>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/" element={<h1>홈</h1>} />
          <Route path="/jobs/:id" element={<h1>요청 상세</h1>} />
        </Routes>
        <NavSpy />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { bodies, nav };
}
async function submitLogin() {
  await userEvent.type(screen.getByLabelText("사용자명"), "alice");
  await userEvent.type(screen.getByLabelText("비밀번호"), "good");
  await userEvent.click(screen.getByRole("button", { name: "로그인" }));
}

test("로그인 성공 뒤 state.from(원래 열려던 내부 경로)으로 replace 이동한다 -- 봉인 전송은 그대로", async () => {
  const { bodies, nav } = renderLoginWithState({ from: "/jobs/r-1?tab=log#out" });
  await submitLogin();
  expect(await screen.findByRole("heading", { name: "요청 상세" })).toBeInTheDocument();
  expect(nav.loc).toBe("/jobs/r-1?tab=log#out");
  // push 면 뒤로 가기가 로그인 폼(이미 로그인된)으로 돌아온다 -- RequireRole 도 replace 로 보냈다.
  expect(nav.type).toBe("REPLACE");
  expect(bodies).toHaveLength(1);
  expect(bodies[0].password).toBeUndefined();
  expect(isSealed(bodies[0].password_enc)).toBe(true);
});

test("state.from 이 프로토콜 상대 주소면 「/」로 간다(앱 내부 경로만 -- 나머지 규칙은 navigation.test)", async () => {
  const { nav } = renderLoginWithState({ from: "//evil.example/x" });
  await submitLogin();
  expect(await screen.findByRole("heading", { name: "홈" })).toBeInTheDocument();
  expect(nav.loc).toBe("/");
  expect(nav.type).toBe("REPLACE");
});

test("인증번호 안내의 도메인은 서버 설정을 따른다(하드코딩 아님) -- Knox 메일이면 개발용 코드 안내가 없다", async () => {
  server.use(
    http.get("/api/auth/mail-info", () => HttpResponse.json({ email_domain: "corp.example", delivery: "knox_relay" })),
    http.post("/api/auth/verification-codes", () =>
      HttpResponse.json({ email: "lee.k@corp.example", expires_in_seconds: 300 })));
  renderLogin();
  await userEvent.click(screen.getByRole("tab", { name: "계정 생성" }));
  await userEvent.type(screen.getByLabelText("회사 아이디"), "lee.k");
  expect(await screen.findByText(/lee\.k@corp\.example 로 전송됩니다/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "인증번호 받기" }));
  expect(await screen.findByText(/lee\.k@corp\.example 로 인증번호를 보냈습니다/)).toBeInTheDocument();
  expect(screen.queryByText(/개발용 안내/)).not.toBeInTheDocument();
});

test("발송 확인이 늦으면(delivery_uncertain) 그렇게 알리고 인증번호 입력은 그대로", async () => {
  server.use(http.post("/api/auth/verification-codes", () =>
    HttpResponse.json({ email: "a.b@samsung.com", expires_in_seconds: 300, delivery_uncertain: true })));
  renderLogin();
  await userEvent.click(screen.getByRole("tab", { name: "계정 생성" }));
  await userEvent.type(screen.getByLabelText("회사 아이디"), "a.b");
  await userEvent.click(screen.getByRole("button", { name: "인증번호 받기" }));
  expect(await screen.findByText(/발송 확인이 늦어지고 있습니다/)).toBeInTheDocument();
  expect(screen.getByLabelText("인증번호")).toBeEnabled();
});

test("누적 실패 잠금은 429 verification_locked 의 한국어 사유로 보인다", async () => {
  server.use(http.post("/api/auth/verification-codes", () =>
    HttpResponse.json({ detail: "verification_locked" }, { status: 429, headers: { "Retry-After": "86000" } })));
  renderLogin();
  await userEvent.click(screen.getByRole("tab", { name: "계정 생성" }));
  await userEvent.type(screen.getByLabelText("회사 아이디"), "a.b");
  await userEvent.click(screen.getByRole("button", { name: "인증번호 받기" }));
  expect(await screen.findByText(/인증번호를 여러 번 틀려 이 아이디의 인증이 잠겼습니다/)).toBeInTheDocument();
});

test("인증 메일 실패·상한은 한국어 사유로 보인다", async () => {
  server.use(http.post("/api/auth/verification-codes", () =>
    HttpResponse.json({ detail: "verification_rate_limited" }, { status: 429, headers: { "Retry-After": "120" } })));
  renderLogin();
  await userEvent.click(screen.getByRole("tab", { name: "계정 생성" }));
  await userEvent.type(screen.getByLabelText("회사 아이디"), "a.b");
  await userEvent.click(screen.getByRole("button", { name: "인증번호 받기" }));
  expect(await screen.findByText(/인증 메일 요청이 너무 잦거나 발송이 몰렸습니다/)).toBeInTheDocument();
  server.use(http.post("/api/auth/verification-codes", () =>
    HttpResponse.json({ detail: "verification_email_failed" }, { status: 502 })));
  await userEvent.click(screen.getByRole("button", { name: "인증번호 받기" }));
  expect(await screen.findByText(/인증 메일을 보내지 못했습니다/)).toBeInTheDocument();
});


test("로그인 화면 브랜드에 서브네임이 붙는다(AI Storage Portal - SSC)", async () => {
  server.use(http.get("/api/portal-info", () => HttpResponse.json({ subtitle: "SSC" })));
  renderLogin();
  expect(await screen.findByText("AI Storage Portal - SSC")).toBeInTheDocument();
  await waitFor(() => expect(document.title).toBe("AI Storage Portal - SSC"));
});
