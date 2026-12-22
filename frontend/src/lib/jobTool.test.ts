import { describe, test, expect } from "vitest";
import SHARED from "./fanoutLimitCases.json";
import { fanoutNotes, toolSummary } from "./jobTool";
import type { WorkerPool } from "./types";

test("단면 배치(dsync/dscan/drm)는 도구 + 총 노드 수", () => {
  expect(toolSummary({ tool: "dsync", worker_pool: { node_count: 2, process_count: 8 } }))
    .toBe("dsync · 2 노드");
});

test("양면 배치(nsync)는 소스·목적지 노드 수를 각각 말한다", () => {
  expect(toolSummary({ tool: "nsync", worker_pool: {
    source_count: 2, destination_count: 3, node_count: 5, process_count: 20 } }))
    .toBe("nsync · 소스 2 + 목적지 3 노드");
});

test("tool 이 null/부재면 null — 계획 전은 표시 자체를 생략한다", () => {
  expect(toolSummary({ tool: null, worker_pool: { node_count: 2 } })).toBeNull();
  expect(toolSummary({})).toBeNull();
  expect(toolSummary(undefined)).toBeNull();
});

test("worker_pool 이 없거나 수치가 아니면 도구 이름만 — 수치를 지어내지 않는다", () => {
  expect(toolSummary({ tool: "dscan" })).toBe("dscan");
  expect(toolSummary({ tool: "dscan", worker_pool: null })).toBe("dscan");
  expect(toolSummary({ tool: "dscan", worker_pool: { node_count: null } })).toBe("dscan");
});

test("노드 수 0 은 정상값이라 그대로 적는다(null≠0)", () => {
  expect(toolSummary({ tool: "dsync", worker_pool: { node_count: 0 } }))
    .toBe("dsync · 0 노드");
  expect(toolSummary({ tool: "nsync", worker_pool: { source_count: 1, destination_count: 0 } }))
    .toBe("nsync · 소스 1 + 목적지 0 노드");
});

test("한쪽 면 수치만 있으면 양면 문구를 만들지 않고 총 노드로 물러선다(반쪽 진실 금지)", () => {
  expect(toolSummary({ tool: "nsync", worker_pool: { source_count: 2, node_count: 4 } }))
    .toBe("nsync · 4 노드");
});

// ---- 노드 CPU 상한(2026-10-16): 워커는 프로세스 수만큼 CPU 코어를 요청하고 planner·stepper 가 노드가 담는 만큼으로 줄인다 ----

test("procs_per_node 가 있으면 노드당 프로세스를 붙인다", () => {
  expect(toolSummary({ tool: "dsync", worker_pool: { node_count: 4, process_count: 4,
    procs_per_node: 1, procs_per_node_requested: 1 } })).toBe("dsync · 4 노드 × 1 프로세스");
  expect(toolSummary({ tool: "nsync", worker_pool: { source_count: 2, destination_count: 3, node_count: 5,
    procs_per_node: 2, procs_per_node_requested: 2 } })).toBe("nsync · 소스 2 + 목적지 3 노드 × 2 프로세스");
});

test("toolSummary 는 머리만 — 줄어든 단계(노드 CPU 상한 등)는 붙이지 않는다(2026-12-15 fanoutNotes 로 분리)", () => {
  expect(toolSummary({ tool: "dsync", worker_pool: { node_count: 4, process_count: 4,
    procs_per_node: 1, procs_per_node_requested: 2 } })).toBe("dsync · 4 노드 × 1 프로세스");
  expect(toolSummary({ tool: "nsync", worker_pool: { source_count: 1, destination_count: 1,
    procs_per_node: 3, procs_per_node_requested: 8 } }))
    .toBe("nsync · 소스 1 + 목적지 1 노드 × 3 프로세스");
});

