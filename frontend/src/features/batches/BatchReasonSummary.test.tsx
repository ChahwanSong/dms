// 배치 사유 요약(2026-12-09 dms-k8s 8086db57·b12f1ce8·b9eaae5a 이식 -- ?view=reasons · BatchReasonSummary)의 화면 계약: 상태 타일·
// 분할 막대·사유 순위 막대·툴팁·표 보기·실패 근거, 그리고 막대를 누르면 항목 목록이 그 상태 + 사유로 걸리는 BatchDetail 연결.
// ssc 배치 상세의 쪽·검색·상태는 URL 이 아니라 화면 상태다 -- 연결 시험은 주소가 아니라 msw 가 받은 view=items 요청의 파라미터와
// 화면의 칩으로 단언한다.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, onTestFinished, test, vi } from "vitest";
import { BatchReasonSummary, pctText, shortReason, statusPartsOf } from "./BatchReasonSummary";
import { BatchDetail } from "./BatchDetail";
import { reasonsOf } from "./batchView";
import type { BatchItem } from "../../lib/types";

const server = setupServer(
  http.get("/api/user/storages", () => HttpResponse.json([])),
  http.get("/api/user/requests/:rid/jobs", () => HttpResponse.json([])),
  // 실행 설정(BatchSettings)이 정책 배치 지정 상한을 읽는다(2026-12-15) -- 빈 목록이면 숫자 경고 없음.
  http.get("/api/admin/policies", () => HttpResponse.json([])));
beforeAll(() => server.listen()); afterEach(() => server.resetHandlers()); afterAll(() => server.close());

// 실제 배치(ssc 「gpu1 전체 sync」 1316 항목, Failed 237)의 모양 -- 사용자 보고의 수 그대로.
const detail = (over: Record<string, unknown> = {}) => ({
  jobs_total: 236, jobs_scanned: 236, jobs_read: 230, aborted: 61, abort_ops: { write: 50, read: 8, other: 3 },
  errnos: { 28: 163, 5: 12, 77: 2 }, ops: { write: 170, copy: 4, unknown: 1 }, tools: { dsync: 200, nsync: 36 },
  capped: false, cap: 5000, legacy_total: 0, legacy_scanned: 0, ...over });
const body = (over: Record<string, unknown> = {}) => ({
  item_total: 1316,
  status_counts: { Queued: 0, Materialized: 0, Succeeded: 1077, Failed: 237, Rejected: 0, Cancelled: 2 },
  groups: [
    { status: "Failed", reason_code: "destination_full", count: 163, seqs: [3, 9, 11, 12, 20] },
    { status: "Failed", reason_code: "tool_aborted", count: 61, seqs: [5] },
    { status: "Failed", reason_code: "sync_items_failed", count: 6, seqs: [7] },
    { status: "Failed", reason_code: "zz_unknown_code", count: 6, seqs: [8] },
    { status: "Failed", reason_code: null, count: 1, seqs: [40] },
    { status: "Cancelled", reason_code: "cancelled_by_batch", count: 2, seqs: [1300, 1301] },
  ],
  groups_omitted: {}, group_cap: 50, failed_detail: detail(), ...over });

function renderSummary(json: Record<string, unknown>, props: Partial<{ activeStatus: string | null; activeReason: string | null }> = {}) {
  server.use(http.get("/api/admin/batches/b1", () => HttpResponse.json(json)));
  const onPick = vi.fn();
  const onClear = vi.fn();
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const r = render(<QueryClientProvider client={qc}>
    <BatchReasonSummary batchId="b1" batchStatus="Completed" activeStatus={props.activeStatus ?? null}
                        activeReason={props.activeReason ?? null} onPick={onPick} onClear={onClear} />
  </QueryClientProvider>);
  return { ...r, onPick, onClear, qc };
}

describe("순수 도우미", () => {
  test("pctText: 분모 0 은 「—」(0/0 은 0% 가 아니다), 0 은 「0%」, 극소는 「<0.1%」, 소수 한 자리", () => {
    expect(pctText(5, 0)).toBe("—");
    expect(pctText(0, 10)).toBe("0%");
    expect(pctText(1, 50000)).toBe("<0.1%");
    expect(pctText(49999, 50000)).toBe(">99.9%");
    expect(pctText(163, 237)).toBe("68.8%");
    expect(pctText(1, 2)).toBe("50%");
    expect(pctText(3, 3)).toBe("100%");
  });
  test("shortReason: 사유 문장의 「 — 」 앞 · null 은 「사유 기록 없음」 · 모르는 코드는 원문", () => {
    expect(shortReason("destination_full")).toBe("목적지 공간 또는 쿼터가 가득 차 항목을 쓰거나 만들지 못했습니다");
    expect(shortReason(null)).toBe("사유 기록 없음");
    expect(shortReason("zz_unknown_code")).toBe("zz_unknown_code");
    // ssc 고유 LDAP 사유(위치 인자 IdentityRejected -- AST 추출기 밖이지만 양쪽 등록)는 원문 코드로 새지 않는다
    expect(shortReason("ldap_identity_not_found")).toBe("LDAP에서 실행 신원 계정을 찾을 수 없습니다");
    // 빈 코드(DB 변조 행)는 빈 글자로 사라지지 않고 그 사실을 말한다
    expect(shortReason("")).toBe("빈 사유 코드");
  });
  test("statusPartsOf: 진행 중 = Queued + Materialized, 알려진 상태 밖은 「기타 상태」로 차이를 말한다", () => {
    const r = reasonsOf(body({ item_total: 10, status_counts: { Queued: 2, Materialized: 1, Succeeded: 4, Failed: 1 } }))!;
    const rows = statusPartsOf(r).map((x) => [x.part.label, x.count]);
    expect(rows).toEqual([["성공", 4], ["실패", 1], ["거부", 0], ["취소", 0], ["진행 중", 3], ["기타 상태", 2]]);
  });
  test("statusPartsOf: 멈춘 항목은 「중단」 조각(「기타 상태」 아님) -- 있을 때만, 일시중단된 배치의 남은 항목은 「대기」 (2026-12-12)", () => {
    const r = reasonsOf(body({ item_total: 9, status_counts: { Queued: 2, Materialized: 0, Stopped: 3, Succeeded: 3, Failed: 1 } }))!;
    const rows = (st?: string) => statusPartsOf(r, st).map((x) => [x.part.label, x.count]);
    expect(rows("Paused")).toEqual([["성공", 3], ["실패", 1], ["거부", 0], ["취소", 0], ["중단", 3], ["대기", 2]]);
    // 끄는 중에는 아직 도는 작업이 있다 -- 「진행 중」 그대로
    expect(rows("Pausing")).toEqual([["성공", 3], ["실패", 1], ["거부", 0], ["취소", 0], ["중단", 3], ["진행 중", 2]]);
    expect(rows()).toEqual(rows("Running"));
  });
  test("reasonsOf: 이상한 칸은 빼고(지어내지 않는다), 전체 배치 응답(옛 파드)은 null", () => {
    const r = reasonsOf(body({ groups: [{ status: "Failed", reason_code: 7, count: 1, seqs: [] },
                                        { status: "Failed", reason_code: "x", count: -1, seqs: [] },
                                        { status: "Failed", reason_code: "ok", count: 2, seqs: [1, "z", 2.5] }],
                               failed_detail: { jobs_total: "a" } }))!;
    expect(r.groups).toEqual([{ status: "Failed", reason_code: "ok", count: 2, seqs: [1] }]);
    expect(r.failed_detail).toBeNull();
    // 음수 수는 수가 아니다(서버 값 불신 -- 0 이상만)
    expect(reasonsOf(body({ item_total: -1 }))).toBeNull();
    expect(reasonsOf(body({ status_counts: { Failed: -2, Succeeded: 3 } }))!.status_counts).toEqual({ Succeeded: 3 });
    // 옛 항목 수(legacy_*)는 0 이상 정수만, 없거나 이상하면 null(모름 -- 0 을 지어내지 않는다)
    const d = (over: Record<string, unknown>) => reasonsOf(body({ failed_detail: detail(over) }))!.failed_detail!;
    expect([d({}).legacy_total, d({}).legacy_scanned]).toEqual([0, 0]);
    expect([d({ legacy_total: 7, legacy_scanned: 3 }).legacy_total, d({ legacy_scanned: 3 }).legacy_scanned]).toEqual([7, 3]);
    expect([d({ legacy_total: undefined }).legacy_total, d({ legacy_total: -1 }).legacy_total,
            d({ legacy_total: 1.5 }).legacy_total, d({ legacy_scanned: "2" }).legacy_scanned]).toEqual([null, null, null, null]);
    expect(reasonsOf({ batch_id: "b1", item_total: 2, groups: [], items: [] })).toBeNull();
    expect(reasonsOf({ detail: "x" })).toBeNull();
  });
});

