// 배치 상세의 미리보기 생략(2026-12-08 사용자 요청 「미리보기도 skip 하는 기능」 -- 설계 §7-3·§7-4): 머리 배지 · 실행 설정 「실행 확인」
// 세 번째 값 · 배너 세 경우(Previewing + 생략 유효 → 「실행 준비 중」 / 보류 → 「이번 회차는 … 미리보기를 거칩니다」 / Running → 「확인된
// 항목은…」 대신 생략 문장) · 브레이크 둘(확인 창 -- rm 의 「미리보기 생략 끄기」는 미리보기 뒤 자동 삭제임을 빨간 글씨로, 파괴적 배치에
// 스케줄이 있으면 일시정지 문장) · 항목 추가·CSV 교체·재실행 문구 · 실행 설정 창의 자식 체크(바꿨을 때만 싣기, 넘겨받기 동의).
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, expect, test } from "vitest";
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

const SYNC_ITEM = { seq: 0, payload: { source_storage: "s1", source: "a", destination_storage: "s2", destination: "b" },
                    status: "Materialized", request_id: "r1", reason_code: null };
const RM_ITEM = { seq: 0, payload: { storage: "s1", target: "old/a" }, status: "Materialized", request_id: "r1",
                  reason_code: null };
const DAILY = { schedule_id: "sch1", kind: "daily", spec: { hour: 2, minute: 0 }, enabled: true,
                next_run_at: "2026-11-16T17:00:00Z", last_outcome: null, last_reason_code: null, paused_reason_code: null };
// 옛 파드 모양(전체 응답 -- headerOf 가 items 에서 머리를 파생한다). 생략 배치는 서버 불변식대로 자동 실행도 같은 사람이다.
const batch = (over: Record<string, unknown> = {}) => ({
  batch_id: "b1", operation: "sync", status: "Running", max_concurrency: 2, item_count: 1, succeeded_count: 0,
  failed_count: 0, note: null, created_at: "", options: {}, auto_confirm: true, auto_confirm_by: "mason",
  auto_confirm_hold: null, skip_preview: true, skip_preview_by: "mason", skip_preview_hold: null, schedule: null,
  items: [over.operation === "rm" ? RM_ITEM : SYNC_ITEM], ...over });

function renderBatch(over: Record<string, unknown> = {}) {
  server.use(http.get("/api/admin/batches/b1", () => HttpResponse.json(batch(over))));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail />} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}

test("머리 배지: 자동 실행 배지 대신 「미리보기 생략(켠 사람)」 -- rm 은 빨강 「사전 점검 뒤 확인 없이 삭제」, 실행 설정은 세 번째 값", async () => {
  const view = renderBatch();
  expect(await screen.findByText("미리보기 생략 (켠 사람 mason)")).toHaveClass("text-accent");
  expect(screen.queryByText("자동 실행 (켠 사람 mason)")).toBeNull();
  await userEvent.click(screen.getByText("실행 설정"));
  expect(screen.getByText("실행 확인").nextElementSibling).toHaveTextContent(
    "미리보기 없이 — 사전 점검 뒤 곧바로 실행 (켠 사람 mason)");
  view.unmount();
  renderBatch({ operation: "rm", options: { recursive: true } });
  expect(await screen.findByText("미리보기 생략 — 사전 점검 뒤 확인 없이 삭제 (켠 사람 mason)")).toHaveClass("text-bad");
  await userEvent.click(screen.getByText("실행 설정"));
  const dd = screen.getByText("실행 확인").nextElementSibling!;
  expect(dd).toHaveTextContent("미리보기 없이 — 사전 점검 뒤 곧바로 삭제 (켠 사람 mason)");
  expect(dd).toHaveClass("text-bad");
});

