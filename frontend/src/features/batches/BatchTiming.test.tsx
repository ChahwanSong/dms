// 배치 소요 시간(2026-12-15 사용자 요청) 화면 계약: 카드(전체·단계별 흐름·오래 걸린 항목·표 보기·진행 중 이어 세기)와 항목 펼침의
// 「소요 시간」(진행 중이면 1초마다), 오래 걸린 항목을 누르면 그 항목이 있는 쪽에서 펼쳐지는 BatchDetail 연결.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, beforeEach, expect, test, vi } from "vitest";
import { BatchDetail } from "./BatchDetail";
import { BatchTiming, sharedDir } from "./BatchTiming";
import { ItemTiming } from "./ItemTiming";
import type { BatchItem } from "../../lib/types";

const server = setupServer(
  http.get("/api/user/storages", () => HttpResponse.json([])),
  http.get("/api/user/requests/:rid/jobs", () => HttpResponse.json([])),
  // 실행 설정(BatchSettings)이 정책 배치 지정 상한을 읽는다(2026-12-15) -- 빈 목록이면 숫자 경고 없음.
  http.get("/api/admin/policies", () => HttpResponse.json([])));
beforeAll(() => server.listen()); afterAll(() => server.close());
const NOW = Date.parse("2026-12-15T10:10:00Z");
beforeEach(() => { vi.useFakeTimers({ shouldAdvanceTime: true }); vi.setSystemTime(NOW); });
afterEach(() => { server.resetHandlers(); vi.useRealTimers(); });

const timing = (over: Record<string, unknown> = {}) => ({
  as_of: "2026-12-15T10:10:00Z", round: { seq: 0, started_at: "2026-12-15T10:00:00Z", via: null }, attempts: 3, retries: 0, live: 1,
  unknown: 0, started_at: "2026-12-15T10:00:00Z", ended_at: null, wall_s: 600, span_s: 600,
  phases: [
    { key: "preflight", count: 3, live: 0, wall_s: 12, sum_s: 30, median_s: 10, max_s: 11, max_seq: 2, max_live: false, spans: [[0, 12]] },
    { key: "preview", count: 3, live: 0, wall_s: 100, sum_s: 180, median_s: 60, max_s: 70, max_seq: 0, max_live: false, spans: [[12, 112]] },
    { key: "confirm", count: 3, live: 0, wall_s: 88, sum_s: 200, median_s: 60, max_s: 88, max_seq: 1, max_live: false, spans: [[112, 200]] },
    { key: "execution", count: 3, live: 1, wall_s: 400, sum_s: 700, median_s: 150, max_s: 400, max_seq: 150, max_live: true, spans: [[200, 600]] },
  ],
  slowest: [
    { seq: 150, index: 130, request_id: "r150", live: true, work_s: 470, total_s: 600, phases: { preflight: 10, preview: 60, confirm: 130, execution: 400 },
      payload: { source_storage: "s1", source: "proj/slow", destination_storage: "s2", destination: "bak/slow" } },
    { seq: 1, index: 1, request_id: "r1", live: false, work_s: 200, total_s: 300, phases: { preview: 50, execution: 150 }, payload: null }],
  ...over });
const DONE = { live: 0, ended_at: "2026-12-15T10:10:00Z",
               phases: timing().phases.map((p) => ({ ...p, live: 0, max_live: false })),
               slowest: timing().slowest.map((s) => ({ ...s, live: false })) };

function renderCard(json: unknown, status = "Running") {
  server.use(http.get("/api/admin/batches/b1", () => HttpResponse.json(json as Record<string, unknown>)));
  const onJump = vi.fn();
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const r = render(<QueryClientProvider client={qc}>
    <BatchTiming batchId="b1" batchStatus={status} operation="sync" onJump={onJump} /></QueryClientProvider>);
  return { ...r, onJump };
}
const flow = () => screen.getByRole("region", { name: "단계별 흐름" });

