import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider, QueryClient, focusManager } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route, useLocation, useNavigate } from "react-router-dom";
import { setupServer } from "msw/node";
import { delay, http, HttpResponse } from "msw";
import { beforeAll, afterAll, afterEach, test, expect } from "vitest";
import { SubmitJob } from "./SubmitJob";
import { DIRECT_HELP, HELP_SUMMARY, OPEN_NOATIME_HELP, QUIET_HELP, SCAN_INT_FIELDS, SYNC_DSYNC_SPECIAL_FILE_NOTE, SYNC_INT_FIELDS,
         SYNC_MAX_ERRORS_NOTE, SYNC_OPTION_HELP } from "./optionRules";
import { REASON_MESSAGES } from "../../lib/api";
import { NODE_CPU_CAP_NOTE } from "../../lib/jobTool";
import type { UserStorage } from "../../lib/types";
import type { Me } from "../../lib/types";
import {
  buttonsWithoutType, chooseOp, goStep, next, nextButton, prevButton, reasonLine, stepCard, stepHeading, toReview,
} from "../../test/wizard";

// 2026-10-06: SubmitJob 이 4스텝 위저드에서 한 장짜리 시트(번호 구획) + 오른쪽 제출 요약이 됐다.
// 2026-11-27: 단계별 등록(dms-k8s 219e8870·798480ab·b1eddc3c 이식) -- 작업 종류(+ 관리자의 실행 신원·root 실행) → 대상 → 옵션 →
// 검토·제출 네 단계 + 하단 고정 바. 값·검증·바디는 그대로다: 바디 toEqual 단언은 한 글자도 바꾸지 않았다(그것이 「바이트 단위로
// 같다」의 그물이다). 옛 「제출 버튼 잠금」 단언은 그 막힘을 고치는 단계의 「다음」 잠금(aria-disabled + 바 이유)으로 옮겼고, 옛
// 요약 패널 단언은 ④ 검토 카드로 옮겼다. 단계 이동은 test/wizard 헬퍼.

const storageRows: UserStorage[] = [
  { storage_name: "cephfs", backend_type: "cephfs", status: "Ready" },
  { storage_name: "cephfs-secondary", backend_type: "cephfs", status: "Ready" },
];
const meUser: Me = { actor: "alice", role: "user" };
// 관리자 기본 = root 자격 있음(특권 목록 + 세션) -- 서버 me.can_run_as_root. 자격 없는 관리자는
// meAdminNoRoot 로 따로 고정한다.
const meAdmin: Me = { actor: "root", role: "admin", can_run_as_root: true };
const meAdminNoRoot: Me = { actor: "ops2", role: "admin", can_run_as_root: false };

// sync 고급 숫자 옵션의 프리필 기본값(사용자 조정 2026-08-16) — 폼이 값을 미리
// 채우므로 바디에 **항상** 실린다. 리터럴이 아니라 단일 출처를 읽어 폼과 테스트가
// 같은 값을 보게 한다(사본이면 프리필을 바꿀 때 테스트가 조용히 낡는다).
const SYNC_NUM_DEFAULTS = {
  batch_files: Number(SYNC_INT_FIELDS.batch_files.prefill),
  bufsize: Number(SYNC_INT_FIELDS.bufsize.prefill),
};
// pristine 관리자 sync 폼이 싣는 옵션: open_noatime(기본 ON) + 숫자 프리필. open_noatime 은
// root 여부와 무관하게 체크박스 그대로 실린다(2026-10-27 — 포크가 타인 소유 파일의 O_NOATIME EPERM 을
// 그 파일만 O_NOATIME 없이 다시 열어 복사한다, 아래 open_noatime 테스트).
const SYNC_DEFAULT_OPTS = { open_noatime: true, ...SYNC_NUM_DEFAULTS };

// 기본 me = admin(2026-08-20): rm·scan·고급옵션·우선순위·실행신원은 운영자
// 전용이라, 그 기능들을 다루는 대다수 테스트는 admin 컨텍스트여야 한다. 사용자
// 제약(sync 만·옵션 단순화)은 meUser 를 명시한 테스트가 따로 고정한다.
// 사용자 sync 허용 쌍(2026-09-30, 기본 전부 불가): 사용자 테스트의 fillSyncTarget 조합
// (cephfs → cephfs-secondary)을 허용해 둔다. 관리자는 조회하지 않는다(제한 없음).
const userPairs = { restricted: true, pairs: [
  { source_storage: "cephfs", destination_storage: "cephfs-secondary" }] };
let posts = 0;
const server = setupServer(
  http.get("/api/auth/me", () => HttpResponse.json(meAdmin)),
  http.get("/api/user/storages", () => HttpResponse.json(storageRows)),
  http.get("/api/user/sync-pairs", () => HttpResponse.json(userPairs)),
);
beforeAll(() => server.listen());
afterEach(() => { server.resetHandlers(); posts = 0; });
afterAll(() => server.close());

// 지금 URL 의 검색 문자열(위저드의 ?step= 거울)과 뒤로·앞으로 가기(숨은 버튼 -- 역할 질의에 안 잡힌다).
function Probe() {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <div hidden>
      <span data-testid="search">{location.search}</span>
      <button type="button" data-testid="back" onClick={() => navigate(-1)} />
      <button type="button" data-testid="forward" onClick={() => navigate(1)} />
    </div>
  );
}
const search = () => new URLSearchParams(screen.getByTestId("search").textContent ?? "");

function renderPage(entries: string[] = ["/jobs/new"]) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const utils = render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
        <Routes>
          <Route path="/jobs/new" element={<><SubmitJob /><Probe /></>} />
          <Route path="/jobs/:id" element={<h1>요청 상세</h1>} />
          <Route path="/away" element={<h1>다른 화면</h1>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...utils, qc };
}

// ---- 입력 헬퍼 ---------------------------------------------------------------
// 관리자는 연산이 셋이라 ① 작업 종류에서 시작하고, 사용자(sync 하나뿐)는 me 로드 뒤 ② 에서 시작한다. 스토리지 목록 로드는 option
// 등장으로 기다린다(기다리지 않고 selectOptions 하면 user-event 가 "Value not found in options" 로 던진다). 끝 상태는 「그 단계에
// 머문다」 -- 제출 바디 시험은 그 뒤 toReview() → 제출한다.

const submitButton = () => screen.getByRole("button", { name: "제출" });
const REVIEW = "검토·제출";
const OPTIONS = "옵션·실행 설정";      // 관리자 ③ 제목
const USER_OPTIONS = "옵션";           // 사용자 ③ 제목
const ADMIN_LEAD = "경로 하나에 sync·scan·rm 을 실행합니다 — 여러 경로의 sync·scan·rm 은 배치 작업으로 묶어 요청하세요.";
const USER_LEAD = "스토리지 사이에서 디렉토리 하나를 sync 합니다.";

// me(admin) 로드 대기 -- rm 카드가 생긴다.
const meLoaded = () => screen.findByRole("radio", { name: "rm" });
const opNames = () => within(screen.getByRole("radiogroup", { name: "연산" })).getAllByRole("radio")
  .map((r) => r.getAttribute("aria-label"));

// ② 소스와 목적지(sync)에 닿는다: me 로드(머리 부제)를 기다린 뒤 관리자는 ① 에서 「다음」, 사용자는 ② 시작을 기다린다.
async function reachSyncTarget() {
  await screen.findByText((_, el) => el?.tagName === "P" && (el.textContent === ADMIN_LEAD || el.textContent === USER_LEAD));
  if (screen.queryByRole("radio", { name: "rm" }) !== null) await next("소스와 목적지");
  else await waitFor(() => expect(stepHeading()).toHaveTextContent("소스와 목적지"));
}

// sync(초기 연산)의 소스·목적지 4필드를 채운다(② 에 머문다).
async function fillSyncTarget() {
  await reachSyncTarget();
  const sourceSelect = screen.getByLabelText("소스 스토리지");
  // 옵션 텍스트는 이름만(상태 접미 제거, 2026-08-22) -- 정확 매칭으로 기다린다
  // (cephfs 는 cephfs-secondary 의 부분 문자열이라 exact 필수).
  await within(sourceSelect).findByRole("option", { name: "cephfs" });
  await userEvent.selectOptions(sourceSelect, "cephfs");
  await userEvent.type(screen.getByLabelText("소스 경로"), "a/b");
  await userEvent.selectOptions(screen.getByLabelText("목적지 스토리지"), "cephfs-secondary");
  await userEvent.type(screen.getByLabelText("목적지 경로"), "c/d");
}

// 연산을 바꾸고(scan·rm 은 admin 전용이라 me 로드 후에야 카드가 생긴다) ② 로 가서 스토리지 목록 로드를 기다린다(② 에 머문다).
async function chooseOperation(op: "scan" | "rm") {
  await meLoaded();
  await chooseOp(op);
  await next(op === "scan" ? "스캔 대상" : "삭제 대상");
  const storageSelect = screen.getByLabelText("스토리지");
  await within(storageSelect).findByRole("option", { name: "cephfs" });
  return storageSelect;
}

// rm 을 고르고 스토리지·경로를 채운다(② 에 머문다).
async function fillRmTarget() {
  const storageSelect = await chooseOperation("rm");
  await userEvent.selectOptions(storageSelect, "cephfs");
  await userEvent.type(screen.getByLabelText("대상 경로"), "a/b");
}

// 검토까지 가서 제출하고 요청 상세를 기다린다.
async function submitFromHere() {
  await toReview(REVIEW);
  await userEvent.click(submitButton());
  expect(await screen.findByRole("heading", { name: "요청 상세" })).toBeInTheDocument();
}

// 입력 칸 하나의 묶음(라벨 + 그 아래 오류) -- 같은 문장이 소유권 안내 카드에도 나오는 오류를
// 그 칸으로 좁혀 단언할 때 쓴다(예: chown 이름 오류는 카드의 소유권 문장에도 들어간다).
const fieldBox = (label: string) =>
  screen.getByLabelText(label).closest("label")!.parentElement as HTMLElement;

// msw 로 request body 를 캡처해 "무엇이 실제로 전송되는가"를 단언한다.
function captureSubmit() {
  const captured: { body: any } = { body: null };
  server.use(http.post("/api/user/requests", async ({ request }) => {
    posts += 1;
    captured.body = await request.json();
    return HttpResponse.json({ request_id: "rX", state: "Pending" }, { status: 202 });
  }));
  return captured;
}

// 막힌 「다음」: aria-disabled + 이유 줄 + 눌러도 단계 그대로.
async function expectNextBlocked(reason: string) {
  expect(nextButton()).toHaveAttribute("aria-disabled", "true");
  expect(reasonLine()).toHaveTextContent(reason);
  expect(nextButton()).toHaveAccessibleDescription(reason);
  const title = stepHeading().textContent;
  await userEvent.click(nextButton());
  expect(stepHeading()).toHaveTextContent(title ?? "");
}
const expectNextOpen = () => expect(nextButton()).not.toHaveAttribute("aria-disabled");

// 강제 submit 이벤트: 제출 버튼은 type=button 이라 정상 동선으론 form submit 이 안 나지만, 가드는 Enter 유출·미래 회귀에 대한
// 이중 방어다 -- 이벤트를 직접 쏴서 막히는지 관측한다(뮤테이션 표적). 막힌 단계에서 쏘면 단계 가드가 먼저 막는다(blocked 가드
// 자체의 관측은 「비동기 막힘 뒤 강제 submit」 시험이 맡는다).
async function forceSubmitAndSettle(form: HTMLFormElement) {
  fireEvent.submit(form);
  // mutate → msw 왕복이 비동기라, 잘못 전송됐다면 캡처가 도착할 시간을 준다.
  await new Promise((r) => setTimeout(r, 150));
}

const ownershipCard = () => screen.getByLabelText("목적지 조건과 소유권");

// ---- 단계 구조 ----------------------------------------------------------------

test("단계 넷(작업 종류 → 소스와 목적지 → 옵션·실행 설정 → 검토·제출) — 지금 단계 본문만 그리고 오른쪽 제출 요약은 없다", async () => {
  const { unmount } = renderPage();
  await meLoaded();              // me(admin) 로드
  const nav = screen.getByRole("navigation", { name: "진행 단계" });
  const stepButtons = within(nav).getAllByRole("button");
  expect(stepButtons).toHaveLength(4);
  ["작업 종류", "소스와 목적지", OPTIONS, REVIEW].forEach((t, i) => expect(stepButtons[i]).toHaveAccessibleName(new RegExp(`^${t}`)));
  // 스테퍼 아래 값(방문한 단계만): 지금 ① 은 고른 연산 + root 실행(자격 있는 관리자 기본)
  expect(stepButtons[0]).toHaveAccessibleName("작업 종류 sync · root (현재 단계)");
  expect(stepHeading()).toHaveTextContent("작업 종류");
  expect(screen.queryByRole("heading", { level: 2, name: "제출 요약" })).toBeNull();
  expect(screen.getByRole("button", { name: "다음" })).toBeInTheDocument();
  // ① 의 칸만 있다(연산·실행 신원·root 실행) -- 대상·옵션 칸은 그 단계에서만 그린다
  expect(screen.getByRole("radiogroup", { name: "연산" })).toBeInTheDocument();
  expect(screen.getByLabelText("실행 신원(선택)")).toBeInTheDocument();
  expect(screen.getByLabelText("root 권한으로 실행")).toBeInTheDocument();
  expect(screen.queryByLabelText("소스 경로")).toBeNull();
  expect(screen.queryByLabelText("delete")).toBeNull();
  await next("소스와 목적지");
  expect(screen.getByLabelText("소스 경로")).toBeInTheDocument();
  expect(screen.queryByRole("radiogroup", { name: "연산" })).toBeNull();
  expect(screen.queryByLabelText("실행 신원(선택)")).toBeNull();
  unmount();

  // 사용자(연산 sync 하나뿐): ②에서 시작하고 ③ 제목은 「옵션」 -- 실행 설정(우선순위)은 관리자 전용
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meUser)));
  renderPage();
  await screen.findByText(USER_LEAD);   // me(user) 로드
  await waitFor(() => expect(stepHeading()).toHaveTextContent("소스와 목적지"));
  const userOptions = within(screen.getByRole("navigation", { name: "진행 단계" })).getByRole("button", { name: /^옵션/ });
  expect(userOptions.textContent).not.toContain("실행 설정");
});

test("연산 카드마다 무엇이 일어나는지 한 줄로 말하고(라디오의 설명), 고르면 ② 제목이 바뀐다 — rm 카드는 「되돌릴 수 없음」", async () => {
  renderPage();
  await meLoaded();
  const radio = (op: string) => screen.getByRole("radio", { name: op });
  expect(radio("sync")).toBeChecked();
  expect(radio("sync")).toHaveAccessibleDescription("소스 디렉토리의 내용을 목적지로 복사·동기화합니다.");
  expect(radio("scan")).toHaveAccessibleDescription("대상 경로의 파일 수·용량·데이터 온도 통계를 수집합니다.");
  // d194: 대상 자신이 심볼릭 링크면 링크만 지운다 -- 「그 아래를 모두」가 링크 너머까지로 읽히지 않게
  expect(radio("rm")).toHaveAccessibleDescription("대상 경로와 그 아래를 모두 삭제합니다(대상이 심볼릭 링크면 링크만 지웁니다).");
  expect(radio("rm").closest("label")).toHaveTextContent("되돌릴 수 없음");
  await chooseOp("scan");
  expect(radio("scan")).toBeChecked();
  expect(screen.getByRole("button", { name: /^스캔 대상/ })).toBeInTheDocument();
  await chooseOp("rm");
  await next("삭제 대상");
  // ② 머리 칩 -- 삭제는 되돌릴 수 없다
  expect(within(stepCard()).getByText("삭제 — 되돌릴 수 없음")).toBeInTheDocument();
});