test("Previewing + 생략 유효: 「실행 준비 중」 배너 -- 자동 실행 배너(「자동 실행 끄기」를 누르세요)는 없다", async () => {
  const view = renderBatch({ status: "Previewing", items: [{ ...SYNC_ITEM, status: "Queued", request_id: null }] });
  expect(await screen.findByText(/^실행 준비 중 — 미리보기 생략이 켜져 있어 곧 사전 점검 뒤 바로 실행\(root\)됩니다/))
    .toBeInTheDocument();
  expect(screen.queryByText(/항목별 미리보기\(dry-run\) 중입니다/)).toBeNull();
  expect(screen.queryByText(/「자동 실행 끄기」를 누르세요/)).toBeNull();
  view.unmount();
  renderBatch({ status: "Previewing", operation: "rm", options: { recursive: true } });
  const p = await screen.findByText(/^실행 준비 중 — 미리보기 생략이 켜져 있어 곧 사전 점검 뒤 바로 삭제\(root\)됩니다/);
  expect(p).toHaveClass("text-bad");
  // 넘김이 막힌 상태(미리보기 중인 자식이 있다)에선 orchestrator 가 그 회차의 남은 Queued 를 모두 Previewing 에서 만든다 -- 「그
  // 항목만」이 아니라 「남은 항목도 모두」(리뷰).
  expect(p).toHaveTextContent("이미 미리보기를 거치는 항목이 있으면 이번 회차의 남은 항목도 모두 미리보기를 거친 뒤 자동 삭제됩니다.");
  expect(p).not.toHaveTextContent("그 항목은 미리보기 뒤");
});

// 사유 문장을 담은 문단 수(같은 사유를 두 번 말하지 않는지 -- d54 실증 nit ②).
const paragraphsWith = (text: string) =>
  screen.queryAllByText((_, el) => el?.tagName === "P" && (el.textContent ?? "").includes(text));

test("Previewing·PreviewReady + 생략 보류가 자동 확인 보류와 같은 사유: 한 문장으로 -- 둘 다 보류라는 사실과 사유를 한 번만(d54 실증 nit ②)", async () => {
  // 서버 skip_preview_hold 의 4단계는 auto_confirm_hold 그대로라 같은 사유가 주황 줄과 자동 실행 배너·상자에 두 번 찍혔다.
  const notPriv = REASON_MESSAGES.auto_confirm_not_privileged;
  const view = renderBatch({ status: "Previewing", skip_preview_hold: "auto_confirm_not_privileged",
                             auto_confirm_hold: "auto_confirm_not_privileged" });
  const p = await screen.findByText(/^항목별 미리보기\(dry-run\) 중입니다 — 미리보기 생략과 자동 실행이 켜져 있지만 둘 다 보류될 상태라/);
  expect(p).toHaveTextContent(`이번 회차는 미리보기를 거치고 끝나면 「배치 확인」을 눌러야 실행됩니다: ${notPriv}`);
  expect(p).toHaveClass("text-attn");                                  // 주황 줄을 대신한다
  expect(screen.queryByText(/^이번 회차는 미리보기 생략이 보류돼/)).toBeNull();
  expect(screen.queryByText(/자동 실행이 켜져 있지만 지금은 보류될 상태라/)).toBeNull();
  expect(screen.queryByText(/^실행 준비 중/)).toBeNull();
  expect(paragraphsWith(notPriv)).toHaveLength(1);
  view.unmount();
  const v2 = renderBatch({ status: "Previewing", operation: "rm", options: { recursive: true },
                           skip_preview_hold: "auto_confirm_not_privileged", auto_confirm_hold: "auto_confirm_not_privileged" });
  expect(await screen.findByText(/둘 다 보류될 상태라/)).toHaveTextContent("끝나면 「배치 확인」을 눌러야 삭제됩니다: ");
  v2.unmount();
  const notAdmin = REASON_MESSAGES.auto_confirm_not_admin;
  renderBatch({ status: "PreviewReady", skip_preview_hold: "auto_confirm_not_admin", auto_confirm_hold: "auto_confirm_not_admin" });
  expect(await screen.findByRole("status"))
    .toHaveTextContent(`이번 회차는 미리보기 생략과 자동 실행이 보류됐습니다 — ${notAdmin}`);
  expect(screen.queryByText(/^이번 회차는 미리보기 생략이 보류돼/)).toBeNull();
  expect(paragraphsWith(notAdmin)).toHaveLength(1);
});

