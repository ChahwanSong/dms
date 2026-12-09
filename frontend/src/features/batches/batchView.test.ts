import { describe, expect, test } from "vitest";
import { REASON_FILTER_UNSUPPORTED, REASON_NONE, directToolsOf, headerOf, itemMatches, pageOf, payloadsOf,
         reasonPickable, reasonsOf } from "./batchView";
import type { BatchItem, BatchSummary } from "../../lib/types";

const row = { batch_id: "b1", operation: "sync", status: "PreviewReady", max_concurrency: 2, item_count: 9,
              succeeded_count: 0, failed_count: 0, note: null, created_at: "" };
const item = (seq: number, over: Partial<BatchItem> = {}): BatchItem => ({
  seq, payload: { source_storage: "s1", source: `src${seq}`, destination_storage: "s2", destination: `dst${seq}` },
  status: "Materialized", request_id: `r${seq}`, reason_code: null, ...over });

test("headerOf(새 서버): 서버 집계를 그대로 — executing_count null·status_counts 의 0 을 접지 않는다, items 는 떼어 낸다", () => {
  const h = headerOf({ ...row, item_total: 3, status_counts: { Queued: 0, Failed: 3 }, first_payload: { storage: "s1" },
                       executing_count: null, direct_tools: null, items: [item(0)] } as BatchSummary);
  expect(h.item_total).toBe(3);
  expect(h.status_counts).toEqual({ Queued: 0, Failed: 3 });
  expect(h.executing_count).toBeNull();
  expect(h.first_payload).toEqual({ storage: "s1" });
  expect("items" in h).toBe(false);
});

test("headerOf(새 서버): 항목 0개는 0(모름이 아님), 0 인 executing_count 도 0 — 모양이 틀린 direct_tools 는 null", () => {
  const h = headerOf({ ...row, item_total: 0, status_counts: {}, first_payload: null, executing_count: 0,
                       direct_tools: { tools_known: "2", nsync: 1, undecided: 0 } } as unknown as BatchSummary);
  expect(h.item_total).toBe(0);
  expect(h.executing_count).toBe(0);
  expect(h.direct_tools).toBeNull();
  expect(h.first_payload).toBeNull();
});

test("headerOf(옛 파드 = item_total 없음): items 에서 수·상태별 수·첫 payload·실행 중 수·direct 셈을 파생한다", () => {
  const h = headerOf({ ...row, options: { direct: true }, items: [
    item(3, { job_state: "Executing", job_tool: "nsync" }),
    item(5, { status: "Queued", request_id: null }),
    item(7, { status: "Rejected" }),
  ] } as BatchSummary);
  expect(h.item_total).toBe(3);
  expect(h.status_counts).toEqual({ Materialized: 1, Queued: 1, Rejected: 1 });
  expect(h.first_payload).toEqual(item(3).payload);
  expect(h.executing_count).toBe(1);
  // 도구가 확인된 1개(nsync) · 미정 1개(Queued) — 거부로 끝난 항목은 미정이 아니다
  expect(h.direct_tools).toEqual({ tools_known: 1, nsync: 1, undecided: 1 });
});

test("headerOf(옛 파드): items 마저 없는 모양이면 항목 수는 배치 행 카운터 — 0 을 지어내지 않는다", () => {
  const h = headerOf({ ...row } as BatchSummary);
  expect(h.item_total).toBe(9);
  expect(h.first_payload).toBeNull();
});

test("directToolsOf: direct 가 명시 true 가 아니면 null, 도구는 job_tool 먼저(없으면 미리보기 v2 의 tool)", () => {
  expect(directToolsOf({ direct: "true" }, [item(0, { job_tool: "nsync" })])).toBeNull();
  expect(directToolsOf(undefined, [item(0, { job_tool: "nsync" })])).toBeNull();
  expect(directToolsOf({ direct: true }, [
    item(0, { job_tool: "dsync", preview_summary: { tool: "nsync", detail_version: 2 } as never }),
    item(1, { preview_summary: { tool: "nsync", detail_version: 2 } as never }),
    item(2, { status: "Failed" }),
  ])).toEqual({ tools_known: 2, nsync: 1, undecided: 0 });
});

