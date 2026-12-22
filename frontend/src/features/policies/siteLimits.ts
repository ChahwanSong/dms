import type { Policy, Storage } from "../../lib/types";
import { policyBatchLimit } from "../../lib/fanoutLimits";
import { siteOf } from "../storages/storageSite";
import { numText } from "./policyText";
import type { NsyncSiteLimit, SitePairKey } from "./useSiteLimits";

// nsync Site 쌍별 추가 한도의 화면 계산(2026-12-22). 서버 규칙(placement.resolve_fanout)의 미러다: 정책 단계 — 노드·프로세스를
// 비운 작업은 정책 기본값, 배치가 지정하면 min(지정, 배치 지정 상한) — 뒤에 쌍 한도가 min 으로 걸린다. 늘리는 일은 없다. 그 뒤의 노드
// CPU 상한·후보 노드 수는 노드를 봐야 아는 값이라 여기서 말하지 않는다.

/** 등록된 Site → 그 Site 의 스토리지 이름들(이름순). 고르기 목록과 「쓰는 스토리지 없음」 판정이 같은 값을 본다. */
export function storagesBySite(storages: Storage[]): Map<string, string[]> {
  const m = new Map<string, string[]>();
  for (const s of storages) {
    const site = siteOf(s);
    if (site !== null) m.set(site, [...(m.get(site) ?? []), s.storage_name]);
  }
  return new Map([...m].sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => [k, v.sort((a, b) => a.localeCompare(b))]));
}

export const samePair = (a: SitePairKey, b: SitePairKey): boolean =>
  a.source_site === b.source_site && a.destination_site === b.destination_site;

/** 한 칸(노드 또는 프로세스)의 쌍 한도가 지금 정책과 견줘 하는 일.
 *  none = 한도 없음 · always = 기본값부터 줄인다 · batch = 배치가 더 크게 지정할 때만 줄인다 · idle = 정책이 이미 더 작아 지금은 효과
 *  없음 · unknown = 배치 지정 상한이 변조된 값이라 견줄 수 없다(그 정책으로 지정한 배치는 계획 때 거부된다). */
export type FieldEffect = "none" | "always" | "batch" | "idle" | "unknown";
export type LimitField = "node_count" | "procs_per_node";

export interface FieldOutcome {
  limit: number | null; def: number; cap: number | null; effect: FieldEffect;
  byDefault: number;          // 노드·프로세스를 비운 작업이 받는 값
  byBatch: number | null;     // 배치가 지정할 때 올라갈 수 있는 끝(null = 모름)
}

export function fieldOutcome(limit: number | null, policy: Policy, field: LimitField): FieldOutcome {
  const def = field === "node_count" ? policy.max_nodes : policy.procs_per_node;
  const cap = policyBatchLimit(policy, field);
  const cut = (n: number) => (limit === null ? n : Math.min(n, limit));
  const effect: FieldEffect = limit === null ? "none" : limit < def ? "always"
    : cap === null ? "unknown" : limit < cap ? "batch" : "idle";
  return { limit, def, cap, effect, byDefault: cut(def), byBatch: cap === null ? null : cut(cap) };
}

export const outcomeOf = (l: Pick<NsyncSiteLimit, "max_nodes" | "procs_per_node">, policy: Policy) => ({
  nodes: fieldOutcome(l.max_nodes, policy, "node_count"),
  procs: fieldOutcome(l.procs_per_node, policy, "procs_per_node"),
});

/** 그 칸이 늘 걸리지 않을 때의 한 줄(늘 걸리면 null -- 「실제 적용」 열이 값을 말한다). */
export function effectNote(o: FieldOutcome): string | null {
  switch (o.effect) {
    case "idle": return `정책(${numText(o.cap!)})보다 크거나 같아 지금은 효과 없음`;
    case "batch": return `배치가 ${numText(o.limit!)}보다 크게 지정할 때만 줄어듦`;
    case "unknown": return "정책의 배치 지정 상한 값이 올바르지 않아 견줄 수 없음";
    default: return null;
  }
}