test("Previewing·PreviewReady + 생략 보류의 사유가 자동 확인 보류와 다르면: 자동 실행 배너·상자는 그대로, 「이번 회차는 미리보기 생략이 보류돼 미리보기를 거칩니다: 사유」를 덧붙인다", async () => {
  // 생략 고유 사유(켠 사람 불일치 -- 자동 확인은 그 사람으로 따로 판정된다)와 자동 확인 보류가 갈리는 경우.
  const skipWhy = REASON_MESSAGES.skip_preview_without_auto_confirm;
  const view = renderBatch({ status: "Previewing", auto_confirm_by: "ops2", skip_preview_hold: "skip_preview_without_auto_confirm",
                             auto_confirm_hold: "auto_confirm_not_admin" });
  expect(await screen.findByText(/자동 실행이 켜져 있지만 지금은 보류될 상태라/))
    .toHaveTextContent(REASON_MESSAGES.auto_confirm_not_admin);
  expect(screen.getByText(`이번 회차는 미리보기 생략이 보류돼 미리보기를 거칩니다: ${skipWhy}`)).toHaveClass("text-attn");
  expect(screen.queryByText(/둘 다 보류될 상태라/)).toBeNull();
  view.unmount();
  const v2 = renderBatch({ status: "PreviewReady", auto_confirm_by: "ops2", skip_preview_hold: "skip_preview_without_auto_confirm",
                           auto_confirm_hold: "auto_confirm_not_admin" });
  expect(await screen.findByRole("status"))
    .toHaveTextContent(`자동 실행이 보류됐습니다 — ${REASON_MESSAGES.auto_confirm_not_admin}`);
  expect(screen.getByText(`이번 회차는 미리보기 생략이 보류돼 미리보기를 거칩니다: ${skipWhy}`)).toBeInTheDocument();
  v2.unmount();
  // 자동 확인은 보류가 아닌데 생략만 보류(생략 고유 사유): 상자는 「곧 자동 실행」, 주황 줄이 생략 보류를 말한다.
  renderBatch({ status: "PreviewReady", auto_confirm_by: "ops2", skip_preview_hold: "skip_preview_without_auto_confirm",
                auto_confirm_hold: null });
  expect(await screen.findByRole("status")).toHaveTextContent("미리보기가 끝났습니다 — 자동 실행이 켜져 있어 곧");
  expect(screen.getByText(`이번 회차는 미리보기 생략이 보류돼 미리보기를 거칩니다: ${skipWhy}`)).toBeInTheDocument();
});

test("Running + 생략: 「확인된 항목은…」 대신 「미리보기 생략 — 항목마다 사전 점검이 끝나면 …(동시 N개)」, 보류면 「남은 항목은 미리보기를 거칩니다」", async () => {
  const view = renderBatch({ operation: "rm", options: { recursive: true } });
  const p = await screen.findByText("미리보기 생략 — 항목마다 사전 점검이 끝나면 미리보기·확인 없이 삭제됩니다(동시 2개).");
  expect(p).toHaveClass("text-bad");
  expect(screen.queryByText(/확인된 항목은 동시 실행 상한/)).toBeNull();
  view.unmount();
  renderBatch({ skip_preview_hold: "skip_preview_without_auto_confirm" });
  expect(await screen.findByText(/^미리보기 생략 보류 — 남은 항목은 미리보기를 거칩니다: /)).toBeInTheDocument();
  expect(screen.queryByText(/확인된 항목은 동시 실행 상한/)).toBeNull();
});

test("rm 브레이크 「미리보기 생략 끄기」: 확인 창이 미리보기 뒤 **자동 삭제**를 빨간 글씨로 말하고, 「끄기」가 :skip-preview-off", async () => {
  let off = 0;
  server.use(http.post("/api/admin/batches/b1:skip-preview-off", () => {
    off += 1; return HttpResponse.json(batch({ operation: "rm", skip_preview: false, skip_preview_by: null })); }));
  renderBatch({ operation: "rm", options: { recursive: true } });
  await userEvent.click(await screen.findByRole("button", { name: "미리보기 생략 끄기" }));
  const dlg = await screen.findByRole("dialog", { name: "미리보기 생략 끄기" });
  expect(dlg).toHaveTextContent("이미 실행 중인 항목은 끝까지 돕니다. 사전 점검 중·대기 중인 항목은 미리보기를 거칩니다.");
  expect(within(dlg).getByText("미리보기가 끝나면 자동으로 삭제됩니다")).toHaveClass("text-bad");
  expect(dlg).toHaveTextContent("결과를 보고 직접 확인하려면 「자동 실행 끄기」를 누르세요.");
  expect(dlg).not.toHaveTextContent("스케줄은 다음 회차에 일시정지됩니다");          // 스케줄 없음
  expect(off).toBe(0);                                                          // 여는 것만으로는 보내지 않는다
  await userEvent.click(within(dlg).getByRole("button", { name: "끄기" }));
  await waitFor(() => expect(off).toBe(1));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "미리보기 생략 끄기" })).toBeNull());
});