test("itemMatches: q 는 target·source·destination 부분 문자열(대소문자 구분), status 는 정확 일치, 문자열 아닌 경로는 안 맞는다", () => {
  const it = item(0);
  expect(itemMatches(it, "", null)).toBe(true);
  expect(itemMatches(it, "dst0", null)).toBe(true);
  expect(itemMatches(it, "SRC0", null)).toBe(false);
  expect(itemMatches(it, "s1", null)).toBe(false);                    // 스토리지 이름은 검색 대상이 아니다
  expect(itemMatches(it, "", "Materialized")).toBe(true);
  expect(itemMatches(it, "", "Unknown")).toBe(false);
  expect(itemMatches(item(1, { payload: { target: 7 } }), "7", null)).toBe(false);
});

test("pageOf: 새 서버의 쪽은 그대로, 옛 파드 전체 응답은 같은 규칙으로 거르고 100개씩 자른다", () => {
  const fresh = { total: 1, offset: 0, limit: 100, items: [item(0)] };
  expect(pageOf(fresh, { page: 1, q: "", status: null })).toBe(fresh);
  const old = { ...row, items: Array.from({ length: 250 }, (_, i) => item(i, { status: i % 2 ? "Failed" : "Succeeded" })) };
  const p2 = pageOf(old, { page: 2, q: "", status: null });
  expect(p2.total).toBe(250);
  expect(p2.items.map((it) => it.seq)).toEqual(Array.from({ length: 100 }, (_, i) => 100 + i));
  const failed = pageOf(old, { page: 1, q: "src1", status: "Failed" });
  // src1·src1x·src1xx 중 홀수(Failed)만
  expect(failed.items.every((it) => it.status === "Failed" && String(it.payload.source).includes("src1"))).toBe(true);
  expect(failed.total).toBe(failed.items.length);
  expect(failed.total).toBeGreaterThan(0);
  expect(pageOf(old, { page: 9, q: "", status: null }).items).toEqual([]);   // 범위 밖 쪽 = 빈 쪽(total 은 그대로)
  expect(() => pageOf({ detail: "x" }, { page: 1, q: "", status: null })).toThrow();
});