test("실패·거부·취소가 하나도 없으면 카드를 그리지 않는다(0 은 정상값 -- 말할 사유가 없다)", async () => {
  const zero = body({ status_counts: { Succeeded: 3, Failed: 0, Rejected: 0, Cancelled: 0 }, item_total: 3, groups: [] });
  let hits = 0;
  server.use(http.get("/api/admin/batches/b1", () => { hits += 1; return HttpResponse.json(zero); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { container } = render(<QueryClientProvider client={qc}>
    <BatchReasonSummary batchId="b1" batchStatus="Completed" activeStatus={null} activeReason={null} onPick={() => {}}
                        onClear={() => {}} />
  </QueryClientProvider>);
  await waitFor(() => expect(hits).toBe(1));
  await act(() => new Promise((r) => setTimeout(r, 20)));
  expect(container).toBeEmptyDOMElement();
});

test("일시중단된 배치의 요약: 「중단」 타일(보라 채움 + 아이콘)이 서고, 멈춘 사유는 실패·거부·취소 사유로 세지 않는다 (2026-12-12)", async () => {
  server.use(http.get("/api/admin/batches/b1", () => HttpResponse.json(body({
    item_total: 1318, status_counts: { Queued: 0, Materialized: 0, Stopped: 2, Succeeded: 1077, Failed: 237, Rejected: 0, Cancelled: 2 } }))));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}>
    <BatchReasonSummary batchId="b1" batchStatus="Paused" activeStatus={null} activeReason={null} onPick={() => {}}
                        onClear={() => {}} />
  </QueryClientProvider>);
  const tiles = await screen.findByRole("list", { name: "상태별 항목 수" });
  const tile = within(tiles).getByText("중단").closest("li")!;
  expect(tile).toHaveTextContent("2");
  expect(tile.querySelector(".bg-stopped")).not.toBeNull();
  expect(tile.querySelector("svg")).toHaveClass("text-stopped");
  expect(within(tiles).getByText("대기")).toBeInTheDocument();
  expect(within(tiles).queryByText("진행 중")).toBeNull();
  expect(screen.getByText("실패·거부·취소 항목 239개 — 전체 1,318개의 18.1%", { exact: false })).toBeInTheDocument();
});

test("옛 파드(view 를 모른다 -- 전체 배치 응답)·직전 파드(view 패턴 밖 422)면 카드를 그리지 않는다", async () => {
  const old = renderSummary({ batch_id: "b1", item_total: 1, groups: [], items: [] });
  await act(() => new Promise((r) => setTimeout(r, 30)));
  expect(old.container).toBeEmptyDOMElement();
  old.unmount();
  let hits = 0;
  server.use(http.get("/api/admin/batches/b1", () => {
    hits += 1; return HttpResponse.json({ detail: "x" }, { status: 422 }); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const prev = render(<QueryClientProvider client={qc}>
    <BatchReasonSummary batchId="b1" batchStatus="Running" activeStatus={null} activeReason={null} onPick={() => {}}
                        onClear={() => {}} />
  </QueryClientProvider>);
  await waitFor(() => expect(hits).toBe(1));
  await act(() => new Promise((r) => setTimeout(r, 20)));
  expect(prev.container).toBeEmptyDOMElement();
});

test("머리: 상태 타일(수·전체 대비 %)과 분할 막대의 접근 이름이 모든 조각의 수·비율을 말한다", async () => {
  renderSummary(body());
  expect(await screen.findByRole("region", { name: "실패·거부·취소 사유" })).toBeInTheDocument();
  // 「실행되지 않은 항목」이라고 말하지 않는다 -- Failed 에는 도구가 돌다 멈춘 실행 실패(일부 반영됐을 수 있다)도 있다(리뷰)
  expect(screen.getByText("실패·거부·취소 항목 239개 — 전체 1,316개의 18.2%", { exact: false })).toBeInTheDocument();
  expect(screen.queryByText(/실행되지 않은/)).toBeNull();
  const tiles = screen.getByRole("list", { name: "상태별 항목 수" });
  const failedTile = within(tiles).getByText("실패").closest("li")!;
  expect(failedTile).toHaveTextContent("237");
  expect(failedTile).toHaveTextContent("18%");
  // 0 도 값이다 -- 거부 0 · 0%
  expect(within(tiles).getByText("거부").closest("li")!).toHaveTextContent("00%");
  // 거부 아이콘은 warn 의 어두운 단계(warnink) -- attn(「운영자 행동 필요」 하나의 색)을 다시 쓰지 않는다
  const rejectIcon = within(tiles).getByText("거부").closest("li")!.querySelector("svg")!;
  expect(rejectIcon).toHaveClass("text-warnink");
  expect(rejectIcon).not.toHaveClass("text-attn");
  // 이 요약의 색은 목록 StatusPill 과 다른 한 벌이라고 말한다
  expect(screen.getByText("색은 이 요약 안의 상태 구분용입니다 — 아래 항목 목록의 상태 표시 색과 다릅니다")).toBeInTheDocument();
  const bar = screen.getByRole("img", { name: /항목 상태 구성/ });
  expect(bar.getAttribute("aria-label")).toContain("성공 1,077개(81.8%)");
  expect(bar.getAttribute("aria-label")).toContain("실패 237개(18%)");
  // 0 인 조각은 그리지 않는다(성공·실패·취소 셋)
  expect(bar.children).toHaveLength(3);
  // 조각의 맞히기 상자는 24px(h-6), 8px 막대는 그 안에 -- 상자에 올리면 툴팁
  const failedSeg = bar.children[1] as HTMLElement;
  expect(failedSeg).toHaveClass("h-full");
  expect(bar).toHaveClass("h-6");
  expect(failedSeg.firstElementChild).toHaveClass("h-2", "bg-bad");
  fireEvent.mouseEnter(failedSeg);
  expect(await screen.findByRole("tooltip")).toHaveTextContent("237개 · 18%실패");
  fireEvent.mouseLeave(failedSeg);
  await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
});

test("사유 순위: 상태마다 수 내림차순, 짧은 사유 + 수 + 그 상태 안의 % · 사유 없음·모르는 코드도 행", async () => {
  renderSummary(body());
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const rows = within(failed).getAllByRole("button");
  expect(rows.map((b) => b.getAttribute("aria-label"))).toEqual([
    "목적지 공간 또는 쿼터가 가득 차 항목을 쓰거나 만들지 못했습니다 163개(실패의 68.8%) — 항목 목록을 이 사유로 거르기",
    "도구가 비정상 종료했습니다(MPI 중단) 61개(실패의 25.7%) — 항목 목록을 이 사유로 거르기",
    "일부 항목을 반영하지 못했습니다 6개(실패의 2.5%) — 항목 목록을 이 사유로 거르기",
    "zz_unknown_code 6개(실패의 2.5%) — 항목 목록을 이 사유로 거르기",
    "사유 기록 없음 1개(실패의 0.4%) — 항목 목록을 이 사유로 거르기",
  ]);
  expect(within(failed).getByText("Failed · 237개 · 사유 5가지")).toBeInTheDocument();
  // 거부 0 은 단면이 없고, 취소는 있다
  expect(screen.queryByRole("region", { name: "거부 사유" })).toBeNull();
  expect(within(screen.getByRole("region", { name: "취소 사유" })).getByText("배치 취소로 종료되었습니다"))
    .toBeInTheDocument();
});

test("ssc 고유 사유(LDAP 신원·사전 점검 거부)도 한국어 짧은 사유로 보인다 -- 원문 코드로 새지 않는다", async () => {
  // batch_items.reason_code 의 ssc 사유 = reject_queued_item 의 DomainValidationError 코드 + 요청 종단 사유 전부(LDAP 계열 포함)
  renderSummary(body({
    status_counts: { Succeeded: 1077, Failed: 237, Rejected: 5, Cancelled: 2 }, item_total: 1321,
    groups: [...body().groups,
      { status: "Rejected", reason_code: "ldap_identity_not_found", count: 4, seqs: [50, 51, 52, 53] },
      { status: "Rejected", reason_code: "destination_not_writable", count: 1, seqs: [60] }] }));
  const rejected = await screen.findByRole("region", { name: "거부 사유" });
  const rows = within(rejected).getAllByRole("button");
  expect(rows.map((b) => b.getAttribute("aria-label"))).toEqual([
    "LDAP에서 실행 신원 계정을 찾을 수 없습니다 4개(거부의 80%) — 항목 목록을 이 사유로 거르기",
    "목적지 디렉토리에 쓸 수 없습니다 1개(거부의 20%) — 항목 목록을 이 사유로 거르기",
  ]);
  expect(within(rejected).getByText("LDAP에서 실행 신원 계정을 찾을 수 없습니다")).toBeInTheDocument();
  expect(within(rejected).queryByText("ldap_identity_not_found")).toBeNull();      // 원문 코드는 글자로 보이지 않는다(툴팁·표만)
  // 거부의 채움은 warn(노랑) -- attn(앰버)은 bad 와 정상 시각 ΔE 6.1 이라 붙은 막대 조각을 가르지 못해 채움에서 뺐다(타일 견본·분할
  // 막대 조각·사유 막대 셋 다 같은 한 벌)
  const tiles = screen.getByRole("list", { name: "상태별 항목 수" });
  const swatch = within(tiles).getByText("거부").closest("li")!.querySelector("span[aria-hidden]")!;
  expect(swatch).toHaveClass("bg-warn");
  expect(swatch).not.toHaveClass("bg-attn");
  const segs = screen.getByRole("img", { name: /항목 상태 구성/ }).children;
  expect(segs).toHaveLength(4);                                                    // 성공·실패·거부·취소
  expect(segs[2].firstElementChild).toHaveClass("bg-warn");
  expect(rows[0].querySelector("[aria-hidden] > span")).toHaveClass("bg-warn");
  // 표 보기: 짧은 사유 + 코드(작은 글자)
  await userEvent.click(screen.getByRole("button", { name: "표로 보기" }));
  const table = screen.getByRole("table", { name: "실패·거부·취소 사유별 항목 수" });
  expect(within(table).getAllByRole("row").find((r) => r.textContent?.includes("ldap_identity_not_found")))
    .toHaveTextContent("거부LDAP에서 실행 신원 계정을 찾을 수 없습니다ldap_identity_not_found480%50, 51, 52, 53");
});

test("툴팁(마우스·포커스): 전체 사유 문장·코드·예시 항목 · 접근 설명도 같은 사실", async () => {
  renderSummary(body());
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const first = within(failed).getAllByRole("button")[0];
  fireEvent.mouseEnter(first);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("163개 · 실패의 68.8% · 전체의 12.4%");
  expect(tip).toHaveTextContent("공간을 확보한 뒤 다시 실행하세요");          // 「 — 」 뒤까지 전체 문장
  expect(tip).toHaveTextContent("destination_full");
  expect(tip).toHaveTextContent("예: 항목 3, 9, 11, 12, 20");
  fireEvent.mouseLeave(first);
  await waitFor(() => expect(screen.queryByRole("tooltip")).toBeNull());
  const desc = document.getElementById(first.getAttribute("aria-describedby")!);
  expect(desc).toHaveTextContent("코드 destination_full · 예: 항목 3, 9, 11, 12, 20");
  fireEvent.focus(first);
  expect(await screen.findByRole("tooltip")).toHaveTextContent("destination_full");
});

test("행을 누르면 onPick(상태, 사유) -- 사유 없음은 null · 걸린 거르기와 같은 행은 눌림(aria-pressed)이고 다시 누르면 onClear", async () => {
  const { onPick, onClear } = renderSummary(body(), { activeStatus: "Failed", activeReason: "-" });
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const rows = within(failed).getAllByRole("button");
  await userEvent.click(rows[0]);
  expect(onPick).toHaveBeenLastCalledWith("Failed", "destination_full");
  expect(rows[4]).toHaveAttribute("aria-pressed", "true");
  expect(rows[0]).toHaveAttribute("aria-pressed", "false");
  // 눌린 행(사유 기록 없음 = 「-」)을 다시 누르면 사유 거르기를 푼다(토글) -- onPick 이 아니라 onClear
  expect(rows[4].getAttribute("aria-label")).toBe("사유 기록 없음 1개(실패의 0.4%) — 사유 거르기 풀기");
  onPick.mockClear();
  await userEvent.click(rows[4]);
  expect(onClear).toHaveBeenCalledTimes(1);
  expect(onPick).not.toHaveBeenCalled();
  fireEvent.mouseEnter(rows[4]);
  expect(await screen.findByRole("tooltip")).toHaveTextContent("다시 누르면 사유 거르기를 풉니다");
  fireEvent.mouseLeave(rows[4]);
  // 키보드(버튼이라 Enter)
  act(() => rows[1].focus());
  await userEvent.keyboard("{Enter}");
  expect(onPick).toHaveBeenLastCalledWith("Failed", "tool_aborted");
});

test("눌림은 상태까지 같아야 -- 같은 사유(사유 기록 없음)가 다른 상태에도 있으면 그 행은 눌림이 아니고, 누르면 그 상태로 건다", async () => {
  // 실제로 흔하다: 사유 기록 없음이 실패·취소 둘 다에, ssc 요청 종단 사유 하나가 실패·거부 둘 다에
  const { onPick, onClear } = renderSummary(body({
    item_total: 5, status_counts: { Failed: 3, Cancelled: 2 },
    groups: [{ status: "Failed", reason_code: null, count: 3, seqs: [1] },
             { status: "Cancelled", reason_code: null, count: 2, seqs: [4] }],
    failed_detail: detail({ jobs_total: 0, jobs_scanned: 0, jobs_read: 0, tools: {} }) }),
    { activeStatus: "Failed", activeReason: "-" });
  const failedRow = within(await screen.findByRole("region", { name: "실패 사유" })).getAllByRole("button")[0];
  const cancelledRow = within(screen.getByRole("region", { name: "취소 사유" })).getAllByRole("button")[0];
  expect(failedRow).toHaveAttribute("aria-pressed", "true");
  expect(cancelledRow).toHaveAttribute("aria-pressed", "false");
  expect(cancelledRow.getAttribute("aria-label")).toBe("사유 기록 없음 2개(취소의 100%) — 항목 목록을 이 사유로 거르기");
  await userEvent.click(cancelledRow);
  expect(onPick).toHaveBeenLastCalledWith("Cancelled", null);
  expect(onClear).not.toHaveBeenCalled();
});

test("빈 코드·글자 그대로 「-」인 코드(DB 변조 행)는 거르지 않고 그 사실을 말한다 -- 「-」는 사유 기록 없음 행과 함께 눌리지 않는다",
     async () => {
  // 「-」를 보내면 서버가 REASON_NONE(IS NULL)으로 읽어 누른 사유가 아닌 목록이 걸리고, 빈 값은 서버가 「거르지 않음」으로 읽는다
  const { onPick, onClear } = renderSummary(body({ groups: [
    { status: "Failed", reason_code: "-", count: 150, seqs: [1] },
    { status: "Failed", reason_code: "", count: 50, seqs: [2] },
    { status: "Failed", reason_code: null, count: 37, seqs: [3] }] }), { activeStatus: "Failed", activeReason: "-" });
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const rows = within(failed).getAllByRole("button");
  expect(rows.map((r) => r.getAttribute("aria-label"))).toEqual([
    "- 150개(실패의 63.3%) — 이 사유 코드로는 목록을 거를 수 없습니다",
    "빈 사유 코드 50개(실패의 21.1%) — 이 사유 코드로는 목록을 거를 수 없습니다",
    "사유 기록 없음 37개(실패의 15.6%) — 사유 거르기 풀기",
  ]);
  expect(rows.map((r) => r.getAttribute("aria-pressed"))).toEqual(["false", "false", "true"]);
  expect(rows[0]).toHaveAttribute("aria-disabled", "true");
  expect(rows[1]).toHaveAttribute("aria-disabled", "true");
  expect(rows[1]).toHaveTextContent("빈 사유 코드");                        // 빈 글자로 사라지지 않는다
  await userEvent.click(rows[0]);
  await userEvent.click(rows[1]);
  expect(onPick).not.toHaveBeenCalled();
  expect(onClear).not.toHaveBeenCalled();
  fireEvent.mouseEnter(rows[0]);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("이 사유 코드로는 목록을 거를 수 없습니다");
  expect(tip).not.toHaveTextContent("너무 길어");                            // 길이 때문이 아니다 -- 사실만 말한다
  fireEvent.mouseLeave(rows[0]);
});

test("서버 상한(512자)을 넘는 사유 코드는 누를 수 없다고 말하고 거르지 않는다 -- 보내면 422 로 항목 목록이 굳는다", async () => {
  const long = "z".repeat(513);
  const { onPick } = renderSummary(body({ groups: [
    { status: "Failed", reason_code: long, count: 200, seqs: [1] },
    { status: "Failed", reason_code: "destination_full", count: 37, seqs: [2] }] }));
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const rows = within(failed).getAllByRole("button");
  expect(rows[0]).toHaveAttribute("aria-disabled", "true");
  expect(rows[0].getAttribute("aria-label")).toBe(`${long} 200개(실패의 84.4%) — 사유 코드가 너무 길어 목록을 거를 수 없습니다`);
  await userEvent.click(rows[0]);
  expect(onPick).not.toHaveBeenCalled();
  fireEvent.mouseEnter(rows[0]);
  expect(await screen.findByRole("tooltip")).toHaveTextContent("사유 코드가 너무 길어 목록을 거를 수 없습니다");
  fireEvent.mouseLeave(rows[0]);
  // 다른 행은 그대로 누를 수 있다
  expect(rows[1]).not.toHaveAttribute("aria-disabled");
  await userEvent.click(rows[1]);
  expect(onPick).toHaveBeenLastCalledWith("Failed", "destination_full");
});

test("실패 근거: errno 분포(ENOSPC 공간 부족 -- 잡 수·읽은 잡 중 %), 중단·중단 연산, 실패 연산·도구, 분모 각주", async () => {
  renderSummary(body());
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const errnos = within(failed).getByRole("list", { name: "오류(errno)별 잡 수" });
  const items = within(errnos).getAllByRole("listitem");
  expect(items[0]).toHaveTextContent("공간 부족ENOSPC · errno 28잡 16370.9%");
  expect(items[1]).toHaveTextContent("입출력 오류EIO · errno 5잡 125.2%");
  expect(items[2]).toHaveTextContent("오류 77errno 77잡 2");                // 모르는 번호는 이름을 지어내지 않는다
  expect(failed).toHaveTextContent("도구 중단(MPI abort)61개 — 쓰기 중 50 · 읽기 중 8 · 기타 3");
  expect(failed).toHaveTextContent("실패한 연산쓰기 170 · 복사 4 · 알 수 없음 1");
  expect(failed).toHaveTextContent("도구 dsync 200 · nsync 36");
  expect(failed).toHaveTextContent(
    "Failed 항목 237개 중 잡이 있는 236개 · 결과 요약을 읽은 230개 기준 — 잡 하나가 여러 오류를 가질 수 있어");
  expect(failed).not.toHaveTextContent("살폈습니다");
});

test("실패 근거 막대는 칸을 넘지 않는다 -- other 가 읽은 잡 수보다 커도(옛 파드·변조) 너비 100% 상한", async () => {
  renderSummary(body({ failed_detail: detail({ jobs_read: 4, errnos: { other: 6, 28: 2 } }) }));
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const items = within(within(failed).getByRole("list", { name: "오류(errno)별 잡 수" })).getAllByRole("listitem");
  const bar = (li: HTMLElement) => (li.querySelector("[aria-hidden] > span") as HTMLElement).style.width;
  expect(items[0]).toHaveTextContent("기타 오류");
  expect(bar(items[0])).toBe("100%");
  expect(bar(items[1])).toBe("50%");
});

test("실패 근거 막대는 극소값도 최소 1.5% -- 픽셀 0 으로 사라져 「없음」처럼 보이지 않는다", async () => {
  renderSummary(body({ failed_detail: detail({ jobs_read: 50000, errnos: { 28: 1 } }) }));
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const li = within(within(failed).getByRole("list", { name: "오류(errno)별 잡 수" })).getAllByRole("listitem")[0];
  expect(li).toHaveTextContent("잡 1<0.1%");
  expect((li.querySelector("[aria-hidden] > span") as HTMLElement).style.width).toBe("1.5%");
});

test("실패 근거 라벨: 같은 수는 키 순으로 늘 같은 순서 · 번호가 아닌 키는 그 글자 그대로 · 도구 unknown·other 는 한국어", async () => {
  renderSummary(body({ failed_detail: detail({ errnos: { 5: 3, 28: 3, abc: 2 }, tools: { unknown: 1, other: 2, dsync: 2 } }) }));
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const items = within(within(failed).getByRole("list", { name: "오류(errno)별 잡 수" })).getAllByRole("listitem");
  // 수가 같으면 키 글자 순(「28」 < 「5」) -- 폴링마다 순서가 흔들리지 않는다(정수 키의 객체 순서 = 숫자 오름차순에 기대지 않는다)
  expect(items.map((li) => li.textContent)).toEqual([
    "공간 부족ENOSPC · errno 28잡 31.3%", "입출력 오류EIO · errno 5잡 31.3%", "abc잡 20.9%"]);
  expect(items[2]).not.toHaveTextContent("NaN");                          // 번호로 읽지 못한 키를 「오류 NaN」으로 바꾸지 않는다
  expect(failed).toHaveTextContent("도구 dsync 2 · 기타 2 · 알 수 없음 1");
});

test("실패 근거: 상한에 닿으면 그 사실, 읽은 요약이 0 이면 「없음」(0% 를 지어내지 않는다), 잡이 없으면 그 말", async () => {
  // 상한은 근거가 저장되기 전에 끝난 옛 항목에만 걸린다(서버 항목 근거, 2026-12-09) -- 각주도 옛 항목의 말이다
  const { unmount } = renderSummary(body({ failed_detail: detail({
    jobs_total: 9000, jobs_scanned: 7000, capped: true, legacy_total: 7000, legacy_scanned: 5000 }) }));
  expect(await screen.findByText(
    /그중 근거가 저장되기 전에 끝난 옛 항목 7,000개는 가장 최근 5,000개만 살폈습니다\(옛 항목 상한 5,000\)/)).toBeInTheDocument();
  expect(screen.queryByText(/그중 가장 최근 7,000개만/)).toBeNull();
  unmount();
  // 옛 파드(legacy_* 없음 -- 롤링 배포 창)는 그 파드의 뜻 그대로: 실패 항목 전체에 걸린 상한
  const old = renderSummary(body({ failed_detail: detail({ jobs_total: 9000, jobs_scanned: 5000, capped: true,
                                                           legacy_total: undefined, legacy_scanned: undefined }) }));
  expect(await screen.findByText(/그중 가장 최근 5,000개만 살폈습니다\(상한 5,000\)/)).toBeInTheDocument();
  old.unmount();
  // legacy_* 중 하나만 없어도 옛 문구다(새 문구의 「가장 최근 N개」에 모름을 지어 넣지 않는다)
  const half = renderSummary(body({ failed_detail: detail({ jobs_total: 9000, jobs_scanned: 5000, capped: true,
                                                            legacy_total: 5, legacy_scanned: undefined }) }));
  expect(await screen.findByText(/그중 가장 최근 5,000개만 살폈습니다\(상한 5,000\)/)).toBeInTheDocument();
  expect(screen.queryByText(/옛 항목 5개는/)).toBeNull();
  half.unmount();
  const r2 = renderSummary(body({ failed_detail: detail({ jobs_read: 0, errnos: {}, ops: {}, aborted: 0, abort_ops: {} }) }));
  expect(await screen.findByText("잡 236개를 살폈지만 읽을 수 있는 결과 요약이 없습니다(요약 없음·옛 형식).")).toBeInTheDocument();
  expect(screen.queryByRole("list", { name: "오류(errno)별 잡 수" })).toBeNull();
  r2.unmount();
  renderSummary(body({ failed_detail: detail({ jobs_total: 0, jobs_scanned: 0, jobs_read: 0, tools: {} }) }));
  expect(await screen.findByText("실패 항목에 실행된 잡이 없어 결과 요약이 없습니다.")).toBeInTheDocument();
});

test("그룹 상한을 넘은 사유는 지우지 않고 수를 말한다(차트·표 둘 다)", async () => {
  renderSummary(body({ groups_omitted: { Failed: { groups: 12, count: 30 } } }));
  expect(await screen.findByText("그 밖의 사유 12가지(항목 30개)는 싣지 않았습니다 — 많은 순 상위 50가지만")).toBeInTheDocument();
  // 머리의 「사유 N가지」도 싣지 않은 그룹까지 센다(실은 5 + 생략 12)
  expect(within(screen.getByRole("region", { name: "실패 사유" })).getByText("Failed · 237개 · 사유 17가지")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "표로 보기" }));
  const table = screen.getByRole("table", { name: "실패·거부·취소 사유별 항목 수" });
  expect(within(table).getByText("그 밖의 사유 12가지")).toBeInTheDocument();
});

test("표로 보기: 같은 데이터를 <table>(상태·사유·항목 수·비율·예시) -- 칸은 글자만, errno 표도", async () => {
  renderSummary(body());
  await screen.findByRole("region", { name: "실패 사유" });
  await userEvent.click(screen.getByRole("button", { name: "표로 보기" }));
  expect(screen.getByRole("button", { name: "표로 보기" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.queryByRole("region", { name: "실패 사유" })).toBeNull();     // 차트 대신 표
  const table = screen.getByRole("table", { name: "실패·거부·취소 사유별 항목 수" });
  const rows = within(table).getAllByRole("row");
  expect(within(rows[0]).getAllByRole("columnheader").map((h) => h.textContent))
    .toEqual(["상태", "사유", "항목 수", "비율", "예시 항목"]);
  expect(rows[1]).toHaveTextContent("실패목적지 공간 또는 쿼터가 가득 차 항목을 쓰거나 만들지 못했습니다destination_full16368.8%3, 9, 11, 12, 20");
  expect(rows[5]).toHaveTextContent("실패사유 기록 없음10.4%40");
  expect(rows[6]).toHaveTextContent("취소배치 취소로 종료되었습니다cancelled_by_batch2100%1300, 1301");
  expect(within(table).queryAllByRole("button")).toHaveLength(0);
  const errnoTable = screen.getByRole("table", { name: "실패 잡의 오류(errno)별 잡 수" });
  expect(within(errnoTable).getAllByRole("row")[1]).toHaveTextContent("공간 부족ENOSPC · errno 2816370.9%");
  // 차트 보기의 중단·연산·도구도 표로 -- 표 보기로 바꿔도 사라지지 않는다(리뷰)
  const facts = screen.getByRole("table", { name: "실패 잡의 중단·연산·도구별 잡 수" });
  expect(within(facts).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual([
    "도구 중단(MPI abort)전체61", "중단 연산쓰기 중50", "중단 연산읽기 중8", "중단 연산기타3",
    "실패한 연산쓰기170", "실패한 연산복사4", "실패한 연산알 수 없음1", "도구dsync200", "도구nsync36"]);
  expect(within(facts).queryAllByRole("button")).toHaveLength(0);
  // 하나씩 반올림한 비율의 합은 100% 와 조금 다를 수 있다(68.8 + 25.7 + 2.5 + 2.5 + 0.4 = 99.9) -- 각주로 말한다
  expect(screen.getByText("비율은 소수 한 자리로 반올림해, 한 상태 안의 합이 100%와 조금 다를 수 있습니다")).toBeInTheDocument();
});

test("표로 보기: 읽은 요약이 없으면 중단·연산 행을 지어내지 않고 그 사실을 말한다(도구 행은 살핀 잡 그대로)", async () => {
  renderSummary(body({ failed_detail: detail({ jobs_read: 0, errnos: {}, ops: {}, aborted: 0, abort_ops: {} }) }));
  await screen.findByRole("region", { name: "실패 사유" });
  await userEvent.click(screen.getByRole("button", { name: "표로 보기" }));
  expect(screen.getByText("잡 236개를 살폈지만 읽을 수 있는 결과 요약이 없습니다(요약 없음·옛 형식).")).toBeInTheDocument();
  const facts = screen.getByRole("table", { name: "실패 잡의 중단·연산·도구별 잡 수" });
  expect(within(facts).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual(["도구dsync200", "도구nsync36"]);
  expect(screen.queryByRole("table", { name: "실패 잡의 오류(errno)별 잡 수" })).toBeNull();
});

test("표로 보기: errno 가 없는 읽은 요약은 그 사실을 말하고, 실패가 0 인 배치엔 실패 근거의 빈 줄을 지어내지 않는다", async () => {
  // 읽은 요약은 있는데 errno 가 하나도 없다 -- 표 보기도 차트처럼 그 사실을 말한다(빈 표·침묵이 아니다)
  const r1 = renderSummary(body({ failed_detail: detail({ errnos: {} }) }));
  const region = await screen.findByRole("region", { name: "실패·거부·취소 사유" });
  // 차트 보기의 안내(막대를 누르면 거른다)는 차트에만 -- 표 보기엔 누를 막대가 없다
  expect(region).toHaveTextContent("사유 막대를 누르면 아래 항목 목록이 그 사유로 걸러집니다");
  await userEvent.click(screen.getByRole("button", { name: "표로 보기" }));
  expect(region).not.toHaveTextContent("사유 막대를 누르면");
  expect(screen.getByText("결과 요약에 기록된 오류 번호(errno)가 없습니다.")).toBeInTheDocument();
  expect(screen.queryByRole("table", { name: "실패 잡의 오류(errno)별 잡 수" })).toBeNull();
  r1.unmount();
  // 실패 0 · 취소만 있는 배치: 서버(reason_overview)는 실패 근거를 늘 싣는다(jobs_total 0) -- 「실패 항목에 실행된 잡이 없어」는 실패가
  // 있을 때의 말이다
  renderSummary(body({ item_total: 5, status_counts: { Succeeded: 3, Failed: 0, Cancelled: 2 },
                       groups: [{ status: "Cancelled", reason_code: "cancelled_by_batch", count: 2, seqs: [3, 4] }],
                       failed_detail: detail({ jobs_total: 0, jobs_scanned: 0, jobs_read: 0, aborted: 0, abort_ops: {},
                                               errnos: {}, ops: {}, tools: {} }) }));
  await screen.findByRole("region", { name: "취소 사유" });
  await userEvent.click(screen.getByRole("button", { name: "표로 보기" }));
  expect(screen.getByRole("table", { name: "실패·거부·취소 사유별 항목 수" })).toHaveTextContent("배치 취소로 종료되었습니다");
  expect(screen.queryByText(/실패 항목에 실행된 잡이 없어/)).toBeNull();
  expect(screen.queryByText("결과 요약에 기록된 오류 번호(errno)가 없습니다.")).toBeNull();
});

test("툴팁은 사유 키로 붙는다 -- 폴링으로 순위가 바뀌면 옛 자리의 툴팁을 닫고, 다시 열면 그 사유를 보인다", async () => {
  const { qc } = renderSummary(body());
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const second = within(failed).getAllByRole("button")[1];
  fireEvent.focus(second);
  expect(await screen.findByRole("tooltip")).toHaveTextContent("tool_aborted");
  // 다음 폴링: tool_aborted 가 1위로(같은 사유 키의 버튼은 DOM 에서 자리를 옮긴다)
  const swapped = body({ groups: [
    { status: "Failed", reason_code: "tool_aborted", count: 170, seqs: [5] },
    { status: "Failed", reason_code: "destination_full", count: 60, seqs: [3] },
    { status: "Failed", reason_code: "sync_items_failed", count: 7, seqs: [7] }] });
  act(() => { qc.setQueryData(["batch", "b1", "reasons"], reasonsOf(swapped)); });
  await waitFor(() => expect(within(failed).getAllByRole("button")[0].getAttribute("aria-label"))
    .toContain("도구가 비정상 종료했습니다"));
  expect(screen.queryByRole("tooltip")).toBeNull();                 // 옛 자리에 다른 사유를 보이지 않는다
  fireEvent.focus(within(failed).getAllByRole("button")[0]);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("170개 · 실패의 71.7%");
  expect(tip).toHaveTextContent("tool_aborted");
  expect(tip).not.toHaveTextContent("destination_full");
});

// --- BatchDetail 연결: 막대 클릭 → 화면 상태(상태 + 사유) → 항목 쪽 조회에 reason, 사유 칩으로 지운다 ---
// ssc 는 쪽·검색·상태를 URL 에 넣지 않는다(BatchDetail 「화면 상태」 주석) -- 단언은 msw 가 받은 view=items 요청과 화면의 칩이다.
const STATUSES = ["Queued", "Materialized", "Succeeded", "Failed", "Rejected", "Cancelled"];
const item = (seq: number, status: string, reason_code: string | null): BatchItem => ({
  seq, payload: { storage: "s1", target: `proj/T${seq}` }, status, request_id: `r${seq}`, reason_code });

// opt.pages = view=items 요청의 쪽까지 적는다(「status=…&reason=…&offset=…」 -- 쪽 되돌림 시험), opt.fail = 그 사유의 쪽 조회를 500 으로.
function serveDetail(items: BatchItem[], calls: string[],
                     opt: { pages?: string[]; fail?: (reason: string | null) => boolean } = {}) {
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    const u = new URL(request.url);
    const view = u.searchParams.get("view");
    if (view === "summary") {
      const counts: Record<string, number> = Object.fromEntries(STATUSES.map((s) => [s, 0]));
      for (const it of items) counts[it.status] += 1;
      return HttpResponse.json({ batch_id: "b1", operation: "scan", status: "Completed", max_concurrency: 1,
        item_count: items.length, succeeded_count: 0, failed_count: 0, note: null, created_at: "", options: {},
        storage: "s1", item_total: items.length, status_counts: counts, first_payload: items[0].payload,
        executing_count: null, direct_tools: null });
    }
    if (view === "reasons") {
      const counts: Record<string, number> = Object.fromEntries(STATUSES.map((s) => [s, 0]));
      const groups = new Map<string, { status: string; reason_code: string | null; count: number; seqs: number[] }>();
      for (const it of items) {
        counts[it.status] += 1;
        if (!["Failed", "Rejected", "Cancelled"].includes(it.status)) continue;
        const k = `${it.status}|${it.reason_code}`;
        const g = groups.get(k) ?? { status: it.status, reason_code: it.reason_code, count: 0, seqs: [] };
        g.count += 1; g.seqs.push(it.seq); groups.set(k, g);
      }
      return HttpResponse.json({ item_total: items.length, status_counts: counts,
        groups: [...groups.values()].sort((a, b) => b.count - a.count), groups_omitted: {}, group_cap: 50,
        failed_detail: detail({ jobs_total: 0, jobs_scanned: 0, jobs_read: 0, tools: {} }) });
    }
    // view=items -- 서버 get_batch 의 거울(q 는 ssc 규칙: target·source·destination 부분 문자열, 대소문자 구분) + 거르기 메아리
    const q = u.searchParams.get("q"), st = u.searchParams.get("status"), reason = u.searchParams.get("reason");
    const offset = Number(u.searchParams.get("offset") ?? 0), limit = Number(u.searchParams.get("limit") ?? 100);
    calls.push(`items?q=${q}&status=${st}&reason=${reason}`);
    opt.pages?.push(`status=${st}&reason=${reason}&offset=${offset}`);
    if (opt.fail?.(reason)) return HttpResponse.json({ detail: "zz_page_boom" }, { status: 500 });
    const hits = items.filter((it) => (st === null || it.status === st)
      && (reason === null || (reason === "-" ? it.reason_code === null : it.reason_code === reason))
      && (q === null || String(it.payload.target).includes(q)));
    return HttpResponse.json({ total: hits.length, offset, limit, items: hits.slice(offset, offset + limit),
                               filters: { q, status: st, reason } });
  }));
}

// 마지막으로 받은 view=items 요청(tsconfig lib 이 ES2020 이라 Array.at 은 쓰지 않는다).
const last = (calls: string[]): string | undefined => calls[calls.length - 1];

function renderDetail() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<BatchDetail />} /></Routes>
  </MemoryRouter></QueryClientProvider>);
}