test("사용자 화면은 관리자 전용 정책 API 를 부르지 않는다(403 잡음 없음) — 검토의 우선순위는 정책 기본", async () => {
  let asked = 0;
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json(meUser)),
    http.get("/api/admin/policies", () => { asked += 1; return HttpResponse.json({ detail: "forbidden" }, { status: 403 }); }));
  renderPage();
  await fillSyncTarget();
  await toReview(REVIEW);
  expect(screen.getByText("우선순위").closest("div")).toHaveTextContent("(정책 기본)");
  expect(asked).toBe(0);
});

test("관리자 화면은 정책을 조회해 ③ 실행 설정에 우선순위 기본값 실값을 보인다", async () => {
  let asked = 0;
  server.use(http.get("/api/admin/policies", () => {
    asked += 1;
    return HttpResponse.json([{ tool: "dsync", max_nodes: 6, procs_per_node: 4, queue: "dms-data",
      default_priority: "high", max_priority: "high", preview_timeout_seconds: null,
      execution_timeout_seconds: 3600, enabled: 1, updated_at: "2026-08-05T00:00:00Z", updated_by: "admin" }]);
  }));
  renderPage();
  await fillSyncTarget();
  await next(OPTIONS);
  expect(await screen.findByRole("option", { name: "(정책 기본: high)" })).toBeInTheDocument();
  expect(asked).toBeGreaterThan(0);
  // 실행 설정 캡션: 요약 한 줄은 늘 보이고, 정책 캡션·노드 CPU 상한(2026-10-16, 배치 생성과 같은 문장)은 「자세히」
  const summary = screen.getByText(HELP_SUMMARY.policy);
  expect(summary).toBeVisible();
  expect(screen.getByText(NODE_CPU_CAP_NOTE)).not.toBeVisible();
  expect(screen.getByText(NODE_CPU_CAP_NOTE).tagName).toBe("P");
  await userEvent.click(within(summary.closest("p")!).getByRole("button", { name: "자세히" }));
  expect(screen.getByText(NODE_CPU_CAP_NOTE)).toBeVisible();
  // 단건 캡션은 정책 기본값만(2026-12-15 -- 단건은 노드·프로세스를 지정할 수 없어 배치 지정 상한을 싣지 않는다)
  const caption = screen.getByText(/^정책 기본값\(dsync\): 최대 6노드 · 노드당 4프로세스/);
  expect(caption).toBeVisible();
  expect(caption.textContent).not.toContain("배치 지정 상한");
  expect(HELP_SUMMARY.policy).toBe("노드 수·프로세스 수는 정책 기본값을 씁니다(지정은 배치에서만).");
});

test("정책이 비활성이거나 정책 목록 조회에 실패하면 ③ 정책 캡션을 「자세히」에 접지 않고 펼친다 -- 잡 배치 거부를 모른 채 제출하지 않게", async () => {
  // dms-k8s b1eddc3c: 옛 한 장 시트는 캡션이라 늘 보였는데 요약 + 자세히로 접히자 「비활성(잡 배치 거부)」가 숨었다.
  const row = { tool: "dsync", max_nodes: 6, procs_per_node: 4, queue: "dms-data", default_priority: "mid", max_priority: "high",
    preview_timeout_seconds: null, execution_timeout_seconds: 3600, enabled: 0, updated_at: "2026-08-05T00:00:00Z", updated_by: "admin" };
  server.use(http.get("/api/admin/policies", () => HttpResponse.json([row])));
  const first = renderPage();
  await fillSyncTarget();
  await next(OPTIONS);
  expect(await screen.findByText(/^정책 기본값\(dsync\): 최대 6노드 · 노드당 4프로세스 · 비활성\(잡 배치 거부\)/)).toBeVisible();
  expect(screen.getByText(NODE_CPU_CAP_NOTE)).toBeVisible();
  expect(screen.getByText(HELP_SUMMARY.policy)).toBeVisible();                       // 요약 한 줄은 그대로
  expect(within(screen.getByText(HELP_SUMMARY.policy).closest("p")!).queryByRole("button", { name: "자세히" })).toBeNull();
  first.unmount();
  // 조회 실패(500) -- 「정책 미조회 — 정책 목록을 불러오지 못했습니다」도 같은 처지
  server.use(http.get("/api/admin/policies", () => HttpResponse.json({ detail: "boom" }, { status: 500 })));
  renderPage();
  await fillSyncTarget();
  await next(OPTIONS);
  expect(await screen.findByText("정책 미조회 — 정책 목록을 불러오지 못했습니다")).toBeVisible();
});

// ---- Enter·제출 방어(dms-k8s design-wizard §1-6) ------------------------------------------------------------------

test("Enter: 유효하면 다음 단계일 뿐 절대 제출하지 않는다 — 막혔으면 그대로(요약을 보기 전 조기 제출 방지)", async () => {
  // 관리자 기본이 root 이고 rm 도 있다 -- 경로·실행 신원 입력 중 Enter 한 번에 요청이 나가면 안 된다.
  const captured = captureSubmit();
  renderPage();
  await meLoaded();
  // ① 실행 신원 칸의 Enter = 다음 단계(① 은 막히지 않는다)
  await userEvent.type(screen.getByLabelText("실행 신원(선택)"), "{Enter}");
  await waitFor(() => expect(stepHeading()).toHaveTextContent("소스와 목적지"));
  expect(stepHeading()).toHaveFocus();
  // 막힌 단계의 Enter: 단계 그대로 · 포커스도 그대로(스토리지를 아직 안 골라 aria-invalid·nudge 칸이 없다)
  const srcPath = screen.getByLabelText("소스 경로");
  await userEvent.type(srcPath, "a/b{Enter}");
  expect(stepHeading()).toHaveTextContent("소스와 목적지");
  expect(srcPath).toHaveFocus();
  const sourceSelect = screen.getByLabelText("소스 스토리지");
  await within(sourceSelect).findByRole("option", { name: "cephfs" });
  await userEvent.selectOptions(sourceSelect, "cephfs");
  await userEvent.selectOptions(screen.getByLabelText("목적지 스토리지"), "cephfs-secondary");
  await userEvent.type(screen.getByLabelText("목적지 경로"), "c/d{Enter}");
  // 유효해졌으니 Enter = 다음 단계(제목으로 포커스)
  await waitFor(() => expect(stepHeading()).toHaveTextContent(OPTIONS));
  expect(stepHeading()).toHaveFocus();
  // 체크박스의 Enter 는 막기만(브라우저는 체크박스 Enter 로도 form 을 제출한다)
  const del = screen.getByLabelText("delete");
  del.focus();
  const ev = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
  del.dispatchEvent(ev);
  expect(ev.defaultPrevented).toBe(true);
  expect(stepHeading()).toHaveTextContent(OPTIONS);
  expect(del).not.toBeChecked();
  // 숫자 칸 Enter → 검토. 검토 단계에서도 Enter 는 제출하지 않는다(마지막 단계는 아무것도 안 한다)
  await userEvent.click(screen.getByText("고급 옵션"));
  await userEvent.type(screen.getByLabelText("batch_files"), "{Enter}");
  await waitFor(() => expect(stepHeading()).toHaveTextContent(REVIEW));
  await new Promise((r) => setTimeout(r, 150));
  expect(captured.body).toBeNull();
  expect(screen.queryByRole("heading", { name: "요청 상세" })).not.toBeInTheDocument();
});

test("조합 중 Enter(keyCode 229 — 한글 조합 확정)는 무시한다", async () => {
  renderPage();
  await fillSyncTarget();
  const dst = screen.getByLabelText("목적지 경로");
  const ev = new KeyboardEvent("keydown", { key: "Enter", keyCode: 229, bubbles: true, cancelable: true });
  dst.dispatchEvent(ev);
  expect(ev.defaultPrevented).toBe(false);
  expect(stepHeading()).toHaveTextContent("소스와 목적지");
});

test("type 불변식: 어느 단계에도 type 없는 버튼이 없다(form 안 type 없는 버튼 = submit 버튼)", async () => {
  const captured = captureSubmit();
  const { container } = renderPage();
  await meLoaded();
  expect(buttonsWithoutType(container)).toHaveLength(0);                       // ①
  await fillSyncTarget();
  expect(buttonsWithoutType(container)).toHaveLength(0);                       // ② (sync)
  await next(OPTIONS);
  await userEvent.click(screen.getByText("고급 옵션"));
  expect(buttonsWithoutType(container)).toHaveLength(0);                       // ③ (고급 옵션 펼침)
  await next(REVIEW);
  expect(buttonsWithoutType(container)).toHaveLength(0);                       // ④
  // 스테퍼로 ② 에 돌아가도(검토 「수정」과 같은 go) 요청은 나가지 않는다
  await goStep("소스와 목적지");
  expect(stepHeading()).toHaveTextContent("소스와 목적지");
  await goStep("작업 종류");
  await chooseOp("rm");
  await next("삭제 대상");
  expect(buttonsWithoutType(container)).toHaveLength(0);                       // ② (rm)
  await new Promise((r) => setTimeout(r, 100));
  expect(captured.body).toBeNull();
});

test("암묵 제출 방어: 대상이 유효한 ②에서 Enter·강제 submit 은 요청을 내지 않고, ③ 「다음」은 검토를 보인다", async () => {
  const captured = captureSubmit();
  const { container } = renderPage();
  await fillRmTarget();
  fireEvent.submit(container.querySelector("form")!);                         // 단계 가드(current !== "review")
  await new Promise((r) => setTimeout(r, 100));
  expect(captured.body).toBeNull();
  await userEvent.type(screen.getByLabelText("대상 경로"), "{Enter}");
  await waitFor(() => expect(stepHeading()).toHaveTextContent(OPTIONS));
  fireEvent.submit(container.querySelector("form")!);
  await userEvent.click(nextButton());
  expect(stepHeading()).toHaveTextContent(REVIEW);
  await new Promise((r) => setTimeout(r, 100));
  expect(captured.body).toBeNull();
  expect(posts).toBe(0);
});

test("더블클릭 방어: ③에서 「다음」을 두 번 눌러도 제출되지 않고(두 번째 클릭은 같은 노드의 「제출」), 새로 누르면 한 번 제출된다", async () => {
  const captured = captureSubmit();
  renderPage();
  await fillSyncTarget();
  await next(OPTIONS);
  const btn = nextButton();
  await userEvent.dblClick(btn);
  expect(stepHeading()).toHaveTextContent(REVIEW);
  expect(btn).toBe(submitButton());                // 두 번째 클릭이 실제로 제출 노드에 떨어졌다(시험이 헛돌지 않는다)
  await new Promise((r) => setTimeout(r, 100));
  expect(posts).toBe(0);
  await userEvent.click(submitButton());
  expect(await screen.findByRole("heading", { name: "요청 상세" })).toBeInTheDocument();
  expect(posts).toBe(1);
  expect(captured.body.operation).toBe("sync");
});

test("비동기 막힘 뒤 강제 submit: 검토에서 스토리지 목록 재조회가 실패하면 검토에 머물고 제출이 잠기며 blocked 가드가 막는다", async () => {
  // react-query 는 창 포커스 때 다시 조회하고 데이터가 있어도 재조회 실패면 isError -- 그때 검토에서 ②로 끌어내리지 않는다.
  const captured = captureSubmit();
  const { container, qc } = renderPage();
  await fillSyncTarget();
  await toReview(REVIEW);
  expect(submitButton()).toBeEnabled();
  server.use(http.get("/api/user/storages", () => HttpResponse.json({ detail: "storage_list_failed" }, { status: 500 })));
  await act(async () => { await qc.invalidateQueries({ queryKey: ["user-storages"] }); });
  await waitFor(() => expect(submitButton()).toBeDisabled());
  expect(stepHeading()).toHaveTextContent(REVIEW);
  // 바의 첫 이유 + 검토 목록(SubmitHints) 둘 다 같은 문장 -- 목록으로 좁혀 본다
  expect(reasonLine()).toHaveTextContent("스토리지 목록 조회 실패 — 새로고침 후 다시 시도하세요");
  expect(within(document.getElementById("submit-job-hints")!).getByText("스토리지 목록 조회 실패 — 새로고침 후 다시 시도하세요"))
    .toBeInTheDocument();
  expect(submitButton()).toHaveAccessibleDescription(/스토리지 목록 조회 실패/);
  expect(screen.getByRole("button", { name: /^2단계에서 고치기/ })).toBeInTheDocument();
  // 단계 가드는 통과(검토)하고 blocked 가드가 막는다 -- 옛 「강제 submit 도 차단」의 뮤테이션 표적 역할
  fireEvent.submit(container.querySelector("form")!);
  await new Promise((r) => setTimeout(r, 150));
  expect(captured.body).toBeNull();
  // 「이전」·「다음」은 현재 단계 게이트만 본다(③ 은 통과) -- ② 에는 빨간 점(고칠 것이 있음)
  await userEvent.click(prevButton());
  expect(stepHeading()).toHaveTextContent(OPTIONS);
  expect(screen.getByRole("button", { name: /^소스와 목적지.*\(고칠 것이 있음\)$/ })).toBeInTheDocument();
  await userEvent.click(nextButton());
  expect(stepHeading()).toHaveTextContent(REVIEW);
  await userEvent.click(screen.getByRole("button", { name: /^2단계에서 고치기/ }));
  expect(stepHeading()).toHaveTextContent("소스와 목적지");
});

test("「옵션 기본값으로 검토」: ②에서 바로 검토로 — 바디는 ③을 거친 것과 같고, ③을 거친 뒤엔 「검토로 건너뛰기」", async () => {
  const captured = captureSubmit();
  renderPage();
  await fillSyncTarget();
  const skip = screen.getByRole("button", { name: "옵션 기본값으로 검토" });
  // 좁은 폭(<sm)에서만 숨긴다(dms-k8s b1eddc3c) -- 640~1023px(태블릿·좁은 창)에서도 ③ 을 건너뛸 수 있게
  expect(skip).toHaveClass("max-sm:hidden");
  expect(skip.className).not.toMatch(/max-(md|lg|xl):hidden/);
  await userEvent.click(skip);
  expect(stepHeading()).toHaveTextContent(REVIEW);
  expect(stepHeading()).toHaveFocus();
  // ③을 들렀다 ② 로 돌아오면 「검토로 돌아가기」가 바에 대신 선다(검토를 이미 봤다)
  await goStep(OPTIONS);
  await goStep("소스와 목적지");
  expect(screen.queryByRole("button", { name: "옵션 기본값으로 검토" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "검토로 돌아가기" }));
  expect(stepHeading()).toHaveTextContent(REVIEW);
  await userEvent.click(submitButton());
  expect(await screen.findByRole("heading", { name: "요청 상세" })).toBeInTheDocument();
  expect(captured.body).toEqual({
    operation: "sync", source_storage: "cephfs", source: "a/b", destination_storage: "cephfs-secondary", destination: "c/d",
    options: SYNC_DEFAULT_OPTS, run_as_root: true,
  });
});

test("옵션이 막혀 검토로 갈 수 없으면 ②의 지름길은 잠긴다(aria-disabled — 눌러도 그대로, 이유는 title)", async () => {
  renderPage();
  await fillRmTarget();
  await next(OPTIONS);
  await userEvent.click(screen.getByLabelText("재귀 삭제(필수)"));
  await goStep("삭제 대상");
  const skip = screen.getByRole("button", { name: "검토로 건너뛰기" });     // ③을 거친 뒤의 이름
  expect(skip).toHaveAttribute("aria-disabled", "true");
  expect(skip).toHaveAttribute("title", "빨간 안내가 붙은 옵션 값을 고치세요");
  await userEvent.click(skip);
  expect(stepHeading()).toHaveTextContent("삭제 대상");
});

