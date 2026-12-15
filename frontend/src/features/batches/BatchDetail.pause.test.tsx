// 배치 일시중단·재시작(2026-12-12 사용자 요청 「기존 진행되고 있던 것들은 끄고(표시는 stopped) 재시작 버튼 눌리면 stopped 잡들은 처음부터
// 다시 시작, 일시정지된 상태에서 취소되면 일괄취소」): 머리 버튼·확인 창 셋(중단·재시작·중단 중 취소) · 재시작이 사람 확인 없이 root 로 이어지는
// 갈래(자동 실행·생략·rm)와 보류 사유 · 배너(누가 언제·스케줄) · 항목 잠금 · 브레이크·항목 추가 문구 · 항목 펼침의 「Stopped」 표기.
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, test } from "vitest";
import { BatchDetail } from "./BatchDetail";
import { BatchesList } from "./BatchesList";
import { REASON_MESSAGES } from "../../lib/api";

const server = setupServer(
  http.get("/api/user/storages", () => HttpResponse.json([])),
  http.get("/api/user/requests/:rid/jobs", () => HttpResponse.json([])),
  // 실행 설정(BatchSettings)·실행 설정 변경 창이 정책 배치 지정 상한을 읽는다(2026-12-15) -- 기본은 빈 목록(숫자 경고 없음).
  http.get("/api/admin/policies", () => HttpResponse.json([])),
  http.get("/api/auth/me", () => HttpResponse.json({ actor: "ops", role: "admin", can_run_as_root: true })));
beforeAll(() => server.listen()); afterEach(() => server.resetHandlers()); afterAll(() => server.close());

const DAILY = { schedule_id: "sch1", kind: "daily", spec: { hour: 2, minute: 0 }, enabled: true,
                next_run_at: "2026-12-12T17:00:00Z", last_outcome: null, last_reason_code: null, paused_reason_code: null };
const payload = (op: string, i: number) => (op === "sync"
  ? { source_storage: "s1", source: `a${i}`, destination_storage: "s2", destination: `b${i}` } : { storage: "s1", target: `t${i}` });
const ITEMS = (op: string) => [
  { seq: 0, payload: payload(op, 0), status: "Succeeded", request_id: "r0", reason_code: null, request_state: "Succeeded" },
  { seq: 1, payload: payload(op, 1), status: "Stopped", request_id: "r1", reason_code: "stopped_by_batch_pause", request_state: "Cancelled" },
  { seq: 2, payload: payload(op, 2), status: "Queued", request_id: null, reason_code: null, request_state: null },
  { seq: 3, payload: payload(op, 3), status: "Failed", request_id: "r3", reason_code: "destination_full", request_state: "Failed" }];
// 새 서버 모양(view 별 응답). status_counts 는 배치 전체의 수라 이 쪽의 항목 수와 다를 수 있다 -- 문구의 수가 어느 쪽에서 오는지 가른다.
const COUNTS = { Queued: 1200, Materialized: 0, Stopped: 3, Succeeded: 1, Failed: 1, Rejected: 0, Cancelled: 0 };
type Over = Record<string, unknown>;
const head = (over: Over = {}) => ({
  batch_id: "b1", operation: "sync", status: "Paused", max_concurrency: 2, item_count: 1205, succeeded_count: 1, failed_count: 1,
  note: null, created_at: "", options: {}, auto_confirm: false, auto_confirm_by: null, auto_confirm_hold: null,
  skip_preview: false, skip_preview_by: null, skip_preview_hold: null, schedule: null,
  pause: { by: "ops", at: "2026-12-12T03:15:00Z" }, item_total: 1205, status_counts: COUNTS,
  first_payload: payload((over.operation as string) ?? "sync", 0), executing_count: null, direct_tools: null, ...over });
const AUTO = { auto_confirm: true, auto_confirm_by: "ops" };
const SKIP = { ...AUTO, skip_preview: true, skip_preview_by: "ops" };

// 서버가 들고 있는 배치 하나 -- POST 뒤 상태가 바뀌는 흐름은 cur 를 갈아 끼운다.
function serve(first: Over) {
  const s = { cur: first, posts: [] as string[], summaries: 0 };
  server.use(
    http.get("/api/admin/batches/b1", ({ request }) => {
      const view = new URL(request.url).searchParams.get("view");
      const b = head(s.cur);
      const items = ITEMS(b.operation as string);
      if (view === "items") return HttpResponse.json({ total: items.length, offset: 0, limit: 100, items,
                                                       filters: { q: null, status: null, reason: null } });
      if (view === "reasons") return HttpResponse.json({ detail: "x" }, { status: 422 });
      if (view === "payloads") return HttpResponse.json({ items: items.map(({ seq, payload: p, status }) => ({ seq, payload: p, status })) });
      s.summaries += 1;
      return HttpResponse.json(b);
    }),
    http.post(/\/api\/admin\/batches\/b1:(\S+)$/, async ({ request }) => {
      const verb = new URL(request.url).pathname.split(":")[1];
      s.posts.push(`${verb} ${await request.text()}`.trim());
      return HttpResponse.json({ status: "Pausing", stopped: 0, pending: 0 });
    }));
  return s;
}
function renderBatch(over: Over = {}) {
  const s = serve(over);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail />} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  return Object.assign(s, { view, qc });
}
const button = (name: string) => screen.queryByRole("button", { name });
const openDialog = async (trigger: string, title: string) => {
  await userEvent.click(await screen.findByRole("button", { name: trigger }));
  return screen.findByRole("dialog", { name: title });
};

