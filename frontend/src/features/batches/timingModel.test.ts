// 소요 시간 규칙의 화면 쪽(2026-12-15): 공용 사례(timingCases.json)로 서버 batch_timing 과 같은 답인지 + 응답 거르기 · 이어 세기 · 시간축.
import { describe, expect, test } from "vitest";
import SHARED from "./timingCases.json";
import { axisOf } from "./timingChart";
import { newestJob, PHASE_INFO, PHASES, secText, segmentsOf, steadySkew, tickOverview, timingOf, type BatchTimingView,
         type PhaseKey } from "./timingModel";
import type { DataJob } from "../../lib/types";

test("단계 목록·순서와 「일하는 단계」가 서버와 같다(공용 사례 파일)", () => {
  expect(PHASES).toEqual(SHARED.phases);
  expect(PHASES.filter((p) => PHASE_INFO[p].work)).toEqual(SHARED.work);
});

describe("segmentsOf -- 서버 tests/test_batch_timing.py 와 같은 사례", () => {
  for (const c of SHARED.cases) {
    test(c.name, () => {
      const got = segmentsOf({ requestCreatedAt: c.request_created_at, requestState: c.request_state,
                               requestEndedAt: c.request_ended_at, job: c.job }, Date.parse(c.now) / 1000);
      if (c.expect === null) { expect(got).toBeNull(); return; }
      const origin = Date.parse(c.request_created_at) / 1000;
      expect([got!.live, got!.unsplit]).toEqual([c.expect.live, c.expect.unsplit]);
      expect(got!.segments.map((s) => [s.phase, s.start - origin, s.end - origin])).toEqual(c.expect.segments);
    });
  }
  test("브라우저 시계가 서버보다 뒤여도 음수가 되지 않는다", () => {
    const live = SHARED.cases.find((c) => c.name.includes("미리보기가 지금까지"))!;
    const got = segmentsOf({ requestCreatedAt: live.request_created_at, requestState: live.request_state, requestEndedAt: null,
                             job: live.job }, Date.parse(live.request_created_at) / 1000 - 500)!;
    expect(got.segments.every((s) => s.end >= s.start)).toBe(true);
  });
});

test("secText: 0 은 「0초」, 하루를 넘으면 날로", () => {
  expect([0, 59, 90, 3600, 5400, 86_400, 100_000].map(secText))
    .toEqual(["0초", "59초", "1분 30초", "1시간", "1시간 30분", "1일", "1일 3시간"]);
});

test("steadySkew: 서버 시각의 초 절사·왕복으로 뒤로 흔들려도 가장 앞선 값을 지키고, 시계가 크게 바뀌면 새로 잡는다", () => {
  const seen: number[] = [];
  [2600, 3400, 2500, 3100, 3450].reduce<number | null>((acc, m) => { const v = steadySkew(acc, m); seen.push(v); return v; }, null);
  expect(seen).toEqual([2600, 3400, 3400, 3400, 3450]);
  expect(steadySkew(3450, -600_000)).toBe(-600_000);
});

test("newestJob: 만든 시각이 가장 늦은 잡(목록 순서와 무관), 없으면 null", () => {
  const j = (job_id: string, created_at: string) => ({ job_id, created_at }) as unknown as DataJob;
  expect(newestJob([])).toBeNull();
  expect(newestJob([j("b", "2026-12-15T10:05:00Z"), j("a", "2026-12-15T10:00:00Z")])!.job_id).toBe("b");
  expect(newestJob([j("a", "2026-12-15T10:00:00Z"), j("b", "2026-12-15T10:00:00Z")])!.job_id).toBe("b");
});

const phase = (key: PhaseKey, spans: [number, number][], over: Record<string, unknown> = {}) => ({
  key, count: 2, live: 0, wall_s: spans.reduce((a, [s, e]) => a + e - s, 0), sum_s: 10, median_s: 5, max_s: 6, max_seq: 1,
  max_live: false, first_s: spans[0][0], last_s: spans[spans.length - 1][1], spans, ...over });
const body = (over: Record<string, unknown> = {}) => ({
  as_of: "2026-12-15T10:10:00Z", round: { seq: 0, started_at: "2026-12-15T10:00:00Z", via: null }, attempts: 2, retries: 0, live: 1,
  unknown: 0, started_at: "2026-12-15T10:00:00Z", ended_at: null, wall_s: 600, span_s: 600,
  phases: [phase("preview", [[0, 100]]), phase("execution", [[100, 300], [400, 600]], { live: 1, max_live: true })],
  slowest: [{ seq: 1, index: 1, request_id: "r1", live: true, work_s: 250, total_s: 600, phases: { preview: 50, execution: 200 },
              payload: { storage: "s1", target: "a" } },
            { seq: 0, index: 0, request_id: "r0", live: false, work_s: 100, total_s: 300, phases: { preview: 100 }, payload: null }],
  ...over });