test("제출 바디 동일: ③에서 값을 바꿨다 되돌리고 ①↔④ 를 오가도 바디는 기본 바디와 같다", async () => {
  const captured = captureSubmit();
  renderPage();
  await fillSyncTarget();
  await next(OPTIONS);
  await userEvent.click(screen.getByLabelText("delete"));
  await userEvent.click(screen.getByLabelText("delete"));
  await next(REVIEW);
  await goStep("작업 종류");
  await toReview(REVIEW);
  await userEvent.click(submitButton());
  expect(await screen.findByRole("heading", { name: "요청 상세" })).toBeInTheDocument();
  expect(captured.body).toEqual({
    operation: "sync", source_storage: "cephfs", source: "a/b", destination_storage: "cephfs-secondary", destination: "c/d",
    options: SYNC_DEFAULT_OPTS, run_as_root: true,
  });
});

test("언마운트 상태 보존: ① 실행 신원·②의 경로·③의 옵션·고급 옵션 펼침이 단계를 오간 뒤에도 그대로다", async () => {
  renderPage();
  await meLoaded();
  await userEvent.type(screen.getByLabelText("실행 신원(선택)"), "alice");
  await fillSyncTarget();
  await next(OPTIONS);
  await userEvent.click(screen.getByLabelText("contents"));
  await userEvent.click(screen.getByText("고급 옵션"));
  await goStep("소스와 목적지");
  expect(screen.getByLabelText("소스 경로")).toHaveValue("a/b");
  expect(screen.getByLabelText("목적지 스토리지")).toHaveValue("cephfs-secondary");
  await goStep("작업 종류");
  expect(screen.getByLabelText("실행 신원(선택)")).toHaveValue("alice");
  expect(screen.getByLabelText("root 권한으로 실행")).not.toBeChecked();     // 다른 실행 신원 → 기본 꺼짐이 그대로
  await goStep(OPTIONS);
  expect(screen.getByLabelText("contents")).toBeChecked();
  expect(screen.getByText("고급 옵션").closest("details")!.open).toBe(true);
});

// ---- URL(?step=) -------------------------------------------------------------------------------------------------

test("URL: 「다음」마다 ?step= 를 push 하고 뒤로·앞으로 가기가 단계를 오간다, 새로고침한 ?step=review 는 빈 폼이라 ②로 맞춘다", async () => {
  const view = renderPage();
  await meLoaded();
  await next("소스와 목적지");
  expect(search().get("step")).toBe("target");
  fireEvent.click(screen.getByTestId("back"));
  await waitFor(() => expect(stepHeading()).toHaveTextContent("작업 종류"));
  fireEvent.click(screen.getByTestId("forward"));
  await waitFor(() => expect(stepHeading()).toHaveTextContent("소스와 목적지"));
  view.unmount();

  // 값이 사라진 다시 마운트 -- 「값 없이 검토 화면」을 보이지 않는다(replace)
  renderPage(["/jobs/new?step=review"]);
  await screen.findByLabelText("소스 경로");
  expect(stepHeading()).toHaveTextContent("소스와 목적지");
  await waitFor(() => expect(search().get("step")).toBe("target"));
});

test("사용자(연산 sync 하나뿐)는 ①을 완료로 두고 ②에서 시작한다 — ①은 다시 열 수 있고 URL 은 replace", async () => {
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meUser)));
  renderPage(["/away", "/jobs/new"]);
  await screen.findByText(USER_LEAD);
  await waitFor(() => expect(stepHeading()).toHaveTextContent("소스와 목적지"));
  expect(screen.getByRole("button", { name: /^작업 종류.*\(완료\)$/ })).toBeInTheDocument();
  expect(stepHeading()).not.toHaveFocus();                 // jump 는 포커스를 옮기지 않는다
  await waitFor(() => expect(search().get("step")).toBe("target"));
  // 사용자 연산 allowlist(2026-08-20, 사용자 결정): 사용자는 sync 만(표시 게이트 · 서버 403 이 진짜 차단)
  await goStep("작업 종류");
  expect(opNames()).toEqual(["sync"]);
  // 실행 신원·root 실행은 관리자 전용
  expect(screen.queryByLabelText("실행 신원(선택)")).toBeNull();
  expect(screen.queryByLabelText("root 권한으로 실행")).toBeNull();
  await next("소스와 목적지");
  // replace 였으니 ①로 가는 히스토리 항목이 없다 -- 뒤로 두 번(②←① push 하나 + 시작)이면 화면을 떠난다
  fireEvent.click(screen.getByTestId("back"));
  await waitFor(() => expect(stepHeading()).toHaveTextContent("작업 종류"));
  fireEvent.click(screen.getByTestId("back"));
  await waitFor(() => expect(stepHeading()).toHaveTextContent("소스와 목적지"));
  fireEvent.click(screen.getByTestId("back"));
  expect(await screen.findByRole("heading", { name: "다른 화면" })).toBeInTheDocument();
});

// ---- 경로 즉답 ---------------------------------------------------------------

test("입력한 상대경로를 관리 디렉토리에 붙인 「지정 경로」를 보여 준다(모르면 생략)", async () => {
  // 2026-10-27 d192(괴리 [C2]): 글자 그대로 붙인 경로라 링크를 풀지 않는다 -- 「실제 경로」라 부르지 않는다.
  server.use(http.get("/api/user/storages", () => HttpResponse.json([
    { storage_name: "cephfs", backend_type: "cephfs", status: "Ready", managed_root: "/cephfs/managed" },
    { storage_name: "cephfs-secondary", backend_type: "cephfs", status: "Ready" }])));   // 뿌리 모름
  renderPage();
  await fillSyncTarget();
  expect(screen.getByText("지정 경로: /cephfs/managed/a/b")).toBeInTheDocument();
  expect(screen.queryByText(/실제 경로/)).toBeNull();
  // 목적지 스토리지는 managed_root 가 없다 -- 거짓 경로를 지어내지 않는다.
  expect(screen.queryByText(/지정 경로: .*c\/d/)).toBeNull();
});

test("서버가 거부할 경로(/ 시작·..·관리 디렉토리 자신)는 지정 경로 대신 이유를 보이고 「다음」을 잠근다", async () => {
  // domain.validate_relative_path(422 unsafe_path)의 즉답 미러. 예전엔 다듬은 값으로 절대경로를 지어
  // 보여 "/team/data" 에도 그럴듯한 절대경로가 떴다(리뷰 2026-10-06).
  let received: any = null;
  server.use(
    http.get("/api/user/storages", () => HttpResponse.json([
      { storage_name: "cephfs", backend_type: "cephfs", status: "Ready", managed_root: "/cephfs/managed" },
      { storage_name: "cephfs-secondary", backend_type: "cephfs", status: "Ready" }])),
    http.post("/api/user/requests", async ({ request }) => {
      received = await request.json();
      return HttpResponse.json({ request_id: "rP", state: "Pending" }, { status: 202 });
    }));
  const { container } = renderPage();
  await fillSyncTarget();
  expectNextOpen();
  await userEvent.clear(screen.getByLabelText("소스 경로"));
  await userEvent.type(screen.getByLabelText("소스 경로"), "/a/b");
  expect(screen.getByText(/"\/" 로 시작할 수 없습니다/)).toBeInTheDocument();
  expect(screen.queryByText(/^지정 경로: /)).toBeNull();
  expect(screen.getByLabelText("소스 경로")).toHaveAttribute("aria-invalid", "true");
  await expectNextBlocked("경로를 관리 디렉토리 아래 상대경로로 고치세요");
  expect(screen.getByLabelText("소스 경로")).toHaveFocus();                 // 막힌 「다음」은 빨간 칸으로 포커스
  fireEvent.submit(container.querySelector("form")!);
  await new Promise((r) => setTimeout(r, 150));
  expect(received).toBeNull();
  await userEvent.clear(screen.getByLabelText("소스 경로"));
  await userEvent.type(screen.getByLabelText("소스 경로"), "a/../b");
  expect(screen.getByText(/"\.\." 은 쓸 수 없습니다/)).toBeInTheDocument();
  expect(nextButton()).toHaveAttribute("aria-disabled", "true");
  await userEvent.clear(screen.getByLabelText("소스 경로"));
  await userEvent.type(screen.getByLabelText("소스 경로"), "a/b");
  expect(screen.getByText("지정 경로: /cephfs/managed/a/b")).toBeInTheDocument();
  expectNextOpen();
  expect(reasonLine()).toHaveTextContent(`다음: ${OPTIONS}`);
});

test("경로 조건에 심볼릭 링크 규칙이 있다 — sync 는 검토의 목적지 조건 카드, rm 은 ② 대상 경로 아래(d191 봉쇄 검사)", async () => {
  // 2026-10-27 d192(괴리 [14]): 링크로 된 목적지가 「디렉토리여야 합니다」를 만족한다고 보고 낸 요청이 거부됐다.
  const view = renderPage();
  await fillSyncTarget();
  expect(screen.queryByRole("note", { name: "삭제 경로 조건" })).toBeNull();
  await toReview(REVIEW);
  expect(ownershipCard()).toHaveTextContent(
    "소스·목적지 경로가 관리 디렉토리 아래 어느 단계든(마지막 이름 포함) 심볼릭 링크를 거치면 거부됩니다 — 링크가 가리키는 "
    + "곳이 아니라 링크를 거치지 않는 경로로 요청하세요.");
  view.unmount();
  renderPage();
  await chooseOperation("rm");
  // rm 은 링크를 따라가 지우지 않는다(괴리 [27] -- 「링크가 가리키는 곳으로 다시」를 권하지 않는다). d194(2026-10-28 사용자
  // 결정)부터 중간 단계 링크만 거부하고, 대상 자신이 링크면 링크만 지운다(drm lstat) -- 옛 「대상 자신 포함 거부」는 거짓이다.
  const rule = screen.getByRole("note", { name: "삭제 경로 조건" });
  expect(rule).toHaveTextContent(
    "삭제할 경로의 중간 단계(관리 디렉토리 아래)가 심볼릭 링크면 거부됩니다 — 링크를 따라가 지우지 않습니다. 경로 자신(마지막 "
    + "이름)이 링크면 링크만 지우고, 링크가 가리키는 곳은 지우지 않습니다.");
  expect(rule).not.toHaveTextContent(/대상 자신 포함|링크 자체를 지우지도/);
});

test("rm 경로 끝의 「/」: 서버가 지우는 모양(normpath)으로 지정 경로를 짓고, 그 이름이 링크면 링크만 지워진다고 말한다(d194)", async () => {
  // 셸에선 「link/」 가 링크 너머를 가리키지만 서버는 끝 「/」 를 지워 저장한다 -- 대상은 「team/link」 자신이다.
  server.use(http.get("/api/user/storages", () => HttpResponse.json([
    { storage_name: "cephfs", backend_type: "cephfs", status: "Ready", managed_root: "/cephfs/managed" },
    { storage_name: "cephfs-secondary", backend_type: "cephfs", status: "Ready" }])));
  const captured = captureSubmit();
  renderPage();
  const storageSelect = await chooseOperation("rm");
  await userEvent.selectOptions(storageSelect, "cephfs");
  await userEvent.type(screen.getByLabelText("대상 경로"), "team/link");
  expect(screen.getByText("지정 경로: /cephfs/managed/team/link")).toBeInTheDocument();
  expect(screen.queryByRole("note", { name: "저장되는 경로" })).toBeNull();      // 입력 = 저장 모양이면 줄이 없다
  await userEvent.type(screen.getByLabelText("대상 경로"), "/");
  // 지정 경로는 끝 「/」 없이(서버가 지울 바로 그 경로), 끝 「/」 의 뜻을 입력 자리에서
  expect(screen.getByText("지정 경로: /cephfs/managed/team/link")).toBeInTheDocument();
  expect(screen.queryByText("지정 경로: /cephfs/managed/team/link/")).toBeNull();
  expect(screen.getByRole("note", { name: "저장되는 경로" }))
    .toHaveTextContent("끝의 / 는 무시됩니다 — 이 이름이 링크면 링크만 지워집니다(저장되는 경로: team/link)");
  await submitFromHere();
  expect(captured.body.target).toBe("team/link/");                             // 보내는 값은 입력 그대로(정리는 서버 몫)
});

test("sync·scan 경로도 서버가 정리해 저장하는 모양을 보인다 -- 링크 문장은 rm 의 끝 「/」 에만", async () => {
  server.use(http.get("/api/user/storages", () => HttpResponse.json([
    { storage_name: "cephfs", backend_type: "cephfs", status: "Ready", managed_root: "/cephfs/managed" },
    { storage_name: "cephfs-secondary", backend_type: "cephfs", status: "Ready" }])));
  renderPage();
  await fillSyncTarget();
  await userEvent.clear(screen.getByLabelText("소스 경로"));
  await userEvent.type(screen.getByLabelText("소스 경로"), "a//./b/");
  expect(screen.getByText("지정 경로: /cephfs/managed/a/b")).toBeInTheDocument();
  expect(screen.getByRole("note", { name: "저장되는 경로" }))
    .toHaveTextContent("서버는 이 경로를 정리해 저장합니다(저장되는 경로: a/b)");
  expect(screen.queryByText(/링크만 지워집니다/)).toBeNull();
});

test("경로의 제어 문자(탭·줄바꿈 -- 붙여 넣기)는 서버처럼 거부하고 「다음」을 잠근다(d194 unsafe_path 미러)", async () => {
  renderPage();
  const storageSelect = await chooseOperation("rm");
  await userEvent.selectOptions(storageSelect, "cephfs");
  // 입력칸에 탭을 칠 수는 없지만 붙여 넣으면 들어온다 -- 값 변경으로 넣는다
  fireEvent.change(screen.getByLabelText("대상 경로"), { target: { value: "team/a\tb" } });
  expect(screen.getByText("제어 문자(줄바꿈·탭 등)는 쓸 수 없습니다 — 경로에 보이지 않는 문자가 섞였는지 확인하세요"))
    .toBeInTheDocument();
  expect(screen.queryByText(/^지정 경로: /)).toBeNull();
  expect(nextButton()).toHaveAttribute("aria-disabled", "true");
  fireEvent.change(screen.getByLabelText("대상 경로"), { target: { value: "team/ab" } });
  expect(screen.queryByText(/제어 문자/)).toBeNull();
  expectNextOpen();
});

test("rm 대상이 관리 디렉토리 자신(.)이면 「다음」이 잠긴다", async () => {
  renderPage();
  const storageSelect = await chooseOperation("rm");
  await userEvent.selectOptions(storageSelect, "cephfs");
  await userEvent.type(screen.getByLabelText("대상 경로"), "./");
  expect(screen.getByText(/관리 디렉토리 자신\(\.\)은 지정할 수 없습니다/)).toBeInTheDocument();
  await expectNextBlocked("경로를 관리 디렉토리 아래 상대경로로 고치세요");
});

test("앞뒤 공백은 다듬지 않고 그대로 보낸다 — 화면도 그 사실을 말한다", async () => {
  // 서버는 경로를 다듬지 않는다(공백도 이름) -- 화면이 다듬은 값으로 경로를 지어 보이면 거짓이 된다.
  server.use(http.get("/api/user/storages", () => HttpResponse.json([
    { storage_name: "cephfs", backend_type: "cephfs", status: "Ready", managed_root: "/cephfs/managed" },
    { storage_name: "cephfs-secondary", backend_type: "cephfs", status: "Ready" }])));
  const captured = captureSubmit();
  renderPage();
  await fillSyncTarget();
  await userEvent.type(screen.getByLabelText("소스 경로"), " ");
  expect(screen.getByText("앞뒤 공백도 경로 이름에 그대로 들어갑니다.")).toBeInTheDocument();
  expect(screen.getByText((_, el) => el?.tagName === "P"
    && el.textContent === "지정 경로: /cephfs/managed/a/b ")).toBeInTheDocument();
  await submitFromHere();
  expect(captured.body.source).toBe("a/b ");
});