test("옛 행(fanout_limits 없음)이 노드 CPU 상한으로 줄었으면 라벨 없이 「B → 노드 CPU 상한 P」(조용히 줄이지 않는다)", () => {
  expect(fanoutNotes({ node_count: 4, process_count: 4, procs_per_node: 1, procs_per_node_requested: 2 }))
    .toEqual(["프로세스: 2 → 노드 CPU 상한 1"]);
  expect(fanoutNotes({ source_count: 1, destination_count: 1, procs_per_node: 3, procs_per_node_requested: 8 }))
    .toEqual(["프로세스: 8 → 노드 CPU 상한 3"]);
  // 줄지 않았으면 줄이 없다
  expect(fanoutNotes({ node_count: 4, procs_per_node: 2, procs_per_node_requested: 2 })).toEqual([]);
});

test("요청값을 모르면(키 없음·null·숫자 아님) 클램프 문구를 지어내지 않는다", () => {
  expect(toolSummary({ tool: "dscan", worker_pool: { node_count: 2, procs_per_node: 1 } }))
    .toBe("dscan · 2 노드 × 1 프로세스");
  expect(fanoutNotes({ node_count: 2, procs_per_node: 1 })).toEqual([]);
  expect(fanoutNotes({ node_count: 2, procs_per_node: 1, procs_per_node_requested: null })).toEqual([]);
  expect(fanoutNotes({ node_count: 2, procs_per_node: 1, procs_per_node_requested: "8" as unknown as number })).toEqual([]);
  expect(fanoutNotes(null)).toEqual([]);
  expect(fanoutNotes(undefined)).toEqual([]);
});

test("이 기능 전에 계획된 잡(procs_per_node 없음)은 종전 그대로 — process_count 로 노드당 값을 지어내지 않는다", () => {
  expect(toolSummary({ tool: "dsync", worker_pool: { node_count: 2, process_count: 8 } })).toBe("dsync · 2 노드");
  expect(toolSummary({ tool: "dsync", worker_pool: { node_count: 2, procs_per_node: null } })).toBe("dsync · 2 노드");
  // 노드 수를 모르면 도구 이름만(노드당 값만 떠도는 문구를 만들지 않는다)
  expect(toolSummary({ tool: "dsync", worker_pool: { procs_per_node: 1 } })).toBe("dsync");
});

// ---- 정책 기본값·배치 지정 상한(2026-12-15): 줄어든 단계를 줄마다(fanoutNotes) ----

const wp = (extra: WorkerPool, limits: Record<string, unknown>): WorkerPool =>
  ({ ...extra, fanout_limits: { policy: "dsync", ...limits } as WorkerPool["fanout_limits"] });
const P = (asked: number | null, limit: number, kind: string) => ({ procs_per_node: { asked, limit, kind } });
const N = (asked: number | null, limit: number, kind: string, perSide = false) =>
  ({ nodes: { asked, limit, kind, per_side: perSide } });

test("프로세스 줄 표: 지정 + 정책 컷 + CPU 컷 / 정책 컷 / CPU 컷 / CPU 모름 / 컷 없음", () => {
  // 지정 32 → 정책 상한 16 → 노드 CPU 상한 8
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 16 }, P(32, 16, "batch"))))
    .toEqual(["프로세스: 지정 32 → 정책 상한 16 → 노드 CPU 상한 8"]);
  // 지정 32 → 정책 상한 16
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 16, procs_per_node_requested: 16 }, P(32, 16, "batch"))))
    .toEqual(["프로세스: 지정 32 → 정책 상한 16"]);
  // 지정 16 → 노드 CPU 상한 8(정책이 자르지 않았다)
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 16 }, P(16, 32, "batch"))))
    .toEqual(["프로세스: 지정 16 → 노드 CPU 상한 8"]);
  // 비배치 지정(변조·시험 경로)은 정책 기본값으로 잘린다 — kind default
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8 }, P(32, 8, "default"))))
    .toEqual(["프로세스: 지정 32 → 정책 기본값 8"]);
  // 고른 노드의 CPU 상한을 몰라 기본값으로 접음
  expect(fanoutNotes(wp({ node_count: 1, procs_per_node: 8, procs_per_node_requested: 8 }, P(32, 8, "cpu_unknown"))))
    .toEqual(["프로세스: 지정 32 → 정책 기본값 8(노드 CPU 상한 모름)"]);
  // 지정했고 그대로 적용 — 줄 없음
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 32, procs_per_node_requested: 32 }, P(32, 32, "batch")))).toEqual([]);
});