// jsdom 엔 scrollIntoView 가 없다 -- 이 시험 동안만 심는다.
function stubScroll() {
  const scroll = vi.fn();
  const had = Object.prototype.hasOwnProperty.call(Element.prototype, "scrollIntoView");
  const prevScroll = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = scroll;
  onTestFinished(() => {
    if (had) Element.prototype.scrollIntoView = prevScroll;
    else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });
  return scroll;
}

test("BatchDetail: 사유 막대를 누르면 상태 + 사유로 항목이 걸리고 목록으로 스크롤 · 사유 칩으로 지운다 · 상태 칩은 사유를 지운다",
     async () => {
  const items = [item(0, "Failed", "destination_full"), item(1, "Failed", "destination_full"), item(2, "Failed", null),
                 item(3, "Succeeded", null), item(4, "Cancelled", "cancelled_by_batch")];
  const calls: string[] = [];
  serveDetail(items, calls);
  const scroll = stubScroll();
  const focusSpy = vi.spyOn(HTMLElement.prototype, "focus");
  onTestFinished(() => focusSpy.mockRestore());
  renderDetail();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  await waitFor(() => expect(calls).toContain("items?q=null&status=null&reason=null"));
  // 요약 카드는 머리 카드와 항목 카드 사이 -- 항목 카드보다 앞이다(막대를 누르면 아래 목록으로 내려간다)
  const card = document.getElementById("batch-items")!;
  const summary = screen.getByRole("region", { name: "실패·거부·취소 사유" });
  expect(summary.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // 스크롤 닻은 카드 머리를 화면 끝에 붙이지 않게 여백(scroll-mt-4), 포커스가 오는 머리는 키보드 포커스 고리를 보인다
  expect(card).toHaveClass("scroll-mt-4");
  const head = screen.getByRole("heading", { name: "항목" });
  expect(head).toHaveAttribute("tabindex", "-1");
  expect(head).toHaveClass("focus-visible:ring-2");
  await userEvent.click(within(failed).getAllByRole("button")[0]);
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=Failed&reason=destination_full"));
  expect(await screen.findByRole("button", { name: "항목 1 상세" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "항목 2 상세" })).toBeNull();
  // 항목 카드(id batch-items)로 스크롤 -- 움직임 줄이기가 아니면 부드럽게
  expect(scroll).toHaveBeenCalledWith({ block: "start", behavior: "smooth" });
  expect(scroll.mock.contexts[0]).toBe(card);
  // 포커스는 항목 카드 머리로(스크롤만 하면 다음 Tab 이 위의 요약 버튼으로 끌고 간다) · 결과 수는 aria-live 영역이 말한다.
  // 포커스는 스크롤 없이(preventScroll) -- 즉시 스크롤이 부드러운 scrollIntoView 와 싸우지 않게
  expect(head).toHaveFocus();
  const headFocus = focusSpy.mock.calls.filter((_, i) => focusSpy.mock.contexts[i] === head);
  expect(headFocus).toEqual([[{ preventScroll: true }]]);
  const count = await screen.findByText("검색 결과 2개");
  expect(count).toHaveAttribute("aria-live", "polite");
  expect(screen.getByText("사유: 목적지 공간 또는 쿼터가 가득 차 항목을 쓰거나 만들지 못했습니다")).toBeInTheDocument();
  // 상태 칩도 그 상태로 눌려 있다(사유는 상태와 함께 건다)
  expect(screen.getByRole("button", { name: "실패 3" })).toHaveAttribute("aria-pressed", "true");
  expect(within(failed).getAllByRole("button")[0]).toHaveAttribute("aria-pressed", "true");
  // 사유 기록 없음 = reason=-
  await userEvent.click(within(failed).getAllByRole("button")[1]);
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=Failed&reason=-"));
  expect(await screen.findByRole("button", { name: "항목 2 상세" })).toBeInTheDocument();
  expect(screen.getByText("사유: 사유 기록 없음")).toBeInTheDocument();
  // 칩의 ✕ = 사유만 지운다(상태는 남는다). ✕ 는 칩과 함께 사라지므로 포커스를 항목 머리로 옮긴다 -- body 로 떨어지면 키보드·스크린
  // 리더 사용자가 자리를 잃는다
  await userEvent.click(screen.getByRole("button", { name: "사유 거르기 지우기(사유 기록 없음)" }));
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=Failed&reason=null"));
  expect(screen.queryByText(/^사유: /)).toBeNull();
  expect(head).toHaveFocus();
  expect(screen.getByRole("button", { name: "실패 3" })).toHaveAttribute("aria-pressed", "true");
  // 상태 칩은 상태 단위의 새 거르기 -- 사유를 지운다
  await userEvent.click(within(failed).getAllByRole("button")[0]);
  await waitFor(() => expect(screen.getByText(/^사유: 목적지 공간/)).toBeInTheDocument());
  await userEvent.click(screen.getByRole("button", { name: "취소 1" }));
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=Cancelled&reason=null"));
  expect(screen.queryByText(/^사유: /)).toBeNull();
  // 칩의 ✕ 이름은 원문 코드를 싣는다(짧은 사유는 글자로 이미 보인다)
  await userEvent.click(within(failed).getAllByRole("button")[0]);
  expect(await screen.findByRole("button", { name: "사유 거르기 지우기(destination_full)" })).toBeInTheDocument();
});

test("BatchDetail: 검색 중에 사유 막대를 누르면 새 거르기라 검색어도 지운다(목록 수 = 막대 수) · 눌린 막대를 다시 누르면 사유만 푼다",
     async () => {
  const items = [item(0, "Failed", "destination_full"), item(1, "Failed", "destination_full"), item(2, "Failed", null),
                 item(3, "Succeeded", null)];
  const calls: string[] = [];
  serveDetail(items, calls);
  const scroll = stubScroll();
  // 움직임 줄이기면 바로 옮긴다(behavior auto)
  const prevMM = window.matchMedia;
  window.matchMedia = ((q: string) => ({ matches: q.includes("reduce"), media: q })) as unknown as typeof window.matchMedia;
  onTestFinished(() => { window.matchMedia = prevMM; });
  renderDetail();
  const box = await screen.findByRole("searchbox");
  await userEvent.type(box, "T0");
  await waitFor(() => expect(last(calls)).toBe("items?q=T0&status=null&reason=null"));
  expect(await screen.findByText("검색 결과 1개")).toBeInTheDocument();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  await userEvent.click(within(failed).getAllByRole("button")[0]);
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=Failed&reason=destination_full"));
  expect(box).toHaveValue("");                                              // 칸도 비운다(디바운스가 옛 검색어로 되돌리지 않게)
  expect(scroll).toHaveBeenCalledWith({ block: "start", behavior: "auto" });
  // 300ms 디바운스가 지나도 옛 검색어로 되돌아가지 않는다
  await act(() => new Promise((r) => setTimeout(r, 400)));
  expect(last(calls)).toBe("items?q=null&status=Failed&reason=destination_full");
  expect(calls.filter((c) => c.startsWith("items?q=T0&status=Failed"))).toEqual([]);
  expect(await screen.findByText("검색 결과 2개")).toBeInTheDocument();         // 막대의 수(2)와 같다
  // 눌린 막대를 다시 누르면 사유 거르기만 푼다(상태는 남는다 -- 사유 칩 ✕ 와 같다)
  const pressed = within(failed).getAllByRole("button")[0];
  expect(pressed).toHaveAttribute("aria-pressed", "true");
  await userEvent.click(pressed);
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=Failed&reason=null"));
  expect(within(failed).getAllByRole("button")[0]).toHaveAttribute("aria-pressed", "false");
  expect(screen.queryByText(/^사유: /)).toBeNull();
  // 「검색 지우기」(0건일 때)도 사유를 지운다 -- 사유를 다시 걸고 검색해 0건을 만든다
  await userEvent.click(within(failed).getAllByRole("button")[0]);
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=Failed&reason=destination_full"));
  await userEvent.type(box, "nomatch");
  await waitFor(() => expect(last(calls)).toBe("items?q=nomatch&status=Failed&reason=destination_full"));
  await userEvent.click(await screen.findByRole("button", { name: "검색 지우기" }));
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=null&reason=null"));
  expect(screen.queryByText(/^사유: /)).toBeNull();
});

test("BatchDetail: 사유 막대를 누르거나 사유 칩을 지우면 1쪽으로 -- 2쪽에서 누른 막대가 걸린 목록의 2쪽(또는 마지막 쪽)을 보이지 않는다",
     async () => {
  const items = Array.from({ length: 250 }, (_, i) => item(i, "Failed", i < 220 ? "aaa" : "bbb"));
  const calls: string[] = [];
  const pages: string[] = [];
  serveDetail(items, calls, { pages });
  renderDetail();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  await waitFor(() => expect(last(pages)).toBe("status=null&reason=null&offset=0"));
  await userEvent.click(within(await screen.findByRole("navigation", { name: "항목 쪽" })).getByRole("button", { name: "다음" }));
  await waitFor(() => expect(last(pages)).toBe("status=null&reason=null&offset=100"));
  // 2쪽에서 aaa(220개 = 3쪽) 막대 -- 걸린 목록의 1쪽부터
  await userEvent.click(within(failed).getAllByRole("button")[0]);
  await waitFor(() => expect(last(pages)).toMatch(/^status=Failed&reason=aaa&/));
  expect(last(pages)).toBe("status=Failed&reason=aaa&offset=0");
  expect(await screen.findByText("1 / 3쪽")).toBeInTheDocument();
  // 걸린 목록의 2쪽에서 사유 칩 ✕ -- 상태만 남은 목록의 1쪽부터
  await userEvent.click(within(screen.getByRole("navigation", { name: "항목 쪽" })).getByRole("button", { name: "다음" }));
  await waitFor(() => expect(last(pages)).toBe("status=Failed&reason=aaa&offset=100"));
  await userEvent.click(screen.getByRole("button", { name: "사유 거르기 지우기(aaa)" }));
  await waitFor(() => expect(last(pages)).toMatch(/^status=Failed&reason=null&/));
  expect(last(pages)).toBe("status=Failed&reason=null&offset=0");
});

test("BatchDetail: 사유만 바뀌어도 선택·일괄 무장을 비운다 -- 선택은 쪽·거르기 단위다(보이는 항목이라도 다른 거르기에서 고른 것)",
     async () => {
  const items = [item(0, "Failed", "aaa"), item(1, "Failed", "aaa"), item(2, "Failed", "bbb"), item(3, "Succeeded", null)];
  const calls: string[] = [];
  serveDetail(items, calls);
  renderDetail();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  await userEvent.click(within(failed).getAllByRole("button")[0]);
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=Failed&reason=aaa"));
  await userEvent.click(await screen.findByRole("checkbox", { name: "항목 0 선택" }));
  expect(screen.getByRole("checkbox", { name: "항목 0 선택" })).toBeChecked();
  await userEvent.click(screen.getByRole("button", { name: "선택 삭제" }));
  expect(screen.getByRole("button", { name: "1개 삭제 확인" })).toBeInTheDocument();
  // 쪽(1)·상태(Failed)는 그대로, 사유만 지운다 -- 항목 0 은 새 목록에도 보이지만 선택·무장은 비워진다
  await userEvent.click(screen.getByRole("button", { name: "사유 거르기 지우기(aaa)" }));
  await waitFor(() => expect(last(calls)).toBe("items?q=null&status=Failed&reason=null"));
  expect(await screen.findByRole("checkbox", { name: "항목 2 선택" })).toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: "항목 0 선택" })).not.toBeChecked();
  expect(screen.queryByRole("button", { name: "1개 삭제 확인" })).toBeNull();
});