test("생략 배치의 「자동 실행 끄기」도 확인 창(둘 다 끈다) -- 「끄기」가 :auto-confirm-off, 파괴적 배치에 스케줄이 있으면 일시정지 문장", async () => {
  let off = 0;
  server.use(http.post("/api/admin/batches/b1:auto-confirm-off", () => {
    off += 1; return HttpResponse.json(batch({ auto_confirm: false, skip_preview: false })); }));
  renderBatch({ options: { delete: true }, schedule: DAILY });
  await userEvent.click(await screen.findByRole("button", { name: "자동 실행 끄기" }));
  const dlg = await screen.findByRole("dialog", { name: "자동 실행 끄기" });
  expect(dlg).toHaveTextContent("이미 실행 중인 항목은 끝까지 돕니다. 남은 항목은 미리보기 뒤 「배치 확인」을 기다립니다");
  expect(dlg).toHaveTextContent("스케줄은 다음 회차에 일시정지됩니다 — 스케줄 화면에서 다시 켜세요.");
  await userEvent.click(within(dlg).getByRole("button", { name: "끄기" }));
  await waitFor(() => expect(off).toBe(1));
  // 「미리보기 생략 끄기」 창에도 같은 스케줄 문장, sync 의 결과는 「자동으로 실행」(빨강 아님)
  await userEvent.click(screen.getByRole("button", { name: "미리보기 생략 끄기" }));
  const d2 = await screen.findByRole("dialog", { name: "미리보기 생략 끄기" });
  expect(within(d2).getByText("미리보기가 끝나면 자동으로 실행됩니다")).not.toHaveClass("text-bad");
  expect(d2).toHaveTextContent("스케줄은 다음 회차에 일시정지됩니다");
});

test("생략만 남은 변조·옛 행(자동 실행 꺼짐): 「미리보기 생략 끄기」만 -- 확인 창은 「배치 확인」을 기다린다고 말한다", async () => {
  renderBatch({ auto_confirm: false, auto_confirm_by: null, skip_preview_hold: "skip_preview_without_auto_confirm" });
  await userEvent.click(await screen.findByRole("button", { name: "미리보기 생략 끄기" }));
  expect(screen.queryByRole("button", { name: "자동 실행 끄기" })).toBeNull();
  const dlg = await screen.findByRole("dialog", { name: "미리보기 생략 끄기" });
  expect(dlg).toHaveTextContent("남은 항목은 미리보기 뒤 「배치 확인」을 기다립니다.");
  expect(dlg).not.toHaveTextContent("자동으로 실행됩니다");
});

test("끝난 생략 배치: 재실행 경고는 「미리보기 없이 곧바로」, 브레이크 대신 실행 설정 변경 -- 항목 추가·CSV 교체 문구도 생략", async () => {
  renderBatch({ status: "Completed", operation: "rm", options: { recursive: true }, schedule: DAILY,
                items: [{ ...RM_ITEM, status: "Succeeded" }] });
  const warn = await screen.findByText(/재실행하거나 항목을 추가하면 미리보기 없이 사전 점검 뒤 곧바로 삭제\(root\)됩니다/);
  expect(warn).toHaveClass("text-bad");
  expect(screen.queryByText(/미리보기가 끝나는 즉시 「배치 확인」 없이 삭제/)).toBeNull();
  expect(screen.queryByRole("button", { name: "미리보기 생략 끄기" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "항목 추가" }));
  const add = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(add).toHaveTextContent("미리보기 생략 배치입니다 — 추가한 경로는 미리보기 없이 사전 점검 뒤 곧바로 삭제(root)됩니다 — 되돌릴 수 없습니다.");
  expect(add).not.toHaveTextContent("자동 실행이 켜진 배치입니다");
  await userEvent.click(within(add).getByRole("button", { name: "닫기" }));
  await userEvent.click(screen.getByRole("button", { name: "CSV로 전체 교체" }));
  const rep = await screen.findByRole("dialog", { name: "CSV로 전체 교체" });
  expect(within(rep).getByRole("note", { name: "삭제 경로 교체" }))
    .toHaveTextContent("미리보기 생략이 켜져 있어 다음 재실행에서 미리보기 없이 사전 점검이 끝나는 즉시");
  expect(within(rep).getByRole("note", { name: "스케줄 일시정지" }))
    .toHaveTextContent("이 배치의 스케줄은 배치가 바뀌어 다음 회차에 일시정지됩니다");
});