test("프로세스 줄: 지정 없음은 CPU 로 줄었을 때만 「정책 기본값 B → 노드 CPU 상한 P」 — 지정 없는 새 행이 옛 행 경로로 떨어지지 않는다", () => {
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 4, procs_per_node_requested: 8 }, P(null, 8, "default"))))
    .toEqual(["프로세스: 정책 기본값 8 → 노드 CPU 상한 4"]);
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8 }, P(null, 8, "default")))).toEqual([]);
});

test("노드 줄(단면): 지정 → 정책 상한 → 쓸 수 있는 노드, 필요한 단계만 잇는다 · 지정 없으면 줄 없음", () => {
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8 }, N(8, 4, "batch"))))
    .toEqual(["노드: 지정 8 → 정책 상한 4 → 쓸 수 있는 노드 2"]);
  expect(fanoutNotes(wp({ node_count: 4, procs_per_node: 8, procs_per_node_requested: 8 }, N(8, 4, "batch"))))
    .toEqual(["노드: 지정 8 → 정책 상한 4"]);
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8 }, N(4, 8, "batch"))))
    .toEqual(["노드: 지정 4 → 쓸 수 있는 노드 2"]);
  expect(fanoutNotes(wp({ node_count: 4, procs_per_node: 8, procs_per_node_requested: 8 }, N(8, 4, "default"))))
    .toEqual(["노드: 지정 8 → 정책 기본값 4"]);
  // 지정 없음: 후보가 기본값보다 적어도(대부분의 dsync 잡) 줄이 없다
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8 }, N(null, 8, "default")))).toEqual([]);
  // 지정대로 다 받았으면 줄이 없다
  expect(fanoutNotes(wp({ node_count: 4, procs_per_node: 8, procs_per_node_requested: 8 }, N(4, 8, "batch")))).toEqual([]);
});

test("노드 줄(nsync): 면마다 min(지정, 상한)과 견준다 — 합계 node_count 와 견주지 않는다", () => {
  // 지정 4 · 상한 4 · 후보 2+2 — 합계 4 == 4 지만 면마다 모자랐다
  expect(fanoutNotes(wp({ source_count: 2, destination_count: 2, node_count: 4, procs_per_node: 8,
    procs_per_node_requested: 8 }, N(4, 4, "batch", true))))
    .toEqual(["노드(소스·목적지 각각): 지정 4 → 쓸 수 있는 노드 소스 2 · 목적지 2"]);
  // 지정 2 · 실제 2+2 — 합계 4 > 2 지만 면마다 그대로다
  expect(fanoutNotes(wp({ source_count: 2, destination_count: 2, node_count: 4, procs_per_node: 8,
    procs_per_node_requested: 8 }, N(2, 8, "batch", true)))).toEqual([]);
  // 정책 컷 + 한 면만 모자람
  expect(fanoutNotes(wp({ source_count: 1, destination_count: 4, node_count: 5, procs_per_node: 8,
    procs_per_node_requested: 8 }, N(8, 4, "batch", true))))
    .toEqual(["노드(소스·목적지 각각): 지정 8 → 정책 상한 4 → 쓸 수 있는 노드 소스 1 · 목적지 4"]);
  expect(fanoutNotes(wp({ source_count: 4, destination_count: 4, node_count: 8, procs_per_node: 8,
    procs_per_node_requested: 8 }, N(8, 4, "batch", true))))
    .toEqual(["노드(소스·목적지 각각): 지정 8 → 정책 상한 4"]);
});

