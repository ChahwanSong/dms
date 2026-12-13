import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { beforeAll, afterAll, afterEach, test, expect, vi } from "vitest";
import { useBatches, useUpdateBatch, useUpdateBatchItem, useDeleteBatch, useDeleteBatches,
         useReplaceBatchItems, useRerunBatchItems, needsBatchConfirm, headerPollInterval, useBatch,
         useBatchPayloads, SCHEDULED_IDLE_POLL_MS, isSkipPreview, skipPreviewable, skipPreviewLive,
         skipHoldHoldsAutoConfirm, useDisableSkipPreview, usePauseBatch, useResumeBatch, useBatchItems, useBatchReasons,
         BATCH_PAUSED_POLL_MS, BATCH_REASONS_POLL_MS } from "./useBatches";
import type { BatchHeader } from "./batchView";
import type { Query } from "@tanstack/react-query";
const server = setupServer();
beforeAll(() => server.listen()); afterEach(() => server.resetHandlers()); afterAll(() => server.close());
test("useUpdateBatch PATCHes and invalidates batch queries", async () => {
  let patched: any = null;
  server.use(http.patch("/api/admin/batches/b1", async ({ request }) => {
    patched = await request.json();
    return HttpResponse.json({ batch_id: "b1", name: "n" });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const spy = { calls: [] as unknown[] };
  const origInvalidate = qc.invalidateQueries.bind(qc);
  qc.invalidateQueries = ((opts: unknown) => { spy.calls.push(opts); return origInvalidate(opts as never); }) as never;
  const { result } = renderHook(() => useUpdateBatch("b1"), { wrapper: ({children}) =>
    <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  result.current.mutate({ name: "n", note: "m" });
  await waitFor(() => expect(patched).toEqual({ name: "n", note: "m" }));
  // 저장 후 상세·목록 쿼리 무효화(onSettled) — 화면이 옛 이름을 계속 그리면 안 된다
  await waitFor(() => expect(spy.calls).toEqual(expect.arrayContaining([
    expect.objectContaining({ queryKey: ["batch", "b1"] }),
    expect.objectContaining({ queryKey: ["batches"] }),
  ])));
});

test("useUpdateBatchItem PUTs item payload and invalidates batch queries", async () => {
  let sent: any = null;
  server.use(http.put("/api/admin/batches/b1/items/2", async ({ request }) => {
    sent = await request.json();
    return HttpResponse.json({ seq: 2, status: "Queued" });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const spy = { calls: [] as unknown[] };
  const origInvalidate = qc.invalidateQueries.bind(qc);
  qc.invalidateQueries = ((opts: unknown) => { spy.calls.push(opts); return origInvalidate(opts as never); }) as never;
  const { result } = renderHook(() => useUpdateBatchItem("b1"), { wrapper: ({children}) =>
    <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  result.current.mutate({ seq: 2, item: { storage: "s1", target: "edited" } });
  await waitFor(() => expect(sent).toEqual({ storage: "s1", target: "edited" }));
  // 저장 후 상세·목록 쿼리 무효화(onSettled) — 화면이 옛 payload 를 계속 그리면 안 된다
  await waitFor(() => expect(spy.calls).toEqual(expect.arrayContaining([
    expect.objectContaining({ queryKey: ["batch", "b1"] }),
    expect.objectContaining({ queryKey: ["batches"] }),
  ])));
});

test("useReplaceBatchItems PUTs {items} 컬렉션 and invalidates batch queries", async () => {
  let sent: any = null;
  server.use(http.put("/api/admin/batches/b1/items", async ({ request }) => {
    sent = await request.json();
    return HttpResponse.json({ replaced: 2 });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const spy = { calls: [] as unknown[] };
  const origInvalidate = qc.invalidateQueries.bind(qc);
  qc.invalidateQueries = ((opts: unknown) => { spy.calls.push(opts); return origInvalidate(opts as never); }) as never;
  const { result } = renderHook(() => useReplaceBatchItems("b1"), { wrapper: ({children}) =>
    <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  result.current.mutate([{ storage: "s1", target: "x" }, { storage: "s1", target: "y" }]);
  await waitFor(() => expect(sent).toEqual({ items: [
    { storage: "s1", target: "x" }, { storage: "s1", target: "y" }] }));
  // 교체 후 상세·목록 쿼리 무효화(onSettled) — 화면이 옛 항목을 계속 그리면 안 된다
  await waitFor(() => expect(spy.calls).toEqual(expect.arrayContaining([
    expect.objectContaining({ queryKey: ["batch", "b1"] }),
    expect.objectContaining({ queryKey: ["batches"] }),
  ])));
});

test("useRerunBatchItems POSTs {seqs} and invalidates batch queries", async () => {
  let sent: any = null;
  server.use(http.post("/api/admin/batches/b1/items:rerun", async ({ request }) => {
    sent = await request.json();
    return HttpResponse.json({ requeued: 1, skipped: [
      { seq: 5, reason: "batch_item_not_rerunnable" }], status: "Running" });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const spy = { calls: [] as unknown[] };
  const origInvalidate = qc.invalidateQueries.bind(qc);
  qc.invalidateQueries = ((opts: unknown) => { spy.calls.push(opts); return origInvalidate(opts as never); }) as never;
  const { result } = renderHook(() => useRerunBatchItems("b1"), { wrapper: ({children}) =>
    <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  result.current.mutate([0, 5]);
  await waitFor(() => expect(sent).toEqual({ seqs: [0, 5] }));
  // 부분 성공은 isError 가 아니라 **데이터**다 — 서버가 requeued/skipped 로 말한다
  await waitFor(() => expect(result.current.data).toEqual({ requeued: 1,
    skipped: [{ seq: 5, reason: "batch_item_not_rerunnable" }], status: "Running" }));
  // 재실행 후 상세·목록 무효화(onSettled) — 화면이 옛 항목 상태를 계속 그리면 안 된다
  await waitFor(() => expect(spy.calls).toEqual(expect.arrayContaining([
    expect.objectContaining({ queryKey: ["batch", "b1"] }),
    expect.objectContaining({ queryKey: ["batches"] }),
  ])));
});

test("useBatches fetches list", async () => {
  server.use(http.get("/api/admin/batches", () => HttpResponse.json([{batch_id:"b1",operation:"scan",
    status:"Running",max_concurrency:2,item_count:3,succeeded_count:1,failed_count:0,note:null,created_at:""}])));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  const { result } = renderHook(() => useBatches(), { wrapper: ({children}) =>
    <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  await waitFor(() => expect(result.current.data?.[0].batch_id).toBe("b1"));
});

test("needsBatchConfirm: 확인 흐름은 sync·rm 명시 집합 — scan·모르는 연산·부재는 아니다(DB 신뢰 경계)", () => {
  expect(needsBatchConfirm("sync")).toBe(true);
  expect(needsBatchConfirm("rm")).toBe(true);
  for (const op of ["scan", "bogus", "", undefined]) expect(needsBatchConfirm(op)).toBe(false);
});

test("useBatches({enabled:false}) 는 조회하지 않는다 — 배치 스케줄러 추가 창이 열렸을 때만 같은 키로 읽는다", async () => {
  let hits = 0;
  server.use(http.get("/api/admin/batches", () => { hits += 1; return HttpResponse.json([]); }));
  const qc = new QueryClient({ defaultOptions:{ queries:{ retry:false }}});
  const wrapper = ({children}: {children: React.ReactNode}) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  const { result, rerender } = renderHook(({ on }) => useBatches({ enabled: on }), { wrapper, initialProps: { on: false } });
  await new Promise((r) => setTimeout(r, 50));
  expect(hits).toBe(0);
  expect(result.current.fetchStatus).toBe("idle");
  rerender({ on: true });
  await waitFor(() => expect(result.current.data).toEqual([]));
  expect(hits).toBe(1);
  // 같은 키(["batches"]) -- 배치 목록 화면과 캐시를 나눠 쓴다
  expect(qc.getQueryData(["batches"])).toEqual([]);
});

// 배치 삭제는 그 배치의 스케줄·회차 기록도 지운다(서버 같은 트랜잭션) -- 스케줄러 화면이 지운 배치의 스케줄을 남겨 보이지 않게
// 두 삭제 훅 모두 ["batch-schedules"] 를 무효화한다(2026-11-16).
function spyInvalidate(qc: QueryClient) {
  const calls: unknown[] = [];
  const orig = qc.invalidateQueries.bind(qc);
  qc.invalidateQueries = ((opts: unknown) => { calls.push(opts); return orig(opts as never); }) as never;
  return calls;
}

test("useDeleteBatch 는 성공하면 배치 스케줄 목록도 무효화한다", async () => {
  server.use(http.delete("/api/admin/batches/b1", () => HttpResponse.json({ deleted: "b1" })),
             http.get("/api/admin/batches", () => HttpResponse.json([])));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const calls = spyInvalidate(qc);
  const { result } = renderHook(() => useDeleteBatch("b1"), { wrapper: ({children}) =>
    <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  result.current.mutate();
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(calls).toEqual(expect.arrayContaining([expect.objectContaining({ queryKey: ["batch-schedules"] })]));
});

test("useDeleteBatches(목록 일괄 삭제)도 배치 스케줄 목록을 무효화한다", async () => {
  server.use(http.delete("/api/admin/batches/:id", () => HttpResponse.json({ deleted: "x" })));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const calls = spyInvalidate(qc);
  const { result } = renderHook(() => useDeleteBatches(), { wrapper: ({children}) =>
    <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  result.current.mutate(["b1", "b2"]);
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(calls).toEqual(expect.arrayContaining([
    expect.objectContaining({ queryKey: ["batches"] }),
    expect.objectContaining({ queryKey: ["batch-schedules"] }),
  ]));
});

// --- 종단 배치 머리 폴링(2026-11-16 리뷰): 켜진 스케줄이 사람 없이 종단 배치를 되살리므로 멈추지 않는다 ---------------------
const NOW = Date.parse("2026-11-16T16:00:00Z");
const head = (status: string, schedule?: unknown) => ({ batch_id: "b1", status, schedule } as unknown as BatchHeader);
const sch = (over: object = {}) => ({ schedule_id: "s1", kind: "daily", spec: { hour: 2, minute: 0 }, enabled: true,
  next_run_at: "2026-11-16T17:00:00Z", last_run_at: null, last_outcome: null, last_reason_code: null,
  paused_reason_code: null, ...over });
const at = (ms: number) => new Date(NOW + ms).toISOString();

test("headerPollInterval: 비종단·모름은 2.5초, 스케줄 없는 종단은 멈춤", () => {
  expect(headerPollInterval(undefined, NOW)).toBe(2500);
  expect(headerPollInterval(head("Running"), NOW)).toBe(2500);
  expect(headerPollInterval(head("PreviewReady", sch()), NOW)).toBe(2500);
  for (const s of [undefined, null, sch({ enabled: false }), sch({ enabled: 0 }), sch({ enabled: "1" }),
                   sch({ next_run_at: null }), sch({ next_run_at: "garbage" })]) {
    expect(headerPollInterval(head("Completed", s), NOW)).toBe(false);
  }
});

test("headerPollInterval: 켜진 스케줄의 종단 배치는 다음 회차가 멀면 30초, 직전·직후는 2.5초, 한참 지나면 다시 30초", () => {
  expect(headerPollInterval(head("Completed", sch({ next_run_at: at(3_600_000) })), NOW)).toBe(SCHEDULED_IDLE_POLL_MS);
  expect(headerPollInterval(head("Cancelled", sch({ enabled: 1, next_run_at: at(20_000) })), NOW)).toBe(17_500);
  expect(headerPollInterval(head("Completed", sch({ next_run_at: at(3_000) })), NOW)).toBe(2500);
  expect(headerPollInterval(head("Completed", sch({ next_run_at: at(-60_000) })), NOW)).toBe(2500);
  expect(headerPollInterval(head("Completed", sch({ next_run_at: at(-300_000) })), NOW)).toBe(SCHEDULED_IDLE_POLL_MS);
});

test("useBatch: 켜진 스케줄이 걸린 Completed 배치는 다시 조회해 스케줄러가 되살린 상태(Running)를 본다", async () => {
  let n = 0;
  server.use(http.get("/api/admin/batches/b1", () => {
    n += 1;
    return HttpResponse.json({ batch_id: "b1", operation: "scan", status: n === 1 ? "Completed" : "Running",
      max_concurrency: 1, item_count: 1, succeeded_count: 0, failed_count: 0, note: null, created_at: "",
      item_total: 1, status_counts: {}, first_payload: null, executing_count: null, direct_tools: null,
      schedule: sch({ next_run_at: new Date(Date.now() + 1000).toISOString() }) });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result } = renderHook(() => useBatch("b1"), { wrapper: ({children}) =>
    <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  await waitFor(() => expect(result.current.data?.status).toBe("Completed"));
  await waitFor(() => expect(result.current.data?.status).toBe("Running"), { timeout: 5000 });
}, 10_000);

test("useBatchPayloads: 전역 staleTime(5초) 안에 다시 열어도 다시 받는다(staleTime 0)", async () => {
  let n = 0;
  server.use(http.get("/api/admin/batches/b1", () => { n += 1; return HttpResponse.json({ items: [] }); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 5000 } } });
  const { result, rerender } = renderHook(({ on }: { on: boolean }) => useBatchPayloads("b1", on), {
    initialProps: { on: true },
    wrapper: ({children}) => <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(n).toBe(1);
  rerender({ on: false });
  rerender({ on: true });
  await waitFor(() => expect(n).toBe(2));
});

// --- 사유 거르기·사유 요약(2026-12-09 dms-k8s 이식) ---
const wrap = (qc: QueryClient) => ({ wrapper: ({ children }: { children: React.ReactNode }) =>
  <QueryClientProvider client={qc}>{children}</QueryClientProvider> });

test("useBatchItems: 사유 거르기는 reason 으로 싣고, 메아리에 reason 이 없는 쪽(사유 거르기를 모르는 파드)은 거른 쪽으로 믿지 않는다",
     async () => {
  const seen: URLSearchParams[] = [];
  let echo: Record<string, unknown> | undefined = { q: null, status: "Failed", reason: "-" };
  const one = { seq: 1, payload: { target: "a" }, status: "Failed", request_id: "r1", reason_code: null };
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    seen.push(new URL(request.url).searchParams);
    return HttpResponse.json({ total: 1, offset: 0, limit: 100, items: [one], ...(echo ? { filters: echo } : {}) }); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result } = renderHook(() => useBatchItems("b1", { page: 1, q: "", status: "Failed", reason: "-" }, "Running"),
                                wrap(qc));
  await waitFor(() => expect(result.current.data?.total).toBe(1));
  expect(seen[0].get("view")).toBe("items");
  expect(seen[0].get("status")).toBe("Failed");
  expect(seen[0].get("reason")).toBe("-");
  // 사유로 거르지 않으면 reason 을 싣지 않는다
  const qc0 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const r0 = renderHook(() => useBatchItems("b1", { page: 1, q: "", status: null }, "Running"), wrap(qc0));
  await waitFor(() => expect(r0.result.current.isSuccess).toBe(true));
  expect(seen[seen.length - 1].has("reason")).toBe(false);
  // 사유 거르기 이전 파드: reason 을 무시하고 거르지 않은 쪽(메아리에 reason 이 없다 · 메아리 자체가 없다)
  for (const old of [{ q: null, status: "Failed" }, undefined]) {
    echo = old;
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const r2 = renderHook(() => useBatchItems("b1", { page: 1, q: "", status: "Failed", reason: "x" }, "Running"), wrap(qc2));
    await waitFor(() => expect(r2.result.current.isError).toBe(true));
    expect((r2.result.current.error as Error).message).toContain("사유 거르기");
  }
});

const reasonsBody = { item_total: 3, status_counts: { Queued: 1, Materialized: 0, Succeeded: 0, Failed: 2, Rejected: 0,
  Cancelled: 0 }, groups: [{ status: "Failed", reason_code: "x", count: 2, seqs: [1, 2] }], groups_omitted: {},
  group_cap: 50, failed_detail: { jobs_total: 0, jobs_scanned: 0, jobs_read: 0, aborted: 0, abort_ops: {}, errnos: {},
  ops: {}, tools: {}, capped: false, cap: 5000, legacy_total: 0, legacy_scanned: 0 } };
// 캐시의 Query.options 타입(QueryOptions)엔 observer 옵션이 없다 -- 훅이 넘긴 값(함수 또는 수)을 그대로 꺼내 지금 상태로 읽는다.
const reasonsInterval = (qc: QueryClient) => {
  const query = qc.getQueryCache().find({ queryKey: ["batch", "b1", "reasons"] }) as Query;
  const v = (query.options as unknown as { refetchInterval: number | false | ((q: Query) => number | false) }).refetchInterval;
  return typeof v === "function" ? v(query) : v;
};

test("useBatchReasons: 키 [batch, id, reasons](무효화 접두 유지)·?view=reasons, 진행 중엔 10초 폴링, 종단이면 한 번 더 받고 멈춘다",
     async () => {
  const seen: string[] = [];
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    seen.push(new URL(request.url).search); return HttpResponse.json(reasonsBody); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result, rerender } = renderHook(({ st }: { st: string }) => useBatchReasons("b1", st),
                                          { ...wrap(qc), initialProps: { st: "Running" } });
  await waitFor(() => expect(result.current.data?.item_total).toBe(3));
  expect(seen[0]).toBe("?view=reasons");
  expect(result.current.data?.groups).toEqual([{ status: "Failed", reason_code: "x", count: 2, seqs: [1, 2] }]);
  expect(reasonsInterval(qc)).toBe(BATCH_REASONS_POLL_MS);
  expect(BATCH_REASONS_POLL_MS).toBe(10_000);
  // 종단으로 넘어가는 순간 한 번 더 받고(마지막 항목들의 끝 사유 -- useBatchItems 와 같은 이유), 그 뒤로는 멈춘다
  rerender({ st: "Completed" });
  await waitFor(() => expect(seen.length).toBe(2));
  expect(reasonsInterval(qc)).toBe(false);
  // 처음부터 종단인 배치는 한 번만 받는다(앞 상태 모름 -- 두 번 받지 않는다)
  const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const before = seen.length;
  const r2 = renderHook(() => useBatchReasons("b1", "Completed"), wrap(qc2));
  await waitFor(() => expect(r2.result.current.isSuccess).toBe(true));
  await new Promise((r) => setTimeout(r, 30));
  expect(seen.length - before).toBe(1);
});

test("useBatchReasons: 사유 요약 모양이 아닌 응답(view 를 모르는 옛 파드의 전체 배치)은 null -- 카드를 그리지 않는다", async () => {
  server.use(http.get("/api/admin/batches/b1", () => HttpResponse.json({ batch_id: "b1", operation: "scan",
    status: "Running", item_count: 1, items: [{ seq: 0, payload: {}, status: "Failed", request_id: null, reason_code: "x" }] })));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result } = renderHook(() => useBatchReasons("b1", "Running"), wrap(qc));
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(result.current.data).toBeNull();
});

test("skipPreviewable·isSkipPreview: 미리보기 생략은 sync·rm 명시 집합, 배치는 skip_preview === true 일 때만 -- scan·모르는 연산·부재는 아니다", () => {
  expect(skipPreviewable("sync")).toBe(true);
  expect(skipPreviewable("rm")).toBe(true);
  for (const op of ["scan", "bogus", "", undefined]) expect(skipPreviewable(op)).toBe(false);
  expect(isSkipPreview({ operation: "rm", skip_preview: true })).toBe(true);
  expect(isSkipPreview({ operation: "sync" })).toBe(false);                       // 부재 = 꺼짐(옛 서버)
  expect(isSkipPreview({ operation: "scan", skip_preview: true })).toBe(false);   // 변조 행이어도 scan 엔 생략 문구를 짓지 않는다
  expect(isSkipPreview(undefined)).toBe(false);
});

test("skipPreviewLive: 서버 _skip_preview_change 의 「켜짐」 거울 -- 생략 칸이 있고 자동 실행이 같은 사람으로 켜졌을 때만", () => {
  const live = { operation: "rm", skip_preview: true, skip_preview_by: "ops", auto_confirm: true, auto_confirm_by: "ops" };
  expect(skipPreviewLive(live)).toBe(true);
  expect(skipPreviewLive({ ...live, auto_confirm: false, auto_confirm_by: null })).toBe(false);   // 낡은 칸(자동 실행 꺼짐)
  expect(skipPreviewLive({ ...live, auto_confirm_by: "mason" })).toBe(false);                    // 낡은 칸(다른 사람)
  expect(skipPreviewLive({ ...live, skip_preview: false, skip_preview_by: null })).toBe(false);  // 꺼짐
  expect(skipPreviewLive({ ...live, skip_preview_by: undefined, auto_confirm_by: undefined })).toBe(false);  // 부재(옛 서버)
  expect(skipPreviewLive({ ...live, operation: "scan" })).toBe(false);                           // 변조 행
});

test("skipHoldHoldsAutoConfirm: 생략 고유 사유(skip_preview_*)가 아닌 생략 보류는 auto_confirm_hold 의 값 -- 자동 확인도 보류다", () => {
  // ssc 의 경로 바인딩(auto_confirm_storage_changed)은 auto_confirm_hold 단계라 자동 확인도 실제로 보류된다 -- 참.
  for (const code of ["auto_confirm_not_admin", "auto_confirm_not_privileged", "auto_confirm_privileged_disabled",
                      "auto_confirm_sync_only", "chown_name_not_supported", "auto_confirm_storage_changed"])
    expect(skipHoldHoldsAutoConfirm(code)).toBe(true);
  // ssc 의 요청자 자격 단계(skip_preview_requester_not_privileged)는 생략 hold 에만 있다 -- 자동 확인은 보류되지 않는다(거짓).
  for (const code of ["skip_preview_without_auto_confirm", "skip_preview_sync_rm_only", "skip_preview_off",
                      "skip_preview_requester_not_privileged"])
    expect(skipHoldHoldsAutoConfirm(code)).toBe(false);
  expect(skipHoldHoldsAutoConfirm(null)).toBe(false);                             // 보류 없음
  expect(skipHoldHoldsAutoConfirm(undefined)).toBe(false);                        // 부재(옛 서버)
});

test("useDisableSkipPreview POSTs :skip-preview-off and invalidates batch queries", async () => {
  let hit = 0;
  server.use(http.post("/api/admin/batches/b1:skip-preview-off", () => {
    hit += 1; return HttpResponse.json({ batch_id: "b1", skip_preview: false }); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const spy = vi.spyOn(qc, "invalidateQueries");
  const { result } = renderHook(() => useDisableSkipPreview("b1"), { wrapper: ({children}) =>
    <QueryClientProvider client={qc}>{children}</QueryClientProvider> });
  result.current.mutate();
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(hit).toBe(1);
  expect(spy).toHaveBeenCalledWith({ queryKey: ["batch", "b1"] });
  expect(spy).toHaveBeenCalledWith({ queryKey: ["batches"] });
});

// --- 배치 일시중단·재시작(2026-12-12) ---
test("usePauseBatch·useResumeBatch: 본문 없이 :pause·:resume 을 POST 하고 상세·목록을 무효화한다", async () => {
  const sent: string[] = [];
  const capture = async ({ request }: { request: Request }) => {
    sent.push(`${new URL(request.url).pathname} ${await request.text()}`.trim());
    return HttpResponse.json({ status: "Pausing", stopped: 1, pending: 1 });
  };
  server.use(http.post(/\/api\/admin\/batches\/b1:(pause|resume)$/, capture));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const spy = vi.spyOn(qc, "invalidateQueries");
  const { result } = renderHook(() => ({ pause: usePauseBatch("b1"), resume: useResumeBatch("b1") }), wrap(qc));
  result.current.pause.mutate();
  await waitFor(() => expect(result.current.pause.isSuccess).toBe(true));
  expect(spy.mock.calls.map((c) => c[0]?.queryKey)).toEqual([["batch", "b1"], ["batches"]]);
  result.current.resume.mutate();
  await waitFor(() => expect(result.current.resume.isSuccess).toBe(true));
  expect(sent).toEqual(["/api/admin/batches/b1:pause", "/api/admin/batches/b1:resume"]);
});

test("폴링: 일시중단된 배치(Paused)는 머리·항목·사유 모두 15초, 끄는 중(Pausing)은 그대로 -- 멈춘 순간 항목·사유를 한 번 더 받는다", async () => {
  const hits: Record<string, number> = { summary: 0, items: 0, reasons: 0 };
  let status = "Pausing";
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    const view = new URL(request.url).searchParams.get("view")!;
    hits[view] += 1;
    if (view === "reasons") return HttpResponse.json(reasonsBody);
    if (view === "items") return HttpResponse.json({ total: 0, offset: 0, limit: 100, items: [], filters: { q: null, status: null, reason: null } });
    return HttpResponse.json({ batch_id: "b1", operation: "scan", status, max_concurrency: 1, note: null, created_at: "",
      options: {}, item_total: 3, status_counts: {} });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const params = { page: 1, q: "", status: null };
  const { rerender } = renderHook(({ st }: { st: string }) => {
    useBatch("b1"); useBatchItems("b1", params, st); useBatchReasons("b1", st);
  }, { ...wrap(qc), initialProps: { st: "Pausing" } });
  await waitFor(() => expect(hits).toEqual({ summary: 1, items: 1, reasons: 1 }));
  const every = (key: unknown[]) => {
    const query = qc.getQueryCache().find({ queryKey: key }) as Query;
    // 항목·사유 훅은 refetchInterval 을 값으로, 머리 훅은 함수로 넘긴다(위 reasonsInterval 과 같은 규칙)
    const v = (query.options as unknown as { refetchInterval: number | false | ((q: Query) => number | false) }).refetchInterval;
    return typeof v === "function" ? v(query) : v;
  };
  const all = () => [every(["batch", "b1"]), every(["batch", "b1", "items", params]), every(["batch", "b1", "reasons"])];
  await waitFor(() => expect(all()).toEqual([2500, 2500, BATCH_REASONS_POLL_MS]));
  // 머리가 Paused 를 본 순간: 항목·사유의 앞선 조회가 15초 동안 낡은 채 남지 않게 한 번 더
  status = "Paused";
  await qc.refetchQueries({ queryKey: ["batch", "b1"], exact: true });
  rerender({ st: "Paused" });
  await waitFor(() => expect([hits.items, hits.reasons]).toEqual([2, 2]));
  expect(all()).toEqual([BATCH_PAUSED_POLL_MS, BATCH_PAUSED_POLL_MS, BATCH_PAUSED_POLL_MS]);
  expect(BATCH_PAUSED_POLL_MS).toBe(15_000);
});
