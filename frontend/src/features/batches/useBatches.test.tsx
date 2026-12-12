import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";
import { beforeAll, afterAll, afterEach, test, expect, vi } from "vitest";
import { useBatch, useBatchItems, useBatchReasons, useBatches, useUpdateBatch, useUpdateBatchItem,
         useReplaceBatchItems, useRerunBatchItems, needsBatchConfirm, isSkipPreview, skipPreviewable,
         skipHoldHoldsAutoConfirm, skipPreviewLive, useDisableSkipPreview, usePauseBatch, useResumeBatch,
         BATCH_PAUSED_POLL_MS, BATCH_REASONS_POLL_MS } from "./useBatches";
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

// --- 상세 쪽 조회(2026-11-16): 머리 ?view=summary · 항목 ?view=items -- 옛 파드(view 무시 → 전체 응답)는 같은 모양으로 물러선다 ---
const fullBatch = { batch_id: "b1", operation: "scan", status: "Running", max_concurrency: 1, item_count: 2,
  succeeded_count: 0, failed_count: 0, note: null, created_at: "", options: {},
  items: [{ seq: 3, payload: { storage: "s1", target: "a" }, status: "Queued", request_id: null, reason_code: null },
          { seq: 4, payload: { storage: "s1", target: "b" }, status: "Failed", request_id: null, reason_code: "x" }] };
const wrap = (qc: QueryClient) => ({ wrapper: ({ children }: { children: React.ReactNode }) =>
  <QueryClientProvider client={qc}>{children}</QueryClientProvider> });

test("useBatch: ?view=summary 로 묻고, 옛 파드의 전체 응답이면 items 에서 머리를 파생한다(items 는 버린다)", async () => {
  const seen: string[] = [];
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    seen.push(new URL(request.url).search); return HttpResponse.json(fullBatch); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result } = renderHook(() => useBatch("b1"), wrap(qc));
  await waitFor(() => expect(result.current.data?.item_total).toBe(2));
  expect(seen[0]).toBe("?view=summary");
  expect(result.current.data?.status_counts).toEqual({ Queued: 1, Failed: 1 });
  expect(result.current.data?.first_payload).toEqual({ storage: "s1", target: "a" });
  expect("items" in (result.current.data ?? {})).toBe(false);
});

test("useBatchItems: 쪽·검색·상태를 쿼리로 싣고, 옛 파드의 전체 응답은 화면에서 거르고 자른다", async () => {
  const seen: URLSearchParams[] = [];
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    seen.push(new URL(request.url).searchParams); return HttpResponse.json(fullBatch); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result } = renderHook(() => useBatchItems("b1", { page: 1, q: "B", status: "Failed" }, "Running"), wrap(qc));
  await waitFor(() => expect(result.current.data?.total).toBe(1));
  expect(result.current.data?.items.map((it) => it.seq)).toEqual([4]);
  const p = seen[0];
  expect([p.get("view"), p.get("offset"), p.get("limit"), p.get("q"), p.get("status")])
    .toEqual(["items", "0", "100", "B", "Failed"]);
});