test("노드·프로세스 둘 다 줄었으면 노드 줄이 먼저(머리 「N 노드 × P 프로세스」 순서)", () => {
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 16 },
    { ...N(8, 4, "batch"), ...P(32, 16, "batch") })))
    .toEqual(["노드: 지정 8 → 정책 상한 4 → 쓸 수 있는 노드 2", "프로세스: 지정 32 → 정책 상한 16 → 노드 CPU 상한 8"]);
});

test("모양이 깨지면 그 줄을 생략한다(지어내지 않는다)", () => {
  // 모르는 kind
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8 }, P(32, 8, "weird")))).toEqual([]);
  // 노드엔 CPU 모름 단계가 없다
  expect(fanoutNotes(wp({ node_count: 4, procs_per_node: 8, procs_per_node_requested: 8 }, N(8, 4, "cpu_unknown")))).toEqual([]);
  // 숫자 아닌 asked·limit
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8 },
    { nodes: { asked: "8", limit: 4, kind: "batch" } }))).toEqual([]);
  // 면당이라는데 면별 수가 없다 — 합계와 견주지 않는다
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8 }, N(8, 4, "batch", true)))).toEqual([]);
  // procs limit 이 숫자가 아니면 옛 행 규칙(라벨 없음)으로 물러선다 — 그 문장은 여전히 참이다
  expect(fanoutNotes(wp({ node_count: 2, procs_per_node: 4, procs_per_node_requested: 8 },
    { procs_per_node: { asked: 32, limit: null, kind: "batch" } }))).toEqual(["프로세스: 8 → 노드 CPU 상한 4"]);
  // fanout_limits 가 배열·문자열
  expect(fanoutNotes({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8,
    fanout_limits: [] as unknown as WorkerPool["fanout_limits"] })).toEqual([]);
});

// ---- kind 어휘 계약(2026-12-15 dms-ssc 이식 검토): 서버 placement.resolve_fanout 이 실제로 내는 kind 는 면마다 공용 사례
// (fanoutLimitCases.json 의 kinds)와 정확히 같고(tests/test_fanout_limit_contract.py), 화면은 그 kind 마다 정책 단계를 그린다.
// 위 표의 손으로 쓴 kind 만으로는 서버가 kind 이름을 바꿔도(planner·pytest 까지 고쳐) 여기가 초록인 채 「지정 → …」 줄이 조용히
// 사라졌다 -- 이 기능이 드러내려던 침묵. 문구는 위 표가 고정하고, 여기는 kind 를 읽어 limit 을 말했는지만 본다.

const LIMIT = 13;                                         // 지정(32)·노드 수 어느 것과도 겹치지 않는 수
const HAS_LIMIT = new RegExp(`(^|\\D)${LIMIT}(\\D|$)`);
const KINDS = SHARED.kinds;

/** 「<머리>: 지정 32 → <정책 단계>」 한 줄인지(정책 단계 = limit 을 담은 한 마디, 뒤에 CPU·후보 단계 없음). */
function expectPolicyStepOnly(notes: string[], head: string) {
  expect(notes).toHaveLength(1);
  const [first, step, ...rest] = notes[0].split(" → ");
  expect(first).toBe(`${head}: 지정 32`);
  expect(step).toMatch(HAS_LIMIT);
  expect(rest).toEqual([]);
}

