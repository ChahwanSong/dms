// 정책 배치 지정 상한(2026-12-15 사용자 결정 「정책을 기본값·상한 둘로」) — 서버 placement.batch_limit 의 미러.
//
// 정책 행의 기존 칸(max_nodes·procs_per_node)은 **정책 기본값**이다: 단건 작업과 노드·프로세스를 비운 배치가 쓴다. 새 칸
// (override_max_nodes·override_max_procs_per_node)은 **배치 지정 상한**이다: 배치가 노드·프로세스를 지정했을 때 그 값이 올라갈
// 수 있는 끝(NULL = 기본값과 같음). 그전에는 min(정책, 지정) 하나라 배치가 32 를 지정해도 dsync 시드 8 로 조용히 잘렸다(프로덕션
// 배치 sr5_500 — 값은 전달됐는데 화면 어디에도 줄어든 사실이 없었다).
//
// 규칙(공용 사례 fanoutLimitCases.json 을 서버 시험과 이 파일의 시험이 함께 읽는다 — 한쪽만 고치면 빨간불):
//   override 부재·null → 기본값
//   override 가 정수가 아님·bool·< 1·> 위생 상한 → 변조. 서버는 invalid_policy 로 거부하고(fail-closed) 화면은 null(모름 — 숫자
//     경고를 그리지 않는다. 지어내지 않는다)
//   override < 기본값 → 기본값(단조 — 지정한 배치가 비운 배치보다 덜 받지 않는다)
//   그 밖 → override
// 위생 상한은 칸의 표현 한계다(운영 상한이 아니다): 노드 = int4(정책 칸이 INTEGER), 프로세스 = 워커당 rank 상한
// (execution_manifests.MAX_PROCESSES_PER_WORKER) — 정책 화면(PolicyDialog)의 칸 상한과 같은 수.
import type { Policy } from "./types";

export const NODE_LIMIT_HI = 2147483647;
export const PROCS_LIMIT_HI = 1024;

const isInt = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v);

/** 실효 배치 지정 상한. null = 모름(변조된 정책 값 — 서버는 그 배치 자식의 계획을 invalid_policy 로 거부한다). */
export function batchLimit(def: unknown, override: unknown, hi: number): number | null {
  // 기본값 자체가 정수가 아니면(옛 픽스처·변조) 비교할 기준이 없다 — 모름.
  if (!isInt(def)) return null;
  if (override === undefined || override === null) return def;
  if (!isInt(override) || override < 1 || override > hi) return null;
  return override < def ? def : override;
}

/** 노드·프로세스 칸 이름(배치 바디·정책 칸의 짝). */
export type FanoutField = "node_count" | "procs_per_node";

/** 정책 행 하나에서 그 칸의 실효 배치 지정 상한. */
export function policyBatchLimit(p: Pick<Policy, "max_nodes" | "procs_per_node" | "override_max_nodes"
  | "override_max_procs_per_node">, field: FanoutField): number | null {
  return field === "node_count"
    ? batchLimit(p.max_nodes, p.override_max_nodes, NODE_LIMIT_HI)
    : batchLimit(p.procs_per_node, p.override_max_procs_per_node, PROCS_LIMIT_HI);
}
