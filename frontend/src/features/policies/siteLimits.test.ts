import { describe, expect, it, test } from "vitest";
import { effectNote, fieldOutcome, outcomeOf, samePair, storagesBySite } from "./siteLimits";
import { siteOf } from "../storages/storageSite";
import type { Policy, Storage } from "../../lib/types";

// 화면 계산이 서버 규칙(정책 단계 → 쌍 한도 min)의 미러인지. 서버 쪽 규칙 자체는 fanoutLimitCases.json 이 고정한다.
const policy = (extra: Partial<Policy> = {}): Policy => ({
  tool: "nsync", max_nodes: 8, procs_per_node: 8, queue: "dms-data", default_priority: "mid", max_priority: "high",
  preview_timeout_seconds: 3600, execution_timeout_seconds: 3600, enabled: 1, updated_at: null, updated_by: null,
  override_max_nodes: null, override_max_procs_per_node: 32, ...extra } as Policy);

describe("fieldOutcome", () => {
  test.each([
    // [한도, 효과, 비운 작업이 받는 값, 배치 지정이 올라갈 수 있는 끝]
    [null, "none", 8, 32],
    [4, "always", 4, 4],
    [8, "batch", 8, 8],          // 기본값과 같으면 비운 작업에는 아무 일도 없고 배치 지정만 줄인다
    [16, "batch", 8, 16],
    [32, "idle", 8, 32],         // 배치 지정 상한과 같으면 줄이는 것이 없다
    [64, "idle", 8, 32],
  ] as const)("노드당 프로세스 한도 %s → %s", (limit, effect, byDefault, byBatch) => {
    expect(fieldOutcome(limit, policy(), "procs_per_node")).toMatchObject({ effect, byDefault, byBatch, def: 8, cap: 32 });
  });

  it("상한을 따로 정하지 않은 칸은 기본값이 곧 끝이다 -- 기본값과 같은 한도는 효과 없음", () => {
    expect(fieldOutcome(8, policy(), "node_count")).toMatchObject({ effect: "idle", cap: 8 });
    expect(fieldOutcome(7, policy(), "node_count")).toMatchObject({ effect: "always", byDefault: 7, byBatch: 7 });
  });

  it("변조된 배치 지정 상한은 모름이다(지어내지 않는다) -- 기본값보다 작은 한도는 그래도 늘 걸린다", () => {
    const bad = policy({ override_max_procs_per_node: 0 });
    expect(fieldOutcome(16, bad, "procs_per_node")).toMatchObject({ effect: "unknown", cap: null, byDefault: 8, byBatch: null });
    expect(fieldOutcome(4, bad, "procs_per_node")).toMatchObject({ effect: "always", byDefault: 4, byBatch: null });
  });
});

test("effectNote: 늘 걸리는 칸·한도 없는 칸은 말이 없고, 안 걸리는 칸만 이유를 말한다", () => {
  const o = outcomeOf({ max_nodes: 8, procs_per_node: 1024 }, policy({ override_max_procs_per_node: 1024 }));
  expect(effectNote(o.nodes)).toBe("정책(8)보다 크거나 같아 지금은 효과 없음");
  expect(effectNote(o.procs)).toBe("정책(1,024)보다 크거나 같아 지금은 효과 없음");
  const p = outcomeOf({ max_nodes: null, procs_per_node: 16 }, policy());
  expect(effectNote(p.nodes)).toBeNull();
  expect(effectNote(p.procs)).toBe("배치가 16보다 크게 지정할 때만 줄어듦");
  expect(effectNote(fieldOutcome(2, policy(), "node_count"))).toBeNull();
  expect(effectNote(fieldOutcome(16, policy({ override_max_procs_per_node: -1 }), "procs_per_node")))
    .toBe("정책의 배치 지정 상한 값이 올바르지 않아 견줄 수 없음");
});

test("storagesBySite: Site 순·이름순으로 묶고, 미지정(null·빈칸·키 부재)은 뺀다", () => {
  const s = (storage_name: string, site?: string | null) => ({ storage_name, site }) as Storage;
  const m = storagesBySite([s("b", "본사"), s("x"), s("a", "본사"), s("y", null), s("z", ""), s("c", "DC1")]);
  expect(new Map(m).get("본사")).toEqual(["a", "b"]);
  expect([...m.keys()].sort()).toEqual(["DC1", "본사"]);
  expect(siteOf(s("w", "  "))).toBeNull();
});

test("samePair 는 방향을 가린다", () => {
  const ab = { source_site: "A", destination_site: "B" };
  expect(samePair(ab, { ...ab })).toBe(true);
  expect(samePair(ab, { source_site: "B", destination_site: "A" })).toBe(false);
});