test("진행 중 sync 생략 배치의 항목 추가: 「다시 미리보기 단계로 돌아갑니다」가 아니라 「미리보기 없이 곧바로 실행」", async () => {
  renderBatch();
  await userEvent.click(await screen.findByRole("button", { name: "항목 추가" }));
  const dlg = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(dlg).toHaveTextContent("미리보기 생략 배치입니다 — 추가한 항목은 미리보기 없이 사전 점검 뒤 곧바로 실행(root)됩니다.");
  expect(dlg).not.toHaveTextContent("다시 미리보기 단계로 돌아갑니다");
});

test("진행 중 생략 배치의 생략이 자동 확인 사유로 보류되면 항목 추가는 「자동 실행」이 아니라 사람 확인 -- 생략 고유 사유면 자동 실행 문구 그대로", async () => {
  // auto_confirm_hold 는 Running 에서 계산되지 않는다(null) -- 생략 보류 사유가 auto_confirm_*(켠 사람 강등 등)이면 자동 확인도 보류다.
  const view = renderBatch({ skip_preview_hold: "auto_confirm_not_admin", auto_confirm_hold: null });
  await userEvent.click(await screen.findByRole("button", { name: "항목 추가" }));
  let dlg = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(dlg).not.toHaveTextContent("자동 실행이 켜진 배치입니다");
  expect(dlg).not.toHaveTextContent("미리보기 생략 배치입니다");
  expect(dlg).toHaveTextContent("진행 중인 배치에 추가하면 배치가 다시 미리보기 단계로 돌아갑니다");
  expect(dlg).toHaveTextContent("「배치 확인」을 다시 눌러야 나머지가 실행되며");
  view.unmount();
  // 옵션이 지금 규칙에 어긋나 자동 확인이 보류된 경우(사유가 auto_confirm_* 가 아니어도 auto_confirm_hold 의 값)도 같다.
  const v2 = renderBatch({ skip_preview_hold: "chown_name_not_supported", auto_confirm_hold: null });
  await userEvent.click(await screen.findByRole("button", { name: "항목 추가" }));
  dlg = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(dlg).not.toHaveTextContent("자동 실행이 켜진 배치입니다");
  v2.unmount();
  // 생략 고유 사유(불변식 위반 -- 자동 확인은 따로 판정된다)면 자동 실행 문구는 그대로다.
  renderBatch({ skip_preview_hold: "skip_preview_without_auto_confirm", auto_confirm_hold: null });
  await userEvent.click(await screen.findByRole("button", { name: "항목 추가" }));
  dlg = await screen.findByRole("dialog", { name: "항목 추가" });
  expect(dlg).toHaveTextContent("자동 실행이 켜진 배치입니다 — 추가한 항목도 미리보기가 끝나면 「배치 확인」 없이 실행(root)됩니다.");
});

test("꺼진 스케줄(사람 끄기·자동 일시정지)은 「다음 회차에 일시정지」가 거짓 -- 브레이크 창·CSV 교체 창이 말하지 않는다", async () => {
  // 서버는 enabled 를 bool 로 접지만 옛 모양(INTEGER 0)도 꺼짐이다(scheduleEnabled).
  const OFF = { ...DAILY, enabled: 0, next_run_at: null };
  const view = renderBatch({ options: { delete: true }, schedule: OFF });
  await userEvent.click(await screen.findByRole("button", { name: "자동 실행 끄기" }));
  const dlg = await screen.findByRole("dialog", { name: "자동 실행 끄기" });
  expect(dlg).toHaveTextContent("이미 실행 중인 항목은 끝까지 돕니다.");
  expect(dlg).not.toHaveTextContent("스케줄은 다음 회차에 일시정지됩니다");
  await userEvent.click(within(dlg).getByRole("button", { name: "닫기" }));
  await userEvent.click(screen.getByRole("button", { name: "미리보기 생략 끄기" }));
  expect(await screen.findByRole("dialog", { name: "미리보기 생략 끄기" })).not.toHaveTextContent("스케줄은 다음 회차에 일시정지됩니다");
  view.unmount();
  renderBatch({ status: "Completed", operation: "rm", options: { recursive: true }, schedule: { ...OFF, enabled: false },
                items: [{ ...RM_ITEM, status: "Succeeded" }] });
  await userEvent.click(await screen.findByRole("button", { name: "CSV로 전체 교체" }));
  const rep = await screen.findByRole("dialog", { name: "CSV로 전체 교체" });
  expect(within(rep).getByRole("note", { name: "삭제 경로 교체" })).toBeInTheDocument();
  expect(within(rep).queryByRole("note", { name: "스케줄 일시정지" })).toBeNull();
});

