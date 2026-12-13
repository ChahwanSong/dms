// 배치 일시중단으로 꺼진 자식(2026-12-12)의 화면 표기: 작업 목록·요청 상세(배너·잡 카드·단계 줄)가 모두 「Stopped」·「멈춤」(중립색)이고
// 다음 할 일은 배치다. DB 상태는 Cancelled 라 서버 불리언(stopped_by_pause)을 읽지 않으면 빨간 「Cancelled」로 보인다.
import { render, screen, within } from "@testing-library/react";
import { QueryClientProvider, QueryClient } from "@tanstack/react-query";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { beforeAll, afterAll, afterEach, test, expect } from "vitest";
import { JobsList } from "./JobsList";
import { RequestDetail } from "./RequestDetail";

const BID = "b".repeat(32);
const RID = "a".repeat(32);
const at = (sec: number) => `2026-12-12T03:15:${String(sec).padStart(2, "0")}Z`;
const tr = (from: string | null, to: string, sec: number, extra: object = {}) => ({ from_state: from, to_state: to, at: at(sec), ...extra });
const REASON = "stopped_by_batch_pause";
const REQ = {
  request_id: RID, operation: "sync", requester_id: "ops", resource_key: "k", priority: "mid", state: "Cancelled",
  created_at: at(0), updated_at: at(40), payload: {}, batch_id: BID, batch_exists: true, batch_name: "이관",
  reason_code: REASON, stopped_by_pause: true,
  transitions: [tr(null, "Pending", 0), tr("Pending", "Planned", 2), tr("Planned", "Cancelled", 40, { reason_code: REASON })],
};
const JOB = {
  job_id: "j1", request_id: RID, operation: "sync", state: "Cancelled", reason_code: REASON,
  preview_fingerprint: null, preview_expires_at: null, result_summary: null, artifact_uri: null, phase_refs: { preflight: "a", preview: "b" },
  transitions: [tr(null, "Pending", 0), tr("Pending", "Preflight", 2), tr("Preflight", "PreviewRunning", 7),
    tr("PreviewRunning", "ConfirmPending", 17), tr("ConfirmPending", "Cancelled", 30, { reason_code: REASON })],
};
let role = "admin";
const server = setupServer(
  http.get("/api/user/storages", () => HttpResponse.json([])),
  http.get("/api/admin/request-purges", () => HttpResponse.json({ pending: 0, stalled: 0, oldest_requested_at: null, items: [] })),
  http.get("/api/user/jobs/:jid/artifacts", () => HttpResponse.json({ entries: [], truncated: false })),
  http.get("/api/auth/me", () => HttpResponse.json({ actor: "ops", role })));
beforeAll(() => server.listen());
afterEach(() => { server.resetHandlers(); role = "admin"; });
afterAll(() => server.close());

function renderDetail(req: object) {
  server.use(http.get(`/api/user/requests/${RID}`, () => HttpResponse.json(req)),
    http.get(`/api/user/requests/${RID}/jobs`, () => HttpResponse.json([JOB])));
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[`/jobs/${RID}`]}>
        <Routes><Route path="/jobs/:requestId" element={<RequestDetail />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>);
}
const pills = (text: string) => screen.queryAllByText(text, { exact: true }).filter((el) => el.classList.contains("rounded-full"));