describe("사유 거르기(2026-12-09 dms-k8s 이식 -- 사유 요약의 막대 클릭)", () => {
  test("reasonPickable: 사유 기록 없음(null)과 서버 상한(512자) 안의 코드만 거를 수 있다 -- 빈 코드·너무 긴 코드는 아니다", () => {
    expect(reasonPickable(null)).toBe(true);
    expect(reasonPickable("destination_full")).toBe(true);
    expect(reasonPickable("x".repeat(512))).toBe(true);
    expect(reasonPickable("x".repeat(513))).toBe(false);          // 서버 Query max_length 512 -- 보내면 422 로 목록이 굳는다
    expect(reasonPickable("")).toBe(false);
    // 글자 그대로 「-」인 코드(DB 변조 행)는 서버가 REASON_NONE(사유 기록 없음 = IS NULL)으로 읽는다 -- 보내면 누른 사유가 아니라
    // 사유 없는 항목이 「사유: 사유 기록 없음」 칩 밑에 걸린다(2026-12-09 리뷰)
    expect(reasonPickable(REASON_NONE)).toBe(false);
  });
  test("itemMatches: reason 은 정확 일치(접두 아님), REASON_NONE 은 사유 기록 없음 -- q 의 ssc 규칙(대소문자 구분)과 AND", () => {
    expect(itemMatches(item(0, { reason_code: "destination_full" }), "", null, "destination_full")).toBe(true);
    expect(itemMatches(item(0, { reason_code: "destination_full:x" }), "", null, "destination_full")).toBe(false);
    expect(itemMatches(item(0, { reason_code: null }), "", null, REASON_NONE)).toBe(true);
    expect(itemMatches(item(0, { reason_code: "x" }), "", null, REASON_NONE)).toBe(false);
    // 옛 파드의 항목은 reason_code 키 자체가 없을 수 있다 -- 그것도 사유 기록 없음이다(null 과 같게)
    const { reason_code: _drop, ...noKey } = item(0);
    expect(itemMatches(noKey as BatchItem, "", null, REASON_NONE)).toBe(true);
    expect(itemMatches(noKey as BatchItem, "", null, "x")).toBe(false);
    expect(itemMatches(item(0, { reason_code: "x", status: "Failed" }), "", "Rejected", "x")).toBe(false);   // 상태와 AND
    expect(itemMatches(item(0, { reason_code: "x" }), "dst0", null, "x")).toBe(true);
    expect(itemMatches(item(0, { reason_code: "x" }), "DST0", null, "x")).toBe(false);                        // q 는 ssc 규칙 그대로
    expect(itemMatches(item(0, { reason_code: "x" }), "", null, null)).toBe(true);                            // 생략 = 전체
  });
  test("pageOf: 사유로 거른 조회는 메아리에 reason 이 있어야 믿는다(모르는 파드의 거르지 않은 쪽을 거른 쪽으로 보이지 않는다)", () => {
    const env = { total: 1, offset: 0, limit: 100, items: [item(1)], filters: { q: null, status: "Failed", reason: "x" } };
    expect(pageOf(env, { page: 1, q: "", status: "Failed", reason: "x" })).toBe(env);
    const before = { ...env, filters: { q: null, status: "Failed" } };
    expect(() => pageOf(before, { page: 1, q: "", status: "Failed", reason: "x" })).toThrow(REASON_FILTER_UNSUPPORTED);
    // 메아리 자체가 없는 봉투(사유 거르기 이전의 ssc 파드)도 같다
    expect(() => pageOf({ total: 1, offset: 0, limit: 100, items: [] }, { page: 1, q: "", status: null, reason: "x" }))
      .toThrow(REASON_FILTER_UNSUPPORTED);
    expect(pageOf(before, { page: 1, q: "", status: "Failed" })).toBe(before);   // 사유로 거르지 않으면 지금 그대로
    expect(pageOf(before, { page: 1, q: "", status: "Failed", reason: null })).toBe(before);
    // 키가 있어도 값이 보낸 사유와 다르면 믿지 않는다 -- 파라미터를 떨군 채 reason:null 을 메아리하는 서버·프록시의 쪽은 거르지
    // 않은 목록이다(2026-12-09 리뷰)
    const dropped = { ...env, filters: { q: null, status: "Failed", reason: null } };
    expect(() => pageOf(dropped, { page: 1, q: "", status: "Failed", reason: "x" })).toThrow(REASON_FILTER_UNSUPPORTED);
    const other = { ...env, filters: { q: null, status: "Failed", reason: "y" } };
    expect(() => pageOf(other, { page: 1, q: "", status: "Failed", reason: "x" })).toThrow(REASON_FILTER_UNSUPPORTED);
    // 사유 기록 없음(REASON_NONE)도 같은 값으로 메아리돼야 믿는다
    const none = { ...env, filters: { q: null, status: "Failed", reason: REASON_NONE } };
    expect(pageOf(none, { page: 1, q: "", status: "Failed", reason: REASON_NONE })).toBe(none);
  });
  test("reasonsOf: 수 칸은 0 이상 정수만 -- 실패 근거의 수 칸 하나라도 이상하면 근거 전체를 모름(null), 사전은 이상한 칸만 뺀다", () => {
    const fd = (over: Record<string, unknown> = {}) => ({
      jobs_total: 3, jobs_scanned: 3, jobs_read: 2, aborted: 1, abort_ops: { write: 1 }, errnos: { 28: 2 }, ops: { write: 2 },
      tools: { dsync: 3 }, capped: false, cap: 5000, legacy_total: 0, legacy_scanned: 0, ...over });
    const body = (over: Record<string, unknown> = {}) => ({
      item_total: 4, status_counts: { Failed: 3, Succeeded: 1 }, groups: [], groups_omitted: {}, group_cap: 50,
      failed_detail: fd(), ...over });
    const detail = (over: Record<string, unknown>) => reasonsOf(body({ failed_detail: fd(over) }))!.failed_detail;
    expect(detail({})).toMatchObject({ jobs_total: 3, jobs_scanned: 3, jobs_read: 2, aborted: 1, cap: 5000, capped: false });
    // 분모·수 칸(jobs_scanned·jobs_read·aborted·cap)은 jobs_total 과 같은 규칙 -- 하나라도 수가 아니면 근거를 지어내지 않는다
    for (const bad of [{ jobs_scanned: "3" }, { jobs_read: "x" }, { aborted: null }, { cap: -1 }, { cap: undefined },
                       { jobs_read: -2 }]) {
      expect([bad, detail(bad)]).toEqual([bad, null]);
    }
    // capped 는 명시 true 만 참(「살피지 못한 옛 항목이 있다」는 지어내지 않는다)
    expect(detail({ capped: "yes" })!.capped).toBe(false);
    expect(detail({ capped: 1 })!.capped).toBe(false);
    expect(detail({ capped: true })!.capped).toBe(true);
    // 사전(errnos·abort_ops·ops·tools)은 0 이상 정수인 칸만 남긴다 -- 소수·음수·글자는 빼고 나머지는 그대로
    const d = detail({ errnos: { 28: 2.5, 5: -1, 13: 3 }, abort_ops: { write: 1, read: "2" }, ops: { copy: 0.5, write: 2 },
                       tools: { dsync: "3", nsync: 1 } })!;
    expect(d.errnos).toEqual({ 13: 3 });
    expect(d.abort_ops).toEqual({ write: 1 });
    expect(d.ops).toEqual({ write: 2 });
    expect(d.tools).toEqual({ nsync: 1 });
    // status_counts 의 소수는 수가 아니다
    expect(reasonsOf(body({ status_counts: { Failed: 1.5, Succeeded: 1 } }))!.status_counts).toEqual({ Succeeded: 1 });
    // 생략 그룹은 groups·count 둘 다 0 이상 수일 때만 싣고, group_cap 이 수가 아니면 0(글자 「50」을 수로 읽지 않는다)
    const r = reasonsOf(body({ groups_omitted: { Failed: { groups: "a", count: 1 }, Rejected: { groups: 2, count: -1 },
                                                 Cancelled: { groups: 2, count: 5 } }, group_cap: "50" }))!;
    expect(r.groups_omitted).toEqual({ Cancelled: { groups: 2, count: 5 } });
    expect(r.group_cap).toBe(0);
  });
  test("pageOf: 옛 전체 응답은 사유도 같은 규칙으로 거른다", () => {
    const all = { ...row, items: [item(0, { reason_code: "a" }), item(1, { reason_code: null }), item(2, { reason_code: "a" })] };
    expect(pageOf(all, { page: 1, q: "", status: null, reason: "a" }).items.map((x) => x.seq)).toEqual([0, 2]);
    expect(pageOf(all, { page: 1, q: "", status: null, reason: REASON_NONE }).items.map((x) => x.seq)).toEqual([1]);
  });
});

test("payloadsOf: items 목록을 읽고, 목록이 아니면 오류 — 빈 목록으로 접어 「항목 없음」을 지어내지 않는다", () => {
  expect(payloadsOf({ items: [{ seq: 0, payload: { target: "a" }, status: "Queued" }] })).toHaveLength(1);
  expect(payloadsOf({ ...row, items: [item(0)] })).toHaveLength(1);           // 옛 파드 전체 응답도 같은 자리
  expect(() => payloadsOf({ items: null })).toThrow();
  expect(() => payloadsOf(null)).toThrow();
});