test("② 바 이유: 빈 폼에선 남은 입력을 말하고 「다음」이 잠기며, 다 채우면 풀리고 검토에 값·옵션 토큰이 보인다", async () => {
  renderPage();
  await reachSyncTarget();
  await expectNextBlocked("소스·목적지 스토리지와 경로를 모두 입력하세요");
  const step = (name: string) => within(screen.getByRole("navigation", { name: "진행 단계" }))
    .getByRole("button", { name: new RegExp(`^${name}`) });
  expect(step("소스와 목적지")).toHaveAccessibleName("소스와 목적지 미선택 (현재 단계)");
  await fillSyncTarget();
  expect(reasonLine()).toHaveTextContent(`다음: ${OPTIONS}`);
  await toReview(REVIEW);
  const card = stepCard();
  expect(within(card).getByText("cephfs:a/b")).toBeInTheDocument();
  expect(within(card).getByText("cephfs-secondary:c/d")).toBeInTheDocument();
  // 옵션은 JSON 한 줄이 아니라 값 토큰(제출 바디와 같은 함수에서)
  for (const t of ["open_noatime", "batch_files=1000000", "bufsize=4194304"])
    expect(within(card).getByText(t)).toBeInTheDocument();
  expect(submitButton()).toBeEnabled();
  expect(document.getElementById("submit-job-hints")).toBeNull();          // 막힌 이유가 없으면 목록도 없다
});

// ---- 대상 sanity -------------------------------------------------------------

test("대상 sanity: sync 경로가 비면 「다음」이 잠기고 문구가 뜬다(운영자/사용자 공통)", async () => {
  // 사용자 결정(2026-08-22): 스토리지·경로 미입력이면 제출할 수 없다.
  renderPage();
  await reachSyncTarget();
  // 아무것도 안 채운 상태: 잠김 + 안내
  await expectNextBlocked("소스·목적지 스토리지와 경로를 모두 입력하세요");
  // 스토리지만 고르고 경로는 비움 → 여전히 잠김
  const srcSel = screen.getByLabelText("소스 스토리지");
  await within(srcSel).findByRole("option", { name: "cephfs" });   // 목록 로드 대기(스코프)
  await userEvent.selectOptions(srcSel, "cephfs");
  await userEvent.selectOptions(screen.getByLabelText("목적지 스토리지"), "cephfs-secondary");
  expect(nextButton()).toHaveAttribute("aria-disabled", "true");
  // 스토리지를 고르고 경로가 비면 그 칸이 「아직 비어 있는 필수 칸」 -- 빨강 없이 막힌 「다음」이 첫 칸으로 포커스
  expect(screen.getByLabelText("소스 경로")).toHaveAttribute("data-wizard-nudge", "true");
  expect(screen.getByLabelText("소스 경로")).not.toHaveAttribute("aria-invalid");
  await userEvent.click(nextButton());
  expect(screen.getByLabelText("소스 경로")).toHaveFocus();
  // 경로까지 채우면 풀린다(관리자 기본 옵션은 유효하다)
  await userEvent.type(screen.getByLabelText("소스 경로"), "a");
  await userEvent.type(screen.getByLabelText("목적지 경로"), "b");
  expect(screen.getByLabelText("소스 경로")).not.toHaveAttribute("data-wizard-nudge");
  expectNextOpen();
});

test("대상 sanity: rm 은 대상 경로가 비면 「다음」이 잠기고, 막힌 「다음」은 빈 대상 경로로 포커스한다", async () => {
  renderPage();
  const storageSelect = await chooseOperation("rm");
  const target = screen.getByLabelText("대상 경로");
  expect(target).not.toHaveAttribute("data-wizard-nudge");                 // 스토리지를 아직 안 골랐으면 막힘은 스토리지
  await userEvent.selectOptions(storageSelect, "cephfs");
  // dms-k8s b1eddc3c 의 「rm 빈 PV 경로」 자리: 빈 칸은 오류가 아니라 안내(빨강 없음)지만 막힌 「다음」은 이 칸으로 포커스를 보낸다
  expect(target).toHaveAttribute("data-wizard-nudge", "true");
  expect(target).not.toHaveAttribute("aria-invalid");
  await expectNextBlocked("스토리지와 대상 경로를 입력하세요");
  expect(target).toHaveFocus();
  await userEvent.type(target, "x");
  expectNextOpen();
});

test("스토리지 드롭다운이 API 목록으로 채워진다", async () => {
  renderPage();
  await reachSyncTarget();
  const sourceSelect = screen.getByLabelText("소스 스토리지");
  // 이름만(상태 접미 없음). 정확 매칭으로 두 옵션을 구분.
  expect(await within(sourceSelect).findByRole("option", { name: "cephfs" })).toBeInTheDocument();
  expect(within(sourceSelect).getByRole("option", { name: "cephfs-secondary" })).toBeInTheDocument();
  // 상태 접미(Ready/Degraded)는 더 이상 노출되지 않는다.
  expect(within(sourceSelect).queryByText(/\(Ready\)|\(Degraded\)/)).not.toBeInTheDocument();
});

test("sync 는 목적지 조건(없는 경우·있는 경우)과 소유권을 보인다 — ② 에는 요점 한 줄, ④ 검토에 전문(사용자)", async () => {
  // 2026-09-30 사용자 요청: "목적지의 상위 디렉토리에 쓰기 권한이 있어야 하는 조건을 분명히".
  // 2026-10-01 사용자 요청: "목적지가 없는 경우" + "기본적으로 목적지는 요청자 본인 uid:gid 로 셋업".
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json(meUser)),
    http.get("/api/user/storages", () => HttpResponse.json([
      { storage_name: "cephfs", backend_type: "cephfs", status: "Ready", managed_root: "/cephfs/managed" },
      { storage_name: "cephfs-secondary", backend_type: "cephfs", status: "Ready",
        managed_root: "/cephfs2/managed" }])));
  renderPage();
  await fillSyncTarget();                     // 목적지 cephfs-secondary : c/d
  // ② 목적지 한 줄: 요약 행 원문 둘 + 「전문은 ④ 에서」
  const condition = "상위 디렉토리 /cephfs2/managed/c 가 있어야 하고 요청자 본인의 쓰기 권한 필요. "
    + "목적지가 없으면 새로 만들고, 이미 있으면 요청자 본인 소유·쓰기 가능해야 함";
  expect(screen.getByText(condition)).toBeInTheDocument();
  expect(screen.getByText("요청자 본인(alice)의 uid:gid(주 그룹)")).toBeInTheDocument();
  expect(screen.getByText("전문은 ④ 검토·제출에서 봅니다.")).toBeInTheDocument();
  expect(screen.queryByLabelText("목적지 조건과 소유권")).toBeNull();
  await toReview(REVIEW);
  const card = ownershipCard();
  expect(card).toHaveAttribute("role", "note");
  expect(card).toHaveTextContent("목적지가 없는 경우: sync 가 목적지 디렉토리를 새로 만듭니다");
  expect(card).toHaveTextContent("상위 디렉토리는 이미 있고 그 디렉토리에 쓰기 권한");
  expect(card).toHaveTextContent("중간 디렉토리는 만들지 않습니다");
  expect(card).toHaveTextContent("목적지가 이미 있는 경우: 디렉토리여야 합니다(파일이면 거부). 쓰기·진입할 수 있어야 하며");
  expect(card).toHaveTextContent("목적지 조건과 소유권 — 요청자 본인 계정(uid/gid) 기준");
  expect(card).toHaveTextContent("요청자 본인 소유여야 합니다");
  // 보조 그룹 인정(2026-10-07 D15): 조건부 문구 -- 계획 시점 확정·gidNumber 그룹만·중첩 제외·스토리지에 따라 다름
  expect(card).toHaveTextContent("권한은 본인 계정의 uid·LDAP 주 그룹·LDAP 보조 그룹(적용된 경우 — 운영자가 기능을 껐거나 "
    + "그룹이 256개를 넘으면 주 그룹만) 기준으로 판정됩니다");
  // G8(2026-10-08 리뷰): chown 칸은 관리자 전용 -- 사용자에겐 할 수 없는 "chown 에 지정하세요" 대신 관리자에게 요청
  expect(card).not.toHaveTextContent("chown 에 uid:<그룹 gid> 를 지정하세요");
  expect(card).toHaveTextContent("프로젝트(보조) 그룹 소유가 필요하면 관리자에게 chown uid:<그룹 gid> 지정을 요청하세요");
  expect(screen.queryByLabelText("chown")).not.toBeInTheDocument();
  expect(card).toHaveTextContent("보조 그룹은 신청이 계획될 때 한 번 확정되고(gidNumber 가 있는 그룹만, 중첩 그룹 제외)");
  expect(card).toHaveTextContent("그 뒤 그룹에서 빠지면 실행 전에 중단되며 새로 들어간 그룹은 다시 신청해야 반영됩니다");
  expect(card).toHaveTextContent("실제 인정 여부는 스토리지 설정에 따라 다를 수 있습니다.");
  expect(card).not.toHaveTextContent("보조 그룹으로 받은 권한은 인정되지 않습니다");
  expect(card).toHaveTextContent("요청자 본인 소유여야 합니다(sync 가 최상위의 권한·시각을 소스에 맞추기 때문) — 그룹 쓰기 권한만으로는 부족합니다.");
  expect(card).toHaveTextContent("권한 비트·수정 시각은 소스 그대로라 소스의 그룹 권한이 이 주 그룹에 적용");
  // 검증 2차(2026-10-01): 이미 있던 남의 소유 항목은 못 바꾼다 -- dsync 실패 / nsync 건너뜀(도구별로 다르다)
  expect(card).toHaveTextContent("그 안에 다른 사용자 소유 항목이 있으면 작업이 실패하거나 일부 항목의 소유·권한이 바뀌지 않을 수 있습니다");
  expect(card).not.toHaveTextContent("실행 신원");                             // 사용자에겐 없는 개념
  expect(card).toHaveTextContent("상위 디렉토리 쓰기 권한도 마찬가지로 필요");
  expect(within(card).getByText("/cephfs2/managed/c")).toBeInTheDocument();   // c/d 의 상위
  // 소유권: 사용자는 언제나 요청자 본인 uid:gid(_auto_chown) -- 소스 소유자와 무관
  expect(card).toHaveTextContent(
    "소유권: 기본적으로 목적지(새로 만드는 경우 포함)와 복사된 파일·디렉토리는 요청자 본인(alice)의 uid:gid");
  expect(card).toHaveTextContent("소스 소유자와 관계없습니다");
  expect(card).not.toHaveTextContent("root");                                  // 사용자에겐 root 안내 없음
  // 검토 「소스 → 목적지」 카드가 요점을 함께 보인다
  expect(screen.getByText(condition)).toBeInTheDocument();
  expect(screen.getByText("요청자 본인(alice)의 uid:gid(주 그룹)")).toBeInTheDocument();
});

// 보조 그룹 주의문(2026-10-07 D15): 고른 소스·목적지의 등록 종류별 한 줄. 일반 주의문은 권한 문장이 이미 말한다.
const NFS_CAVEAT = "NFS 스토리지(등록 종류 기준): 보조 그룹은 최대 16개까지만 전달되거나, 서버가 그룹을 자체 조회하면 인정되지 않을 수 있습니다.";
const LUSTRE_CAVEAT = "Lustre(등록 종류 기준): 서버(MDS) 설정에 따라 서버가 그룹을 다시 판정하므로 보조 그룹이 인정되지 않을 수 있습니다.";
const GENERIC_CAVEAT = "실제 인정 여부는 스토리지 설정에 따라 다를 수 있습니다(등록된 스토리지 종류 기준 안내).";

async function pickSync(source: string, dest: string) {
  const sourceSelect = await screen.findByLabelText("소스 스토리지");
  await within(sourceSelect).findByRole("option", { name: source });
  await userEvent.selectOptions(sourceSelect, source);
  await userEvent.selectOptions(screen.getByLabelText("목적지 스토리지"), dest);
}

test("sync 권한 안내에 고른 스토리지 종류별 보조 그룹 주의문이 붙는다(netapp·lustre·cephfs)", async () => {
  server.use(http.get("/api/user/storages", () => HttpResponse.json([
    { storage_name: "nas", backend_type: "netapp", status: "Ready" },
    { storage_name: "exa", backend_type: "lustre", status: "Ready" },
    { storage_name: "ceph", backend_type: "cephfs", status: "Ready" },
    { storage_name: "ceph2", backend_type: "cephfs", status: "Ready" }])));
  renderPage();
  await reachSyncTarget();
  await pickSync("ceph", "ceph2");
  await userEvent.type(screen.getByLabelText("소스 경로"), "a");
  await userEvent.type(screen.getByLabelText("목적지 경로"), "b");
  await toReview(REVIEW);
  // cephfs 는 일반 주의문뿐이고 권한 문장이 이미 그 말을 한다 -- 같은 말을 두 번 하지 않는다
  expect(ownershipCard()).toHaveTextContent("실제 인정 여부는 스토리지 설정에 따라 다를 수 있습니다.");
  expect(within(ownershipCard()).queryByText(NFS_CAVEAT)).toBeNull();
  expect(within(ownershipCard()).queryByText(LUSTRE_CAVEAT)).toBeNull();
  expect(ownershipCard()).not.toHaveTextContent(GENERIC_CAVEAT);

  await goStep("소스와 목적지");
  await pickSync("nas", "exa");
  await goStep(REVIEW);
  expect(within(ownershipCard()).getByText(NFS_CAVEAT)).toBeInTheDocument();
  expect(within(ownershipCard()).getByText(LUSTRE_CAVEAT)).toBeInTheDocument();

  await goStep("소스와 목적지");
  await pickSync("ceph", "nas");
  await goStep(REVIEW);
  expect(within(ownershipCard()).getAllByText(NFS_CAVEAT)).toHaveLength(1);
});

test("관리자 전용 스토리지는 관리자 피커에 (관리자 전용) 으로 구분된다", async () => {
  // 2026-09-30 사용 범위: 비관리자 응답엔 아예 없고(서버), 관리자에겐 admin_only 표식이 온다.
  server.use(http.get("/api/user/storages", () => HttpResponse.json([
    ...storageRows, { storage_name: "adm-only", backend_type: "cephfs", status: "Ready",
                      admin_only: true }])));
  renderPage();
  await reachSyncTarget();
  const sourceSelect = screen.getByLabelText("소스 스토리지");
  expect(await within(sourceSelect).findByRole("option", { name: "adm-only (관리자 전용)" }))
    .toBeInTheDocument();
  expect(within(sourceSelect).getByRole("option", { name: "cephfs" })).toBeInTheDocument();
});

test("연산을 rm으로 바꾸면 대상 필드 구성이 바뀌고, 검토 단계에 rm 경고가 한 번 뜬다", async () => {
  renderPage();
  await reachSyncTarget();
  expect(screen.getByLabelText("목적지 스토리지")).toBeInTheDocument();
  expect(screen.getByLabelText("목적지 경로")).toBeInTheDocument();
  expect(screen.queryByLabelText("대상 경로")).not.toBeInTheDocument();

  // 값 상태는 단일 useState 라 전환 정책(현행 유지 -- 초기화하지 않음)이 그대로 적용된다.
  await goStep("작업 종류");
  await chooseOp("rm");
  // 삭제가 root 로 수행된다는 사실(① root 실행 바로 아래 -- 관리자 기본 root)
  expect(screen.getByText("삭제가 root 권한으로 수행됩니다")).toBeInTheDocument();
  await next("삭제 대상");
  expect(screen.queryByLabelText("목적지 스토리지")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("목적지 경로")).not.toBeInTheDocument();
  expect(screen.getByLabelText("대상 경로")).toBeInTheDocument();
  const storageSelect = screen.getByLabelText("스토리지");
  await within(storageSelect).findByRole("option", { name: "cephfs" });
  await userEvent.selectOptions(storageSelect, "cephfs");
  await userEvent.type(screen.getByLabelText("대상 경로"), "a/b");
  // 경고는 한 곳(검토 단계 제출 버튼 위) -- getByText 는 둘 이상이면 던진다
  await toReview(REVIEW);
  expect(screen.getByText(
    "삭제는 되돌릴 수 없습니다. 미리보기에서 대상을 확인한 뒤 확인해야 실행됩니다.",
  )).toBeInTheDocument();
});