test("timingOf: view 를 모르는 옛 파드(전체 배치 응답)는 null, 이상한 칸은 빼고 모르는 수는 지어내지 않는다", () => {
  expect(timingOf({ batch_id: "b1", items: [] })).toBeNull();
  expect(timingOf(null)).toBeNull();
  const t = timingOf(body({ phases: [phase("preview", [[0, 100]], { median_s: null, max_seq: null }), { key: "nope" },
                                     phase("execution", [[5, 1], [1, 5]] as [number, number][])],
                            slowest: [{ seq: "x" }], unknown: "?" }))!;
  expect(t.phases.map((p) => p.key)).toEqual(["preview", "execution"]);
  expect([t.phases[0].median_s, t.phases[0].max_seq, t.unknown]).toEqual([null, null, 0]);
  expect(t.phases[1].spans).toEqual([[1, 5]]);                       // 거꾸로 선 구간은 버린다
  expect(t.slowest).toEqual([]);
  // 새 칸이 없는 응답(직전 빌드)은 0·거짓으로 읽고, 잴 것이 없던 max 는 null 로 남는다
  expect([t.wait_s, t.phases[0].unsplit]).toEqual([0, 0]);
  expect(timingOf(body({ phases: [phase("execution", [[0, 9]], { unsplit: 2, max_s: null, median_s: null })] }))!.phases[0])
    .toMatchObject({ unsplit: 2, max_s: null, median_s: null });
});

test("timingOf: 못 읽는 시작·끝 시각은 null -- 그대로 두면 시각을 만드는 자리가 던져 화면 전체가 오류로 간다", () => {
  const t = timingOf(body({ started_at: "1-01-01T00:00:00Z", ended_at: "9999-12-31T23:59:59Z" }))!;
  expect([t.started_at, t.ended_at]).toEqual([null, null]);
});

test("tickOverview: 진행 중인 것만 늘린다 -- 끝난 단계·항목은 그대로, 기다리는 항목은 일한 시간이 늘지 않는다", () => {
  const t = timingOf(body())!;
  const u = tickOverview(t, 7);
  expect([u.wall_s, u.span_s, u.wait_s]).toEqual([607, 607, 0]);          // 일하는 단계가 돌고 있으면 기다리기만 한 시간은 그대로
  const idle = timingOf(body({ phases: [phase("confirm", [[0, 600]], { live: 1, max_s: null })], wait_s: 500 }))!;
  expect([tickOverview(idle, 7).wait_s, tickOverview(idle, 7).phases[0].max_s]).toEqual([507, null]);
  expect(u.phases[0]).toEqual(t.phases[0]);
  expect(u.phases[1]).toMatchObject({ wall_s: 407, sum_s: 17, max_s: 13, median_s: 5, spans: [[100, 300], [400, 607]] });
  expect(u.slowest[0]).toMatchObject({ work_s: 257, total_s: 607, phases: { preview: 50, execution: 207 } });
  expect(u.slowest[1]).toEqual(t.slowest[1]);
  const waiting = timingOf(body({ slowest: [{ seq: 1, index: 1, request_id: "r1", live: true, work_s: 50, total_s: 90,
                                              phases: { preview: 50, confirm: 40 }, payload: null }] }))!;
  expect(tickOverview(waiting, 7).slowest[0]).toMatchObject({ work_s: 50, total_s: 97, phases: { preview: 50, confirm: 47 } });
  // 재점검을 마치고 앞선 작업을 기다리는 중 -- 흐름 순으로는 재점검이 뒤지만 늘어나는 것은 기다린 시간이다(서버가 지금 단계를 싣는다)
  const held = { seq: 1, index: 1, request_id: "r1", live: true, work_s: 50, total_s: 90, phases: { path_wait: 40, exec_preflight: 50 } };
  expect(tickOverview(timingOf(body({ slowest: [{ ...held, phase: "path_wait" }] }))!, 7).slowest[0])
    .toMatchObject({ work_s: 50, total_s: 97, phases: { path_wait: 47, exec_preflight: 50 } });
  expect(timingOf(body({ slowest: [{ ...held, phase: "?" }, { ...held, request_id: "r2" }] }))!.slowest.map((s) => s.phase)).toEqual([null, null]);
  expect(tickOverview({ ...t, live: 0 }, 7)).toEqual({ ...t, live: 0 });      // 끝난 배치는 늘지 않는다
});

