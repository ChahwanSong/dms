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
  http.get("/api/user/requests/:rid/jobs", () => HttpResponse.json([])));
beforeAll(() => server.listen()); afterEach(() => server.resetHandlers()); afterAll(() => server.close());

// 실제 배치(1316 항목, Failed 237)의 모양 -- 사용자 보고의 수 그대로.
const detail = (over: Record<string, unknown> = {}) => ({
  jobs_total: 236, jobs_scanned: 236, jobs_read: 230, aborted: 61, abort_ops: { write: 50, read: 8, other: 3 },
  errnos: { 28: 163, 5: 12, 77: 2 }, ops: { write: 170, copy: 4, unknown: 1 }, tools: { dsync: 200, nsync: 36 },
  capped: false, cap: 5000, ...over });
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
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const r = render(<QueryClientProvider client={qc}>
    <BatchReasonSummary batchId="b1" batchStatus="Completed" activeStatus={props.activeStatus ?? null}
                        activeReason={props.activeReason ?? null} onPick={onPick} />
  </QueryClientProvider>);
  return { ...r, onPick };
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
    expect(shortReason("destination_full")).toBe("목적지 공간 또는 쿼터가 가득 차 항목을 쓰지 못했습니다");
    expect(shortReason(null)).toBe("사유 기록 없음");
    expect(shortReason("zz_unknown_code")).toBe("zz_unknown_code");
  });
  test("statusPartsOf: 진행 중 = Queued + Materialized, 알려진 상태 밖은 「기타 상태」로 차이를 말한다", () => {
    const r = reasonsOf(body({ item_total: 10, status_counts: { Queued: 2, Materialized: 1, Succeeded: 4, Failed: 1 } }))!;
    const rows = statusPartsOf(r).map((x) => [x.part.label, x.count]);
    expect(rows).toEqual([["성공", 4], ["실패", 1], ["거부", 0], ["취소", 0], ["진행 중", 3], ["기타 상태", 2]]);
  });
  test("reasonsOf: 이상한 칸은 빼고(지어내지 않는다), 전체 배치 응답(옛 파드)은 null", () => {
    const r = reasonsOf(body({ groups: [{ status: "Failed", reason_code: 7, count: 1, seqs: [] },
                                        { status: "Failed", reason_code: "x", count: -1, seqs: [] },
                                        { status: "Failed", reason_code: "ok", count: 2, seqs: [1, "z", 2.5] }],
                               failed_detail: { jobs_total: "a" } }))!;
    expect(r.groups).toEqual([{ status: "Failed", reason_code: "ok", count: 2, seqs: [1] }]);
    expect(r.failed_detail).toBeNull();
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
    <BatchReasonSummary batchId="b1" batchStatus="Completed" activeStatus={null} activeReason={null} onPick={() => {}} />
  </QueryClientProvider>);
  await waitFor(() => expect(hits).toBe(1));
  await act(() => new Promise((r) => setTimeout(r, 20)));
  expect(container).toBeEmptyDOMElement();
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
    <BatchReasonSummary batchId="b1" batchStatus="Running" activeStatus={null} activeReason={null} onPick={() => {}} />
  </QueryClientProvider>);
  await waitFor(() => expect(hits).toBe(1));
  await act(() => new Promise((r) => setTimeout(r, 20)));
  expect(prev.container).toBeEmptyDOMElement();
});

test("머리: 상태 타일(수·전체 대비 %)과 분할 막대의 접근 이름이 모든 조각의 수·비율을 말한다", async () => {
  renderSummary(body());
  expect(await screen.findByRole("region", { name: "실패·거부·취소 사유" })).toBeInTheDocument();
  expect(screen.getByText("실행되지 않은 항목 239개 — 전체 1,316개의 18.2%", { exact: false })).toBeInTheDocument();
  const tiles = screen.getByRole("list", { name: "상태별 항목 수" });
  const failedTile = within(tiles).getByText("실패").closest("li")!;
  expect(failedTile).toHaveTextContent("237");
  expect(failedTile).toHaveTextContent("18%");
  // 0 도 값이다 -- 거부 0 · 0%
  expect(within(tiles).getByText("거부").closest("li")!).toHaveTextContent("00%");
  const bar = screen.getByRole("img", { name: /항목 상태 구성/ });
  expect(bar.getAttribute("aria-label")).toContain("성공 1,077개(81.8%)");
  expect(bar.getAttribute("aria-label")).toContain("실패 237개(18%)");
  // 0 인 조각은 그리지 않는다(성공·실패·취소 셋)
  expect(bar.children).toHaveLength(3);
});