// --- 버튼 자리 ---
test("머리 버튼: 진행 중엔 「일시중단」(취소 왼쪽), 일시중단되면 「재시작」(주 동작), 끄는 중엔 「취소」만, 끝나면 셋 다 없다", async () => {
  for (const status of ["Previewing", "PreviewReady", "Running"]) {
    const { view } = renderBatch({ status, pause: null });
    const pause = await screen.findByRole("button", { name: "일시중단" });
    const cancel = screen.getByRole("button", { name: "취소" });
    expect(pause.compareDocumentPosition(cancel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(button("재시작")).toBeNull();
    view.unmount();
  }
  const paused = renderBatch();
  expect(await screen.findByRole("button", { name: "재시작" })).toHaveClass("bg-accent");
  expect(button("취소")).toBeInTheDocument();
  expect(button("일시중단")).toBeNull();
  // 종단 전용 동작은 없다(서버도 거부한다)
  for (const name of ["전체 재실행", "실패분 재실행", "실행 설정 변경", "배치 삭제"]) expect(button(name)).toBeNull();
  paused.view.unmount();
  const pausing = renderBatch({ status: "Pausing" });
  expect(await screen.findByRole("button", { name: "취소" })).toBeInTheDocument();
  expect(button("재시작")).toBeNull();
  expect(button("일시중단")).toBeNull();
  pausing.view.unmount();
  for (const status of ["Completed", "Cancelled", "Cancelling"]) {
    const { view } = renderBatch({ status, pause: null });
    await screen.findByText(/전체 1205/);
    for (const name of ["일시중단", "재시작", "취소"]) expect(button(name)).toBeNull();
    view.unmount();
  }
});

// --- 일시중단 창 ---
test("일시중단 창: 되돌리지 않는 것·버려지는 미리보기를 먼저 말하고, 「지금 멈추기」에서만 보낸다 → 일시중단 중 배너", async () => {
  const s = renderBatch({ status: "Running", pause: null });
  const dlg = await openDialog("일시중단", "배치 일시중단");
  expect(dlg).toHaveTextContent("새 항목은 시작되지 않고, 진행 중이던 작업을 지금 종료합니다 — 이미 복사·삭제된 것은 되돌리지 않습니다.");
  expect(dlg).toHaveTextContent("마친 미리보기와 받은 확인도 버려집니다 — 재시작하면 미리보기부터 다시 합니다.");
  expect(dlg).not.toHaveTextContent("스케줄");
  expect(s.posts).toEqual([]);
  s.cur = { status: "Pausing", status_counts: { ...COUNTS, Materialized: 2, Stopped: 1 } };
  await userEvent.click(within(dlg).getByRole("button", { name: "지금 멈추기" }));
  await waitFor(() => expect(s.posts).toEqual(["pause"]));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "배치 일시중단" })).toBeNull());
  expect(await screen.findByRole("status", { name: "배치 일시중단" })).toHaveTextContent(
    "일시중단하는 중입니다 — 진행 중이던 작업 2개를 종료하고 있습니다. 종료하지 못한 작업은 컨트롤러가 1분쯤 뒤 다시 종료합니다.");
  expect(screen.getByText("일시중단 중", { exact: true })).toBeInTheDocument();      // 머리 배지
});

test("일시중단 창: scan 은 데이터를 바꾸지 않고(미리보기 문장 없음), 켜진 스케줄은 회차를 건너뛴다고 -- 파괴적 배치면 항목을 바꿀 때의 일까지", async () => {
  const scan = renderBatch({ operation: "scan", status: "Running", pause: null, schedule: DAILY });
  let dlg = await openDialog("일시중단", "배치 일시중단");
  expect(dlg).toHaveTextContent("진행 중이던 작업을 지금 종료합니다 — 스캔은 데이터를 바꾸지 않습니다.");
  expect(dlg).toHaveTextContent("재시작하면 멈춘 항목은 처음부터 다시 실행합니다.");
  expect(dlg).not.toHaveTextContent("미리보기");
  expect(dlg).toHaveTextContent("재시작하거나 취소할 때까지 스케줄 회차를 건너뜁니다.");
  expect(dlg).not.toHaveTextContent("항목을 바꾸면");
  scan.view.unmount();
  const rm = renderBatch({ operation: "rm", status: "Running", pause: null, schedule: DAILY });
  dlg = await openDialog("일시중단", "배치 일시중단");
  expect(dlg).toHaveTextContent("스케줄 회차를 건너뜁니다. 그동안 항목을 바꾸면 스케줄이 일시정지돼 다시 켜야 합니다.");
  rm.view.unmount();
  // 꺼진 스케줄은 돌지 않으니 말하지 않는다
  renderBatch({ operation: "rm", status: "Running", pause: null, schedule: { ...DAILY, enabled: false } });
  dlg = await openDialog("일시중단", "배치 일시중단");
  expect(dlg).not.toHaveTextContent("스케줄");
});