describe("axisOf -- 시간축", () => {
  const view = (phases: ReturnType<typeof phase>[], span_s: number): BatchTimingView =>
    timingOf(body({ phases, span_s, wall_s: span_s, live: 0 }))!;
  test("보통은 비례 그대로 -- 눈금은 한국시간으로 떨어지는 시각, 글자는 양 끝 시각 글자의 자리를 비운다", () => {
    const a = axisOf(view([phase("preview", [[0, 600]]), phase("execution", [[600, 3600]])], 3600));
    expect([a.at(0), a.at(1800), a.at(3600), a.breaks.length]).toEqual([0, 50, 100, 0]);
    expect(a.ticks.length).toBeGreaterThan(1);
    expect(a.ticks.every((k) => k.epoch % a.step === 0)).toBe(true);
    const labels = a.ticks.filter((k) => k.label);
    expect(labels.length).toBeGreaterThan(0);
    expect(labels.every((k) => k.left >= 28 && k.left <= 72)).toBe(true);
  });
  test("일한 시간 전체보다 긴 쉼만 줄인다 -- 사람이 다음 날 확인해도 미리보기·실행이 점이 되지 않는다", () => {
    const day = 20 * 3600;
    const a = axisOf(view([phase("preview", [[0, 180]]), phase("confirm", [[180, 180 + day]]),
                           phase("execution", [[180 + day, 480 + day]])], 480 + day));
    expect(a.breaks).toHaveLength(1);
    expect(a.breaks[0]).toMatchObject({ from: 180, to: 180 + day, width: 8 });
    expect(a.at(180)).toBeCloseTo(92 * (180 / 480), 5);                // 나머지 92% 를 일한 시간끼리 비례로 나눈다
    expect(a.at(480 + day) - a.at(180 + day)).toBeCloseTo(92 * (300 / 480), 5);
    expect(a.at(480 + day)).toBeCloseTo(100, 5);
    expect(a.ticks.every((k) => k.left < a.breaks[0].left || k.left > a.breaks[0].left + 8)).toBe(true);
    // 눈금 수는 폭이 정한다 -- 20시간을 1분 눈금으로 세지 않는다
    expect(a.ticks.length).toBeLessThan(8);
  });
  test("글자는 이웃과 겹치지 않는다 -- 줄인 사이를 건너 가까워진 눈금, 초까지 적는 눈금(더 넓다)도", () => {
    for (const span of [8, 45, 100, 138, 700, 2463, 9000, 86_400, 700_000]) {
      for (const cut of [false, true]) {
        const p = cut ? [phase("preview", [[0, span / 2]]), phase("execution", [[span / 2 + span * 20 + 600, span * 21 + 600]])]
          : [phase("execution", [[0, span]])];
        const a = axisOf(view(p as ReturnType<typeof phase>[], cut ? span * 21 + 600 : span));
        const at = a.ticks.filter((k) => k.label).map((k) => k.left);
        const [gap, edge] = a.step < 60 ? [22, 32] : [16, 28];
        expect(at.every((x, i) => x >= edge && x <= 100 - edge && (i === 0 || x - at[i - 1] >= gap)), `${span} ${cut}`).toBe(true);
        expect(a.ticks.length, `${span} ${cut}`).toBeLessThanOrEqual(8);
      }
    }
  });
  test("일한 시간보다 짧은 쉼·5분 미만의 쉼은 그대로 둔다", () => {
    expect(axisOf(view([phase("preview", [[0, 1000]]), phase("execution", [[1900, 2000]])], 2000)).breaks).toHaveLength(0);
    expect(axisOf(view([phase("preview", [[0, 10]]), phase("execution", [[200, 210]])], 210)).breaks).toHaveLength(0);
  });
  test("쉼이 많아도 줄인 폭의 합은 40% 를 넘지 않고, 자리는 뒤로 가지 않는다", () => {
    const spans = Array.from({ length: 12 }, (_, i): [number, number] => [i * 10_000, i * 10_000 + 5]);
    const a = axisOf(view([phase("execution", spans)], 110_005));
    expect(a.breaks).toHaveLength(11);
    expect(a.breaks.reduce((acc, b) => acc + b.width, 0)).toBeCloseTo(40, 5);
    const at = Array.from({ length: 400 }, (_, i) => a.at(i * 275));
    expect(at.every((x, i) => i === 0 || x >= at[i - 1])).toBe(true);
  });
  test("목록보다 긴 축(수십 년)도 눈금 수는 폭이 정한다 -- 화면을 얼리지 않는다", () => {
    const a = axisOf(view([phase("execution", [[0, 2_500_000_000]])], 2_500_000_000));
    expect(a.ticks.length).toBeGreaterThan(0);
    expect(a.ticks.length).toBeLessThanOrEqual(8);
  });
  test("폭이 0 인 배치(모두 0초)도 나누기 오류 없이 그린다", () => {
    const a = axisOf(view([phase("start_wait", [[0, 0]])], 0));
    expect(Number.isFinite(a.at(0)) && a.ticks.length === 0).toBe(true);
  });
});

test("일한 단계와 기다린 단계의 색이 갈린다 -- 기다림은 모두 같은 회색", () => {
  for (const p of PHASES) expect(PHASE_INFO[p].fill === "bg-phase-wait").toBe(!PHASE_INFO[p].work);
});