// ---- 제출 바디(전송 계약 -- 원문 보존) -------------------------------------------------------------------------------

test("sync 제출 바디가 정확하다", async () => {
  let received: any = null;
  server.use(http.post("/api/user/requests", async ({ request }) => {
    received = await request.json();
    return HttpResponse.json({ request_id: "r1", state: "Pending" }, { status: 202 });
  }));
  renderPage();
  await fillSyncTarget();
  await submitFromHere();

  expect(received).toEqual({
    operation: "sync",
    source_storage: "cephfs", source: "a/b",
    destination_storage: "cephfs-secondary", destination: "c/d",
    // 계약: batch_files·bufsize 프리필이 항상 실린다(지우면 빠진다 -- 아래 테스트).
    // open_noatime 은 관리자 폼 기본 ON(root 여부 무관, 2026-10-27).
    options: SYNC_DEFAULT_OPTS,
    // priority 생략 = (정책 기본) — 슬라이스 37, resolve_priority 가 정책값 해석
    // run_as_root: 자격 있는 관리자는 확정값을 명시로 싣는다(기본 root).
    run_as_root: true,
  });
});

test("사용자 sync 제출 바디 전체 모양 — run_as_root·priority·owner_username 키가 없다", async () => {
  // 서버는 생략 = 비 root 다. 사용자 바디에 run_as_root 를 실으면(false 라도) 계약이 흔들린다.
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meUser)));
  const captured = captureSubmit();
  renderPage();
  await fillSyncTarget();
  await submitFromHere();
  expect(captured.body).toEqual({
    operation: "sync",
    source_storage: "cephfs", source: "a/b",
    destination_storage: "cephfs-secondary", destination: "c/d",
    options: SYNC_NUM_DEFAULTS,
  });
});

test("rm 제출 바디에 options.recursive가 true로 들어간다", async () => {
  let received: any = null;
  server.use(http.post("/api/user/requests", async ({ request }) => {
    received = await request.json();
    return HttpResponse.json({ request_id: "r2", state: "Pending" }, { status: 202 });
  }));
  renderPage();
  await fillRmTarget();
  await submitFromHere();

  expect(received.options.recursive).toBe(true);
  expect(received).toEqual({
    operation: "rm",
    storage: "cephfs", target: "a/b",
    options: { recursive: true },
    // priority 생략 = (정책 기본) — 슬라이스 37, resolve_priority 가 정책값 해석
    run_as_root: true,   // 관리자 기본 root(2026-09-30) — ① 토글·검토 「실행 권한」이 경고한다
  });
});

test("recursive를 해제하면 ③ 「다음」이 잠기고 강제 submit도 차단된다", async () => {
  let received: any = null;
  server.use(http.post("/api/user/requests", async ({ request }) => {
    received = await request.json();
    return HttpResponse.json({ request_id: "rG", state: "Pending" }, { status: 202 });
  }));
  const { container } = renderPage();
  await fillRmTarget();
  await next(OPTIONS);
  expectNextOpen();

  await userEvent.click(screen.getByLabelText("재귀 삭제(필수)"));

  expect(screen.getByText("재귀 옵션이 필요합니다")).toBeInTheDocument();
  await expectNextBlocked("빨간 안내가 붙은 옵션 값을 고치세요");
  // 검토는 잠긴다(현재 단계가 막혀 그 뒤는 도달 불가)
  expect(screen.getByRole("button", { name: /^검토·제출.*\(앞 단계를 먼저 마치세요\)$/ })).toHaveAttribute("aria-disabled", "true");

  await forceSubmitAndSettle(container.querySelector("form")!);
  expect(received).toBeNull();
  expect(screen.queryByRole("heading", { name: "요청 상세" })).not.toBeInTheDocument();
});

test("stat과 lite를 동시에 체크하면 ③ 「다음」이 잠기고 강제 submit도 차단된다", async () => {
  let received: any = null;
  server.use(http.post("/api/user/requests", async ({ request }) => {
    received = await request.json();
    return HttpResponse.json({ request_id: "rG", state: "Pending" }, { status: 202 });
  }));
  const { container } = renderPage();
  await fillRmTarget();
  await next(OPTIONS);
  await userEvent.click(screen.getByLabelText("stat"));
  await userEvent.click(screen.getByLabelText("lite"));

  expect(screen.getAllByText("stat과 lite는 함께 쓸 수 없습니다")).toHaveLength(1);   // lite 토글의 오류 줄 하나(따로 된 줄 없음)
  expect(screen.getByLabelText("lite")).toHaveAttribute("aria-invalid", "true");
  // 바의 잠김 이유는 필드 옆 문구와 다른 문장(같은 문장을 두 번 그리지 않는다)
  await expectNextBlocked("빨간 안내가 붙은 옵션 값을 고치세요");
  // 막힌 「다음」은 lite 토글로 포커스한다(BatchCreate 와 같은 자리 -- Wizard blockedNudge 는 aria-invalid 를 찾는다)
  await userEvent.click(nextButton());
  expect(screen.getByLabelText("lite")).toHaveFocus();

  await forceSubmitAndSettle(container.querySelector("form")!);
  expect(received).toBeNull();
  expect(screen.queryByRole("heading", { name: "요청 상세" })).not.toBeInTheDocument();
});

// 라벨 정정(사용자 결정 2026-08-16): 이 값(owner_username)은 아티팩트 소유자가
// 아니라 **잡의 실행 신원**을 정한다(identity.resolve_job_identity — owner =
// owner_username or requester_id). 필드는 그대로, 라벨·캡션만 사실에 맞춘다.
test("실행 신원 칸은 ① 작업 종류에서 관리자에게만 보인다 — 요약 한 줄은 늘 보이고 전문은 「자세히」", async () => {
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meUser)));
  const { unmount } = renderPage();
  await fillSyncTarget();
  await goStep("작업 종류");
  expect(screen.queryByLabelText("실행 신원(선택)")).not.toBeInTheDocument();
  unmount();

  server.use(http.get("/api/auth/me", () => HttpResponse.json(meAdmin)));
  renderPage();
  expect(await screen.findByLabelText("실행 신원(선택)")).toBeInTheDocument();
  // 요약: 다른 실행 신원의 기본 = 그 사용자 권한(root 아님)을 접힌 채로도 말한다
  expect(screen.getByText(HELP_SUMMARY.runAsSingle)).toBeVisible();
  // 캡션은 "소유자 기록"이 아니라 실행 신원을 말한다 — 비우면 root(자격 있는 관리자 기본),
  // 지정하면 기본은 그 사용자의 uid/gid(2026-09-30 정정: 예전 "root 로 실행되고 지정한 사용자
  // 신원으로 파일을 다룹니다" 는 사실이 아니었다 -- 실제론 무조건 root 였다).
  const full = screen.getByText((_, el) => el?.tagName === "P"
    && (el.textContent ?? "").startsWith("비우면 root 로 실행됩니다(관리자 기본")
    && (el.textContent ?? "").includes("기본은 그 사용자의 uid/gid 로 실행되어"));
  expect(full).not.toBeVisible();
  await userEvent.click(within(screen.getByText(HELP_SUMMARY.runAsSingle).closest("p")!).getByRole("button", { name: "자세히" }));
  expect(full).toBeVisible();
});

// 선택 필드 표기 통일(사용자 지시 2026-08-16): 비워도 되는 입력은 라벨에 (선택).
test("비워도 되는 sync 옵션 입력은 라벨에 (선택) 이 붙는다", async () => {
  renderPage();
  await fillAndOpenAdvanced();
  expect(screen.getByText("batch_files (선택 · 0..10,000,000)")).toBeInTheDocument();
  expect(screen.getByText("bufsize (선택 · 바이트, 4096..1,073,741,824)")).toBeInTheDocument();
  expect(screen.getByText(
    "chmod (선택 · 예: D770,F660 — 콤마 구분, D=디렉터리 F=파일)")).toBeInTheDocument();
  expect(screen.getByText("chown (선택 · 숫자 uid:gid)")).toBeInTheDocument();
});

test("스토리지 목록 로드가 실패하면 ②에 오류가 뜨고 「다음」이 잠긴다", async () => {
  server.use(http.get("/api/user/storages", () =>
    HttpResponse.json({ detail: "storage_list_failed" }, { status: 500 })));
  renderPage();
  await reachSyncTarget();
  expect(await screen.findByText("storage_list_failed")).toBeInTheDocument();
  // 스토리지를 못 고르니 대상 sanity(스토리지·경로 필수)도 잠그지만, 바의 첫 이유는 목록 실패다
  await expectNextBlocked("스토리지 목록 조회 실패 — 새로고침 후 다시 시도하세요");
});

test("검토 단계에 rm 경고와 대상이 노출된다", async () => {
  renderPage();
  await fillRmTarget();
  await toReview(REVIEW);
  expect(screen.getByText(
    "삭제는 되돌릴 수 없습니다. 미리보기에서 대상을 확인한 뒤 확인해야 실행됩니다.",
  )).toBeInTheDocument();
  // 요약이 실제 입력값의 함수임을 확인(빈 껍데기 요약 방지).
  expect(within(stepCard()).getByText("cephfs:a/b")).toBeInTheDocument();
  expect(submitButton()).toBeInTheDocument();
});

// ---- 고급 sync 옵션(슬라이스 26 Task 5) ---------------------------------------
// 서버(domain.py _OPTION_SPECS SYNC)가 최종 심판이고, 폼은 노출+즉답 미러만 한다.
// msw 로 request body 를 캡처해 "무엇이 실제로 전송되는가"를 단언한다 — 빈 값
// 생략(truthy 검사 금지)과 number 변환이 계약이다.

// sync 대상을 채우고 ③ 으로 가서 <details> 고급 옵션을 펼친다(기본 접힘 확인 겸).
async function fillAndOpenAdvanced() {
  await fillSyncTarget();
  await next(OPTIONS);
  const details = screen.getByText("고급 옵션").closest("details")!;
  expect(details.open).toBe(false);
  await userEvent.click(screen.getByText("고급 옵션"));
}

// 프리필 계약(사용자 조정 2026-08-16): batch_files·bufsize 는 placeholder 가 아니라
// **실제 값**으로 미리 채워져 있고, 그래서 손대지 않아도 바디에 실린다.
// batch_files 1,000,000 은 도구 기본(0 = 배칭 안 함)과 **다른 동작**이라 이건
// 의도된 정책이고, bufsize 4194304 는 도구 기본(4 MiB)과 같은 값의 명시다.
test("고급 숫자 옵션은 실제 값으로 프리필돼 있다(placeholder 아님)", async () => {
  renderPage();
  await fillAndOpenAdvanced();
  expect(screen.getByLabelText("batch_files")).toHaveValue(
    SYNC_INT_FIELDS.batch_files.prefill);
  expect(screen.getByLabelText("bufsize")).toHaveValue(
    SYNC_INT_FIELDS.bufsize.prefill);
  // 비웠을 때 무슨 일이 나는지는 placeholder·캡션이 말한다(빈값 = 서버 기본, 2026-09-17).
  expect(screen.getByLabelText("batch_files"))
    .toHaveAttribute("placeholder", "비우면 기본 1,000,000 적용 · 0 = 배칭 끔");
  expect(screen.getByLabelText("bufsize"))
    .toHaveAttribute("placeholder", "비우면 기본 4 MiB 적용");
  expect(screen.getByText(
    "미리 채운 1,000,000 = 서버 기본 배치 사이즈. 비워도 같은 값이 적용되며, 배칭을 끄려면 0 을 입력하세요.",
  )).toBeInTheDocument();
  // d192: bufsize 설명에 direct 조건이 붙는다(괴리 [8]) -- 프리필 문장은 그대로 앞에 있다.
  expect(screen.getByText(
    "미리 채운 4194304 = 4 MiB(서버 기본). 비워도 같은 값이 적용됩니다. direct 를 켜면 4096·8192·…·4194304(4 KiB~4 MiB 의 "
    + "2의 거듭제곱)만 쓸 수 있습니다.",
  )).toBeInTheDocument();
});

test("고급 숫자 옵션을 지우면 그 키가 바디에서 빠진다(도구 기본으로 복귀)", async () => {
  const captured = captureSubmit();
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.clear(screen.getByLabelText("batch_files"));
  await userEvent.clear(screen.getByLabelText("bufsize"));
  await submitFromHere();
  // 빈 문자열은 "미입력"이라 batch_files·bufsize 는 통째로 생략된다. open_noatime
  // 은 관리자 폼 기본 ON 이라 남는다 -- 숫자 생략과 독립.
  expect(captured.body.options).toEqual({ open_noatime: true });
});

test("open_noatime 은 root 를 꺼도 켤 수 있고 그대로 실린다 — 타인 소유 파일은 포크가 O_NOATIME 없이 다시 연다", async () => {
  // 2026-09-30 엔 비 root 의 O_NOATIME 이 타인 소유 파일에서 EPERM(부분 복사 뒤 Failed)이라 잠갔다.
  // 2026-10-27 포크(nsync db1e33c·공통 43ba468)가 그 파일만 O_NOATIME 없이 다시 열어 복사하므로 잠그지 않는다.
  const captured = captureSubmit();
  renderPage();
  await meLoaded();
  await userEvent.click(screen.getByLabelText("root 권한으로 실행"));   // ① 에서 끔
  await fillAndOpenAdvanced();
  expect(screen.getByLabelText("open_noatime")).toBeEnabled();
  expect(screen.getByLabelText("open_noatime")).toBeChecked();
  expect(screen.getByText(OPEN_NOATIME_HELP)).toBeInTheDocument();
  // relatime(리눅스 기본)은 「차이 없음」 쪽이 아니다(2026-10-28 리뷰 portal-batch-27): 하루 넘게 안 읽혔거나 수정 뒤 처음
  // 읽는 파일은 갱신한다 -- 차이가 없는 곳은 noatime 마운트·일부 CephFS 뿐이다.
  expect(OPEN_NOATIME_HELP).toContain("리눅스 기본 relatime 도 마지막 접근이 하루를 넘었거나 수정 뒤 처음 읽는 파일은 갱신하므로 "
    + "차이가 나고, noatime 마운트나 일부 CephFS 처럼 읽기가 atime 을 바꾸지 않는 곳에선 차이가 없습니다");
  expect(OPEN_NOATIME_HELP).not.toContain("relatime·noatime");
  // chown 캡션도 지금 모드를 말한다(root 아님 → 실행 신원 소유로 자동 chown).
  expect(screen.getByText(/비우면 실행 신원의 uid:주 그룹 gid 소유로 자동 chown 됩니다\(지금 root 아님\)/))
    .toBeInTheDocument();
  await submitFromHere();
  expect(captured.body.options).toEqual(SYNC_DEFAULT_OPTS);
  expect(captured.body.run_as_root).toBe(false);
});

test("root 실행(관리자 기본)이면 open_noatime 이 기본 ON 으로 실리고, 해제하면 빠진다", async () => {
  // 사용자 결정(2026-08-22)의 root 실행 기본 ON 은 유지 — 끄면 checkedOptions 가
  // false 를 생략한다.
  const rootOn = captureSubmit();
  const first = renderPage();
  await meLoaded();
  expect(screen.getByLabelText("root 권한으로 실행")).toBeChecked();
  await fillAndOpenAdvanced();
  expect(screen.getByLabelText("open_noatime")).toBeEnabled();
  expect(screen.getByLabelText("open_noatime")).toBeChecked();
  expect(screen.getByText(/비우면 원래\(소스\) 소유권을 보존합니다\(지금 root 실행\)/)).toBeInTheDocument();
  await submitFromHere();
  expect(rootOn.body.options).toEqual({ open_noatime: true, ...SYNC_NUM_DEFAULTS });
  expect(rootOn.body.run_as_root).toBe(true);
  first.unmount();

  const captured = captureSubmit();
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.click(screen.getByLabelText("open_noatime"));  // 해제
  await submitFromHere();
  expect(captured.body.options).toEqual(SYNC_NUM_DEFAULTS);   // open_noatime 빠짐
});