test("일시중단 창은 재시작 뒤의 일을 배치대로 말한다 -- 생략 배치엔 다시 할 미리보기가 없고, 자동 실행은 확인을 기다리지 않는다", async () => {
  const cases: [Over, string, string[]][] = [
    [{ operation: "rm", ...SKIP }, "재시작하면 멈춘 항목은 미리보기 없이 사전 점검 뒤 곧바로 처음부터 다시 삭제됩니다 — 결과를 먼저 보려면 재시작 전에 「자동 실행 끄기」를 누르세요.",
     ["미리보기부터", "버려집니다"]],
    [{ ...AUTO }, "재시작하면 미리보기부터 다시 하고, 자동 실행이 켜져 있어 「배치 확인」 없이 실행됩니다.", ["받은 확인"]],
    // 생략이 보류됐으면 미리보기를 거친다 -- 「미리보기 없이」라고 말하지 않는다
    [{ operation: "rm", ...SKIP, skip_preview_hold: "auto_confirm_not_admin" }, "재시작하면 미리보기부터 다시 합니다.", ["미리보기 없이", "확인」 없이"]]];
  for (const [over, has, hasNot] of cases) {
    const r = renderBatch({ status: "Running", pause: null, ...over });
    const dlg = await openDialog("일시중단", "배치 일시중단");
    expect(dlg).toHaveTextContent(has);
    for (const t of hasNot) expect(dlg).not.toHaveTextContent(t);
    r.view.unmount();
  }
});

test("확인이 끝나 연 버튼이 사라지면 포커스는 배치 제목으로 간다(문서 맨 위가 아니라) -- 그냥 닫으면 연 버튼으로", async () => {
  const title = () => screen.getByRole("heading", { level: 1 });
  const s = renderBatch({ status: "Running", pause: null });
  let dlg = await openDialog("일시중단", "배치 일시중단");
  await userEvent.click(within(dlg).getByRole("button", { name: "닫기" }));
  await waitFor(() => expect(button("일시중단")).toHaveFocus());
  dlg = await openDialog("일시중단", "배치 일시중단");
  s.cur = { status: "Paused" };
  await userEvent.click(within(dlg).getByRole("button", { name: "지금 멈추기" }));
  await waitFor(() => expect(title()).toHaveFocus());
  dlg = await openDialog("재시작", "배치 재시작");
  s.cur = { status: "Previewing", pause: null };
  await userEvent.click(within(dlg).getByRole("button", { name: "다시 시작" }));
  await waitFor(() => expect(title()).toHaveFocus());
  s.view.unmount();
  const c = renderBatch();
  dlg = await openDialog("취소", "배치 취소");
  c.cur = { status: "Cancelled" };
  await userEvent.click(within(dlg).getByRole("button", { name: "모두 취소" }));
  await waitFor(() => expect(title()).toHaveFocus());
});

test("일시중단이 거부되면 창에 사유를 보이고, 그 사이 배치가 끝나 창이 사라져도 머리 카드가 사유를 이어 말한다", async () => {
  const s = renderBatch({ status: "Running", pause: null });
  server.use(http.post("/api/admin/batches/b1:pause", () =>
    HttpResponse.json({ detail: "batch_not_pausable" }, { status: 409 })));
  const dlg = await openDialog("일시중단", "배치 일시중단");
  await userEvent.click(within(dlg).getByRole("button", { name: "지금 멈추기" }));
  expect(await within(dlg).findByRole("alert")).toHaveTextContent(REASON_MESSAGES.batch_not_pausable);
  s.cur = { status: "Completed", pause: null };
  await s.qc.invalidateQueries({ queryKey: ["batch", "b1"] });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByRole("alert")).toHaveTextContent(REASON_MESSAGES.batch_not_pausable);
});

// --- 재시작 창 ---
test("재시작 창: 멈춘·대기 항목 수(배치 전체)를 말하고 「다시 시작」에서만 보낸다 -- 열 때 머리를 새로 읽는다", async () => {
  const s = renderBatch({ operation: "scan" });
  await screen.findByRole("button", { name: "재시작" });
  const before = s.summaries;
  // 15초 폴링 사이에 다른 관리자가 항목을 더했다 -- 창을 열면 새 수를 말한다
  s.cur = { operation: "scan", status_counts: { ...COUNTS, Queued: 1201 } };
  const dlg = await openDialog("재시작", "배치 재시작");
  await waitFor(() => expect(s.summaries).toBeGreaterThan(before));
  await waitFor(() => expect(dlg).toHaveTextContent(
    "멈춘 항목 3개는 처음부터, 대기 항목 1,201개는 이어서 실행합니다. 이미 끝난 항목은 다시 실행하지 않습니다."));
  expect(dlg).toHaveTextContent("확인 없이 바로 실행합니다.");
  expect(s.posts).toEqual([]);
  s.cur = { operation: "scan", status: "Running", pause: null };
  await userEvent.click(within(dlg).getByRole("button", { name: "다시 시작" }));
  await waitFor(() => expect(s.posts).toEqual(["resume"]));
  await waitFor(() => expect(button("재시작")).toBeNull());
  expect(await screen.findByRole("button", { name: "일시중단" })).toBeInTheDocument();
});

test("재시작이 거부되면(특권 없음·아직 끄는 중) 창에 사유를 보이고 닫지 않는다", async () => {
  renderBatch();
  server.use(http.post("/api/admin/batches/b1:resume", () => HttpResponse.json({ detail: "batch_pausing" }, { status: 409 })));
  const dlg = await openDialog("재시작", "배치 재시작");
  await userEvent.click(within(dlg).getByRole("button", { name: "다시 시작" }));
  expect(await within(dlg).findByRole("alert")).toHaveTextContent(REASON_MESSAGES.batch_pausing);
  expect(screen.getByRole("dialog", { name: "배치 재시작" })).toBeInTheDocument();
});