// ---- 실행 설정 변경 창(설계 §7-4) ---------------------------------------------------------------------------------------------

async function openExec(over: Record<string, unknown>) {
  let sent: any = null;
  server.use(http.patch("/api/admin/batches/b1/execution", async ({ request }) => {
    sent = await request.json(); return HttpResponse.json(batch({ status: "Completed" })); }));
  renderBatch({ status: "Completed", ...over });
  await userEvent.click(await screen.findByRole("button", { name: "실행 설정 변경" }));
  const q = within(await screen.findByRole("dialog", { name: "실행 설정 변경" }));
  return { q, sent: () => sent };
}

test("실행 설정: 「미리보기도 건너뛰기」는 자동 실행이 켜졌을 때만 -- 생략만 바꾼 저장은 「변경 없음」으로 잠기지 않고 {skip_preview} 만 싣는다", async () => {
  const { q, sent } = await openExec({ skip_preview: false, skip_preview_by: null, auto_confirm_by: "ops" });
  expect(q.getByLabelText("미리보기 후 자동 실행")).toBeChecked();
  const skip = q.getByLabelText("미리보기도 건너뛰기");
  expect(skip).not.toBeChecked();
  expect(q.getByRole("button", { name: "변경 없음" })).toBeDisabled();
  await userEvent.click(skip);
  expect(q.queryByRole("note", { name: "미리보기 없는 삭제 경고" })).toBeNull();      // 비파괴 sync 는 동의 없음
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent()).not.toBeNull());
  expect(sent().skip_preview).toBe(true);
  for (const k of ["auto_confirm", "acknowledge_skip_preview", "acknowledge_irreversible"]) expect(k in sent()).toBe(false);
});

test("실행 설정: 자동 실행을 끄면 자식 체크가 사라지고 {auto_confirm: false, skip_preview: false}", async () => {
  const { q, sent } = await openExec({});
  expect(q.getByLabelText("미리보기도 건너뛰기")).toBeChecked();
  await userEvent.click(q.getByLabelText("미리보기 후 자동 실행"));
  expect(q.queryByLabelText("미리보기도 건너뛰기")).toBeNull();
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent()).not.toBeNull());
  expect(sent().auto_confirm).toBe(false);
  expect(sent().skip_preview).toBe(false);
});

test("실행 설정 rm: 남이 켠 자동 실행 위에 생략을 켜면(넘겨받기) 빨간 상자 하나·체크 하나가 두 동의를 싣는다", async () => {
  const { q, sent } = await openExec({ operation: "rm", options: { recursive: true }, skip_preview: false,
                                       skip_preview_by: null, auto_confirm_by: "mason", items: [{ ...RM_ITEM, status: "Succeeded" }] });
  await userEvent.click(q.getByLabelText("미리보기도 건너뛰기"));
  const warn = q.getByRole("note", { name: "미리보기 없는 삭제 경고" });
  expect(warn).toHaveClass("text-bad");
  expect(q.getAllByLabelText(/되돌릴 수 없다는 것을 이해했습니다/)).toHaveLength(1);
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.click(q.getByLabelText(/되돌릴 수 없다는 것을 이해했습니다/));
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent()).not.toBeNull());
  expect(sent()).toMatchObject({ skip_preview: true, acknowledge_skip_preview: true, acknowledge_irreversible: true });
  expect("auto_confirm" in sent()).toBe(false);
});

test("실행 설정 rm: 내가 켠 자동 실행 위에 생략을 켜면 「되돌릴 수 없음」 재동의는 싣지 않는다(켤 때 이미 동의) -- 생략 동의만", async () => {
  // 저장하는 관리자(/api/auth/me)를 모르면 넘겨받기로 본다(동의를 더 받는 쪽) -- 그 응답이 착지한 뒤에 누른다.
  let meCalls = 0;
  server.use(http.get("/api/auth/me", () => {
    meCalls += 1; return HttpResponse.json({ actor: "ops", role: "admin", can_run_as_root: true }); }));
  const { q, sent } = await openExec({ operation: "rm", options: { recursive: true }, skip_preview: false,
                                       skip_preview_by: null, auto_confirm_by: "ops", items: [{ ...RM_ITEM, status: "Succeeded" }] });
  await waitFor(() => expect(meCalls).toBeGreaterThan(0));
  await new Promise((r) => setTimeout(r, 0));
  await userEvent.click(q.getByLabelText("미리보기도 건너뛰기"));
  await userEvent.click(q.getByLabelText(/되돌릴 수 없다는 것을 이해했습니다/));
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent()).not.toBeNull());
  expect(sent()).toMatchObject({ skip_preview: true, acknowledge_skip_preview: true });
  expect("acknowledge_irreversible" in sent()).toBe(false);
});

