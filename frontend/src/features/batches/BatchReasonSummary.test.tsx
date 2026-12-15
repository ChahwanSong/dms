// 배치 사유 요약(2026-12-09 -- ?view=reasons · BatchReasonSummary)의 화면 계약: 상태 타일·분할 막대·사유 순위 막대·툴팁·표 보기·
// 실패 근거, 그리고 막대를 누르면 항목 목록이 ?status=&reason= 으로 걸리는 BatchDetail 연결.
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, onTestFinished, test, vi } from "vitest";
import { BatchReasonSummary, pctText, shortReason, statusPartsOf } from "./BatchReasonSummary";
import { BatchDetail } from "./BatchDetail";
import { reasonsOf, type BatchReasons } from "./batchView";
import type { BatchItem } from "../../lib/types";

const server = setupServer(
  http.get("/api/user/storages", () => HttpResponse.json([])),
  http.get("/api/user/requests/:rid/jobs", () => HttpResponse.json([])),
  // 실행 설정(BatchSettings)이 정책 배치 지정 상한을 읽는다(2026-12-15) -- 빈 목록이면 숫자 경고 없음.
  http.get("/api/admin/policies", () => HttpResponse.json([])));
beforeAll(() => server.listen()); afterEach(() => server.resetHandlers()); afterAll(() => server.close());

// 실제 배치(1316 항목, Failed 237)의 모양 -- 사용자 보고의 수 그대로.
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

// 카드는 접힌 채로 시작한다(2026-12-15) -- 사유 막대·실패 근거를 보는 시험은 먼저 모두 펼친다. 사유 행 = 눌림(aria-pressed) 버튼
// (같은 구획의 접고 펼치는 줄은 aria-expanded 다).
const expandAll = async () => userEvent.click(await screen.findByRole("button", { name: "모두 펼치기" }));
const reasonRows = (region: HTMLElement) =>
  within(region).getAllByRole("button").filter((b) => b.hasAttribute("aria-pressed"));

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

test("접힌 채로 시작한다: 수 타일과 상태마다 한 줄(수·가짓수·가장 많은 사유)만, 누르면 그 상태의 사유만 열린다 (2026-12-15)", async () => {
  renderSummary(body());
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const cancelled = screen.getByRole("region", { name: "취소 사유" });
  // 요약은 늘 보인다
  expect(screen.getByRole("list", { name: "상태별 항목 수" })).toBeInTheDocument();
  expect(reasonRows(failed)).toHaveLength(0);
  expect(failed).toHaveTextContent(
    "실패 237개사유 5가지가장 많은 사유: 목적지 공간 또는 쿼터가 가득 차 항목을 쓰거나 만들지 못했습니다 (163개 · 68.8%)");
  // 사유가 하나뿐이면 「가장 많은」이라 하지 않는다
  expect(cancelled).toHaveTextContent("취소 2개사유 1가지배치 취소로 종료되었습니다");
  expect(cancelled).not.toHaveTextContent("가장 많은");
  // 하나만 연다 -- 나머지는 그대로, 실패 근거는 그 안에서도 접혀 있다(가장 많은 오류만)
  const row = within(failed).getByRole("button", { expanded: false });
  await userEvent.click(row);
  expect(row).toHaveAttribute("aria-expanded", "true");
  expect(reasonRows(failed)).toHaveLength(5);
  expect(reasonRows(cancelled)).toHaveLength(0);
  expect(failed).not.toHaveTextContent("가장 많은 사유");
  expect(screen.queryByRole("list", { name: "오류(errno)별 잡 수" })).toBeNull();
  const evidence = within(failed).getByRole("button", { expanded: false });
  expect(evidence).toHaveTextContent("실패 근거가장 많은 오류: 공간 부족 (잡 163개)");
  await userEvent.click(evidence);
  expect(screen.getByRole("list", { name: "오류(errno)별 잡 수" })).toBeInTheDocument();
  // 다시 누르면 접힌다
  await userEvent.click(row);
  expect(reasonRows(failed)).toHaveLength(0);
});

test("모두 펼치기 ↔ 모두 접기 · 폴링으로 수가 바뀌어도 펼친 것은 그대로 · 표로 보기에는 그 버튼이 없다 (2026-12-15)", async () => {
  const { qc } = renderSummary(body());
  await expandAll();
  const failed = screen.getByRole("region", { name: "실패 사유" });
  expect(reasonRows(failed)).toHaveLength(5);
  expect(screen.getByRole("list", { name: "오류(errno)별 잡 수" })).toBeInTheDocument();
  act(() => { qc.setQueryData(["batch", "b1", "reasons"], reasonsOf(body({ item_total: 1400 }))); });
  expect(reasonRows(failed)).toHaveLength(5);
  await userEvent.click(screen.getByRole("button", { name: "모두 접기" }));
  expect(reasonRows(failed)).toHaveLength(0);
  expect(screen.getByRole("button", { name: "모두 펼치기" })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "표로 보기" }));
  expect(screen.queryByRole("button", { name: "모두 펼치기" })).toBeNull();
});