test("chmod·chown 문자열이 그대로 전송된다", async () => {
  const captured = captureSubmit();
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.type(screen.getByLabelText("chmod"), "D770,F660");
  await userEvent.type(screen.getByLabelText("chown"), "10003:10000");
  await submitFromHere();
  expect(captured.body.options).toEqual(
    { ...SYNC_DEFAULT_OPTS, chmod: "D770,F660", chown: "10003:10000" });
});

test("숫자 uid:gid chown 이 즉답 오류 없이 그대로 전송된다", async () => {
  // 서버 _CHOWN_RE 숫자 확장(domain.py)의 미러 검증 — optionRules CHOWN_RE 발산 금지.
  const captured = captureSubmit();
  renderPage();
  await fillAndOpenAdvanced();
  expect(screen.getByLabelText("chown")).toHaveAttribute("placeholder", "예: 10003:10000");
  await userEvent.type(screen.getByLabelText("chown"), "10003:10000");
  expect(screen.queryByText(/chown 형식이 올바르지 않습니다/)).toBeNull();
  await submitFromHere();
  expect(captured.body.options).toEqual({ ...SYNC_DEFAULT_OPTS, chown: "10003:10000" });
});

test("batch_files·bufsize 숫자 입력은 number 로 전송된다", async () => {
  const captured = captureSubmit();
  renderPage();
  await fillAndOpenAdvanced();
  // 프리필 값을 지우고 사용자가 직접 넣는다 — 프리필은 기본이지 잠금이 아니다.
  await userEvent.clear(screen.getByLabelText("batch_files"));
  await userEvent.type(screen.getByLabelText("batch_files"), "1000");
  await userEvent.clear(screen.getByLabelText("bufsize"));
  await userEvent.type(screen.getByLabelText("bufsize"), "4096");
  await submitFromHere();
  expect(captured.body.options).toEqual({ open_noatime: true, batch_files: 1000, bufsize: 4096 });
});

test("batch_files 상한은 1,000만 — 그 값은 통과, 넘으면 즉답 문구 + 「다음」 잠김", async () => {
  // 서버 _OPTION_SPECS[SYNC] 상한(사용자 조정 2026-08-16: 100만 → 1,000만)의 미러.
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.clear(screen.getByLabelText("batch_files"));
  await userEvent.type(screen.getByLabelText("batch_files"), "10000000");
  expect(screen.queryByText(/batch_files는/)).toBeNull();
  expectNextOpen();
  await userEvent.type(screen.getByLabelText("batch_files"), "0");   // → 1,000만 초과
  expect(screen.getByText("batch_files는 0..10000000 범위의 정수여야 합니다"))
    .toBeInTheDocument();
  expect(nextButton()).toHaveAttribute("aria-disabled", "true");
});

test("잘못된 chmod는 「다음」을 잠그고 필드별 문구를 띄운다 — 막힌 「다음」을 누르면 그 칸으로 포커스", async () => {
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.type(screen.getByLabelText("chmod"), "999x");
  expect(screen.getByText("chmod 형식이 올바르지 않습니다 (예: D770,F660)")).toBeInTheDocument();
  expect(screen.getByLabelText("chmod")).toHaveAttribute("aria-invalid", "true");
  await expectNextBlocked("빨간 안내가 붙은 옵션 값을 고치세요");
  expect(screen.getByLabelText("chmod")).toHaveFocus();
});

test("범위 밖 bufsize는 「다음」을 잠근다", async () => {
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.clear(screen.getByLabelText("bufsize"));
  await userEvent.type(screen.getByLabelText("bufsize"), "100");
  expect(nextButton()).toHaveAttribute("aria-disabled", "true");
  expect(screen.getByText("bufsize는 4096..1073741824 범위의 정수여야 합니다")).toBeInTheDocument();
  // 범위 오류가 먼저다 -- direct 를 켜도 같은 칸에 두 문장을 겹쳐 그리지 않는다.
  await userEvent.click(screen.getByLabelText("direct"));
  expect(screen.queryByText(REASON_MESSAGES.direct_bufsize_misaligned)).toBeNull();
});

test("direct 를 켜면 bufsize 는 4096·2^k ≤ 4 MiB 만 — 서버 422 direct_bufsize_misaligned 와 같은 문장으로 즉답·잠금", async () => {
  // 2026-10-27 d192(괴리 [8]): dsync 는 O_DIRECT 로 4 MiB 조각을 나눠 읽어, 그 약수가 아닌 버퍼면 큰 파일에서 MPI 중단했다.
  const captured = captureSubmit();
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.clear(screen.getByLabelText("bufsize"));
  await userEvent.type(screen.getByLabelText("bufsize"), "8388608");        // 8 MiB -- direct 없이는 정상
  expect(screen.queryByText(REASON_MESSAGES.direct_bufsize_misaligned)).toBeNull();
  expectNextOpen();
  await userEvent.click(screen.getByLabelText("direct"));
  expect(screen.getByText(REASON_MESSAGES.direct_bufsize_misaligned)).toBeInTheDocument();
  expect(nextButton()).toHaveAttribute("aria-disabled", "true");
  // 고급 옵션이 접히지 않는다(다음 단계로 못 가는 이유가 숨지 않게 -- advancedError)
  await userEvent.click(screen.getByText("고급 옵션"));
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });  // toggle 이벤트는 비동기
  expect(screen.getByText("고급 옵션").closest("details")!.open).toBe(true);
  for (const bad of ["1000000", "6144", "2048"]) {                         // 2의 거듭제곱 아님·4 KiB 정렬 아님·4 KiB 미만(범위 오류)
    await userEvent.clear(screen.getByLabelText("bufsize"));
    await userEvent.type(screen.getByLabelText("bufsize"), bad);
    expect(nextButton()).toHaveAttribute("aria-disabled", "true");
  }
  await userEvent.clear(screen.getByLabelText("bufsize"));
  await userEvent.type(screen.getByLabelText("bufsize"), "65536");          // 64 KiB = 4096·2^4
  expect(screen.queryByText(REASON_MESSAGES.direct_bufsize_misaligned)).toBeNull();
  await submitFromHere();
  expect(captured.body.options).toEqual({ ...SYNC_DEFAULT_OPTS, direct: true, bufsize: 65536 });
});

test("direct·quiet 요약은 칸 옆에 늘 보이고 켜면(또는 「자세히」) 전문 — quiet 는 실패 원인까지 지운다, direct 는 nsync 무시 + bufsize 조건", async () => {
  // 예전엔 title 툴팁뿐이었고 quiet 는 「로그를 줄인다」고만 했다(괴리 [9]·[13]·[18]·[29]). 2026-11-27 토글 카드: 요약 한 줄이
  // 핵심 사실(nsync 에선 무시·bufsize 조건 / 실패 원인까지 지움)을 담는다.
  const view = renderPage();
  await fillSyncTarget();
  await next(OPTIONS);
  expect(screen.getByText(HELP_SUMMARY.direct)).toBeVisible();
  expect(screen.getByText(DIRECT_HELP)).not.toBeVisible();
  expect(DIRECT_HELP).toContain("nsync 로 실행되면 무시됩니다");
  expect(DIRECT_HELP).toContain("bufsize 는 4 KiB~4 MiB 의 2의 거듭제곱");
  await userEvent.click(screen.getByLabelText("direct"));                     // 켜면 전문이 펼쳐진 채 고정
  expect(screen.getByText(DIRECT_HELP)).toBeVisible();
  expect(screen.getByText(DIRECT_HELP).tagName).toBe("P");
  expect(screen.getByText(HELP_SUMMARY.quietSync)).toBeVisible();
  expect(screen.getByText(QUIET_HELP.sync)).not.toBeVisible();
  const quietSummary = screen.getAllByText(HELP_SUMMARY.quietSync)[0].closest("p")!;
  await userEvent.click(within(quietSummary).getByRole("button", { name: "자세히" }));   // 「자세히」 -- 켜지 않고 읽기만
  expect(screen.getByText(QUIET_HELP.sync)).toBeVisible();
  expect(screen.getByLabelText("quiet")).not.toBeChecked();
  expect(QUIET_HELP.sync).toContain("실패한 항목 목록과 오류 줄도 남지 않아");
  expect(screen.queryByText(/실행 로그를 줄입니다/)).toBeNull();
  // nsync 실패 한도(괴리 [21] -- 화면 어디에도 없어 멈춘 이유를 알 수 없었다)는 sync 「실행 옵션」 머리의 요약 + 자세히
  expect(screen.getByText(HELP_SUMMARY.maxErrors)).toBeVisible();
  expect(screen.getByText(SYNC_MAX_ERRORS_NOTE)).not.toBeVisible();
  expect(SYNC_MAX_ERRORS_NOTE).toContain("기본 65,000건");
  // delete 와 무관한 dsync 삭제는 delete 를 접어 둬도 늘 보인다(dsync 미리보기에는 나오지 않는다)
  expect(screen.getByText(SYNC_DSYNC_SPECIAL_FILE_NOTE)).toBeVisible();
  view.unmount();
  renderPage();
  await fillRmTarget();
  await next(OPTIONS);
  expect(screen.getByText(HELP_SUMMARY.quietRm)).toBeVisible();
  expect(screen.getByText(QUIET_HELP.rm)).not.toBeVisible();
  await userEvent.click(screen.getByLabelText("quiet"));
  expect(screen.getByText(QUIET_HELP.rm)).toBeVisible();
  expect(QUIET_HELP.rm).toContain("지우지 못한 항목 목록과 오류 줄도 남지 않아");
  expect(screen.queryByText(SYNC_MAX_ERRORS_NOTE)).toBeNull();
  expect(screen.queryByText(SYNC_DSYNC_SPECIAL_FILE_NOTE)).toBeNull();
});

// ---- 슬라이스 37: scan 연산(운영자 전용) ------------------------------------

test("비관리자 sync 옵션은 delete·contents 만 — direct·quiet·고급·우선순위 숨김, 숨은 기본 옵션은 토큰으로", async () => {
  // 사용자 결정(2026-08-20): 사용자 단일작업 sync 폼은 최소만 노출한다.
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meUser)));
  renderPage();
  await fillSyncTarget();
  await next(USER_OPTIONS);
  expect(screen.getByLabelText("delete")).toBeInTheDocument();
  // delete 설명은 특수 파일의 같은 이름 목적지 항목을 도구별로 말한다(2026-10-28 리뷰 portal-batch-26·contract-39 -- 사용자
  // 폼도 한 노드(dsync)로 돌 수 있고, dsync 는 종류가 다른 그 항목을 delete 와 무관하게 지운다)
  const deleteHelp = screen.getByText(SYNC_OPTION_HELP.delete);
  expect(deleteHelp).toHaveTextContent("노드 간 실행(nsync)은 대상의 같은 이름 항목을 그대로 두고, 한 노드 실행(dsync)은 그 "
    + "이름의 대상 항목이 다른 종류면 이 옵션과 무관하게 지운 뒤 아무것도 만들지 않아 그 이름이 대상에서 사라집니다");
  expect(deleteHelp).not.toHaveTextContent("대상의 같은 이름 항목도 그대로 두며");
  expect(screen.getByText(HELP_SUMMARY.delete)).toBeVisible();
  expect(screen.getByLabelText("contents")).toBeInTheDocument();
  expect(screen.queryByLabelText("direct")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("quiet")).not.toBeInTheDocument();
  expect(screen.queryByText("고급 옵션")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("우선순위")).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { level: 3, name: "실행 설정" })).toBeNull();
  // 숨은 기본(바디와 같은 함수) -- 숫자 프리필은 실리고 open_noatime 은 없다
  const defaults = screen.getByText("기본으로 함께 실립니다:").parentElement!;
  for (const t of ["batch_files=1000000", "bufsize=4194304"]) expect(within(defaults).getByText(t)).toBeInTheDocument();
  expect(within(defaults).queryByText("open_noatime")).toBeNull();
});

test("사용자 sync 제출은 open_noatime 을 싣지 않는다(기본 OFF — 운영자만 ON)", async () => {
  // 사용자 결정(2026-08-22): 사용자 요청은 open_noatime 기본 OFF(비특권 실행의
  // EPERM 회피). 사용자 폼엔 이 옵션이 숨겨져 있고 제출 시 isAdmin 으로 끊긴다.
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meUser)));
  const captured = captureSubmit();
  renderPage();
  await fillSyncTarget();
  await submitFromHere();
  // 숫자 프리필(batch_files·bufsize)은 실리되 open_noatime 은 빠진다.
  expect(captured.body.options).toEqual(SYNC_NUM_DEFAULTS);
  expect(captured.body.options.open_noatime).toBeUndefined();
});

test("admin scan 제출 바디가 정확하다(프리필 batch_files + 입력 broken_limit)", async () => {
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meAdmin)));
  let posted: unknown = null;
  server.use(http.post("/api/user/requests", async ({ request }) => {
    posted = await request.json();
    return HttpResponse.json({ request_id: "r1", state: "Pending" }, { status: 202 });
  }));
  renderPage();
  // admin 은 세 연산 전부 -- scan 은 sync 와 rm 사이.
  await screen.findByRole("radio", { name: "scan" });
  expect(opNames()).toEqual(["sync", "scan", "rm"]);
  const storageSelect = await chooseOperation("scan");
  await userEvent.selectOptions(storageSelect, "cephfs");
  await userEvent.type(screen.getByLabelText("대상 경로"), "team/data");
  await next(OPTIONS);
  await userEvent.clear(screen.getByLabelText("broken_limit"));
  await userEvent.type(screen.getByLabelText("broken_limit"), "500");
  await submitFromHere();
  expect(posted).toEqual({
    operation: "scan", storage: "cephfs", target: "team/data",
    options: { batch_files: 1000000, broken_limit: 500 },   // batch_files 는 프리필(서버 기본과 같은 값)
    run_as_root: true,   // 관리자 기본 root(2026-09-30)
  });
});

test("scan 의 verbose·quiet 동시는 「다음」을 잠근다", async () => {
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meAdmin)));
  renderPage();
  const storageSelect = await chooseOperation("scan");
  await userEvent.selectOptions(storageSelect, "cephfs");
  await userEvent.type(screen.getByLabelText("대상 경로"), "a");
  await next(OPTIONS);
  expectNextOpen();
  await userEvent.click(screen.getByLabelText("verbose"));
  await userEvent.click(screen.getByLabelText("quiet"));
  expect(screen.getAllByText("verbose와 quiet는 함께 쓸 수 없습니다")).toHaveLength(1);  // quiet 토글의 오류 줄 하나(따로 된 줄 없음)
  expect(screen.getByLabelText("quiet")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByLabelText("verbose")).not.toHaveAttribute("aria-invalid");
  await expectNextBlocked("빨간 안내가 붙은 옵션 값을 고치세요");
  // 막힌 단계의 Enter(batch_files 칸)는 단계를 옮기지 않고 quiet 토글로 포커스한다(BatchCreate 와 같은 자리)
  await userEvent.click(screen.getByLabelText("batch_files"));
  await userEvent.keyboard("{Enter}");
  expect(stepHeading()).toHaveTextContent(OPTIONS);
  expect(screen.getByLabelText("quiet")).toHaveFocus();
});