test("실행 설정 rm: skip_preview_by 만 남은 낡은 행은 꺼짐으로 읽는다 -- 부모만 켜면 자동 삭제 동의, 자식까지 켜면 두 동의를 싣는다", async () => {
  // 서버 _skip_preview_change 의 「켜짐」= skip_preview_by 가 auto_confirm_by 와 같음. 낡은 칸을 켜짐으로 읽으면 부모만 켜는 저장이
  // 동의 상자 없이 나가 422 batch_rm_auto_confirm_ack_required 를 받았다(2026-12-08 리뷰).
  const { q, sent } = await openExec({ operation: "rm", options: { recursive: true }, auto_confirm: false, auto_confirm_by: null,
                                       skip_preview: true, skip_preview_by: "ops", items: [{ ...RM_ITEM, status: "Succeeded" }] });
  await userEvent.click(q.getByLabelText("미리보기 후 자동 실행"));
  const skip = q.getByLabelText("미리보기도 건너뛰기");
  expect(skip).not.toBeChecked();
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();         // 자동 삭제 동의 상자(rm 켜기)가 막는다
  await userEvent.click(skip);
  expect(q.getByRole("note", { name: "미리보기 없는 삭제 경고" })).toBeInTheDocument();
  await userEvent.click(q.getByLabelText(/되돌릴 수 없다는 것을 이해했습니다/));
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent()).not.toBeNull());
  expect(sent()).toMatchObject({ auto_confirm: true, skip_preview: true, acknowledge_irreversible: true,
                                 acknowledge_skip_preview: true });
});

test("실행 설정 sync: 자동 실행을 다른 사람이 가진 낡은 생략 칸은 자식 체크가 꺼진 채 열리고, 다른 설정만 바꾸면 skip_preview 를 싣지 않는다", async () => {
  const { q, sent } = await openExec({ auto_confirm_by: "ops", skip_preview: true, skip_preview_by: "mason" });
  expect(q.getByLabelText("미리보기 후 자동 실행")).toBeChecked();
  expect(q.getByLabelText("미리보기도 건너뛰기")).not.toBeChecked();
  await userEvent.click(q.getByLabelText("delete"));
  expect(q.queryByRole("note", { name: "미리보기 없는 삭제 경고" })).toBeNull();   // 생략이 꺼짐이라 동의 없음
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent()).not.toBeNull());
  for (const k of ["skip_preview", "acknowledge_skip_preview", "auto_confirm"]) expect(k in sent()).toBe(false);
  expect(sent().options).toMatchObject({ delete: true });
});

test("실행 설정 sync: 생략이 켜진 채 delete 를 켜면 동의 상자 -- 스케줄이 있으면 생략을 켤 때·끌 때 스케줄 영향을 말한다", async () => {
  const { q, sent } = await openExec({ schedule: DAILY });
  expect(q.queryByRole("note", { name: "스케줄 영향" })).toBeNull();
  await userEvent.click(q.getByLabelText("delete"));
  expect(q.getByRole("note", { name: "미리보기 없는 삭제 경고" })).toHaveTextContent("미러 삭제");
  expect(q.getByRole("button", { name: "저장" })).toBeDisabled();
  await userEvent.click(q.getByLabelText(/되돌릴 수 없다는 것을 이해했습니다/));
  await userEvent.click(q.getByRole("button", { name: "저장" }));
  await waitFor(() => expect(sent()).not.toBeNull());
  expect(sent().options.delete).toBe(true);
  expect(sent().acknowledge_skip_preview).toBe(true);
  expect("skip_preview" in sent()).toBe(false);                                  // 생략 자체는 바꾸지 않았다
});