describe("재시작 창이 그 뒤를 말한다 -- 사람 확인 없이 root 로 이어지는 갈래를 누르기 전에", () => {
  const CONFIRM = "미리보기부터 다시 합니다 — 중단 전에 확인했더라도 미리보기가 끝나면 「배치 확인」을 다시 눌러야";
  const LOST = "배치 요청자(kim)가 지금 root 자격이 없습니다 — 남은 항목은 그 사람의 LDAP 신원으로 돌거나 거부됩니다.";
  const cases: { name: string; over: Over; has: string[]; hasNot: string[]; red: string | null }[] = [
    { name: "직접 확인 sync", over: {}, has: [`${CONFIRM} 실행됩니다.`], hasNot: ["없이", "보류"], red: null },
    { name: "직접 확인 rm", over: { operation: "rm" }, has: [`${CONFIRM} 삭제됩니다.`], hasNot: ["되돌릴 수 없습니다"], red: null },
    { name: "자동 실행 sync", over: AUTO,
      has: ["미리보기가 끝나는 즉시 「배치 확인」 없이 실행(root)됩니다 — 직접 확인하려면 먼저 「자동 실행 끄기」를 누르세요."],
      hasNot: [CONFIRM, "미리보기 없이"], red: null },
    { name: "자동 실행 rm", over: { ...AUTO, operation: "rm" },
      has: ["직접 확인하려면 먼저 「자동 실행 끄기」를 누르세요."], hasNot: [CONFIRM],
      red: "미리보기가 끝나는 즉시 「배치 확인」 없이 삭제(root)됩니다 — 되돌릴 수 없습니다." },
    { name: "생략 sync", over: SKIP, has: ["미리보기 없이 사전 점검 뒤 곧바로 실행(root)됩니다."], hasNot: [CONFIRM, "자동 실행 끄기"], red: null },
    { name: "생략 rm", over: { ...SKIP, operation: "rm" }, has: [], hasNot: [CONFIRM],
      red: "미리보기 없이 사전 점검 뒤 곧바로 삭제(root)됩니다 — 되돌릴 수 없습니다." },
    // 보류 사유(서버가 일시중단 상태에서도 「지금 재시작하면」으로 준다)
    { name: "자동 실행 보류 sync", over: { ...AUTO, auto_confirm_hold: "auto_confirm_not_privileged" },
      has: [`자동 실행이 보류돼 있습니다: ${REASON_MESSAGES.auto_confirm_not_privileged}`, `${CONFIRM} 실행됩니다.`],
      hasNot: ["없이 실행(root)"], red: null },
    { name: "생략·자동 실행이 같은 사유로 보류(rm)",
      over: { ...SKIP, operation: "rm", skip_preview_hold: "auto_confirm_not_admin", auto_confirm_hold: "auto_confirm_not_admin" },
      has: [`미리보기 생략과 자동 실행이 보류돼 미리보기를 거칩니다: ${REASON_MESSAGES.auto_confirm_not_admin}`, `${CONFIRM} 삭제됩니다.`],
      hasNot: ["없이 삭제(root)", "자동 실행이 보류돼 있습니다"], red: null },
    { name: "생략만 보류 -- 미리보기 뒤 자동 실행",
      over: { ...SKIP, skip_preview_hold: "skip_preview_without_auto_confirm" },
      has: [`미리보기 생략이 보류돼 미리보기를 거칩니다: ${REASON_MESSAGES.skip_preview_without_auto_confirm}`,
            "미리보기가 끝나는 즉시 「배치 확인」 없이 실행(root)됩니다"], hasNot: [CONFIRM, "곧바로"], red: null },
    { name: "생략과 자동 실행이 다른 사유로 보류",
      over: { ...SKIP, skip_preview_hold: "skip_preview_without_auto_confirm", auto_confirm_hold: "auto_confirm_not_admin" },
      has: ["미리보기 생략이 보류돼 미리보기를 거칩니다: ", `자동 실행이 보류돼 있습니다: ${REASON_MESSAGES.auto_confirm_not_admin}`,
            `${CONFIRM} 실행됩니다.`], hasNot: ["없이 실행(root)"], red: null },
    // ssc 고유: 요청자 자격 단계로 보류 -- 새 자식은 요청자 LDAP 신원으로 계획되므로 「(root)」 라고 하지 않는다
    { name: "생략이 요청자 자격으로 보류(sync) -- 미리보기 뒤 자동 실행, (root) 단정 없음",
      over: { ...SKIP, skip_preview_hold: "skip_preview_requester_not_privileged" },
      has: [`미리보기 생략이 보류돼 미리보기를 거칩니다: ${REASON_MESSAGES.skip_preview_requester_not_privileged}`,
            "미리보기가 끝나는 즉시 「배치 확인」 없이 실행됩니다"], hasNot: [CONFIRM, "(root)", "곧바로"], red: null },
    { name: "생략이 요청자 자격으로 보류(rm)",
      over: { ...SKIP, operation: "rm", skip_preview_hold: "skip_preview_requester_not_privileged" },
      has: [], hasNot: [CONFIRM, "(root)", "곧바로"],
      red: "미리보기가 끝나는 즉시 「배치 확인」 없이 삭제됩니다 — 되돌릴 수 없습니다." },
    // ssc 고유: 생략이 꺼진 배치는 서버의 requester_problem 이 말한다(생략 보류 사유가 없다) -- 자동 실행 문장에서 「(root)」 를 뺀다
    { name: "요청자가 자격을 잃음 -- 자동 실행만 켠 rm",
      over: { ...AUTO, operation: "rm", requester_id: "kim", requester_problem: "not_admin" },
      has: [LOST], hasNot: [CONFIRM, "(root)"], red: "미리보기가 끝나는 즉시 「배치 확인」 없이 삭제됩니다 — 되돌릴 수 없습니다." },
    { name: "요청자가 자격을 잃음 -- 직접 확인 sync", over: { requester_id: "kim", requester_problem: "not_privileged" },
      has: [LOST, `${CONFIRM} 실행됩니다.`], hasNot: ["(root)"], red: null },
    { name: "요청자가 자격을 잃음 -- scan", over: { operation: "scan", requester_id: "kim", requester_problem: "not_admin" },
      has: [LOST, "확인 없이 바로 실행합니다."], hasNot: ["(root)"], red: null },
    { name: "요청자가 자격을 잃음 -- 생략 보류 사유가 이미 말하면 겹치지 않는다",
      over: { ...SKIP, requester_id: "kim", requester_problem: "not_admin", skip_preview_hold: "skip_preview_requester_not_privileged" },
      has: [REASON_MESSAGES.skip_preview_requester_not_privileged], hasNot: [LOST, "(root)"], red: null },
    { name: "요청자 자격 있음(null)", over: { ...AUTO, requester_id: "kim", requester_problem: null },
      has: ["실행(root)됩니다"], hasNot: [LOST], red: null },
    // ssc 고유: 스토리지 경로 바인딩 -- 일시중단한 사이 경로가 바뀌면 생략도 자동 실행도 보류(사람 확인)
    { name: "일시중단 사이 스토리지 경로가 바뀜(rm)",
      over: { ...SKIP, operation: "rm", skip_preview_hold: "auto_confirm_storage_changed", auto_confirm_hold: "auto_confirm_storage_changed" },
      has: [`미리보기 생략과 자동 실행이 보류돼 미리보기를 거칩니다: ${REASON_MESSAGES.auto_confirm_storage_changed}`, `${CONFIRM} 삭제됩니다.`],
      hasNot: ["삭제(root)", "곧바로"], red: null },
    // ssc 고유: 생략 칸만 남은 낡은 행(자동 실행 꺼짐) -- 보류 사유가 없어도(옛 파드) 「미리보기 없이」라고 하지 않는다
    { name: "생략 칸만 남은 낡은 행", over: { skip_preview: true, skip_preview_by: "ops" },
      has: [`${CONFIRM} 실행됩니다.`], hasNot: ["미리보기 없이", "곧바로"], red: null },
    // 모르는 연산(DB 변조)은 그 뒤를 지어내지 않는다
    { name: "모르는 연산", over: { operation: "bogus" }, has: ["멈춘 항목 3개는 처음부터"], hasNot: ["확인", "미리보기", "삭제"], red: null },
  ];
  test.each(cases)("$name", async ({ over, has, hasNot, red }) => {
    renderBatch(over);
    const dlg = await openDialog("재시작", "배치 재시작");
    for (const t of has) expect(dlg).toHaveTextContent(t);
    for (const t of hasNot) expect(dlg).not.toHaveTextContent(t);
    const strong = dlg.querySelector("strong");
    if (red === null) expect(strong).toBeNull();
    else { expect(strong).toHaveTextContent(red); expect(strong).toHaveClass("text-bad"); }
  });
});