describe("kind 어휘 -- 공용 사례(fanoutLimitCases.json kinds)의 kind 마다 정책 단계를 그린다", () => {
  test("목록이 비어 있지 않다(비면 아래 반복이 아무것도 단언하지 않는다)", () => {
    expect(KINDS.procs_per_node.length).toBeGreaterThan(0);
    expect(KINDS.nodes.length).toBeGreaterThan(0);
  });

  for (const kind of KINDS.procs_per_node) {
    test(`프로세스 · ${kind}`, () => {
      // 정책 단계 뒤 = 실제 = limit(CPU 컷 없음)
      expectPolicyStepOnly(fanoutNotes(wp({ node_count: 2, procs_per_node: LIMIT, procs_per_node_requested: LIMIT },
        P(32, LIMIT, kind))), "프로세스");
    });
  }

  for (const kind of KINDS.nodes) {
    test(`노드(단면) · ${kind}`, () => {
      // 실제 노드 = min(지정, limit) -- 「쓸 수 있는 노드」 단계 없음
      expectPolicyStepOnly(fanoutNotes(wp({ node_count: LIMIT, procs_per_node: 8, procs_per_node_requested: 8 },
        N(32, LIMIT, kind))), "노드");
    });
    test(`노드(nsync 면당) · ${kind}`, () => {
      expectPolicyStepOnly(fanoutNotes(wp({ source_count: LIMIT, destination_count: LIMIT, node_count: 2 * LIMIT,
        procs_per_node: 8, procs_per_node_requested: 8 }, N(32, LIMIT, kind, true))), "노드(소스·목적지 각각)");
    });
  }

  test("그 면의 목록 밖 kind 는 줄을 지어내지 않는다(어휘 밖 이름 · 다른 면에만 있는 kind -- 노드의 cpu_unknown)", () => {
    const all = [...new Set([...KINDS.procs_per_node, ...KINDS.nodes, "weird"])];
    const outsideProcs = all.filter((k) => !KINDS.procs_per_node.includes(k));
    const outsideNodes = all.filter((k) => !KINDS.nodes.includes(k));
    expect(outsideNodes).toContain("cpu_unknown");            // 노드에는 CPU 모름 단계가 없다(사례 파일 kinds 주석)
    for (const kind of outsideProcs) {
      expect(fanoutNotes(wp({ node_count: 2, procs_per_node: LIMIT, procs_per_node_requested: LIMIT },
        P(32, LIMIT, kind)))).toEqual([]);
    }
    for (const kind of outsideNodes) {
      expect(fanoutNotes(wp({ node_count: LIMIT, procs_per_node: 8, procs_per_node_requested: 8 },
        N(32, LIMIT, kind)))).toEqual([]);
    }
  });
});

// ---- nsync Site 쌍별 추가 한도(2026-12-22): 정책 단계 다음의 「Site 쌍 한도 N(소스→목적지)」 -----------------------------------------
// 서버 순서는 정책 → Site 쌍 → CPU 모름 접기 → 노드 CPU 상한이다(placement.resolve_fanout) -- procs_per_node_requested 는 Site 쌍까지 거친 값.
const PAIR = (max_nodes: unknown, procs_per_node: unknown, source_site: unknown = "본사", destination_site: unknown = "DC2") =>
  ({ site_pair: { source_site, destination_site, max_nodes, procs_per_node } });
const nsync = (applied: number, requested: number, src = 2, dst = 2): WorkerPool => ({
  source_count: src, destination_count: dst, node_count: src + dst,
  procs_per_node: applied, procs_per_node_requested: requested });