test("단계마다 걸린 시간과 항목당 보통이 한 줄씩 -- 흐름 순서, 진행 중인 단계와 전체는 「째」", async () => {
  renderCard(timing());
  expect(await screen.findByRole("region", { name: "소요 시간" })).toBeInTheDocument();
  const rows = within(flow()).getAllByRole("listitem").map((li) => li.textContent);
  expect(rows[0]).toBe("사전 점검12초항목당 보통 10초");
  expect(rows[1]).toBe("미리보기1분 40초항목당 보통 1분");
  expect(rows[2]).toBe("확인·차례 대기1분 28초항목당 보통 1분");
  expect(rows[3]).toMatch(/^실행6분 \d+초째항목당 보통 2분 30초$/);
  expect(screen.getByText(/^10분( \d초)?째$/)).toBeInTheDocument();
  expect(screen.getByText("작업 3개 · 1개 진행 중")).toBeInTheDocument();
  expect(screen.getByText("2026-12-15 19:00:00 시작")).toBeInTheDocument();      // 한국시간
});

test("진행 중이면 폴링 사이에도 1초마다 늘고, 폴링이 끊기면 1분까지만 이어 센다", async () => {
  let hits = 0;
  server.use(http.get("/api/admin/batches/b1", () => {
    hits += 1; return hits === 1 ? HttpResponse.json(timing()) : HttpResponse.error(); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><BatchTiming batchId="b1" batchStatus="Running" operation="sync" onJump={() => {}} />
  </QueryClientProvider>);
  await screen.findByRole("region", { name: "소요 시간" });
  await act(() => vi.advanceTimersByTimeAsync(10_000));
  expect(screen.getByText(/^10분 1\d초째$/)).toBeInTheDocument();
  expect(within(flow()).getByText(/^6분 5\d초째$/)).toBeInTheDocument();
  expect(within(flow()).getByText("1분 40초")).toBeInTheDocument();                 // 끝난 미리보기는 그대로
  await act(() => vi.advanceTimersByTimeAsync(300_000));
  expect(screen.getByText("11분째")).toBeInTheDocument();
});

test("끝난 배치: 「째」 없이 시작 → 끝, 시간이 더 늘지 않는다 · 다시 돌린 것·쉰 시간·회차를 말한다", async () => {
  renderCard(timing({ ...DONE, round: { seq: 3, via: "schedule" }, retries: 1, unknown: 2, span_s: 4200, wait_s: 88 }), "Completed");
  await screen.findByRole("region", { name: "소요 시간" });
  expect(screen.getByText("10분")).toBeInTheDocument();
  expect(screen.getByText("2026-12-15 19:00:00 시작 → 19:10:00 끝")).toBeInTheDocument();
  expect(screen.getByText("스케줄 회차 · 작업 3개(다시 돌리거나 고치거나 지운 항목의 앞선 작업 1개 포함) · "
                          + "그중 기다리기만 한 시간 1분 28초 · 아무 작업도 없던 시간은 뺌(1시간) · 시각 기록이 없는 2개는 빠짐")).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(20_000));
  expect(screen.getByText("10분")).toBeInTheDocument();
  expect(screen.queryByText(/째$/)).toBeNull();
});

test("일시중단된 배치는 「끝」이 아니라 「마지막 작업 끝」이라고 말한다", async () => {
  renderCard(timing(DONE), "Paused");
  expect(await screen.findByText("2026-12-15 19:00:00 시작 → 19:10:00 마지막 작업 끝")).toBeInTheDocument();
});

test("막대에 올리면 그 단계의 뜻과 수가 툴팁으로 -- 걸린 시간·거친 작업·가장 오래·모두 더한 시간·시각", async () => {
  renderCard(timing(DONE), "Completed");
  await screen.findByRole("region", { name: "소요 시간" });
  const row = within(flow()).getAllByRole("listitem")[1];
  fireEvent.mouseEnter(row.children[1]);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("미리보기실제로 바꾸지 않고 바뀔 내용을 계산한 시간 — 미리보기를 시작하려고 클러스터에 자리가 나기를 기다린 시간도 들어갑니다");
  expect(tip).toHaveTextContent("걸린 시간1분 40초거친 작업3개항목당 보통1분가장 오래1분 10초 (항목 0)모두 더하면3분시각19:00:12 ~ 19:01:52");
  fireEvent.mouseLeave(row.children[1]);
  await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
});

test("막대의 자리와 길이가 시간축 그대로다 -- 진행 중인 단계에만 끝 점이 있다", async () => {
  renderCard(timing({ as_of: "2026-12-15T10:11:00Z" }));            // as_of 를 앞세워 이어 세기를 멈춘다(0초)
  await screen.findByRole("region", { name: "소요 시간" });
  const bars = within(flow()).getAllByRole("listitem").map((li) =>
    [...li.children[1].querySelectorAll<HTMLElement>("[class*='min-w-[3px]']")]);
  expect(bars.map((b) => b.length)).toEqual([1, 1, 1, 1]);
  const num = (x: string) => Number(/([\d.]+)%/.exec(x)![1]);
  expect(bars.map(([b]) => [num(b.style.left), num(b.style.width)].map((x) => Math.round(x * 10) / 10)))
    .toEqual([[0, 2], [2, 16.7], [18.7, 14.7], [33.3, 66.7]]);
  expect(bars.map(([b]) => b.children.length)).toEqual([0, 0, 0, 1]);
});

test("대기와 실행을 가르지 못한 실행: 막대·합은 그대로, 「보통·가장 오래」와 오래 걸린 항목의 시간에는 넣지 않고 그렇게 말한다", async () => {
  const p = timing(DONE).phases;
  const all = { ...p[3], unsplit: 3, median_s: null, max_s: null, max_seq: null };
  const { unmount } = renderCard(timing({ ...DONE, phases: [p[1], all],
    slowest: [{ ...timing(DONE).slowest[0], unsplit: true, work_s: 70 }, timing(DONE).slowest[1]] }), "Completed");
  await screen.findByRole("region", { name: "소요 시간" });
  const row = within(flow()).getAllByRole("listitem")[1];
  expect(row).toHaveTextContent("실행6분 40초Volcano 대기 포함");
  fireEvent.mouseEnter(row.children[1]);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("3개는 도는 것을 보기 전에 끝나 Volcano 대기와 실행을 가르지 못했습니다");
  expect(tip).not.toHaveTextContent("가장 오래 ");
  fireEvent.mouseLeave(row.children[1]);
  const slow = within(screen.getByRole("region", { name: "오래 걸린 항목" })).getAllByRole("button")[0];
  expect(slow).toHaveAccessibleName("항목 150 proj/slow — 1분 10초 (사전 점검 10초, 미리보기 1분, 실행 시간 모름) — 목록에서 펼치기");
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button", { name: "표로 보기" }));
  expect(within(screen.getByRole("table", { name: "오래 걸린 항목" })).getAllByRole("row")[1]).toHaveTextContent("1분 10초10초1분모름10분");
  unmount();
  renderCard(timing({ ...DONE, phases: [{ ...all, unsplit: 1, median_s: 8, max_s: 9, max_seq: null }] }), "Completed");
  await screen.findByRole("region", { name: "소요 시간" });
  expect(within(flow()).getByRole("listitem")).toHaveTextContent("항목당 보통 8초");
  expect(within(flow()).getByRole("listitem")).not.toHaveTextContent("Volcano 대기 포함");
  fireEvent.mouseEnter(within(flow()).getByRole("listitem").children[1]);
  expect(await screen.findByRole("tooltip")).toHaveTextContent("가장 오래9초 (지금 목록에 없는 작업)");
});

test("서버가 못 읽는 시작 시각을 실어도 화면이 죽지 않는다(시각만 비운다)", async () => {
  renderCard(timing({ ...DONE, started_at: "1-01-01T00:00:00Z" }), "Completed");
  expect(await screen.findByRole("region", { name: "소요 시간" })).toHaveTextContent("10분");
});

test("배치가 끝나면 한 번 더 읽어 「째」가 남지 않는다 · 취소 뒤 종료 중인 작업이 있으면 끝날 때까지 본다", async () => {
  let json: unknown = timing();
  let hits = 0;
  server.use(http.get("/api/admin/batches/b1", () => { hits += 1; return HttpResponse.json(json as never); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const ui = (status: string) => <QueryClientProvider client={qc}>
    <BatchTiming batchId="b1" batchStatus={status} operation="sync" onJump={() => {}} /></QueryClientProvider>;
  const { rerender } = render(ui("Running"));
  await screen.findByText(/^10분( \d초)?째$/);
  rerender(ui("Cancelled"));                                  // 끝났지만 하나가 아직 종료 중
  await act(() => vi.advanceTimersByTimeAsync(9_000));
  expect(hits).toBeGreaterThanOrEqual(3);
  json = timing(DONE);
  await act(() => vi.advanceTimersByTimeAsync(5_000));
  expect(screen.getByText("10분")).toBeInTheDocument();
  const settled = hits;
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(hits).toBe(settled);
});

test("끝난 배치의 첫 조회가 실패하면(배포 중 옛 파드의 422) 받을 때까지 다시 읽는다", async () => {
  let hits = 0;
  server.use(http.get("/api/admin/batches/b1", () => {
    hits += 1; return hits === 1 ? HttpResponse.json({ detail: "x" }, { status: 422 }) : HttpResponse.json(timing(DONE) as never); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><BatchTiming batchId="b1" batchStatus="Completed" operation="sync" onJump={() => {}} />
  </QueryClientProvider>);
  await act(() => vi.advanceTimersByTimeAsync(11_000));
  expect(await screen.findByRole("region", { name: "소요 시간" })).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(hits).toBe(2);
});

test("sharedDir: 모두 같은 긴 앞 디렉터리만 줄인다 -- 짧거나 하나뿐이거나 갈리면 그대로", () => {
  expect(sharedDir(["mgmt_storage/projects/org/run-01/x", "mgmt_storage/projects/org/run-02/x"])).toBe("mgmt_storage/projects/org/");
  expect([sharedDir(["proj/a", "proj/b"]), sharedDir(["mgmt_storage/projects/org/a"]), sharedDir(["—", "long-directory-name/x/y"]),
          sharedDir([])]).toEqual(["", "", "", ""]);
  // 같은 디렉터리 하나가 다른 것의 부모여도 이름이 비지 않는다
  expect(sharedDir(["mgmt_storage/projects", "mgmt_storage/projects/org"])).toBe("");
  // 끝 「/」가 붙은 디렉터리 이름도 이름이 남는다(받은 그대로의 「…/data/」 -- 그대로 나누면 「…/」만 남았다)
  expect(sharedDir(["/gpfs/projects/teamA/data/", "/gpfs/projects/teamA/data/sub"])).toBe("/gpfs/projects/teamA/");
  expect(sharedDir(["/gpfs/projects/teamA/data/", "/gpfs/projects/teamA/data/"])).toBe("/gpfs/projects/teamA/");
});

test("긴 쉼은 줄여 그리고 그 길이를 적는다", async () => {
  const day = 20 * 3600;
  const p = timing(DONE).phases;
  renderCard(timing({ ...DONE, wall_s: 480 + day, span_s: 480 + day, ended_at: "2026-12-16T06:08:00Z", phases: [
    { ...p[1], spans: [[0, 180]] }, { ...p[2], wall_s: day, spans: [[180, 180 + day]] }, { ...p[3], spans: [[180 + day, 480 + day]] }] }), "Completed");
  expect(await screen.findByText("끊긴 자리(//)는 확인·차례나 앞선 작업을 기다리거나 쉰 시간(20시간)을 줄여 그린 것입니다.")).toBeInTheDocument();
  expect(screen.getByText("2026-12-15 19:00:00 시작 → 12-16 15:08:00 끝")).toBeInTheDocument();       // 날이 넘어가면 날짜도
});

test("오래 걸린 항목: 일한 시간 순, 누르면 onJump(순번, 목록의 자리) -- 하나뿐이면 그리지 않는다", async () => {
  const { onJump, unmount } = renderCard(timing(DONE), "Completed");
  const list = await screen.findByRole("region", { name: "오래 걸린 항목" });
  const rows = within(list).getAllByRole("button");
  expect(rows[0]).toHaveAccessibleName("항목 150 proj/slow — 7분 50초 (사전 점검 10초, 미리보기 1분, 실행 6분 40초) — 목록에서 펼치기");
  expect(rows[0]).toHaveAttribute("title", "s1:proj/slow → s2:bak/slow");
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(rows[0]);
  expect(onJump).toHaveBeenCalledWith(150, 130);
  unmount();
  renderCard(timing({ ...DONE, slowest: [timing().slowest[0]] }), "Completed");
  await screen.findByRole("region", { name: "소요 시간" });
  expect(screen.queryByRole("region", { name: "오래 걸린 항목" })).toBeNull();
});

test("오래 걸린 항목의 「째」는 일한 시간이 늘고 있을 때만 -- 확인·차례를 기다리는 항목에는 붙지 않는다", async () => {
  const [a, b] = timing().slowest;
  renderCard(timing({ slowest: [a, { ...b, live: true, work_s: 50, phases: { preview: 50, confirm: 200 } }] }));
  const rows = within(await screen.findByRole("region", { name: "오래 걸린 항목" })).getAllByRole("button");
  expect(rows[0]).toHaveTextContent(/초째$/);
  await act(() => vi.advanceTimersByTimeAsync(3_000));
  expect(rows[1]).toHaveTextContent(/50초$/);
});

test("표로 보기: 같은 사실을 표로(칸은 글자만)", async () => {
  renderCard(timing(DONE), "Completed");
  await screen.findByRole("region", { name: "소요 시간" });
  await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(screen.getByRole("button", { name: "표로 보기" }));
  const table = screen.getByRole("table", { name: "단계별 소요 시간" });
  expect(within(table).getAllByRole("columnheader").map((h) => h.textContent))
    .toEqual(["단계", "걸린 시간", "거친 작업", "항목당 보통", "가장 오래", "모두 더하면", "시작", "끝"]);
  expect(within(table).getAllByRole("row")[2].textContent).toBe("미리보기실제로 바꾸지 않고 바뀔 내용을 계산한 시간 — 미리보기를 시작하려고 클러스터에 자리가 나기를 기다린 시간도 들어갑니다"
      + "1분 40초3개1분1분 10초 · 항목 03분19:00:1219:01:52");
  expect(within(screen.getByRole("table", { name: "오래 걸린 항목" })).getAllByRole("row")[1].textContent)
    .toBe("150s1:proj/slow → s2:bak/slow7분 50초10초1분6분 40초10분");        // 점검 + 미리보기 + 실행 = 일한 시간
  expect(screen.queryByRole("region", { name: "단계별 흐름" })).toBeNull();
  for (const t of screen.getAllByRole("table")) expect(within(t).queryAllByRole("button")).toHaveLength(0);
});

test("시작한 작업이 없거나 옛 파드(view 를 모른다)면 카드를 그리지 않는다", async () => {
  for (const json of [timing({ attempts: 0, live: 0, phases: [], slowest: [], started_at: null }), { batch_id: "b1", items: [] }]) {
    const { container, unmount } = renderCard(json);
    await act(() => vi.advanceTimersByTimeAsync(50));
    expect(container).toBeEmptyDOMElement();
    unmount();
  }
});

// --- 항목 펼침 ---
const item = (over: Partial<BatchItem> = {}): BatchItem => ({
  seq: 0, payload: { storage: "s1", target: "a" }, status: "Materialized", request_id: "r0", reason_code: null, request_state: "Planned",
  request_created_at: "2026-12-15T10:00:00Z", completed_at: null, ...over });
const job = (state: string, tr: [string, string][], over: Record<string, unknown> = {}) => ({
  job_id: "j0", request_id: "r0", operation: "sync", state, created_at: "2026-12-15T10:00:01Z", exec_submitted_at: null,
  sched_wait_seconds: null, transitions: tr.map(([to_state, t]) => ({ from_state: null, to_state, at: `2026-12-15T10:${t}Z`, actor: "t" })),
  ...over });
function renderItem(it: BatchItem, jobs: () => unknown[], batchStatus = "Running") {
  server.use(http.get("/api/user/requests/r0/jobs", () => HttpResponse.json(jobs() as never)));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return { qc, ...render(<QueryClientProvider client={qc}><ItemTiming it={it} batchId="b1" batchStatus={batchStatus} /></QueryClientProvider>) };
}
const steps = () => within(screen.getByRole("list", { name: "단계별 소요 시간" })).getAllByRole("listitem").map((li) => li.textContent);

test("진행 중인 항목: 지금 단계와 걸린 시간이 1초마다 늘고, 다음 단계로 넘어가면 따라간다", async () => {
  let jobs = [job("PreviewRunning", [["Preflight", "00:05"], ["PreviewRunning", "00:15"]])];
  renderItem(item(), () => jobs);
  expect(await screen.findByText("지금 미리보기 중")).toBeInTheDocument();
  expect(steps()).toEqual(["시작 대기5초", "사전 점검10초", expect.stringMatching(/^미리보기9분 4[5-7]초째$/)]);
  expect(screen.getByText("2026-12-15 19:00:00 시작")).toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(10_000));
  expect(steps()[2]).toMatch(/^미리보기9분 5[5-7]초째$/);
  expect(screen.getByText(/^10분 1\d초째$/)).toBeInTheDocument();
  jobs = [job("Running", [["Preflight", "00:05"], ["PreviewRunning", "00:15"], ["ConfirmPending", "10:05"], ["Executing", "10:06"]],
              { exec_submitted_at: "2026-12-15T10:10:08Z", sched_wait_seconds: 2 })];
  await act(() => vi.advanceTimersByTimeAsync(3_000));
  await screen.findByText("지금 실행 중");
  expect(steps().slice(2, 6)).toEqual(["미리보기9분 50초", "확인·차례 대기1초", "실행 직전 재점검2초", "Volcano 대기2초"]);
});

test("끝난 항목: 「째」 없이 시작 → 끝과 단계별 시간", async () => {
  renderItem(item({ status: "Succeeded", request_state: "Succeeded", completed_at: "2026-12-15T10:03:00Z" }), () => [
    job("Succeeded", [["Preflight", "00:05"], ["Running", "00:20"], ["Succeeded", "03:00"]],
        { exec_submitted_at: "2026-12-15T10:00:20Z", sched_wait_seconds: 0 })]);
  expect(await screen.findByText("3분")).toBeInTheDocument();
  expect(screen.getByText("2026-12-15 19:00:00 시작 → 19:03:00 끝")).toBeInTheDocument();
  expect(steps()).toEqual(["시작 대기5초", "사전 점검15초", "Volcano 대기0초", "실행2분 40초"]);
  expect(screen.getByRole("img", { name: "단계별 소요 시간: 시작 대기 5초, 사전 점검 15초, Volcano 대기 0초, 실행 2분 40초" }).children)
    .toHaveLength(3);                                                        // 0초 단계는 막대에 그리지 않는다
});

test("잡이 아직 없으면 시작 대기로 세고, 잡이 생기면 바로 이어 본다", async () => {
  let jobs: unknown[] = [];
  renderItem(item({ request_created_at: "2026-12-15T10:09:50Z", request_state: "Pending" }), () => jobs);
  expect(await screen.findByText("지금 시작 대기 중")).toBeInTheDocument();
  jobs = [job("Preflight", [["Preflight", "09:58"]])];
  await act(() => vi.advanceTimersByTimeAsync(3_000));
  expect(await screen.findByText("지금 사전 점검 중")).toBeInTheDocument();
});

test("시작하지 않은 항목: 차례가 저절로 오는지는 배치 상태가 정한다 · 실행하지 않고 끝난 항목은 시간을 지어내지 않는다", async () => {
  const none = { request_id: null, request_state: null, request_created_at: null };
  for (const [item_, batch, text] of [
    ["Queued", "Running", "아직 시작하지 않았습니다 — 앞 항목이 끝나는 대로 차례가 옵니다."],
    ["Queued", "Paused", "아직 시작하지 않았습니다 — 배치가 일시중단돼 있어 재시작해야 차례가 옵니다."],
    ["Queued", "Pausing", "아직 시작하지 않았습니다 — 배치가 일시중단돼 있어 재시작해야 차례가 옵니다."],
    ["Queued", "Completed", "아직 시작하지 않았습니다 — 끝난 배치라 다시 실행해야 시작합니다."],
    ["Cancelled", "Cancelled", "실행하지 않은 항목이라 걸린 시간이 없습니다."]]) {
    const { unmount } = renderItem(item({ ...none, status: item_ }), () => [], batch);
    expect(screen.getByText(text)).toBeInTheDocument();
    unmount();
  }
});

test("일시중단으로 멈춘 항목: 끈 작업이 쓴 시간과, 재시작하면 처음부터 다시 잰다는 사실", async () => {
  renderItem(item({ status: "Stopped", request_state: "Cancelled", completed_at: "2026-12-15T10:03:00Z" }), () => [
    job("Cancelled", [["Preflight", "00:05"], ["PreviewRunning", "00:20"], ["Cancelled", "03:00"]])], "Paused");
  expect(await screen.findByText("3분")).toBeInTheDocument();
  expect(screen.getByText("배치 일시중단으로 멈춘 작업입니다 — 재시작하면 처음부터 다시 잽니다.")).toBeInTheDocument();
});

test("잡이 만들어지기 전에 거부된 항목은 요청의 끝 시각으로, 요청 시각을 안 싣는 옛 파드면 잡을 만든 때부터 잰다", async () => {
  const { unmount } = renderItem(item({ status: "Rejected", request_state: "Rejected", completed_at: "2026-12-15T10:00:03Z" }), () => []);
  expect(await screen.findByText("2026-12-15 19:00:00 시작 → 19:00:03 끝")).toBeInTheDocument();
  expect(steps()).toEqual(["시작 대기3초"]);
  unmount();
  renderItem(item({ request_created_at: undefined, status: "Succeeded", request_state: "Succeeded" }), () => [
    job("Succeeded", [["Preflight", "00:05"], ["Running", "00:20"], ["Succeeded", "03:01"]],
        { exec_submitted_at: "2026-12-15T10:00:20Z", sched_wait_seconds: 1 })]);
  expect(await screen.findByText("3분")).toBeInTheDocument();
});

test("도는 것을 못 본 채 길게 걸려 끝난 실행은 「Volcano 대기 포함」이라고 말한다", async () => {
  renderItem(item({ status: "Succeeded", request_state: "Succeeded" }), () => [
    job("Succeeded", [["Preflight", "00:05"], ["Running", "00:20"], ["Succeeded", "05:20"]], { exec_submitted_at: "2026-12-15T10:00:20Z" })]);
  await screen.findByText("5분 20초");
  expect(steps()[2]).toBe("실행(Volcano 대기 포함)5분");
  // 막대 툴팁도 같은 이름 -- 「실제로 돈 시간」이라고 말하지 않는다
  const bar = screen.getByRole("img", { name: /^단계별 소요 시간/ });
  fireEvent.mouseEnter(bar.children[bar.children.length - 1]);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("실행(Volcano 대기 포함) 5분");
  expect(tip).toHaveTextContent("Volcano 대기)과 실제로 돈 시간을 가르지 못했습니다");
});

test("갱신이 끊기면 1분까지만 이어 세고 그 사실을 말한다 · 요청이 지워졌으면(404) 다시 묻지 않는다", async () => {
  let status = 200, hits = 0;
  server.use(http.get("/api/user/requests/r0/jobs", () => {
    hits += 1;
    return status === 200 ? HttpResponse.json([job("PreviewRunning", [["Preflight", "00:05"], ["PreviewRunning", "00:15"]])] as never)
      : HttpResponse.json({ detail: "x" }, { status }); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><ItemTiming it={item()} batchId="b1" batchStatus="Running" /></QueryClientProvider>);
  await screen.findByText("지금 미리보기 중");
  status = 503;
  await act(() => vi.advanceTimersByTimeAsync(1_200_000));
  expect(screen.getByText(/^11분( \d초)?째$/)).toBeInTheDocument();
  expect(screen.getByText("갱신이 끊겼습니다 — 마지막으로 확인한 상태입니다.")).toBeInTheDocument();
  status = 404;
  await act(() => vi.advanceTimersByTimeAsync(2_500));
  const stopped = hits;
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(hits).toBe(stopped);
});

test("브라우저 시계가 서버와 크게 어긋나면 서버 시각으로 잰다(소요 시간 응답의 as_of)", async () => {
  const { qc } = renderItem(item(), () => [job("PreviewRunning", [["Preflight", "00:05"], ["PreviewRunning", "00:15"]])]);
  // 서버는 10:20:00, 이 브라우저는 10:10:00 -- 10분 뒤처졌다
  act(() => { qc.setQueryData(["batch", "b1", "timing"], { ...timing(), as_of: "2026-12-15T10:20:00Z" }); });
  await act(() => vi.advanceTimersByTimeAsync(2_000));
  expect(screen.getByText(/^20분( \d초)?째$/)).toBeInTheDocument();
});

test("브라우저 시계가 2~4초 어긋나도 시간이 거꾸로 가지 않는다(서버 시각의 초 절사로 잴 때마다 흔들린다)", async () => {
  const { qc } = renderItem(item(), () => [job("PreviewRunning", [["Preflight", "00:05"], ["PreviewRunning", "00:15"]])]);
  await screen.findByText("지금 미리보기 중");
  const shown: number[] = [];
  for (let i = 0; i < 40; i += 1) {
    // 서버가 3.4초 앞선다 -- 응답은 0.2~0.9초 늦게 오고 초 아래는 버린다
    const server_ = Date.now() + 3_400 - 200 - (i % 8) * 100;
    if (i % 4 === 0) act(() => { qc.setQueryData(["batch", "b1", "timing"],
                                                 { ...timing(), as_of: new Date(Math.floor(server_ / 1000) * 1000).toISOString() }); });
    await act(() => vi.advanceTimersByTimeAsync(1_030));
    const m = /^(\d+)분(?: (\d+)초)?째$/.exec(document.querySelector("p span")!.textContent!)!;
    shown.push(Number(m[1]) * 60 + Number(m[2] ?? 0));
  }
  expect(shown.every((x, i) => i === 0 || (x >= shown[i - 1] && x - shown[i - 1] <= 4))).toBe(true);
});

// --- BatchDetail 연결 ---
function Loc() { return <p data-testid="loc">{useLocation().search}</p>; }
// 앞의 20개를 지운 160개짜리 목록 -- 순번 150 은 130번째(2쪽), 순번 110 은 90번째(1쪽)다. 쪽은 순번이 아니라 자리로 고른다.
function renderDetail(url: string, gate?: Promise<void>) {
  const items = Array.from({ length: 160 }, (_, n) => n + 20).map((i) => item({
    seq: i, request_id: `r${i}`, status: "Succeeded", request_state: "Succeeded", completed_at: "2026-12-15T10:03:00Z",
    payload: { source_storage: "s1", source: `proj/${i}`, destination_storage: "s2", destination: `bak/${i}` } }));
  const [a, b] = timing(DONE).slowest;
  server.use(http.get("/api/admin/batches/b1", async ({ request }) => {
    const u = new URL(request.url);
    const view = u.searchParams.get("view");
    if (view === "timing") return HttpResponse.json(timing({ ...DONE, slowest: [a, { ...b, seq: 110, index: 90 }] }) as never);
    if (view === "reasons") return HttpResponse.json({ detail: "x" }, { status: 422 });
    if (view === "summary") {
      return HttpResponse.json({ batch_id: "b1", operation: "sync", status: "Completed", max_concurrency: 1, item_count: 160,
        succeeded_count: 160, failed_count: 0, note: null, created_at: "2026-12-15T10:00:00Z", options: {}, storage: null, item_total: 160,
        status_counts: { Queued: 0, Materialized: 0, Succeeded: 160, Failed: 0, Rejected: 0, Cancelled: 0 },
        first_payload: items[0].payload, executing_count: null, direct_tools: null });
    }
    const q = u.searchParams.get("q") ?? "";
    const off = Number(u.searchParams.get("offset") ?? 0);
    if (off > 0) await gate;
    const hits = items.filter((it) => String(it.payload.source).includes(q));
    return HttpResponse.json({ total: hits.length, offset: off, limit: 100, items: hits.slice(off, off + 100),
                               filters: { q, status: u.searchParams.get("status"), reason: u.searchParams.get("reason") } } as never);
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={[url]}>
    <Routes><Route path="/admin/batches/:batchId" element={<><BatchDetail /><Loc /></>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}
const slowRows = async () => within(await screen.findByRole("region", { name: "오래 걸린 항목" })).getAllByRole("button");

test("BatchDetail: 오래 걸린 항목을 누르면 거르기를 풀고 그 항목이 있는 쪽에서 펼친다 · 포커스도 그 행으로", async () => {
  renderDetail("/admin/batches/b1?q=proj/7&status=Succeeded&reason=x");
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  const slow = await slowRows();
  expect(await screen.findByRole("button", { name: "항목 70 상세" })).toBeInTheDocument();
  await user.click(slow[0]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?page=2"));
  const row = await screen.findByRole("button", { name: "항목 150 상세" });
  await waitFor(() => expect(row).toHaveFocus());
  expect(row).toHaveAttribute("aria-expanded", "true");
  expect(screen.getAllByRole("heading", { name: "소요 시간" })).toHaveLength(2);      // 카드 + 펼친 항목
  await user.click(slow[1]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe(""));
  await waitFor(() => expect(screen.getByRole("button", { name: "항목 110 상세" })).toHaveFocus());
});

test("BatchDetail: 옮겨 가는 사이 사람이 쪽을 바꾸면 그만둔다 -- 나중에 그 쪽에 가도 화면과 포커스가 튀지 않는다", async () => {
  let open = () => {};
  renderDetail("/admin/batches/b1", new Promise<void>((res) => { open = res; }));
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  await screen.findByRole("button", { name: "항목 20 상세" });
  await user.click((await slowRows())[0]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?page=2"));
  const pager = screen.getByRole("navigation", { name: "항목 쪽" });
  await user.click(within(pager).getByRole("button", { name: /이전/ }));
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe(""));
  open();
  await user.click(within(pager).getByRole("button", { name: /다음/ }));
  const row = await screen.findByRole("button", { name: "항목 150 상세" });
  await act(() => vi.advanceTimersByTimeAsync(200));
  expect(row).not.toHaveFocus();
});