// --- 중단 중 취소 ---
test("일시중단된 배치의 취소: 스케줄이 없어도 창이 묻는다 -- 멈춘·대기 항목 수, 「모두 취소」는 본문 없이", async () => {
  const s = renderBatch();
  const dlg = await openDialog("취소", "배치 취소");
  expect(dlg).toHaveTextContent("멈춘 항목 3개와 대기 항목 1,200개를 모두 취소합니다 — 이미 끝난 항목의 결과는 남습니다. "
    + "이어서 하려면 닫고 「재시작」을 누르세요.");
  expect(within(dlg).queryByRole("checkbox")).toBeNull();
  expect(s.posts).toEqual([]);
  s.cur = { status: "Cancelled", pause: null };
  await userEvent.click(within(dlg).getByRole("button", { name: "모두 취소" }));
  await waitFor(() => expect(s.posts).toEqual(["cancel"]));
  expect(await screen.findByText("Cancelled", { selector: ".rounded-full *, .rounded-full" })).toBeInTheDocument();
});

test("끄는 중 취소·켜진 스케줄: 문구가 다르고, 스케줄이 켜져 있으면 이번 회차만이라고 말한다(ssc :cancel 은 스케줄을 건드리지 않는다)", async () => {
  const note = "이번 회차만 취소합니다 — 다음 예정 시각에 다시 실행됩니다. 반복을 멈추려면 스케줄을 끄세요.";
  const s = renderBatch({ status: "Pausing", schedule: DAILY });
  const dlg = await openDialog("취소", "배치 취소");
  expect(dlg).toHaveTextContent("일시중단 대신 취소로 바꿉니다 — 종료 중인 작업까지 모두 취소로 끝냅니다.");
  expect(dlg).toHaveTextContent(note);
  expect(within(dlg).queryByRole("checkbox")).toBeNull();                              // 「스케줄도 끄기」는 dms-k8s 전용(서버 본문 없음)
  await userEvent.click(within(dlg).getByRole("button", { name: "모두 취소" }));
  await waitFor(() => expect(s.posts).toEqual(["cancel"]));
  s.view.unmount();
  // 꺼진 스케줄은 말하지 않는다
  renderBatch({ schedule: { ...DAILY, enabled: false } });
  expect(await openDialog("취소", "배치 취소")).not.toHaveTextContent("이번 회차만");
});