test("요청 상세: 요청·잡 배지 「Stopped」(중립), 단계·관문 줄 「멈춤」, 사유는 적색이 아니고 「배치로 가기」만 있다", async () => {
  renderDetail(REQ);
  expect(await screen.findByRole("heading", { name: "컨펌 전에 배치 일시중단으로 멈췄습니다" })).toBeInTheDocument();
  expect(pills("Stopped")).toHaveLength(2);                       // 요청 1 + 잡 1
  for (const p of pills("Stopped")) expect(p).toHaveClass("bg-canvas");
  expect(pills("Cancelled")).toHaveLength(0);
  expect(screen.getByText("작업 컨펌 · 컨펌 전에 멈춤")).toBeInTheDocument();
  expect(screen.queryByText(/취소됨/)).toBeNull();
  // 배너·단계 행·전이 이력의 사유 글자 모두 -- 실패가 아니다
  const reasons = screen.getAllByText("배치를 일시중단해 멈췄습니다");
  expect(reasons.length).toBeGreaterThanOrEqual(3);
  for (const el of reasons) expect(el).not.toHaveClass("text-bad");
  expect(screen.getByRole("link", { name: "배치로 가기" })).toHaveAttribute("href", `/admin/batches/${BID}`);
  expect(screen.queryByRole("link", { name: "새 작업 제출" })).toBeNull();
});

test("요청 상세: 일반 사용자에겐 관리자 화면(배치 상세) 대신 그 배치의 작업 목록으로", async () => {
  role = "user";
  renderDetail({ ...REQ, batch_exists: undefined });
  const link = await screen.findByRole("link", { name: "이 배치의 작업 보기" });
  expect(link.getAttribute("href")).toContain(`batch=${BID}`);
  expect(screen.queryByRole("link", { name: "배치로 가기" })).toBeNull();
});

test("중단 뒤 배치를 취소한 자식(stopped_by_pause=false)은 예전 「Cancelled」·「취소됨」 그대로", async () => {
  renderDetail({ ...REQ, stopped_by_pause: false });
  expect(await screen.findByRole("heading", { name: "컨펌 전에 취소되었습니다" })).toBeInTheDocument();
  expect(pills("Cancelled")).toHaveLength(2);
  expect(pills("Stopped")).toHaveLength(0);
  expect(screen.getByText("작업 컨펌 · 컨펌 전에 취소됨")).toBeInTheDocument();
});

test("작업 목록: 꺼진 자식은 「Stopped」(중립), 사람이 취소한 작업은 「Cancelled」(적색), 막힌 배치의 사유는 「배치 일시중단」", async () => {
  const base = { operation: "sync", requester_id: "ops", resource_key: "k", priority: "mid", created_at: at(0), updated_at: at(40),
    payload: { source_storage: "s1", source: "a", destination_storage: "s1", destination: "b" } };
  server.use(http.get("/api/user/requests", () => HttpResponse.json([
    { ...base, request_id: RID, state: "Cancelled", commit_order: 2, batch_id: BID, batch_exists: true, batch_name: "이관", batch_status: "Paused",
      batch_request_count: 1, batch_live_request_count: 0, batch_succeeded_scan_count: 0, batch_request_count_limit: 50000,
      batch_item_count_limit: 10000, stopped_by_pause: true },
    { ...base, request_id: "c".repeat(32), state: "Cancelled", commit_order: 1 },      // 옛 서버·단건: 키 없음
  ])));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><JobsList /></MemoryRouter>
    </QueryClientProvider>);
  const stopped = (await screen.findByText(RID, { exact: false })).closest("tr")!;
  const pill = within(stopped).getByText("Stopped", { exact: true });
  expect(pill).toHaveClass("bg-canvas");
  expect(within(stopped).queryByText("Cancelled", { exact: true })).toBeNull();
  const cancelled = screen.getByText("c".repeat(32), { exact: false }).closest("tr")!;
  expect(within(cancelled).getByText("Cancelled", { exact: true })).toHaveClass("bg-badbg");
  // 배치 칸 둘째 줄(왜 못 고르나) -- 보이는 짧은 사유 + 낭독기용 처방
  const why = document.getElementById(`batch-why-${RID}`)!;
  expect(why.childNodes[0].textContent).toBe("배치 일시중단");
  expect(why).toHaveAttribute("title", "일시중단한 배치입니다 — 배치 상세에서 재시작하거나 취소한 뒤 끝나면 배치 단위로 삭제하세요");
  expect(within(stopped).getByRole("checkbox")).toBeDisabled();
});
