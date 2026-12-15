// 배치 지정 상한 규칙의 화면 쪽(2026-12-15): 공용 사례(fanoutLimitCases.json)로 서버 placement.batch_limit 과 같은 답인지.
import { describe, expect, test } from "vitest";
import SHARED from "./fanoutLimitCases.json";
import { batchLimit, NODE_LIMIT_HI, policyBatchLimit, PROCS_LIMIT_HI } from "./fanoutLimits";

describe("batchLimit -- 서버 tests 와 같은 사례 파일", () => {
  for (const c of SHARED.cases) {
    test(c.name, () => {
      // "invalid" = 서버는 invalid_policy 거부, 화면은 null(모름 -- 숫자 경고를 지어내지 않는다)
      expect(batchLimit(c.default, c.override, c.hi)).toBe(c.expect === "invalid" ? null : c.expect);
    });
  }
});

test("위생 상한은 노드 = int4, 프로세스 = 워커당 rank 상한(사례 파일이 쓰는 두 수와 같다)", () => {
  expect(NODE_LIMIT_HI).toBe(2147483647);
  expect(PROCS_LIMIT_HI).toBe(1024);
  const his = new Set(SHARED.cases.map((c) => c.hi));
  expect([...his].sort((a, b) => a - b)).toEqual([PROCS_LIMIT_HI, NODE_LIMIT_HI]);
});

test("override 키 부재(옛 서버 응답)는 null 과 같다 = 기본값", () => {
  expect(batchLimit(8, undefined, PROCS_LIMIT_HI)).toBe(8);
});

test("기본값이 정수가 아니면 모름(비교할 기준이 없다)", () => {
  expect(batchLimit(null, 32, PROCS_LIMIT_HI)).toBeNull();
  expect(batchLimit("8", null, PROCS_LIMIT_HI)).toBeNull();
});

test("policyBatchLimit -- 칸마다 짝 칸과 위생 상한을 쓴다", () => {
  const p = { max_nodes: 4, procs_per_node: 8, override_max_nodes: 100000, override_max_procs_per_node: 1025 };
  expect(policyBatchLimit(p, "node_count")).toBe(100000);          // 노드는 int4 까지
  expect(policyBatchLimit(p, "procs_per_node")).toBeNull();         // 프로세스는 1024 초과 = 변조
  expect(policyBatchLimit({ max_nodes: 4, procs_per_node: 8 }, "procs_per_node")).toBe(8);
});