test("도는 배치의 취소는 종전대로 창 없이 바로 보낸다 -- 일시중단된 배치만 묻는다", async () => {
  const s = renderBatch({ status: "Running", pause: null });
  await userEvent.click(await screen.findByRole("button", { name: "취소" }));
  await waitFor(() => expect(s.posts).toEqual(["cancel"]));
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("취소 창을 연 사이 다른 관리자가 재시작하면 창이 닫히고, 다시 일시중단돼도 저절로 뜨지 않는다", async () => {
  const s = renderBatch();
  await openDialog("취소", "배치 취소");
  s.cur = { status: "Running", pause: null };
  await s.qc.invalidateQueries({ queryKey: ["batch", "b1"] });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  s.cur = {};
  await s.qc.invalidateQueries({ queryKey: ["batch", "b1"] });
  await screen.findByRole("button", { name: "재시작" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

// --- 배너 ---
test("일시중단됨 배너: 멈춘·대기 항목 수, 켜진 스케줄의 회차 건너뜀, 누가 언제 -- 모르면(null·옛 서버) 말하지 않는다", async () => {
  const s = renderBatch({ schedule: DAILY });
  const banner = await screen.findByRole("status", { name: "배치 일시중단" });
  expect(banner).toHaveTextContent("일시중단했습니다 — 멈춘 항목 3개 · 대기 항목 1,200개. 「재시작」하면 멈춘 항목은 처음부터 다시 실행합니다.");
  expect(banner).toHaveTextContent("재시작하거나 취소할 때까지 스케줄 회차를 건너뜁니다.");
  expect(banner).not.toHaveTextContent("항목을 바꾸면");                          // delete 없는 sync 는 지문을 보지 않는다
  expect(banner).toHaveTextContent("2026-12-12 12:15:00에 ops 일시중단");
  expect(screen.getByText("일시중단됨", { exact: true })).toBeInTheDocument();
  s.view.unmount();
  const none = renderBatch({ pause: null });
  const b2 = await screen.findByRole("status", { name: "배치 일시중단" });
  expect(b2.textContent).not.toMatch(/에 .* 일시중단$/);
  expect(b2).not.toHaveTextContent("스케줄");
  none.view.unmount();
  // 끄는 중인데 남은 작업 수가 0(마지막 기록 직전)이면 수를 말하지 않는다
  renderBatch({ status: "Pausing" });
  expect(await screen.findByRole("status", { name: "배치 일시중단" }))
    .toHaveTextContent("일시중단하는 중입니다 — 진행 중이던 작업을 종료하고 있습니다.");
});

// --- 항목 ---
test("일시중단된 배치: 대기·중단 항목은 고치고 지울 수 있고, 끝난 항목은 잠긴다 -- 선택 재실행은 「재시작」으로 안내", async () => {
  renderBatch();
  const box = (seq: number) => screen.getByRole("checkbox", { name: `항목 ${seq} 선택` });
  expect(await screen.findByRole("button", { name: "항목 1 수정" })).toBeInTheDocument();    // Stopped
  expect(screen.getByRole("button", { name: "항목 2 삭제" })).toBeInTheDocument();            // Queued
  for (const seq of [0, 3]) {
    expect(box(seq)).toBeDisabled();
    expect(box(seq)).toHaveAttribute("title", "끝나지 않은 배치에선 대기(Queued)·중단(Stopped) 항목만 고르거나 고칠 수 있습니다");
    expect(button(`항목 ${seq} 수정`)).toBeNull();
  }
  await userEvent.click(box(1));
  const rerun = screen.getByRole("button", { name: "선택 재실행" });
  expect(rerun).toBeDisabled();
  expect(rerun).toHaveAttribute("title", "멈춘 항목은 「재시작」으로 다시 실행합니다 — 실패한 항목은 배치가 끝난 뒤 재실행하세요");
  expect(screen.getByRole("button", { name: "선택 삭제" })).toBeEnabled();
});

test("끄는 중(Pausing)에는 대기 항목까지 모두 잠기고 왜인지 말한다", async () => {
  renderBatch({ status: "Pausing" });
  const boxes = await screen.findAllByRole("checkbox", { name: /^항목 \d 선택$/ });
  expect(boxes).toHaveLength(4);
  for (const b of boxes) {
    expect(b).toBeDisabled();
    expect(b).toHaveAttribute("title", "일시중단이 끝난 뒤(Paused) 대기·중단 항목을 고르거나 고칠 수 있습니다");
  }
  expect(screen.queryByRole("button", { name: /^항목 \d (수정|삭제)$/ })).toBeNull();
});

test("항목: 상태 칩 「중단」(배치 전체 수)이 있고, 펼치면 요청 상태는 「Stopped(배치 일시중단)」·사유는 빨강이 아니다", async () => {
  renderBatch();
  expect(await screen.findByRole("button", { name: "중단 3" })).toBeInTheDocument();
  await userEvent.click(await screen.findByRole("button", { name: "항목 1 상세" }));
  expect(screen.getByText("요청 상태").nextElementSibling).toHaveTextContent("Stopped(배치 일시중단)");
  const why = screen.getByText(REASON_MESSAGES.stopped_by_batch_pause);
  expect(why).toHaveClass("text-muted");
  expect(why).not.toHaveClass("text-bad");
  // 실패 항목은 그대로 원문 + 빨강
  await userEvent.click(screen.getByRole("button", { name: "항목 3 상세" }));
  expect(screen.getByText("요청 상태").nextElementSibling).toHaveTextContent(/^Failed$/);
  expect(screen.getByText(REASON_MESSAGES.destination_full)).toHaveClass("text-bad");
});

test("항목 추가 창: 재시작할 때까지 돌지 않는다고 먼저 말하고, 그 뒤의 일은 「재시작하면 …」으로 -- 생략·자동·보류·직접 확인", async () => {
  const PAUSED = "일시중단된 배치입니다 — 추가한 항목은 재시작할 때까지 실행되지 않습니다.";
  const cases: [Over, string, string | null][] = [
    [{ operation: "rm", ...SKIP }, "재시작하면 추가한 경로는 미리보기 없이 사전 점검 뒤 곧바로 삭제(root)됩니다 — 되돌릴 수 없습니다.", null],
    [AUTO, "재시작하면 추가한 항목도 미리보기가 끝나면 「배치 확인」 없이 실행(root)됩니다.", "자동 실행이 켜진 배치입니다"],
    [{ ...SKIP, skip_preview_hold: "auto_confirm_not_admin", auto_confirm_hold: "auto_confirm_not_admin" },
     "재시작하면 미리보기 뒤 「배치 확인」을 거쳐 실행됩니다.", "곧바로"],
    [{}, "재시작하면 미리보기 뒤 「배치 확인」을 거쳐 실행됩니다.", "다시 미리보기 단계로"],
    [{ operation: "scan" }, PAUSED, "재시작하면"],
  ];
  for (const [over, text, absent] of cases) {
    const { view } = renderBatch(over);
    const dlg = await openDialog("항목 추가", "항목 추가");
    expect(dlg).toHaveTextContent(PAUSED);
    expect(dlg).toHaveTextContent(text);
    if (absent !== null) expect(dlg).not.toHaveTextContent(absent);
    view.unmount();
  }
});

test("항목 추가 창을 연 채 일시중단이 시작되면 창은 남고(적던 경로 보존) 제출만 잠긴다 -- 다 꺼지면 풀린다", async () => {
  const s = renderBatch({ operation: "scan", status: "Running", pause: null });
  const dlg = await openDialog("항목 추가", "항목 추가");
  await userEvent.type(within(dlg).getByLabelText("추가할 대상 경로"), "new/a");
  s.cur = { operation: "scan", status: "Pausing" };
  await s.qc.invalidateQueries({ queryKey: ["batch", "b1"] });
  expect(await within(dlg).findByRole("status")).toHaveTextContent("아직 일시중단하는 중입니다 — 진행 중이던 작업이 모두 꺼지면 추가할 수 있습니다.");
  expect(within(dlg).getByRole("button", { name: "항목 추가" })).toBeDisabled();
  expect(within(dlg).getByLabelText("추가할 대상 경로")).toHaveValue("new/a");
  s.cur = { operation: "scan" };
  await s.qc.invalidateQueries({ queryKey: ["batch", "b1"] });
  await waitFor(() => expect(within(dlg).getByRole("button", { name: "항목 추가" })).toBeEnabled());
});

// --- 브레이크 ---
test("일시중단된 생략 배치의 브레이크 창: 「이미 실행 중인 항목은 끝까지 돕니다」가 아니라 재시작 뒤의 일로 말한다", async () => {
  const s = renderBatch({ ...SKIP, operation: "rm" });
  let dlg = await openDialog("미리보기 생략 끄기", "미리보기 생략 끄기");
  expect(dlg).toHaveTextContent("재시작하면 멈춘 항목과 대기 항목이 미리보기를 거칩니다.");
  expect(dlg).toHaveTextContent("미리보기가 끝나면 자동으로 삭제됩니다");
  expect(dlg).not.toHaveTextContent("끝까지 돕니다");
  await userEvent.click(within(dlg).getByRole("button", { name: "닫기" }));
  dlg = await openDialog("자동 실행 끄기", "자동 실행 끄기");
  expect(dlg).toHaveTextContent("재시작하면 미리보기 뒤 「배치 확인」을 기다립니다(미리보기 생략도 함께 꺼집니다).");
  expect(dlg).not.toHaveTextContent("끝까지 돕니다");
  s.view.unmount();
  // 도는 배치는 예전 그대로
  renderBatch({ ...SKIP, status: "Running", pause: null });
  dlg = await openDialog("자동 실행 끄기", "자동 실행 끄기");
  expect(dlg).toHaveTextContent("이미 실행 중인 항목은 끝까지 돕니다. 남은 항목은 미리보기 뒤 「배치 확인」을 기다립니다"
    + "(미리보기 생략도 함께 꺼집니다).");
});

// --- 목록 ---
test("배치 목록: 일시중단된 배치는 「일시중단됨」(사람이 움직여야 하는 앰버), 끄는 중은 「일시중단 중」 -- 둘 다 끝나지 않아 삭제 선택이 잠긴다", async () => {
  server.use(http.get("/api/admin/batches", () => HttpResponse.json([
    { ...head(), batch_id: "p1", name: "멈춘 배치" }, { ...head({ status: "Pausing" }), batch_id: "p2", name: "끄는 배치" }])));
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter><BatchesList /></MemoryRouter></QueryClientProvider>);
  const row = (await screen.findByText("멈춘 배치")).closest("tr")!;
  expect(within(row).getByText("일시중단됨").closest(".rounded-full")).toHaveClass("bg-attnbg");
  const row2 = screen.getByText("끄는 배치").closest("tr")!;
  expect(within(row2).getByText("일시중단 중").closest(".rounded-full")).toHaveClass("bg-busybg");
  for (const r of [row, row2]) expect(within(r).getByRole("checkbox")).toBeDisabled();
});

test("요청자가 자격을 잃은 배치의 켜진 스케줄: 건너뛰는 것이 아니라 일시정지된다고 말한다(ssc -- batch_schedule_requester_not_privileged)", async () => {
  const s = renderBatch({ schedule: DAILY, requester_problem: "not_admin" });
  expect(await screen.findByText("배치 요청자가 지금 root 자격이 없어 다음 회차에 스케줄이 일시정지됩니다.")).toBeInTheDocument();
  expect(screen.queryByText(/스케줄 회차를 건너뜁니다/)).toBeNull();
  s.view.unmount();
  const ok = renderBatch({ schedule: DAILY, requester_problem: null });
  expect(await screen.findByText(/스케줄 회차를 건너뜁니다/)).toBeInTheDocument();
  ok.view.unmount();
  // 멈추기 전에 묻는 창도 같은 판정이다
  renderBatch({ status: "Running", pause: null, schedule: DAILY, requester_problem: "not_admin" });
  const dlg = await openDialog("일시중단", "배치 일시중단");
  expect(dlg).toHaveTextContent("배치 요청자가 지금 root 자격이 없어 다음 회차에 스케줄이 일시정지됩니다.");
  expect(dlg).not.toHaveTextContent("건너뜁니다");
});

test("사이트 특권 실행이 꺼진 동안의 스케줄은 일시정지되지 않는다 — 회차만 건너뛴다(서버 batch_schedule_privileged_disabled)", async () => {
  const s = renderBatch({ schedule: DAILY, requester_problem: "privileged_disabled" });
  expect(await screen.findByText(/스케줄 회차를 건너뜁니다/)).toBeInTheDocument();
  expect(screen.queryByText(/다음 회차에 스케줄이 일시정지됩니다/)).toBeNull();
  s.view.unmount();
  renderBatch({ status: "Running", pause: null, schedule: DAILY, requester_problem: "privileged_disabled" });
  const dlg = await openDialog("일시중단", "배치 일시중단");
  expect(dlg).toHaveTextContent("스케줄 회차를 건너뜁니다");
  expect(dlg).not.toHaveTextContent("스케줄이 일시정지됩니다");
});

test("일시중단·재시작의 거부 문장은 배치가 그 상태를 벗어나면 사라진다(옛 거부가 지금 상태 위에 남지 않는다)", async () => {
  const s = renderBatch();
  server.use(http.post("/api/admin/batches/b1:resume", () => HttpResponse.json({ detail: "batch_pausing" }, { status: 409 })));
  await userEvent.click(within(await openDialog("재시작", "배치 재시작")).getByRole("button", { name: "다시 시작" }));
  const dlg = await screen.findByRole("dialog");
  expect(await within(dlg).findByRole("alert")).toHaveTextContent(REASON_MESSAGES.batch_pausing);
  await userEvent.click(within(dlg).getByRole("button", { name: "닫기" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(REASON_MESSAGES.batch_pausing);   // 아직 멈춰 있다 -- 남는다
  s.cur = { status: "Running", pause: null };                                                  // 다른 탭이 재시작했다
  await s.qc.invalidateQueries();
  expect(await screen.findByRole("button", { name: "일시중단" })).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByText(REASON_MESSAGES.batch_pausing)).toBeNull());
  s.view.unmount();
  // 일시중단이 실패 응답으로 왔지만(프록시 시한·다른 탭이 먼저) 배치는 멈췄다 -- 재시작해 다시 돌 때 옛 문장이 되살아나지도 않는다.
  const p = renderBatch({ status: "Running", pause: null });
  server.use(http.post("/api/admin/batches/b1:pause", () => HttpResponse.json({ detail: "batch_not_pausable" }, { status: 409 })));
  const pd = await openDialog("일시중단", "배치 일시중단");
  await userEvent.click(within(pd).getByRole("button", { name: "지금 멈추기" }));
  expect(await within(pd).findByRole("alert")).toHaveTextContent(REASON_MESSAGES.batch_not_pausable);
  p.cur = {};                                                                                  // Paused
  await p.qc.invalidateQueries();
  expect(await screen.findByRole("button", { name: "재시작" })).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByText(REASON_MESSAGES.batch_not_pausable)).toBeNull());
  p.cur = { status: "Running", pause: null };
  await p.qc.invalidateQueries();
  expect(await screen.findByRole("button", { name: "일시중단" })).toBeInTheDocument();
  expect(screen.queryByText(REASON_MESSAGES.batch_not_pausable)).toBeNull();
});