test("BatchDetail: 쪽 수 기억은 사유까지 같은 거르기에서만 -- 다른 사유의 쪽 조회가 실패하면 앞 사유의 「/ 3쪽」을 빌려 보이지 않는다",
     async () => {
  const items = Array.from({ length: 250 }, (_, i) => item(i, "Failed", i < 220 ? "aaa" : "bbb"));
  const calls: string[] = [];
  const pages: string[] = [];
  serveDetail(items, calls, { pages, fail: (reason) => reason === "bbb" });
  renderDetail();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  await userEvent.click(within(failed).getAllByRole("button")[0]);              // aaa -- 3쪽
  await waitFor(() => expect(last(pages)).toBe("status=Failed&reason=aaa&offset=0"));
  await userEvent.click(within(await screen.findByRole("navigation", { name: "항목 쪽" })).getByRole("button", { name: "다음" }));
  await waitFor(() => expect(last(pages)).toBe("status=Failed&reason=aaa&offset=100"));
  expect(await screen.findByText("2 / 3쪽")).toBeInTheDocument();
  // 같은 상태(Failed)의 다른 사유 bbb -- 그 쪽 조회가 500
  await userEvent.click(within(failed).getAllByRole("button")[1]);
  await waitFor(() => expect(last(pages)).toBe("status=Failed&reason=bbb&offset=0"));
  expect(await screen.findByText("zz_page_boom")).toBeInTheDocument();
  expect(screen.queryByText(/\/ 3쪽/)).toBeNull();
  expect(screen.queryByRole("navigation", { name: "항목 쪽" })).toBeNull();
});