test("실행 설정 스케줄 문장: 생략을 켜면 「스케줄 회차도 미리보기 없이」(파괴적이면 일시정지), 파괴적 배치에서 끄면 일시정지", async () => {
  const first = await openExec({ operation: "rm", options: { recursive: true }, skip_preview: false, skip_preview_by: null,
                                 auto_confirm_by: "ops", schedule: DAILY, items: [{ ...RM_ITEM, status: "Succeeded" }] });
  await userEvent.click(first.q.getByLabelText("미리보기도 건너뛰기"));
  expect(first.q.getByRole("note", { name: "스케줄 영향" })).toHaveTextContent(
    "스케줄 회차도 미리보기 없이 실행됩니다. 다음 회차에 일시정지됩니다 — 스케줄 화면에서 다시 동의해야 돕니다.");
  await userEvent.click(first.q.getByLabelText("미리보기도 건너뛰기"));
  expect(first.q.queryByRole("note", { name: "스케줄 영향" })).toBeNull();          // 원래대로면 말하지 않는다
});

test("실행 설정 스케줄 문장: 켜진 생략을 파괴적 배치에서 끄면 「스케줄은 다음 회차에 일시정지됩니다」", async () => {
  const { q } = await openExec({ operation: "rm", options: { recursive: true }, schedule: DAILY,
                                 items: [{ ...RM_ITEM, status: "Succeeded" }] });
  await userEvent.click(q.getByLabelText("미리보기도 건너뛰기"));
  expect(q.getByRole("note", { name: "스케줄 영향" })).toHaveTextContent(
    "스케줄은 다음 회차에 일시정지됩니다(배치가 바뀌었습니다) — 스케줄 화면에서 다시 켜세요.");
});

// 꺼진(사람 끄기·자동 일시정지) 스케줄: 다시 켤 때 지금 배치로 새로 동의·지문을 받는다(enable → _arm) -- 일시정지 문장은 거짓이다(리뷰).
const OFF_SCHEDULE = { ...DAILY, enabled: false, next_run_at: null };

test("실행 설정 스케줄 문장: 꺼진 스케줄이면 파괴적 배치에서 생략·자동 실행을 꺼도 일시정지를 말하지 않는다", async () => {
  const { q } = await openExec({ operation: "rm", options: { recursive: true }, schedule: OFF_SCHEDULE,
                                 items: [{ ...RM_ITEM, status: "Succeeded" }] });
  await userEvent.click(q.getByLabelText("미리보기도 건너뛰기"));                     // 켜진 생략을 끈다(파괴적)
  expect(q.queryByRole("note", { name: "스케줄 영향" })).toBeNull();
  await userEvent.click(q.getByLabelText("미리보기 후 자동 실행"));                    // 자동 실행까지 끈다
  expect(q.queryByRole("note", { name: "스케줄 영향" })).toBeNull();
});

test("실행 설정 스케줄 문장: 꺼진 스케줄에서 생략을 켜면 「스케줄을 다시 켜면 회차도 미리보기 없이」만(일시정지 없음)", async () => {
  const { q } = await openExec({ operation: "rm", options: { recursive: true }, skip_preview: false, skip_preview_by: null,
                                 auto_confirm_by: "ops", schedule: OFF_SCHEDULE, items: [{ ...RM_ITEM, status: "Succeeded" }] });
  await userEvent.click(q.getByLabelText("미리보기도 건너뛰기"));
  const note = q.getByRole("note", { name: "스케줄 영향" });
  expect(note).toHaveTextContent("스케줄을 다시 켜면 회차도 미리보기 없이 실행됩니다.");
  expect(note).not.toHaveTextContent("일시정지");
});

test("배치 목록: 생략 배치의 작업 칸은 「자동」 대신 「생략」 -- rm 은 빨강 + 「미리보기·확인 없이 삭제」 제목", async () => {
  server.use(http.get("/api/admin/batches", () => HttpResponse.json([
    { ...batch({ operation: "rm", options: { recursive: true } }), batch_id: "b1" },
    { ...batch(), batch_id: "b2" },
    { ...batch({ skip_preview: false, skip_preview_by: null }), batch_id: "b3" }])));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches"]}>
    <Routes><Route path="/admin/batches" element={<BatchesList />} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  const rm = await screen.findByTitle("미리보기·확인 없이 삭제");
  expect(rm).toHaveTextContent("생략");
  expect(rm).toHaveClass("text-bad");
  expect(screen.getByTitle("미리보기·확인 없이 실행")).toHaveTextContent("생략");
  expect(screen.getAllByTitle("미리보기가 끝나면 「배치 확인」 없이 실행")).toHaveLength(1);   // b3 만 「자동」
});
