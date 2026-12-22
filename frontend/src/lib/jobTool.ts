import type { WorkerPool } from "./types";

/** 잡이 **실제로 무엇으로 돌았는지**를 한 줄로 옮기는 공용 규칙.
 *
 *  왜 화면에 필요한가: sync 는 제출 시점에 도구가 정해지지 않는다 — 공존 노드가
 *  있으면 dsync, 없으면 nsync 폴백(placement.py)이다. 이 선택이 노드 수의 의미
 *  (dsync=전체 상한 / nsync=면당 상한)·적용 정책·성능 특성을 바꾸는데, 결과 화면엔
 *  무엇이 돌았는지가 없어 "노드가 왜 4개인지"를 설명할 길이 없었다(배치 생성 화면의
 *  「면당 상한」 캡션과 짝을 이루는 사후 확인이다).
 *
 *  요청 상세 잡 카드와 배치 항목 펼침이 이 한 함수를 공유한다 — 두 벌로 갈라지면
 *  같은 사실이 화면마다 다르게 읽힌다. 이 함수는 **머리**(도구 · 노드 × 노드당 프로세스)만 말한다. 값이 어디서 줄었는지
 *  (지정 → 정책 → Site 쌍 한도 → 노드 CPU 상한)는 fanoutNotes 가 줄마다 따로 돌려준다(2026-12-15: 한 줄 문자열에 붙이면 375 폭에서
 *  낱자 단위로 끊기고 「N 노드」와 「× P 프로세스」 사이가 갈라졌다 — 소비처가 머리 아래 break-keep 줄로 그린다).
 */
export function toolSummary(
  job?: { tool?: string | null; worker_pool?: WorkerPool | null } | null,
): string | null {
  const tool = job?.tool;
  // null/부재 = 아직 계획 전(도구 미정)이다. "—"조차 거짓 표시라 호출측이 표시
  // 자체를 생략하도록 null 을 돌려준다. ""(빈 문자열)도 도구 이름이 아니다.
  if (tool === null || tool === undefined || tool === "") return null;
  const wp = job?.worker_pool;
  const src = num(wp?.source_count);
  const dst = num(wp?.destination_count);
  // 도구 이름이 아니라 **worker_pool 의 모양**으로 양면 여부를 가른다 —
  // resolve_fanout(placement.py)이 양면 분기에서만 source/destination_count 를
  // 싣기 때문이다(실질적으로 nsync 한 벌). 이름으로 분기하면 서버가 실은 값과
  // 화면의 가정이 어긋나는 순간 없는 사실을 그린다.
  const procs = procsText(num(wp?.procs_per_node));
  if (src !== null && dst !== null) return `${tool} · 소스 ${src} + 목적지 ${dst} 노드${procs}`;
  const n = num(wp?.node_count);
  return n === null ? tool : `${tool} · ${n} 노드${procs}`;
}

// 숫자만 받는다: 0 은 정상값이라 그대로 쓰고(null≠0), 그 외 모양(문자열·null·부재)은 "모름"으로 접어 수치를 지어내지 않는다.
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** 노드당 프로세스 꼬리(2026-10-16 노드 CPU 상한). procs_per_node 키가 없으면(이 기능 전에 계획된 잡) 꼬리를 생략한다:
 *  process_count ÷ 노드 수로 지어내지 않는다(나누어떨어지지 않는 옛 행이 있다 — 요청 상세의 「프로세스 N개」 꼬리가 그 수를
 *  따로 말한다). 줄어든 단계는 fanoutNotes 의 「프로세스: 」 줄이 말한다. */
function procsText(ppn: number | null): string {
  return ppn === null ? "" : ` × ${ppn} 프로세스`;
}

/** 정책 단계 한 마디(kind = worker_pool.fanout_limits 의 출처). 모르는 kind 는 null — 줄을 지어내지 않고 생략한다.
 *  cpu_unknown 은 프로세스만 있다(노드가 늘어도 워커당 코어는 노드당 프로세스라 노드엔 CPU 모름 규칙이 없다 — placement).
 *  kind 어휘는 서버와 공용 사례 fanoutLimitCases.json 의 kinds 한 곳이다(2026-12-15 dms-ssc 이식 검토): 여기서 이름을 바꾸거나 서버가
 *  목록에 새 kind 를 더하면 jobTool.test.ts 의 어휘 시험이 빨개진다 — 예전엔 서버만 바꾸면 이 함수가 null 로 줄을 조용히 지웠다. */
function policyStep(kind: unknown, limit: number, procs: boolean): string | null {
  if (kind === "batch") return `정책 상한 ${limit}`;
  if (kind === "default") return `정책 기본값 ${limit}`;
  if (procs && kind === "cpu_unknown") return `정책 기본값 ${limit}(노드 CPU 상한 모름)`;
  return null;
}