// scan 프리필 계약(사용자 결정 2026-09-17): batch_files 1,000,000·broken_limit 100 이
// 미리 채워져 있고 손대지 않으면 그대로 전송된다 — 같은 값이 서버 기본
// (domain._OPTION_DEFAULTS)이라 비워도 결과는 같지만, 요청 상세에 명시적으로 남는다.
test("scan 옵션은 batch_files 1,000,000·broken_limit 100 이 프리필돼 그대로 전송된다", async () => {
  let posted: any = null;
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json(meAdmin)),
    http.post("/api/user/requests", async ({ request }) => {
      posted = await request.json();
      return HttpResponse.json({ request_id: "r-scan-prefill", state: "Pending" }, { status: 202 });
    }),
  );
  renderPage();
  const storageSelect = await chooseOperation("scan");
  await userEvent.selectOptions(storageSelect, "cephfs");
  await userEvent.type(screen.getByLabelText("대상 경로"), "team/data");
  await next(OPTIONS);
  expect(screen.getByLabelText("batch_files")).toHaveValue(SCAN_INT_FIELDS.batch_files.prefill);
  expect(screen.getByLabelText("broken_limit")).toHaveValue(SCAN_INT_FIELDS.broken_limit.prefill);
  await submitFromHere();
  expect(posted.options).toEqual({ batch_files: 1000000, broken_limit: 100 });
});


// ---- root 실행 체크박스(2026-09-30) ------------------------------------------------
// 프로덕션 사고: 관리자 계정이 "실행 신원 = 일반 사용자" 로 낸 sync 가 무조건 root 로 돌아, 그
// 사용자가 쓸 수 없는 남의 700 목적지를 소스 소유로 덮어쓰며 성공했다. 사용자 결정(같은 날):
// 관리자는 **기본 root**. 단 실행 신원에 다른 사용자를 적으면 기본이 그 사용자 권한(사고 경로를
// 기본값으로 되살리지 않는다). 자격 있으면 확정값을 run_as_root 로 명시해 싣는다. 단계별 등록부터 ① 작업 종류에 있다.

test("root 실행은 관리자에게 기본 켜짐 — 소유 덮어쓰기 전문이 펼쳐져 있고, run_as_root: true, 검토가 경고한다", async () => {
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meUser)));
  const { unmount } = renderPage();
  await fillSyncTarget();
  await goStep("작업 종류");
  expect(screen.queryByLabelText("root 권한으로 실행")).not.toBeInTheDocument();
  unmount();

  server.use(http.get("/api/auth/me", () => HttpResponse.json(meAdmin)));
  const captured = captureSubmit();
  renderPage();
  const box = await screen.findByLabelText("root 권한으로 실행") as HTMLInputElement;
  expect(box.checked).toBe(true);
  // 켜져 있으면 전문을 접지 않는다 -- 「sync 는 목적지 소유자·권한을 소스와 같게 바꿉니다」가 늘 보인다(2026-09-30 사고)
  expect(screen.getByText(HELP_SUMMARY.runAsRoot)).toBeVisible();
  expect(screen.getByText(/목적지\(이미 있는 디렉토리 포함\)의 소유자·권한을 소스와 같게 바꿉니다/)).toBeVisible();
  await fillSyncTarget();
  await toReview(REVIEW);
  const priv = screen.getByText(/^root\(특권\) — 권한 검사 우회, sync 는 목적지 소유·권한을 소스에 맞춤\(chown·chmod 지정 시 그 값\)$/);
  expect(priv).toHaveClass("text-bad");
  await userEvent.click(submitButton());
  await screen.findByRole("heading", { name: "요청 상세" }).catch(() => null);
  expect(captured.body.run_as_root).toBe(true);
});

test("실행 신원에 다른 사용자를 적으면 root 가 기본으로 꺼진다(사고 경로) — 다시 켤 수 있다", async () => {
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meAdmin)));
  const captured = captureSubmit();
  const first = renderPage();
  await meLoaded();
  await userEvent.type(screen.getByLabelText("실행 신원(선택)"), "alice");
  expect(screen.getByLabelText("root 권한으로 실행")).not.toBeChecked();
  await fillSyncTarget();
  await toReview(REVIEW);
  expect(screen.getByText("실행 신원의 uid/gid(권한 그대로 적용)")).toBeInTheDocument();
  expect(within(stepCard()).getByText("alice")).toBeInTheDocument();          // 검토 「실행 신원」
  await userEvent.click(submitButton());
  await screen.findByRole("heading", { name: "요청 상세" }).catch(() => null);
  expect(captured.body.owner_username).toBe("alice");
  expect(captured.body.run_as_root).toBe(false);
  expect(captured.body.options.open_noatime).toBe(true);   // root 가 아니어도 실린다(2026-10-27)
  first.unmount();

  // 본인 이름을 적는 건 생략과 같다(root 기본 유지).
  const second = renderPage();
  await meLoaded();
  await userEvent.type(screen.getByLabelText("실행 신원(선택)"), "root");
  expect(screen.getByLabelText("root 권한으로 실행")).toBeChecked();
  second.unmount();

  // 명시로 다시 켜면 다른 실행 신원이어도 root(그 이름은 기록용).
  const again = captureSubmit();
  renderPage();
  await meLoaded();
  await userEvent.type(screen.getByLabelText("실행 신원(선택)"), "alice");
  await userEvent.click(screen.getByLabelText("root 권한으로 실행"));
  await fillSyncTarget();
  await submitFromHere();
  expect(again.body.run_as_root).toBe(true);
});

test("root 자격 없는 관리자에겐 체크박스 대신 안내 — run_as_root: false 를 명시한다", async () => {
  // 특권 목록 밖 관리자에게 기본 root 를 켜 두면 제출이 403 privileged_not_authorized 가 된다.
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meAdminNoRoot)));
  const captured = captureSubmit();
  renderPage();
  expect(await screen.findByText(/이 계정은 root 실행 자격이 없습니다/)).toBeInTheDocument();
  // admin 역할만으로는 안 되고 어디서 받는지를 말한다(2026-10-12 사용자 보고 -- 역할을 올렸는데 체크박스가 없었다)
  expect(screen.getByText(/「관리 → 계정」의 root 실행에서 줄 수 있습니다/)).toBeInTheDocument();
  expect(screen.queryByLabelText("root 권한으로 실행")).not.toBeInTheDocument();
  await fillSyncTarget();
  await toReview(REVIEW);
  expect(screen.getByText("실행 신원의 uid/gid(권한 그대로 적용)")).toBeInTheDocument();
  await userEvent.click(submitButton());
  await screen.findByRole("heading", { name: "요청 상세" }).catch(() => null);
  // 관리자는 확정값을 항상 명시 -- 서버의 생략 기본값(비 root)이나 me 판정 시점에 기대지 않는다.
  expect(captured.body.run_as_root).toBe(false);
  expect(captured.body.options.open_noatime).toBe(true);   // 비 root 실행에도 실린다(2026-10-27)
});

// ---- 사용자 sync 허용 쌍(2026-09-30): 소스·목적지 상호 필터 ------------------------------

const threeStorages: UserStorage[] = [
  { storage_name: "ceph-a", backend_type: "cephfs", status: "Ready" },
  { storage_name: "ceph-b", backend_type: "cephfs", status: "Ready" },
  { storage_name: "ceph-c", backend_type: "cephfs", status: "Ready" },
];
const optionNames = (label: string) =>
  Array.from((screen.getByLabelText(label) as HTMLSelectElement).options).map((o) => o.value);

async function openUserTarget(pairs: { source_storage: string; destination_storage: string }[]) {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json(meUser)),
    http.get("/api/user/storages", () => HttpResponse.json(threeStorages)),
    http.get("/api/user/sync-pairs", () => HttpResponse.json({ restricted: true, pairs })),
  );
  renderPage();
  await screen.findByRole("note", { name: "허용된 스토리지 조합" });
}

test("사용자: 한쪽을 고르면 다른 쪽 선택지에서 허용되지 않은 스토리지가 빠진다(양방향)", async () => {
  await openUserTarget([
    { source_storage: "ceph-a", destination_storage: "ceph-b" },
    { source_storage: "ceph-a", destination_storage: "ceph-c" },
    { source_storage: "ceph-c", destination_storage: "ceph-c" },
  ]);
  // 아무것도 안 골랐을 때: 쌍에 나오는 스토리지만(ceph-b 는 소스로 허용된 적이 없다)
  expect(optionNames("소스 스토리지")).toEqual(["", "ceph-a", "ceph-c"]);
  expect(optionNames("목적지 스토리지")).toEqual(["", "ceph-b", "ceph-c"]);
  expect(screen.getByRole("note", { name: "허용된 스토리지 조합" })).toHaveTextContent("(3개)");
  // 소스 ceph-c → 목적지는 ceph-c 만
  await userEvent.selectOptions(screen.getByLabelText("소스 스토리지"), "ceph-c");
  expect(optionNames("목적지 스토리지")).toEqual(["", "ceph-c"]);
  // 소스를 비우고 목적지 ceph-b → 소스는 ceph-a 만
  await userEvent.selectOptions(screen.getByLabelText("소스 스토리지"), "");
  await userEvent.selectOptions(screen.getByLabelText("목적지 스토리지"), "ceph-b");
  expect(optionNames("소스 스토리지")).toEqual(["", "ceph-a"]);
});

test("사용자: 허용 쌍이 없으면 선택지가 비고 안내가 뜨며 ② 「다음」이 잠긴다", async () => {
  await openUserTarget([]);
  expect(screen.getByRole("note", { name: "허용된 스토리지 조합" }))
    .toHaveTextContent("관리자가 허용한 sync 스토리지 조합이 없어");
  expect(optionNames("소스 스토리지")).toEqual([""]);
  expect(optionNames("목적지 스토리지")).toEqual([""]);
  // 바의 이유는 「입력하세요」(할 수 없는 일)가 아니라 「허용 조합이 없다」
  await expectNextBlocked("허용된 sync 조합이 없어 지금은 제출할 수 없습니다");
});

test("사용자: 허용 목록을 불러오는 동안은 sync 선택지가 비고 잠겨 ② 「다음」이 잠긴다", async () => {
  // 신원·허용 목록을 알기 전에는 sync 선택지를 비운다(거르기 전 목록에서 고른 값이 허용 밖일 수 있다) -- 그동안 대상 단계는
  // 대상 미입력으로 막힌다(submitGates 머리 주석: 조회 중은 잎이 아니다).
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json(meUser)),
    http.get("/api/user/sync-pairs", async () => { await delay("infinite"); return HttpResponse.json(userPairs); }),
  );
  renderPage();
  await reachSyncTarget();
  const src = screen.getByLabelText("소스 스토리지");
  expect(src).toBeDisabled();
  expect(optionNames("소스 스토리지")).toEqual([""]);
  expect(within(src).getByRole("option", { name: "불러오는 중…" })).toBeInTheDocument();
  await expectNextBlocked("소스·목적지 스토리지와 경로를 모두 입력하세요");
});

test("사용자: 허용 목록에 없는 조합으로 남으면(일부 해제) 그 자리에서 경보하고 다시 고르라고 한다", async () => {
  let pairs = [{ source_storage: "ceph-b", destination_storage: "ceph-a" },
               { source_storage: "ceph-c", destination_storage: "ceph-c" }];
  await openUserTarget(pairs);
  server.use(http.get("/api/user/sync-pairs", () => HttpResponse.json({ restricted: true, pairs })));
  await userEvent.selectOptions(screen.getByLabelText("소스 스토리지"), "ceph-b");
  await userEvent.selectOptions(screen.getByLabelText("목적지 스토리지"), "ceph-a");
  pairs = [{ source_storage: "ceph-c", destination_storage: "ceph-c" }];
  act(() => { focusManager.setFocused(false); focusManager.setFocused(true); });
  expect(await screen.findByRole("alert")).toHaveTextContent("허용되지 않은 소스 → 목적지 조합입니다");
  await expectNextBlocked("허용된 조합으로 소스·목적지를 다시 고르세요");
  act(() => { focusManager.setFocused(undefined); });
});

test("사용자: 허용 조합을 고르면 제출 바디가 그대로 나간다", async () => {
  const captured = captureSubmit();
  await openUserTarget([{ source_storage: "ceph-b", destination_storage: "ceph-a" }]);
  await userEvent.selectOptions(screen.getByLabelText("소스 스토리지"), "ceph-b");
  await userEvent.type(screen.getByLabelText("소스 경로"), "x");
  await userEvent.selectOptions(screen.getByLabelText("목적지 스토리지"), "ceph-a");
  await userEvent.type(screen.getByLabelText("목적지 경로"), "y");
  await submitFromHere();
  expect(captured.body).toMatchObject({ operation: "sync", source_storage: "ceph-b",
                                        destination_storage: "ceph-a" });
});

test("사용자: 허용 목록 조회가 실패하면 sync 선택지를 비우고 사유를 보이며 ② 「다음」이 잠긴다", async () => {
  server.use(
    http.get("/api/auth/me", () => HttpResponse.json(meUser)),
    http.get("/api/user/sync-pairs", () => HttpResponse.json({ detail: "boom" }, { status: 500 })),
  );
  renderPage();
  expect(await screen.findByText(/허용된 스토리지 조합을 불러오지 못했습니다/)).toBeInTheDocument();
  expect(optionNames("소스 스토리지")).toEqual([""]);
  await expectNextBlocked("허용 조합 조회 실패 — 새로고침 후 다시 시도하세요");
});

test("관리자는 허용 쌍과 무관하게 모든 스토리지가 양쪽에 보인다(조회도 하지 않는다)", async () => {
  let asked = false;
  server.use(http.get("/api/user/sync-pairs", () => { asked = true; return HttpResponse.json(userPairs); }));
  renderPage();
  await reachSyncTarget();
  const src = screen.getByLabelText("소스 스토리지");
  await within(src).findByRole("option", { name: "cephfs" });
  await userEvent.selectOptions(src, "cephfs");
  expect(optionNames("목적지 스토리지")).toEqual(["", "cephfs", "cephfs-secondary"]);
  expect(screen.queryByRole("note", { name: "허용된 스토리지 조합" })).not.toBeInTheDocument();
  expect(asked).toBe(false);
});

test("사용자: 화면에 있는 동안 허용이 해제되면 그 자리에서 이유를 보이고 ② 「다음」이 잠긴다", async () => {
  let pairs = [{ source_storage: "ceph-b", destination_storage: "ceph-a" }];
  server.use(http.get("/api/user/sync-pairs", () => HttpResponse.json({ restricted: true, pairs })));
  await openUserTarget(pairs);
  server.use(http.get("/api/user/sync-pairs", () => HttpResponse.json({ restricted: true, pairs })));
  await userEvent.selectOptions(screen.getByLabelText("소스 스토리지"), "ceph-b");
  await userEvent.type(screen.getByLabelText("소스 경로"), "x");
  await userEvent.selectOptions(screen.getByLabelText("목적지 스토리지"), "ceph-a");
  await userEvent.type(screen.getByLabelText("목적지 경로"), "y");
  expectNextOpen();
  expect(screen.queryByRole("alert")).toBeNull();
  // 관리자가 쌍을 해제 -- 창 포커스 재조회(react-query refetchOnWindowFocus)로 도착한다
  pairs = [];
  act(() => { focusManager.setFocused(false); focusManager.setFocused(true); });
  // 경보는 페이지에 하나(대상 단계) -- findByRole 은 둘 이상이면 던진다
  expect(await screen.findByRole("alert")).toHaveTextContent("허용되지 않은 소스 → 목적지 조합입니다");
  // 허용이 전부 사라졌으니 바의 잠김 이유도 "조합이 없다" 쪽이다
  await expectNextBlocked("허용된 sync 조합이 없어 지금은 제출할 수 없습니다");
  act(() => { focusManager.setFocused(undefined); });
});