test("useBatchItems: 사유 거르기는 reason 으로 싣고, 메아리에 reason 이 없는 쪽(사유 거르기를 모르는 파드)은 거른 쪽으로 믿지 않는다",
     async () => {
  const seen: URLSearchParams[] = [];
  let echo: Record<string, unknown> = { q: null, status: "Failed", reason: "-" };
  server.use(http.get("/api/admin/batches/b1", ({ request }) => {
    seen.push(new URL(request.url).searchParams);
    return HttpResponse.json({ total: 1, offset: 0, limit: 100, items: [fullBatch.items[1]], filters: echo }); }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result } = renderHook(() => useBatchItems("b1", { page: 1, q: "", status: "Failed", reason: "-" }, "Running"),
                                wrap(qc));
  await waitFor(() => expect(result.current.data?.total).toBe(1));
  expect(seen[0].get("reason")).toBe("-");
  echo = { q: null, status: "Failed" };                      // 직전 파드: reason 을 무시하고 거르지 않은 쪽
  const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const r2 = renderHook(() => useBatchItems("b1", { page: 1, q: "", status: "Failed", reason: "x" }, "Running"), wrap(qc2));
  await waitFor(() => expect(r2.result.current.isError).toBe(true));
  expect((r2.result.current.error as Error).message).toContain("사유 거르기");
});

// --- 사유 요약(?view=reasons, 2026-12-09) ---
const reasonsBody = { item_total: 3, status_counts: { Queued: 1, Materialized: 0, Succeeded: 0, Failed: 2, Rejected: 0,
  Cancelled: 0 }, groups: [{ status: "Failed", reason_code: "x", count: 2, seqs: [1, 2] }], groups_omitted: {},
  group_cap: 50, failed_detail: { jobs_total: 0, jobs_scanned: 0, jobs_read: 0, aborted: 0, abort_ops: {}, errnos: {},
  ops: {}, tools: {}, capped: false, cap: 5000 } };
// 캐시의 Query.options 타입(QueryOptions)엔 observer 옵션이 없다 -- 훅이 넘긴 함수를 그대로 꺼내 지금 상태로 불러 본다.
const intervalOf = (qc: QueryClient, id: string) => {
  const query = qc.getQueryCache().find({ queryKey: ["batch", id, "reasons"] }) as Query;
  const fn = (query.options as unknown as { refetchInterval: (q: Query) => number | false }).refetchInterval;
  return fn(query);
};
const reasonsInterval = (qc: QueryClient) => intervalOf(qc, "b1");

test("useBatchReasons: 키 [batch, id, reasons](무효화 접두 유지)·?view=reasons, 진행 중엔 10초 폴링, 종단이면 멈춘다", async () => {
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
  // 종단으로 넘어가는 순간 한 번 더 받고(마지막 항목들의 끝 사유), 그 뒤로는 멈춘다
  rerender({ st: "Completed" });
  await waitFor(() => expect(seen.length).toBe(2));
  expect(reasonsInterval(qc)).toBe(false);
});

test("useBatchReasons: 404(기록 삭제)면 멈추고, 사유 요약 모양이 아닌 응답(옛 파드의 전체 배치)은 null", async () => {
  server.use(http.get("/api/admin/batches/b1", () => HttpResponse.json(fullBatch)));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { result } = renderHook(() => useBatchReasons("b1", "Running"), wrap(qc));
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(result.current.data).toBeNull();
  server.use(http.get("/api/admin/batches/b2", () => HttpResponse.json({ detail: "batch_not_found" }, { status: 404 })));
  const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const r2 = renderHook(() => useBatchReasons("b2", "Running"), wrap(qc2));
  await waitFor(() => expect(r2.result.current.isError).toBe(true));
  expect(intervalOf(qc2, "b2")).toBe(false);
});

test("needsBatchConfirm: 확인 흐름은 sync·rm 명시 집합 — scan·모르는 연산·부재는 아니다(DB 신뢰 경계)", () => {
  expect(needsBatchConfirm("sync")).toBe(true);
  expect(needsBatchConfirm("rm")).toBe(true);
  for (const op of ["scan", "bogus", "", undefined]) expect(needsBatchConfirm(op)).toBe(false);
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
  for (const code of ["auto_confirm_not_admin", "auto_confirm_not_privileged", "auto_confirm_privileged_disabled",
                      "auto_confirm_sync_only", "chown_name_not_supported"]) expect(skipHoldHoldsAutoConfirm(code)).toBe(true);
  for (const code of ["skip_preview_without_auto_confirm", "skip_preview_sync_rm_only", "skip_preview_off"])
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
    return HttpResponse.json({ ...fullBatch, items: undefined, batch_id: "b1", status, item_total: 3 });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const params = { page: 1, q: "", status: null };
  const { rerender } = renderHook(({ st }: { st: string }) => {
    useBatch("b1"); useBatchItems("b1", params, st); useBatchReasons("b1", st);
  }, { ...wrap(qc), initialProps: { st: "Pausing" } });
  await waitFor(() => expect(hits).toEqual({ summary: 1, items: 1, reasons: 1 }));
  const every = (key: unknown[]) => {
    const query = qc.getQueryCache().find({ queryKey: key }) as Query;
    return (query.options as unknown as { refetchInterval: (q: Query) => number | false }).refetchInterval(query);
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