test("사유 거르기가 걸린 채로 열면 그 상태만 펼쳐져 있다 -- 무엇으로 걸렸는지 보인다. 상태 거르기만이면 접힌 채 (2026-12-15)", async () => {
  const r = renderSummary(body(), { activeStatus: "Cancelled", activeReason: "cancelled_by_batch" });
  const cancelled = await screen.findByRole("region", { name: "취소 사유" });
  expect(reasonRows(cancelled)).toHaveLength(1);
  expect(reasonRows(cancelled)[0]).toHaveAttribute("aria-pressed", "true");
  expect(reasonRows(screen.getByRole("region", { name: "실패 사유" }))).toHaveLength(0);
  // 펼쳐진 것도 사람이 접을 수 있다
  await userEvent.click(within(cancelled).getByRole("button", { expanded: true }));
  expect(reasonRows(cancelled)).toHaveLength(0);
  r.unmount();
  renderSummary(body(), { activeStatus: "Failed" });
  expect(reasonRows(await screen.findByRole("region", { name: "실패 사유" }))).toHaveLength(0);
});

test("사유 순위: 상태마다 수 내림차순, 짧은 사유 + 수 + 그 상태 안의 % · 사유 없음·모르는 코드도 행", async () => {
  renderSummary(body());
  await expandAll();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const rows = reasonRows(failed);
  expect(rows.map((b) => b.getAttribute("aria-label"))).toEqual([
    "목적지 공간 또는 쿼터가 가득 차 항목을 쓰거나 만들지 못했습니다 163개(실패의 68.8%) — 항목 목록을 이 사유로 거르기",
    "도구가 비정상 종료했습니다(MPI 중단) 61개(실패의 25.7%) — 항목 목록을 이 사유로 거르기",
    "일부 항목을 반영하지 못했습니다 6개(실패의 2.5%) — 항목 목록을 이 사유로 거르기",
    "zz_unknown_code 6개(실패의 2.5%) — 항목 목록을 이 사유로 거르기",
    "사유 기록 없음 1개(실패의 0.4%) — 항목 목록을 이 사유로 거르기",
  ]);
  expect(within(failed).getByRole("button", { expanded: true, name: /실패 237개\s*사유 5가지/ })).toBeInTheDocument();
  // 거부 0 은 단면이 없고, 취소는 있다
  expect(screen.queryByRole("region", { name: "거부 사유" })).toBeNull();
  expect(within(screen.getByRole("region", { name: "취소 사유" })).getByText("배치 취소로 종료되었습니다"))
    .toBeInTheDocument();
});