// 지정(asked)이 숫자도 「없음」(null·부재)도 아닌 모양 — 「지정 없음」으로 읽어 「정책 기본값 …」을 지어내지 않고 그 줄을 생략한다.
const brokenAsked = (v: unknown): boolean => v !== null && v !== undefined && num(v) === null;

const objOf = (v: unknown): Record<string, unknown> | null =>
  (typeof v === "object" && v !== null && !Array.isArray(v) ? v as Record<string, unknown> : null);

/** nsync Site 쌍별 추가 한도(2026-12-22 -- worker_pool.fanout_limits.site_pair)의 한 단계. cap(정책 단계 뒤 값)보다 **작을 때만** 줄인
 *  것이다 -- 같거나 크면 null(효과가 없는 한도를 「줄었다」고 그리지 않는다). 칸 null = 그 칸은 한도 없음, 숫자가 아니면 모름 = 생략.
 *  Site 이름은 둘 다 읽히는 글자일 때만 괄호로 붙인다(반쪽만 아는 쌍을 그리지 않는다). 키 이름은 서버와 공용 사례
 *  fanoutLimitCases.json 의 site_pair.keys 로 맞춘다(jobTool.test.ts 의 계약 시험). */
function sitePairStep(pair: Record<string, unknown> | null, raw: unknown, cap: number): { limit: number; text: string } | null {
  const limit = num(raw);
  if (pair === null || limit === null || limit >= cap) return null;
  const src = pair.source_site;
  const dst = pair.destination_site;
  const named = typeof src === "string" && src !== "" && typeof dst === "string" && dst !== "";
  return { limit, text: `Site 쌍 한도 ${limit}${named ? `(${src}→${dst})` : ""}` };
}

/** 노드·노드당 프로세스가 **어디서 줄었는지**를 줄마다(2026-12-15 사용자: 「포탈의 배치에서 설정변경을 했는데, 적용되지않는것
 *  같아서」 — 배치 payload 는 32 인데 vcjob 은 8 이었다. 정책이 상한이라 잘렸는데 화면 어디에도 안 보였다). 줄어든 단계가 없으면 [].
 *
 *  새 행 = worker_pool.fanout_limits 가 객체이고 그 칸의 limit 이 숫자(계획 때 placement 가 싣는다). 지정(asked)이 없는 행도 새 행이다
 *  — 값(null)으로 판정하면 지정 없는 새 행이 옛 행 경로로 떨어진다.
 *    순서는 서버와 같다: 정책 단계 → (nsync) Site 쌍 한도 → 노드 CPU 상한·쓸 수 있는 노드. 두 마디 이상일 때만 「 → 」 로 잇는다.
 *    프로세스(머리의 「× P」 줄): 지정 있음 = 「지정 A」 + (limit < A) 정책 단계 + (쌍 한도 < 그 값) 「Site 쌍 한도 N(소스→목적지)」 +
 *      (실제 < CPU 클램프 전 값) 「노드 CPU 상한 P」. 지정 없음 = 「정책 기본값 B」 뒤에 쌍 한도·CPU 로 줄었을 때만. 정책 단계는 limit 으로
 *      판정한다(2026-12-22 — procs_per_node_requested 는 Site 쌍 한도까지 거친 값이라 그것과 견주면 쌍 한도만 줄인 잡에 「정책
 *      상한」을 잘못 그린다). CPU 상한 모름으로 기본값까지 접힌 잡(kind cpu_unknown)은 그 값이 쌍 한도보다 작아 쌍 단계가 없다.
 *      옛 행(fanout_limits 없음) = CPU 로 줄었을 때만 「B → 노드 CPU 상한 P」(라벨 없음 — 그 B 가 정책 값인지 지정 값인지 모른다).
 *    노드: 단면은 「지정 A」 + (limit < A) 정책 단계 + (실제 노드 < min(A, limit)) 「쓸 수 있는 노드 N」 — 후보가 모자라 준 것은 정책
 *      탓이 아니라 따로 말한다. nsync 는 면마다(node_count 는 양면 합계라 지정과 견주면 판정이 틀어진다): 정책 단계 뒤에 Site 쌍 한도
 *      (면당)를 두고, 그 값에 소스·목적지를 각각 견준다. 지정이 없으면 Site 쌍 한도가 정책 기본값을 줄였을 때만 줄이 있다(대부분의
 *      잡이 후보 수만큼 쓴다 — 후보 부족만으로 그리면 늘 꼬리가 붙는다).
 *    Site 쌍 한도는 양면 배치(nsync)에서만 읽는다 — 서버가 거기에만 건다.
 *  숫자만 받는다 — 모양이 깨진 칸은 그 줄을 생략한다(지어내지 않는다). */