test("사유 순위: 상태마다 수 내림차순, 짧은 사유 + 수 + 그 상태 안의 % · 사유 없음·모르는 코드도 행", async () => {
  renderSummary(body());
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const rows = within(failed).getAllByRole("button");
  expect(rows.map((b) => b.getAttribute("aria-label"))).toEqual([
    "목적지 공간 또는 쿼터가 가득 차 항목을 쓰지 못했습니다 163개(실패의 68.8%) — 항목 목록을 이 사유로 거르기",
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

test("행을 누르면 onPick(상태, 사유) -- 사유 없음은 null · 걸린 거르기와 같은 행은 눌림(aria-pressed)", async () => {
  const { onPick } = renderSummary(body(), { activeStatus: "Failed", activeReason: "-" });
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  const rows = within(failed).getAllByRole("button");
  await userEvent.click(rows[0]);
  expect(onPick).toHaveBeenLastCalledWith("Failed", "destination_full");
  await userEvent.click(rows[4]);
  expect(onPick).toHaveBeenLastCalledWith("Failed", null);
  expect(rows[4]).toHaveAttribute("aria-pressed", "true");
  expect(rows[0]).toHaveAttribute("aria-pressed", "false");
  // 키보드(버튼이라 Enter)
  act(() => rows[1].focus());
  await userEvent.keyboard("{Enter}");
  expect(onPick).toHaveBeenLastCalledWith("Failed", "tool_aborted");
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

test("실패 근거: 상한에 닿으면 그 사실, 읽은 요약이 0 이면 「없음」(0% 를 지어내지 않는다), 잡이 없으면 그 말", async () => {
  const { unmount } = renderSummary(body({ failed_detail: detail({ jobs_total: 9000, jobs_scanned: 5000, capped: true }) }));
  expect(await screen.findByText(/그중 가장 최근 5,000개만 살폈습니다\(상한 5,000\)/)).toBeInTheDocument();
  unmount();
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
  expect(rows[1]).toHaveTextContent("실패목적지 공간 또는 쿼터가 가득 차 항목을 쓰지 못했습니다destination_full16368.8%3, 9, 11, 12, 20");
  expect(rows[5]).toHaveTextContent("실패사유 기록 없음10.4%40");
  expect(rows[6]).toHaveTextContent("취소배치 취소로 종료되었습니다cancelled_by_batch2100%1300, 1301");
  expect(within(table).queryAllByRole("button")).toHaveLength(0);
  const errnoTable = screen.getByRole("table", { name: "실패 잡의 오류(errno)별 잡 수" });
  expect(within(errnoTable).getAllByRole("row")[1]).toHaveTextContent("공간 부족ENOSPC · errno 2816370.9%");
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
  const failed = await screen.findByRole("region", { name: "실패 사유" });
  await userEvent.click(within(failed).getAllByRole("button")[0]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed&reason=destination_full"));
  await waitFor(() => expect(calls).toContain("items?status=Failed&reason=destination_full"));
  expect(await screen.findByRole("button", { name: "항목 1 상세" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "항목 2 상세" })).toBeNull();
  expect(scroll).toHaveBeenCalled();
  expect(screen.getByText("사유: 목적지 공간 또는 쿼터가 가득 차 항목을 쓰지 못했습니다")).toBeInTheDocument();
  // 사유 기록 없음 = reason=-
  await userEvent.click(within(failed).getAllByRole("button")[1]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed&reason=-"));
  expect(await screen.findByRole("button", { name: "항목 2 상세" })).toBeInTheDocument();
  expect(screen.getByText("사유: 사유 기록 없음")).toBeInTheDocument();
  // 칩의 ✕ = 사유만 지운다(상태는 남는다)
  await userEvent.click(screen.getByRole("button", { name: "사유 거르기 지우기(사유 기록 없음)" }));
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed"));
  // 상태 칩은 상태 단위의 새 거르기 -- 사유를 지운다
  await userEvent.click(within(failed).getAllByRole("button")[0]);
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Failed&reason=destination_full"));
  await userEvent.click(screen.getByRole("button", { name: "Cancelled 1" }));
  await waitFor(() => expect(screen.getByTestId("loc").textContent).toBe("?status=Cancelled"));
});