test("사용자: 검토에 있는 동안 허용이 해제되면 검토에 머물고 제출이 잠긴다 — 이유 목록 + 「2단계에서 고치기」", async () => {
  // 위저드 도달 규칙: 앞 단계의 비동기 막힘은 사용자를 끌어내리지 않는다 -- 그 단계에 빨간 점, 최종 제출은 합집합 게이트가 막는다.
  let pairs = [{ source_storage: "ceph-b", destination_storage: "ceph-a" }];
  server.use(http.get("/api/user/sync-pairs", () => HttpResponse.json({ restricted: true, pairs })));
  const captured = captureSubmit();
  await openUserTarget(pairs);
  server.use(http.get("/api/user/sync-pairs", () => HttpResponse.json({ restricted: true, pairs })));
  await userEvent.selectOptions(screen.getByLabelText("소스 스토리지"), "ceph-b");
  await userEvent.type(screen.getByLabelText("소스 경로"), "x");
  await userEvent.selectOptions(screen.getByLabelText("목적지 스토리지"), "ceph-a");
  await userEvent.type(screen.getByLabelText("목적지 경로"), "y");
  await toReview(REVIEW);
  expect(submitButton()).toBeEnabled();
  pairs = [{ source_storage: "ceph-c", destination_storage: "ceph-c" }];
  act(() => { focusManager.setFocused(false); focusManager.setFocused(true); });
  await waitFor(() => expect(submitButton()).toBeDisabled());
  expect(stepHeading()).toHaveTextContent(REVIEW);
  expect(within(document.getElementById("submit-job-hints")!).getByText("허용된 조합으로 소스·목적지를 다시 고르세요"))
    .toBeInTheDocument();
  await userEvent.click(submitButton());
  await new Promise((r) => setTimeout(r, 100));
  expect(captured.body).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: /^2단계에서 고치기/ }));
  expect(stepHeading()).toHaveTextContent("소스와 목적지");
  expect(screen.getByRole("alert")).toHaveTextContent("허용되지 않은 소스 → 목적지 조합입니다");
  act(() => { focusManager.setFocused(undefined); });
});

// ---- 목적지 소유권 안내(2026-10-01): 관리자는 실제 설정(root·실행 신원·chown)대로 ---------------

test("관리자 기본(root 실행): 소유권은 소스 그대로 -- 상위 디렉토리는 그래도 있어야 한다(② 한 줄 + ④ 전문)", async () => {
  server.use(http.get("/api/user/storages", () => HttpResponse.json([
    { storage_name: "cephfs", backend_type: "cephfs", status: "Ready", managed_root: "/cephfs/managed" },
    { storage_name: "cephfs-secondary", backend_type: "cephfs", status: "Ready", managed_root: "/cephfs2/managed" }])));
  renderPage();
  await fillSyncTarget();
  // ② 목적지 한 줄: 요약 행 원문 둘 + 「전문은 ④ 에서」
  expect(screen.getByText("상위 디렉토리 /cephfs2/managed/c 가 있어야 함(root 실행 — 권한 검사 우회). 목적지가 없으면 새로 만듦"))
    .toBeInTheDocument();
  expect(screen.getByText("소스의 소유자·그룹 그대로(root 실행)")).toBeInTheDocument();
  await toReview(REVIEW);
  expect(ownershipCard()).toHaveTextContent(
    "소유권: root 실행이라 목적지와 복사된 파일·디렉토리는 소스의 소유자·그룹을 그대로 유지합니다");
  expect(ownershipCard()).toHaveTextContent("상위 디렉토리는 그래도 이미 있어야 합니다");
  // root 실행엔 "쓰기 권한이 필요" 가 아니라 "이미 있어야" -- 요약 문구와 같은 사실
  expect(ownershipCard()).toHaveTextContent("상위 디렉토리는 이미 있어야 합니다(root 실행 — 쓰기 권한 검사 우회)");
  expect(ownershipCard()).toHaveTextContent("/cephfs2/managed/c 가 이미 있어야 합니다");
  expect(ownershipCard()).not.toHaveTextContent(/쓰기 권한(이|도)[^.]*필요/);
  // root 는 최상위뿐 아니라 이미 있던 같은 경로 항목 전부를 소스 소유로(dsync 기본 비교) -- 범위를 축소하지 않는다
  expect(ownershipCard()).toHaveTextContent("그 안의 같은 경로 항목은 소스의 소유·권한·시각으로 다시 맞춰집니다(chown·chmod 를 지정하면 그 값)");
  expect(ownershipCard()).toHaveTextContent("목적지에 이미 있던 같은 경로의 항목(최상위 디렉토리 포함)도 소유자·그룹·권한·시각이 소스 것으로");
  expect(ownershipCard()).toHaveTextContent("root 가 아닌 실행에서 권한은 실행 신원의 uid·LDAP 주 그룹·LDAP 보조 그룹(적용된 경우");
  // root 선택은 단계별 등록부터 ① 작업 종류에 있다(옛 「아래 실행 설정」)
  expect(ownershipCard()).toHaveTextContent("root 권한으로 실행하면 권한·소유 검사는 우회됩니다(① 작업 종류에서 선택)");
  expect(screen.getByText("소스의 소유자·그룹 그대로(root 실행)")).toBeInTheDocument();
  expect(screen.getByText(/상위 디렉토리 .* 가 있어야 함\(root 실행 — 권한 검사 우회\)/)).toBeInTheDocument();
});

test("관리자가 root 를 끄면 ②·④ 안내가 비 root 기준으로 바뀌고, 다른 실행 신원은 그 사용자 uid:gid", async () => {
  const first = renderPage();
  await meLoaded();
  await userEvent.click(screen.getByLabelText("root 권한으로 실행"));          // ① 에서 끔
  await fillSyncTarget();
  expect(screen.getByText("요청자 본인(root)의 uid:gid(주 그룹)")).toBeInTheDocument();   // ② 한 줄(meAdmin.actor)
  await toReview(REVIEW);
  // 검토 카드가 비 root 기준(쓰기 권한·실행 신원 소유)이다
  expect(ownershipCard()).toHaveTextContent("root 실행이 아니면 실행 신원 소유여야 합니다");
  expect(ownershipCard()).toHaveTextContent(/쓰기 권한이 있어야 합니다/);
  expect(ownershipCard()).toHaveTextContent("root 가 아닌 실행에서 권한은 실행 신원의 uid·LDAP 주 그룹·LDAP 보조 그룹(적용된 경우");
  // G8: 관리자는 chown 칸이 있으니(고급 옵션) 직접 지정하라고 말한다
  expect(ownershipCard()).toHaveTextContent("프로젝트(보조) 그룹 소유로 남기려면 chown 에 uid:<그룹 gid> 를 지정하세요(자동 지정은 주 그룹).");
  expect(ownershipCard()).not.toHaveTextContent("관리자에게 chown");
  expect(screen.getByText("요청자 본인(root)의 uid:gid(주 그룹)")).toBeInTheDocument();   // 검토 「목적지 소유」
  first.unmount();

  renderPage();
  await meLoaded();
  await userEvent.type(screen.getByLabelText("실행 신원(선택)"), "cocoa.song");  // root 기본 꺼짐
  await fillSyncTarget();
  expect(screen.getByText("실행 신원 cocoa.song의 uid:gid(주 그룹)")).toBeInTheDocument();
});

test("chown 을 지정하면 소유권 안내가 그 값으로 바뀐다", async () => {
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.type(screen.getByLabelText("chown"), "10003:10000");
  await toReview(REVIEW);
  expect(screen.getByText("chown 지정값 10003:10000")).toBeInTheDocument();
});

test("root 자격 없는 관리자: root 언급 없이 실행 신원 기준, 소유는 본인 uid:gid", async () => {
  server.use(http.get("/api/auth/me", () => HttpResponse.json(meAdminNoRoot)));
  renderPage();
  await fillSyncTarget();
  await toReview(REVIEW);
  expect(ownershipCard()).toHaveTextContent("목적지 조건과 소유권 — 실행 신원(uid/gid) 기준");
  expect(ownershipCard()).toHaveTextContent("실행 신원 소유여야 합니다");
  expect(ownershipCard()).not.toHaveTextContent("root");
  expect(screen.getByText("요청자 본인(ops2)의 uid:gid(주 그룹)")).toBeInTheDocument();
});

test("비 root 에서 chown 을 지정하면 uid 는 본인, gid 는 소속 그룹만이라고 경고한다", async () => {
  renderPage();
  await meLoaded();
  await userEvent.click(screen.getByLabelText("root 권한으로 실행"));          // ① 에서 끔
  await fillAndOpenAdvanced();
  // chown 캡션: 자동은 주 그룹, 프로젝트(보조) 그룹 소유는 명시 chown -- gid 는 계획 시점 멤버십 검증(D7)
  const help = screen.getByText(/비우면 실행 신원의 uid:주 그룹 gid 소유로 자동 chown/);   // FieldRow 도움말 <p>
  expect(help).toHaveTextContent("비우면 실행 신원의 uid:주 그룹 gid 소유로 자동 chown 됩니다(지금 root 아님) — "
    + "프로젝트(보조) 그룹 소유로 남기려면 uid:<그룹 gid> 를 지정하세요.");
  // G9: '소속' 이 아니라 '이 작업에 적용된' 그룹 -- 스위치 꺼짐·256 초과면 주 그룹만
  expect(help).toHaveTextContent("gid 가 실행 신원의 주 그룹 또는 이 작업에 적용된 보조 그룹이 아니면(보조 그룹이 적용되지 않으면 "
    + "주 그룹만) 계획 단계에서 거부되고(chown_group_not_member)");
  expect(help).toHaveTextContent("uid 가 본인이 아니면 도구에 권한이 없어 dsync 는 데이터를 복사한 뒤 Failed 로 끝나고, nsync 는 소유 변경이 적용되지 않습니다");
  await userEvent.type(screen.getByLabelText("chown"), "10003:10000");
  await toReview(REVIEW);
  expect(screen.getByText("chown 지정값 10003:10000 — 비 root: uid 는 본인, gid 는 주·적용된 보조 그룹만(아니면 거부·실패)"))
    .toBeInTheDocument();
});

test("고급 옵션에 오류가 있으면 펼쳐진 채 접히지 않는다(잠긴 「다음」의 이유가 숨지 않게)", async () => {
  // 위저드 시절엔 스텝 재마운트가 가려 주던 함정: open prop 이 true→true 면 React 가 DOM 을 다시
  // 열어 주지 않아, 사용자가 summary 를 눌러 접으면 오류가 닫힌 패널 속에 숨었다.
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.type(screen.getByLabelText("chown"), "alice:users");
  const details = screen.getByText("고급 옵션").closest("details")!;
  await userEvent.click(screen.getByText("고급 옵션"));                     // 접으려 한다
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });  // toggle 이벤트는 비동기
  expect(details.open).toBe(true);
  expect(within(fieldBox("chown")).getByText(/chown 은 숫자 uid:gid 만 지정할 수 있습니다/)).toBeVisible();
  expect(nextButton()).toHaveAttribute("aria-disabled", "true");
  // 오류를 고치면 다시 접을 수 있다
  await userEvent.clear(screen.getByLabelText("chown"));
  await userEvent.click(screen.getByText("고급 옵션"));
  await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
  expect(details.open).toBe(false);
});

test("chown 에 이름을 쓰면 오류로 막는다(잡 컨테이너엔 LDAP 이 없다 -- 서버 chown_name_not_supported)", async () => {
  renderPage();
  await fillAndOpenAdvanced();
  await userEvent.type(screen.getByLabelText("chown"), "cocoa.song:mig");
  // 같은 문장이 소유권 카드에도 나온다(입력값 안내) -- 오류는 chown 칸으로 좁혀 단언한다
  expect(within(fieldBox("chown")).getByText(/chown 은 숫자 uid:gid 만 지정할 수 있습니다/)).toBeInTheDocument();
  expect(nextButton()).toHaveAttribute("aria-disabled", "true");
});

// ---- 단계별 등록 겉모양: 검토 카드·수정·rm 빨강·스테퍼 값 -------------------------------------------------------

test("검토 카드 「수정」은 그 단계로 가고(제목 포커스) 바의 「검토로 돌아가기」로 돌아온다 — 요청은 나가지 않는다(type=button)", async () => {
  const captured = captureSubmit();
  const { container } = renderPage();
  await fillSyncTarget();
  await next(OPTIONS);
  // ③ 「자세히」(form 안 버튼) -- 눌러도 제출되지 않는다
  await userEvent.click(within(screen.getByText(HELP_SUMMARY.delete).closest("p")!).getByRole("button", { name: "자세히" }));
  await next(REVIEW);
  expect(buttonsWithoutType(container)).toHaveLength(0);
  for (const [name, title] of [["수정: 작업", "작업 종류"], ["수정: 소스 → 목적지", "소스와 목적지"], [`수정: ${OPTIONS}`, OPTIONS],
                                ["수정: 목적지 조건과 소유권", "소스와 목적지"]] as const) {
    await userEvent.click(screen.getByRole("button", { name }));
    expect(stepHeading()).toHaveTextContent(title);
    expect(stepHeading()).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "검토로 돌아가기" }));
    expect(stepHeading()).toHaveTextContent(REVIEW);
  }
  await new Promise((r) => setTimeout(r, 100));
  expect(captured.body).toBeNull();
});

test("검토의 목적지 조건과 소유권 카드 끝에 delete 와 무관한 dsync 삭제 한 줄이 있다", async () => {
  renderPage();
  await fillSyncTarget();
  await toReview(REVIEW);
  expect(ownershipCard()).toHaveTextContent(SYNC_DSYNC_SPECIAL_FILE_NOTE);
  expect(SYNC_DSYNC_SPECIAL_FILE_NOTE).toContain("dsync 미리보기에는 나오지 않습니다");
});

test("rm 검토의 「제출」은 빨간 솔리드(destructive), sync 는 파랑(primary)", async () => {
  const view = renderPage();
  await fillSyncTarget();
  await toReview(REVIEW);
  expect(submitButton()).toHaveClass("bg-accent");
  expect(submitButton()).not.toHaveClass("bg-bad");
  view.unmount();
  renderPage();
  await fillRmTarget();
  await toReview(REVIEW);
  expect(submitButton()).toHaveClass("bg-bad");
  expect(submitButton()).not.toHaveClass("bg-accent");
  // 삭제 규칙 카드(빨강) -- 경로는 왼쪽 「대상」 카드 한 곳에만
  expect(screen.getByRole("heading", { level: 3, name: "삭제 규칙" })).toBeInTheDocument();
  expect(within(stepCard()).getAllByText("cephfs:a/b")).toHaveLength(1);
});

test("스테퍼 아래 값: 방문한 단계만 — ① 은 연산·root·실행 신원, 대상은 「소스 → 목적지」, 옵션은 켠 옵션 이름(없으면 기본값)", async () => {
  renderPage();
  await meLoaded();
  const step = (name: string) => within(screen.getByRole("navigation", { name: "진행 단계" }))
    .getByRole("button", { name: new RegExp(`^${name}`) });
  await userEvent.type(screen.getByLabelText("실행 신원(선택)"), "alice");
  expect(step("작업 종류")).toHaveAccessibleName("작업 종류 sync · 실행 신원 alice (현재 단계)");
  await fillSyncTarget();
  expect(step("소스와 목적지")).toHaveAccessibleName("소스와 목적지 cephfs:a/b → cephfs-secondary:c/d (현재 단계)");
  expect(step(OPTIONS)).toHaveAccessibleName(OPTIONS);                     // 아직 안 간 단계는 값이 없다
  await next(OPTIONS);
  expect(step(OPTIONS)).toHaveAccessibleName(`${OPTIONS} 기본값 (현재 단계)`);
  await userEvent.click(screen.getByLabelText("delete"));
  await userEvent.selectOptions(screen.getByLabelText("우선순위"), "high");
  await userEvent.click(screen.getByText("고급 옵션"));
  await userEvent.click(screen.getByLabelText("open_noatime"));
  expect(step(OPTIONS)).toHaveAccessibleName(`${OPTIONS} delete · open_noatime 끔 · 우선순위 high (현재 단계)`);
  await next(REVIEW);
  expect(step("소스와 목적지")).toHaveAccessibleName("소스와 목적지 cephfs:a/b → cephfs-secondary:c/d (완료)");
  expect(step(REVIEW)).toHaveAccessibleName(`${REVIEW} 제출 전 확인 (현재 단계)`);
});