export function fanoutNotes(wp?: WorkerPool | null): string[] {
  if (wp === null || wp === undefined) return [];
  const fl = objOf(wp.fanout_limits);
  const out: string[] = [];
  const src = num(wp.source_count);
  const dst = num(wp.destination_count);
  const twoSided = src !== null && dst !== null;
  const pair = twoSided ? objOf(fl?.site_pair) : null;

  // 노드 줄
  const nodes = objOf(fl?.nodes);
  const nAsked = num(nodes?.asked);
  const nLimit = num(nodes?.limit);
  if (nodes !== null && nLimit !== null) {
    let cap = nAsked === null ? nLimit : Math.min(nAsked, nLimit);
    const pairStep = sitePairStep(pair, pair?.max_nodes, cap);
    // 서버가 면당이라 했는데 면별 수가 없으면 합계(node_count)와 견줄 수밖에 없다 — 틀린 판정을 그리지 않고 생략한다.
    if (!(nodes.per_side === true && !twoSided) && (nAsked !== null || pairStep !== null)) {
      const parts = [nAsked === null ? `정책 기본값 ${nLimit}` : `지정 ${nAsked}`];
      let broken = brokenAsked(nodes.asked);
      if (nAsked !== null && nLimit < nAsked) {
        const step = policyStep(nodes.kind, nLimit, false);
        if (step === null) broken = true; else parts.push(step);
      }
      if (pairStep !== null) { parts.push(pairStep.text); cap = pairStep.limit; }
      if (twoSided) {
        if (src < cap || dst < cap) parts.push(`쓸 수 있는 노드 소스 ${src} · 목적지 ${dst}`);
      } else {
        const n = num(wp.node_count);
        if (n !== null && n < cap) parts.push(`쓸 수 있는 노드 ${n}`);
      }
      if (!broken && parts.length > 1) out.push(`${twoSided ? "노드(소스·목적지 각각)" : "노드"}: ${parts.join(" → ")}`);
    }
  }

  // 프로세스 줄
  const applied = num(wp.procs_per_node);
  const after = num(wp.procs_per_node_requested);       // 정책·Site 쌍 단계 뒤·노드 CPU 클램프 전(stepper 재클램프도 이 값을 본다)
  const cpuCut = applied !== null && after !== null && applied < after;
  const procs = objOf(fl?.procs_per_node);
  const pLimit = num(procs?.limit);
  if (procs !== null && pLimit !== null) {
    const pAsked = num(procs.asked);
    const parts = [pAsked === null ? `정책 기본값 ${pLimit}` : `지정 ${pAsked}`];
    let broken = brokenAsked(procs.asked);
    if (pAsked !== null && pLimit < pAsked) {
      const step = policyStep(procs.kind, pLimit, true);
      if (step === null) broken = true; else parts.push(step);
    }
    const pairStep = sitePairStep(pair, pair?.procs_per_node, pAsked === null ? pLimit : Math.min(pAsked, pLimit));
    if (pairStep !== null) parts.push(pairStep.text);
    if (cpuCut) parts.push(`노드 CPU 상한 ${applied}`);
    if (!broken && parts.length > 1) out.push(`프로세스: ${parts.join(" → ")}`);
  } else if (cpuCut) {
    out.push(`프로세스: ${after} → 노드 CPU 상한 ${applied}`);
  }
  return out;
}

/** 정책 캡션 옆 한 줄(작업 제출·배치 생성 — 같은 사실을 같은 문장으로). 노드당 프로세스는 정책·요청값이 아니라 노드가
 *  담을 수 있는 만큼까지만 적용된다(src/dms/node_cpu.py). */
export const NODE_CPU_CAP_NOTE =
  "노드당 프로세스는 노드 CPU 상한 안에서 적용됩니다 — 워커가 프로세스 수만큼 CPU 코어를 요청하므로, 노드가 담지 못하면 계획 때 줄어듭니다.";

/** nsync Site 쌍 한도 한 줄(2026-12-22 -- 배치 생성·실행 설정 변경, 같은 사실을 같은 문장으로). 배치 지정 상한보다 우선하는 절대
 *  상한이다(repositories/nsync_site_limits.py). 배치 화면은 어느 쌍에 걸렸는지 모르므로 확인할 곳만 말한다. */
export const NSYNC_SITE_PAIR_NOTE =
  "소스·목적지 스토리지의 Site 쌍에 추가 한도가 걸려 있으면 노드 수·노드당 프로세스가 그만큼 더 줄어듭니다(관리 → 정책 → nsync 에서 확인).";