test("툴팁(마우스·포커스): 전체 사유 문장·코드·예시 항목 · 접근 설명도 같은 사실", async () => {
  renderSummary(body());
  await expandAll();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const first = reasonRows(failed)[0];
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
  await expandAll();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const rows = reasonRows(failed);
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

test("실패 근거: errno 분포(ENOSPC 공간 부족 -- 잡 수·읽은 잡 중 %), 중단·중단 연산, 실패 연산·도구, 분모 각주", async () => {
  renderSummary(body());
  await expandAll();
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
  await expandAll();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const items = within(within(failed).getByRole("list", { name: "오류(errno)별 잡 수" })).getAllByRole("listitem");
  const bar = (li: HTMLElement) => (li.querySelector("[aria-hidden] > span") as HTMLElement).style.width;
  expect(items[0]).toHaveTextContent("기타 오류");
  expect(bar(items[0])).toBe("100%");
  expect(bar(items[1])).toBe("50%");
});

test("실패 근거: 상한에 닿으면 그 사실, 읽은 요약이 0 이면 「없음」(0% 를 지어내지 않는다), 잡이 없으면 그 말", async () => {
  // 상한은 근거가 저장되기 전에 끝난 옛 항목에만 걸린다(서버 항목 근거, 2026-12-09) -- 각주도 옛 항목의 말이다
  const { unmount } = renderSummary(body({ failed_detail: detail({
    jobs_total: 9000, jobs_scanned: 7000, capped: true, legacy_total: 7000, legacy_scanned: 5000 }) }));
  await expandAll();
  expect(await screen.findByText(
    /그중 근거가 저장되기 전에 끝난 옛 항목 7,000개는 가장 최근 5,000개만 살폈습니다\(옛 항목 상한 5,000\)/)).toBeInTheDocument();
  expect(screen.queryByText(/그중 가장 최근 7,000개만/)).toBeNull();
  unmount();
  // 옛 파드(legacy_* 없음 -- 롤링 배포 창)는 그 파드의 뜻 그대로: 실패 항목 전체에 걸린 상한
  const old = renderSummary(body({ failed_detail: detail({ jobs_total: 9000, jobs_scanned: 5000, capped: true,
                                                           legacy_total: undefined, legacy_scanned: undefined }) }));
  await expandAll();
  expect(await screen.findByText(/그중 가장 최근 5,000개만 살폈습니다\(상한 5,000\)/)).toBeInTheDocument();
  old.unmount();
  const r2 = renderSummary(body({ failed_detail: detail({ jobs_read: 0, errnos: {}, ops: {}, aborted: 0, abort_ops: {} }) }));
  await expandAll();
  expect(await screen.findByText("잡 236개를 살폈지만 읽을 수 있는 결과 요약이 없습니다(요약 없음·옛 형식).")).toBeInTheDocument();
  expect(screen.queryByRole("list", { name: "오류(errno)별 잡 수" })).toBeNull();
  r2.unmount();
  renderSummary(body({ failed_detail: detail({ jobs_total: 0, jobs_scanned: 0, jobs_read: 0, tools: {} }) }));
  await expandAll();
  expect(await screen.findByText("실패 항목에 실행된 잡이 없어 결과 요약이 없습니다.")).toBeInTheDocument();
});

test("그룹 상한을 넘은 사유는 지우지 않고 수를 말한다(차트·표 둘 다)", async () => {
  renderSummary(body({ groups_omitted: { Failed: { groups: 12, count: 30 } } }));
  await expandAll();
  expect(await screen.findByText("그 밖의 사유 12가지(항목 30개)는 싣지 않았습니다 — 많은 순 상위 50가지만")).toBeInTheDocument();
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

test("툴팁은 사유 키로 붙는다 -- 폴링으로 순위가 바뀌면 옛 자리의 툴팁을 닫고, 다시 열면 그 사유를 보인다", async () => {
  const { qc } = renderSummary(body());
  await expandAll();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const second = reasonRows(failed)[1];
  fireEvent.focus(second);
  expect(await screen.findByRole("tooltip")).toHaveTextContent("tool_aborted");
  // 다음 폴링: tool_aborted 가 1위로(같은 사유 키의 버튼은 DOM 에서 자리를 옮긴다)
  const swapped = body({ groups: [
    { status: "Failed", reason_code: "tool_aborted", count: 170, seqs: [5] },
    { status: "Failed", reason_code: "destination_full", count: 60, seqs: [3] },
    { status: "Failed", reason_code: "sync_items_failed", count: 7, seqs: [7] }] });
  act(() => { qc.setQueryData(["batch", "b1", "reasons"], reasonsOf(swapped)); });
  await waitFor(() => expect(reasonRows(failed)[0].getAttribute("aria-label"))
    .toContain("도구가 비정상 종료했습니다"));
  expect(screen.queryByRole("tooltip")).toBeNull();                 // 옛 자리에 다른 사유를 보이지 않는다
  fireEvent.focus(reasonRows(failed)[0]);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("170개 · 실패의 71.7%");
  expect(tip).toHaveTextContent("tool_aborted");
  expect(tip).not.toHaveTextContent("destination_full");
});

// --- BatchDetail 연결: 막대 클릭 → ?status=&reason= → 항목 쪽 조회에 reason, 사유 칩으로 지운다 ---
const STATUSES = ["Queued", "Materialized", "Succeeded", "Failed", "Rejected", "Cancelled"];
const item = (seq: number, status: string, reason_code: string | null): BatchItem => ({
  seq, payload: { storage: "s1", target: `proj/T${seq}` }, status, request_id: `r${seq}`, reason_code });

function serveDetail(items: BatchItem[], calls: string[]) {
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
    const st = u.searchParams.get("status"), reason = u.searchParams.get("reason");
    calls.push(`items?status=${st}&reason=${reason}`);
    const hits = items.filter((it) => (st === null || it.status === st)
      && (reason === null || (reason === "-" ? it.reason_code === null : it.reason_code === reason)));
    return HttpResponse.json({ total: hits.length, offset: 0, limit: 100, items: hits,
                               filters: { q: null, status: st, reason } });
  }));
}
function Loc() {
  const l = useLocation();
  return <p data-testid="loc">{l.search}</p>;
}

test("BatchDetail: 사유 막대를 누르면 ?status=&reason= 으로 항목이 걸리고 목록으로 스크롤 · 사유 칩으로 지운다 · 상태 칩은 사유를 지운다",
     async () => {
  const items = [item(0, "Failed", "destination_full"), item(1, "Failed", "destination_full"), item(2, "Failed", null),
                 item(3, "Succeeded", null), item(4, "Cancelled", "cancelled_by_batch")];
  const calls: string[] = [];
  serveDetail(items, calls);
  const scroll = vi.fn();
  const had = Object.prototype.hasOwnProperty.call(Element.prototype, "scrollIntoView");
  const prevScroll = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = scroll;          // jsdom 엔 없다 -- 이 시험 동안만
  onTestFinished(() => {
    if (had) Element.prototype.scrollIntoView = prevScroll;
    else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<><BatchDetail /><Loc /></>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  await expandAll();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  await userEvent.click(reasonRows(failed)[0]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed&reason=destination_full"));
  await waitFor(() => expect(calls).toContain("items?status=Failed&reason=destination_full"));
  expect(await screen.findByRole("button", { name: "항목 1 상세" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "항목 2 상세" })).toBeNull();
  expect(scroll).toHaveBeenCalled();
  // 포커스는 항목 카드 머리로(스크롤만 하면 다음 Tab 이 위의 요약 버튼으로 끌고 간다) · 결과 수는 aria-live 영역이 말한다
  expect(screen.getByRole("heading", { name: "항목" })).toHaveFocus();
  const count = await screen.findByText("검색 결과 2개");
  expect(count).toHaveAttribute("aria-live", "polite");
  expect(screen.getByText("사유: 목적지 공간 또는 쿼터가 가득 차 항목을 쓰거나 만들지 못했습니다")).toBeInTheDocument();
  // 사유 기록 없음 = reason=-
  await userEvent.click(reasonRows(failed)[1]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed&reason=-"));
  expect(await screen.findByRole("button", { name: "항목 2 상세" })).toBeInTheDocument();
  expect(screen.getByText("사유: 사유 기록 없음")).toBeInTheDocument();
  // 칩의 ✕ = 사유만 지운다(상태는 남는다)
  await userEvent.click(screen.getByRole("button", { name: "사유 거르기 지우기(사유 기록 없음)" }));
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed"));
  // 상태 칩은 상태 단위의 새 거르기 -- 사유를 지운다
  await userEvent.click(reasonRows(failed)[0]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed&reason=destination_full"));
  await userEvent.click(screen.getByRole("button", { name: "Cancelled 1" }));
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Cancelled"));
});

test("BatchDetail: 검색 중에 사유 막대를 누르면 새 거르기라 검색어도 지운다(목록 수 = 막대 수) · 눌린 막대를 다시 누르면 사유만 푼다",
     async () => {
  const items = [item(0, "Failed", "destination_full"), item(1, "Failed", "destination_full"), item(2, "Failed", null),
                 item(3, "Succeeded", null)];
  const calls: string[] = [];
  serveDetail(items, calls);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={["/admin/batches/b1?q=T0"]}>
    <Routes><Route path="/admin/batches/:batchId" element={<><BatchDetail /><Loc /></>} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  const box = await screen.findByRole("searchbox");
  expect(box).toHaveValue("T0");
  await expandAll();
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  await userEvent.click(reasonRows(failed)[0]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed&reason=destination_full"));
  await waitFor(() => expect(box).toHaveValue(""));                         // 칸은 주소를 따라온다
  // 검색칸 → 주소의 늦은 쓰기가 방금 건 거르기를 지우지 않는다(같은 틱 두 번 쓰기 함정)
  await act(() => new Promise((r) => setTimeout(r, 400)));
  expect(screen.getByTestId("loc").textContent).toBe("?status=Failed&reason=destination_full");
  expect(await screen.findByText("검색 결과 2개")).toBeInTheDocument();         // 막대의 수(2)와 같다
  // 눌린 막대를 다시 누르면 사유 거르기만 푼다(상태는 남는다 -- 사유 칩 ✕ 와 같다)
  const pressed = reasonRows(failed)[0];
  expect(pressed).toHaveAttribute("aria-pressed", "true");
  await userEvent.click(pressed);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed"));
  expect(reasonRows(failed)[0]).toHaveAttribute("aria-pressed", "false");
});