describe("nsync Site 쌍 한도 단계", () => {
  test("프로세스(지정 있음): 지정 → 정책 상한 → Site 쌍 한도 → 노드 CPU 상한, 줄인 단계만", () => {
    expect(fanoutNotes(wp(nsync(2, 4), { ...P(32, 16, "batch"), ...PAIR(null, 4) })))
      .toEqual(["프로세스: 지정 32 → 정책 상한 16 → Site 쌍 한도 4(본사→DC2) → 노드 CPU 상한 2"]);
    expect(fanoutNotes(wp(nsync(4, 4), { ...P(32, 16, "batch"), ...PAIR(null, 4) })))
      .toEqual(["프로세스: 지정 32 → 정책 상한 16 → Site 쌍 한도 4(본사→DC2)"]);
    // 쌍 한도만 줄였다 — requested(4) < 지정(12) 지만 정책은 자르지 않았다. 「정책 상한 16」을 그리면 거짓이다.
    expect(fanoutNotes(wp(nsync(4, 4), { ...P(12, 16, "batch"), ...PAIR(null, 4) })))
      .toEqual(["프로세스: 지정 12 → Site 쌍 한도 4(본사→DC2)"]);
    expect(fanoutNotes(wp(nsync(3, 4), { ...P(4, 16, "batch"), ...PAIR(null, 8) })))
      .toEqual(["프로세스: 지정 4 → 노드 CPU 상한 3"]);
  });

  test("프로세스(지정 없음): 정책 기본값 → Site 쌍 한도(→ 노드 CPU 상한)", () => {
    expect(fanoutNotes(wp(nsync(4, 4), { ...P(null, 8, "default"), ...PAIR(null, 4) })))
      .toEqual(["프로세스: 정책 기본값 8 → Site 쌍 한도 4(본사→DC2)"]);
    expect(fanoutNotes(wp(nsync(2, 4), { ...P(null, 8, "default"), ...PAIR(null, 4) })))
      .toEqual(["프로세스: 정책 기본값 8 → Site 쌍 한도 4(본사→DC2) → 노드 CPU 상한 2"]);
    // 쌍 한도가 줄이지 않고 CPU 만 줄였다
    expect(fanoutNotes(wp(nsync(2, 8), { ...P(null, 8, "default"), ...PAIR(null, 16) })))
      .toEqual(["프로세스: 정책 기본값 8 → 노드 CPU 상한 2"]);
  });

  test("노드 CPU 상한 모름으로 기본값까지 접혔으면 쌍 단계는 없다(접은 값이 쌍 한도보다 작다)", () => {
    expect(fanoutNotes(wp(nsync(8, 8), { ...P(32, 8, "cpu_unknown"), ...PAIR(null, 12) })))
      .toEqual(["프로세스: 지정 32 → 정책 기본값 8(노드 CPU 상한 모름)"]);
  });

  test("노드(면당): 지정 있음 · 지정 없음 · 그 뒤 후보 부족", () => {
    expect(fanoutNotes(wp(nsync(8, 8), { ...N(8, 4, "batch", true), ...PAIR(2, null) })))
      .toEqual(["노드(소스·목적지 각각): 지정 8 → 정책 상한 4 → Site 쌍 한도 2(본사→DC2)"]);
    expect(fanoutNotes(wp(nsync(8, 8), { ...N(3, 4, "batch", true), ...PAIR(2, null) })))
      .toEqual(["노드(소스·목적지 각각): 지정 3 → Site 쌍 한도 2(본사→DC2)"]);
    // 지정 없음 — 쌍 한도가 정책 기본값보다 작을 때만 줄이 생긴다
    expect(fanoutNotes(wp(nsync(8, 8), { ...N(null, 8, "default", true), ...PAIR(2, null) })))
      .toEqual(["노드(소스·목적지 각각): 정책 기본값 8 → Site 쌍 한도 2(본사→DC2)"]);
    // 후보가 쌍 한도에도 못 미치면 「쓸 수 있는 노드」는 쌍 한도와 견준다(정책 수가 아니라)
    expect(fanoutNotes(wp(nsync(8, 8, 1, 4), { ...N(null, 8, "default", true), ...PAIR(4, null) })))
      .toEqual(["노드(소스·목적지 각각): 정책 기본값 8 → Site 쌍 한도 4(본사→DC2) → 쓸 수 있는 노드 소스 1 · 목적지 4"]);
    expect(fanoutNotes(wp(nsync(8, 8, 2, 2), { ...N(8, 8, "batch", true), ...PAIR(2, null) })))
      .toEqual(["노드(소스·목적지 각각): 지정 8 → Site 쌍 한도 2(본사→DC2)"]);
    // 후보가 모자라도 쌍 한도가 줄이지 않았고 지정이 없으면 종전대로 줄이 없다
    expect(fanoutNotes(wp(nsync(8, 8, 1, 2), { ...N(null, 8, "default", true), ...PAIR(8, null) }))).toEqual([]);
  });

  test("한도와 같거나 크면(줄이지 않음) 아무 단계도 없다 · 칸 null = 그 칸은 한도 없음", () => {
    for (const limit of [8, 9, 1024, null]) {
      expect(fanoutNotes(wp(nsync(8, 8), { ...P(null, 8, "default"), ...N(null, 8, "default", true),
        ...PAIR(limit, limit) }))).toEqual([]);
      expect(fanoutNotes(wp(nsync(8, 8, 8, 8), { ...P(8, 16, "batch"), ...N(8, 16, "batch", true),
        ...PAIR(limit, limit) }))).toEqual([]);
    }
  });

  test("노드·프로세스 둘 다 걸리면 노드 줄이 먼저", () => {
    expect(fanoutNotes(wp(nsync(4, 4), { ...P(null, 8, "default"), ...N(null, 8, "default", true), ...PAIR(2, 4) })))
      .toEqual(["노드(소스·목적지 각각): 정책 기본값 8 → Site 쌍 한도 2(본사→DC2)",
                "프로세스: 정책 기본값 8 → Site 쌍 한도 4(본사→DC2)"]);
  });

  test("모양이 깨진 칸은 그 단계만 생략한다 · Site 이름을 모르면 괄호를 생략한다", () => {
    const base = { ...P(32, 16, "batch"), ...N(8, 4, "batch", true) };
    for (const site_pair of [null, [], "x", { source_site: "본사", destination_site: "DC2" },
                             { source_site: "본사", destination_site: "DC2", max_nodes: "2", procs_per_node: true }]) {
      expect(fanoutNotes(wp(nsync(16, 16, 4, 4), { ...base, site_pair })))
        .toEqual(["노드(소스·목적지 각각): 지정 8 → 정책 상한 4", "프로세스: 지정 32 → 정책 상한 16"]);
    }
    // 지정이 숫자도 null 도 아니면 「지정 없음(정책 기본값)」으로 읽지 않는다
    expect(fanoutNotes(wp(nsync(4, 4), { nodes: { asked: "8", limit: 4, kind: "batch", per_side: true },
      procs_per_node: { asked: "32", limit: 8, kind: "batch" }, ...PAIR(2, 4) }))).toEqual([]);
    for (const [src, dst] of [[null, "DC2"], ["본사", 3], ["", "DC2"]]) {
      expect(fanoutNotes(wp(nsync(4, 4), { ...P(null, 8, "default"), ...PAIR(null, 4, src, dst) })))
        .toEqual(["프로세스: 정책 기본값 8 → Site 쌍 한도 4"]);
    }
  });

  test("양면 배치가 아니면 쌍 한도를 그리지 않는다(서버는 nsync 에만 건다)", () => {
    expect(fanoutNotes(wp({ node_count: 8, procs_per_node: 8, procs_per_node_requested: 8 },
      { ...P(null, 8, "default"), ...N(null, 8, "default"), ...PAIR(2, 4) }))).toEqual([]);
  });

  // 계약: 서버가 싣는 키 이름은 공용 사례 fanoutLimitCases.json 의 site_pair.keys 와 정확히 같다(tests/test_fanout_limit_contract.py).
  // 여기서는 **그 목록의 키로만** 행을 만들어 두 줄이 다 그려지는지 본다 -- 어느 쪽이든 이름을 바꾸면 단계가 조용히 사라지는 대신 빨개진다.
  test("공용 사례 site_pair.keys 로 만든 행이 노드·프로세스 단계와 쌍 이름을 그린다", () => {
    const value: Record<string, unknown> = { source_site: "본사", destination_site: "DC2", max_nodes: 2, procs_per_node: 4 };
    expect([...SHARED.site_pair.keys].sort()).toEqual(Object.keys(value).sort());
    const site_pair = Object.fromEntries(SHARED.site_pair.keys.map((k) => [k, value[k]]));
    expect(fanoutNotes(wp(nsync(4, 4), { ...P(null, 8, "default"), ...N(null, 8, "default", true), site_pair })))
      .toEqual(["노드(소스·목적지 각각): 정책 기본값 8 → Site 쌍 한도 2(본사→DC2)",
                "프로세스: 정책 기본값 8 → Site 쌍 한도 4(본사→DC2)"]);
  });
});
