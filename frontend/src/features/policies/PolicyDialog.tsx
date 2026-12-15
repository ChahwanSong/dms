import { useEffect, useState } from "react";
import { Dialog } from "../../components/ui/Dialog";
import { Button } from "../../components/ui/Button";
import { ApiError } from "../../lib/api";
import { useUpsertPolicy } from "./usePolicies";
import type { Policy } from "../../lib/types";
import { NODE_LIMIT_HI, PROCS_LIMIT_HI } from "../../lib/fanoutLimits";
const field = "mt-1 w-full rounded-lg border border-line px-3 py-2";

/** 노드당 프로세스 상한 — 서버 PolicyBody(le=execution_manifests.MAX_PROCESSES_PER_WORKER)의 미러(2026-10-16 리뷰). 워커
    빌더가 워커당 1024 rank 를 넘으면 제출을 거부하므로 정책이 그 위를 저장하면 잡이 사전 점검 뒤에야 실패했다. */
export const MAX_PROCS_PER_NODE = PROCS_LIMIT_HI;

/** 최대 노드·타임아웃 상한 — 서버 PolicyBody(le=routes_policies.INT4_MAX)의 미러(2026-11-11). policies 의 정수 칸이 int4 라
    그 위는 PostgreSQL 22003 → 처리되지 않은 500 「서버 오류」였다. 운영 상한이 아니라 칸의 표현 한계다. */
export const INT4_MAX = NODE_LIMIT_HI;

/** 큐 이름 검증 — 서버 put_policy 의 미러(2026-11-11): 앞뒤 공백은 지우고, Volcano 큐(k8s 객체 이름, DNS-1123 subdomain)
    규칙. 빈 큐는 Volcano 가 default 큐로 채워 dms-data 한도 밖에서 돌고, 규칙 밖 이름은 없는 큐라 그 도구의 잡이 전부
    생성 실패한다. */
const QUEUE_RE = /^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$/;
export function queueError(raw: string): string | null {
  const v = raw.trim();
  if (v === "") return "큐: 값을 입력하세요";
  if (v.length > 253 || !QUEUE_RE.test(v)) return "큐: 소문자·숫자·하이픈·점만 쓸 수 있습니다(k8s 이름 규칙, 253자 이하)";
  return null;
}

/** 필수 정수(≥1) 검증. 서버 계약(pydantic ge=1)의 미러 — 상한(max)은 서버에
    상한이 있는 필드(노드당 프로세스 1024, 최대 노드·타임아웃은 int4)를 그대로 준다.
    빈 값은 intFieldError(선택 필드용)와 달리 여기선 오류다 — 이 필드들은 생략 불가. */
export function requiredIntError(label: string, raw: string, max?: number): string | null {
  const v = raw.trim();
  if (v === "") return `${label}: 값을 입력하세요`;
  const n = Number(v);
  if (!Number.isInteger(n) || n < 1) return `${label}: 1 이상의 정수여야 합니다`;
  if (max !== undefined && n > max) return `${label}: ${max} 이하여야 합니다`;
  return null;
}

/** 선택 정수(비우면 없음). 미리보기 타임아웃 전용 — null 은 "타임아웃 없음". */
export function optionalIntError(label: string, raw: string, max?: number): string | null {
  return raw.trim() === "" ? null : requiredIntError(label, raw, max);
}

/** 배치 지정 상한 칸 검증(2026-12-15). 빈칸 = 기본값과 같음(정상). 정수·≥1·위생 상한(서버 PolicyBody le 미러) 다음에
    「기본값 이상」(서버 upsert_policy 의 422 policy_override_below_default 미러 -- 기본값이 유효할 때만 견준다: 기본값 칸이 틀렸으면
    그 칸이 먼저 말한다). 기본값을 올려서 생긴 경우도 같은 칸에서 말한다. */
export function overrideIntError(label: string, raw: string, def: string, defValid: boolean, max: number): string | null {
  const shape = optionalIntError(label, raw, max);
  if (shape !== null || raw.trim() === "" || !defValid) return shape;
  return Number(raw.trim()) < Number(def.trim())
    ? `배치 지정 상한은 기본값 ${Number(def.trim())} 이상이어야 합니다 — 비우면 기본값과 같습니다` : null;
}

/** 저장할 배치 지정 상한 값: 빈칸·기본값과 같은 수 = null(같은 뜻 -- 서버도 같은 수를 NULL 로 저장한다. 명시로 기본값과 같은 수를
    남겨 두면 나중에 기본값을 올릴 때 「기본값보다 작은 상한」이 되므로 저장 모양을 하나로 둔다). */
function overrideValue(raw: string, def: string): number | null {
  const v = raw.trim();
  if (v === "" || Number(v) === Number(def.trim())) return null;
  return Number(v);
}

/** 입력 중인 초를 사람 단위로(입력 옆 보조 표기) -- 잘못된 값이면 아무것도 안 보인다. */
export function secondsHint(raw: string): string | null {
  const n = Number(raw.trim());
  if (raw.trim() === "" || !Number.isInteger(n) || n < 1) return null;
  const d = Math.floor(n / 86400), h = Math.floor((n % 86400) / 3600), m = Math.floor((n % 3600) / 60);
  const parts = [d ? `${d}일` : "", h ? `${h}시간` : "", m ? `${m}분` : "", n % 60 ? `${n % 60}초` : ""];
  return `= ${parts.filter(Boolean).join(" ")}`;
}

// 병렬 자원 설명(2026-12-15). 「줄 수 있습니다」는 「주다」로도 읽혀 「줄어들 수 있습니다」로 쓴다(NODE_CPU_CAP_NOTE 의 「줄어듭니다」와
// 같은 동사). 상한을 모르는 노드에서 기본값보다 늘리지 않는 이유: 큰 gang 이 담기지 못하는 노드에 놓이면 Volcano 에서 영원히
// Pending 이다(placement.resolve_fanout 의 CPU 상한 모름 규칙). 큐 용량 문장: 배치 지정 상한만큼 gang 이 커지는데 Volcano 큐 한도는
// DMS 가 보지 않는다(운영자 몫). nsync 는 노드 한도가 면당이고 gang 하나가 양면을 다 쥐므로 2배다(재검토 지적 -- 「노드 × 프로세스」만
// 적으면 그 값에 맞춘 capability 큐에서 nsync gang 이 영원히 enqueue 되지 않는다).
const fanoutHelp = (nsync: boolean) => "단건 작업과 노드·프로세스를 비운 배치는 기본값을 씁니다. 배치가 지정한 값은 배치 지정 상한까지만 "
  + "적용되고, 노드당 프로세스는 그 뒤 노드 CPU 상한으로 더 줄어들 수 있습니다(상한을 모르는 노드에서는 기본값보다 늘리지 않습니다). "
  + (nsync ? "배치 지정 상한 노드 × 2(소스·목적지) × 프로세스만큼의 코어를 이 정책의 큐가 받을 수 있어야 합니다."
           : "배치 지정 상한 노드 × 프로세스만큼의 코어를 이 정책의 큐가 받을 수 있어야 합니다.");
// 적용 시점(2026-12-15): 오케스트레이터는 아직 시작하지 않은 항목의 자식을 슬롯이 날 때 만들고(그때 계획) 미리보기 확인 대기 항목은
// 실행 때도 미리보기 계획(worker_pool)을 그대로 쓴다 -- 「다시 실행해야 한다」고만 하면 앞쪽을 틀리게 말하고 뒤쪽 예외를 빠뜨린다.
export const FANOUT_APPLY_NOTE = "바뀐 값은 이후 계획되는 작업부터 적용됩니다 — 진행 중인 배치의 아직 시작하지 않은 항목에도 "
  + "적용되고, 이미 계획된 항목(미리보기 확인 대기 포함)은 그대로입니다. 그 항목까지 바꾸려면 배치를 취소하고 다시 실행하세요.";

function Group({ title, caption, children }: { title: string; caption: string; children: React.ReactNode }) {
  // 정책 수정 묶음(2026-09-30 UI 개선): 9개 필드를 한 줄로 늘어놓던 폼을 병렬 자원 / 스케줄링 /
  // 타임아웃 / 상태로 묶고 묶음마다 무엇에 쓰이는 값인지 한 줄 설명을 단다.
  return (
    <fieldset className="rounded-lg border border-line px-3 pb-3 pt-1">
      <legend className="px-1 text-sm font-semibold">{title}</legend>
      <p className="mb-2 text-xs text-muted break-keep">{caption}</p>
      {children}
    </fieldset>
  );
}

export function PolicyDialog({ policy, trigger }: { policy: Policy; trigger: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  // 숫자 필드는 **문자열 상태**다: number 상태 + Number(e.target.value) 는
  // 지우는 순간 Number("")=0 이 값이 되어 "0"이 그려지고, 그 뒤 "8"을 치면
  // DOM "08" vs 상태 8 을 type=number 가 숫자 동등으로 보아 표시를 안 고쳐
  // "08"이 남는다. 변환은 저장 시점 한 곳에서만 한다(미리보기 타임아웃 선례).
  const [maxNodes, setMaxNodes] = useState(String(policy.max_nodes));
  const [procsPerNode, setProcsPerNode] = useState(String(policy.procs_per_node));
  const [queue, setQueue] = useState(policy.queue);
  const [defaultPriority, setDefaultPriority] = useState(policy.default_priority);
  const [maxPriority, setMaxPriority] = useState(policy.max_priority);
  const [previewTimeout, setPreviewTimeout] = useState(
    policy.preview_timeout_seconds === null ? "" : String(policy.preview_timeout_seconds));
  const [executionTimeout, setExecutionTimeout] = useState(String(policy.execution_timeout_seconds));
  const [enabled, setEnabled] = useState(policy.enabled === 1);
  // 배치 지정 상한(2026-12-15): null·부재(옛 서버) = 빈칸 = 기본값과 같음. 기본값으로 미리 채우지 않는다 -- 채우면 기본값을
  // 올리는 순간 「상한 < 기본값」 오류가 나서 기본값을 올릴 수 없게 된다.
  const ovStr = (v: number | null | undefined) => (v === null || v === undefined ? "" : String(v));
  const [overrideNodes, setOverrideNodes] = useState(ovStr(policy.override_max_nodes));
  const [overrideProcs, setOverrideProcs] = useState(ovStr(policy.override_max_procs_per_node));
  // 저장 응답에 배치 지정 상한이 없거나 보낸 값과 다르다 = 배포 중 옛 서버가 두 칸을 버렸다(옛 API 는 모르는 키를 버리고 DELETE+INSERT
  // 로 NULL 을 쓴다). 창을 닫지 않고 말한다 -- 닫으면 상한을 정한 줄 알고 떠난다.
  const [staleServer, setStaleServer] = useState(false);
  const m = useUpsertPolicy();
  // 열 때만 지금 정책으로 채운다(2026-12-15: 예전엔 [open, policy] 라 열린 창에서 목록이 다시 읽히면(저장 뒤 무효화) 친 값이 서버
  // 값으로 덮였다 -- 옛 서버 저장에서 창을 닫지 않을 때 친 배치 지정 상한이 사라지면 「다시 저장」할 값이 없다).
  useEffect(() => {
    if (!open) { m.reset(); setStaleServer(false); return; }
    setMaxNodes(String(policy.max_nodes)); setProcsPerNode(String(policy.procs_per_node));
    setQueue(policy.queue); setDefaultPriority(policy.default_priority); setMaxPriority(policy.max_priority);
    setPreviewTimeout(policy.preview_timeout_seconds === null ? "" : String(policy.preview_timeout_seconds));
    setExecutionTimeout(String(policy.execution_timeout_seconds));
    setEnabled(policy.enabled === 1);
    setOverrideNodes(ovStr(policy.override_max_nodes)); setOverrideProcs(ovStr(policy.override_max_procs_per_node));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  // 저장 전 검증: 서버 422(pydantic detail 은 원시 문구)에 앞서 어느 필드가
  // 왜 틀렸는지 한국어로 필드 밑에 보여준다.
  const maxNodesError = requiredIntError("최대 노드", maxNodes, INT4_MAX);
  const procsPerNodeError = requiredIntError("노드당 프로세스", procsPerNode, MAX_PROCS_PER_NODE);
  const errors = {
    maxNodes: maxNodesError,
    procsPerNode: procsPerNodeError,
    overrideNodes: overrideIntError("배치 지정 상한(노드)", overrideNodes, maxNodes, maxNodesError === null, INT4_MAX),
    overrideProcs: overrideIntError("배치 지정 상한(노드당 프로세스)", overrideProcs, procsPerNode, procsPerNodeError === null,
                                    MAX_PROCS_PER_NODE),
    queue: queueError(queue),
    previewTimeout: optionalIntError("미리보기 타임아웃", previewTimeout, INT4_MAX),
    executionTimeout: requiredIntError("실행 타임아웃", executionTimeout, INT4_MAX),
  };
  const invalid = Object.values(errors).some((e) => e !== null);
  const totalProcs = errors.maxNodes || errors.procsPerNode ? null : Number(maxNodes) * Number(procsPerNode);
  // 배치 지정 시 최대(상한 칸이 기본값보다 클 때만 -- 같거나 비면 기본과 같은 수라 말하지 않는다)
  const ovNodes = errors.overrideNodes === null ? overrideValue(overrideNodes, maxNodes) : null;
  const ovProcs = errors.overrideProcs === null ? overrideValue(overrideProcs, procsPerNode) : null;
  const totalOverride = totalProcs === null || (ovNodes === null && ovProcs === null) ? null
    : (ovNodes ?? Number(maxNodes)) * (ovProcs ?? Number(procsPerNode));
  const submit = () => {
    if (invalid) return;
    const body = {
      max_nodes: Number(maxNodes), procs_per_node: Number(procsPerNode), queue: queue.trim(),
      default_priority: defaultPriority, max_priority: maxPriority,
      preview_timeout_seconds: previewTimeout.trim() === "" ? null : Number(previewTimeout),
      execution_timeout_seconds: Number(executionTimeout), enabled,
      // 두 키는 늘 싣는다(usePolicies.PolicyBody 주석 -- 키 부재는 서버에서 「유지」라 비움이 조용히 무시된다).
      override_max_nodes: overrideValue(overrideNodes, maxNodes),
      override_max_procs_per_node: overrideValue(overrideProcs, procsPerNode),
    };
    setStaleServer(false);
    m.mutate({ tool: policy.tool, body }, {
      onSuccess: (saved) => {
        const s = (typeof saved === "object" && saved !== null ? saved : {}) as Partial<Policy>;
        const knows = "override_max_nodes" in s && "override_max_procs_per_node" in s
          && s.override_max_nodes === body.override_max_nodes
          && s.override_max_procs_per_node === body.override_max_procs_per_node;
        if (knows) setOpen(false); else setStaleServer(true);
      },
    });
  };
  const hint = (raw: string) => {
    const h = secondsHint(raw);
    return h && <span className="block text-xs text-muted mt-1">{h}</span>;
  };
  // 배치 지정 상한 노드 칸의 보이는 라벨 -- 접근 이름이 같은 값을 담는다(아래 병렬 자원 묶음 주석, WCAG 2.5.3).
  const overrideNodesLabel = policy.tool === "nsync" ? "노드(면당)" : "노드";
  return (
    <Dialog open={open} onOpenChange={setOpen} title={`${policy.tool} 정책 수정`} trigger={trigger} size="lg">
      <form className="space-y-3 text-sm" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        {/* 병렬 자원은 두 묶음(2026-12-15 사용자 결정 「정책을 기본값·상한 둘로」): 기본값(단건·비운 배치)과 배치 지정 상한(배치가
            지정할 때 올라갈 수 있는 끝). 기본값 칸의 접근 이름(「최대 노드」·「노드당 프로세스」)은 그대로다(시험·e2e 접점). 새 칸에는
            「최대」를 쓰지 않는다 -- 기존 「최대 노드」(= 기본값)·「최대 우선순위」와 겹친다. 새 칸의 접근 이름 = 「배치 지정 상한: 」 +
            보이는 라벨 그대로(2026-12-15 dms-ssc 이식 검토: 예전 「배치 지정 상한: 최대 노드」는 nsync 의 보이는 「노드(면당)」를 담지
            않아 WCAG 2.5.3 Label in Name 에 어긋났고 라벨에서 뺀 「최대」가 남았다 -- 음성 입력은 보이는 라벨로 칸을 부른다). */}
        <Group title="병렬 자원" caption={`${policy.tool === "nsync"
          ? "소스·목적지 각각이 쓸 수 있는 최대 노드 수(면당)와 노드당 MPI 프로세스 수입니다 — 양쪽 합계는 2배입니다."
          : "작업 하나가 쓸 수 있는 최대 노드 수와 노드당 MPI 프로세스 수입니다."} ${fanoutHelp(policy.tool === "nsync")}`}>
          <p className="text-xs font-medium text-ink/80 break-keep">기본값 — 단건 작업과 노드·프로세스를 비운 배치</p>
          <div className="mt-1 grid gap-3 sm:grid-cols-2 sm:items-end">
            <label className="block">최대 노드
              <input aria-label="최대 노드" type="number" min={1} className={field} value={maxNodes}
                     onChange={(e) => setMaxNodes(e.target.value)} />
              {errors.maxNodes && <span className="block text-bad mt-1">{errors.maxNodes}</span>}</label>
            <label className="block">노드당 프로세스
              <input aria-label="노드당 프로세스" type="number" min={1} max={MAX_PROCS_PER_NODE} className={field}
                     value={procsPerNode}
                     onChange={(e) => setProcsPerNode(e.target.value)} />
              {errors.procsPerNode && <span className="block text-bad mt-1">{errors.procsPerNode}</span>}</label>
          </div>
          <p className="mt-3 text-xs font-medium text-ink/80 break-keep">배치 지정 상한 — 배치가 노드·프로세스를 지정할 때</p>
          <div className="mt-1 grid gap-3 sm:grid-cols-2 sm:items-end">
            <label className="block">{overrideNodesLabel}
              <input aria-label={`배치 지정 상한: ${overrideNodesLabel}`} type="number" min={1} className={field} value={overrideNodes}
                     placeholder="비우면 기본값과 같음" onChange={(e) => setOverrideNodes(e.target.value)} />
              {errors.overrideNodes && <span className="block text-bad mt-1 break-keep">{errors.overrideNodes}</span>}</label>
            <label className="block">노드당 프로세스
              <input aria-label="배치 지정 상한: 노드당 프로세스" type="number" min={1} max={MAX_PROCS_PER_NODE}
                     className={field} value={overrideProcs}
                     placeholder="비우면 기본값과 같음" onChange={(e) => setOverrideProcs(e.target.value)} />
              {errors.overrideProcs && <span className="block text-bad mt-1 break-keep">{errors.overrideProcs}</span>}</label>
          </div>
          {totalProcs !== null && (
            <p className="mt-2 text-xs text-muted break-keep">{policy.tool === "nsync"
              ? `면당 최대 ${totalProcs}개, 양쪽 합계 최대 ${2 * totalProcs}개 프로세스로 실행됩니다${totalOverride === null ? ""
                  : ` · 배치 지정 시 면당 최대 ${totalOverride}개, 양쪽 합계 최대 ${2 * totalOverride}개`}`
              : `최대 ${totalProcs}개 프로세스로 실행됩니다${totalOverride === null ? "" : ` · 배치 지정 시 최대 ${totalOverride}개`}`}</p>
          )}
          <p className="mt-2 text-xs text-muted break-keep">{FANOUT_APPLY_NOTE}</p>
        </Group>
        <Group title="스케줄링" caption="Volcano 큐와 우선순위입니다 — 요청이 최대보다 높은 우선순위를 원하면 최대로 낮춰집니다.">
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="block">큐
              <input aria-label="큐" className={field} value={queue} onChange={(e) => setQueue(e.target.value)} />
              {errors.queue && <span className="block text-bad mt-1">{errors.queue}</span>}</label>
            {/* nsync 의 기본 우선순위는 어디에서도 읽히지 않는다(2026-11-11): 기본값을 채우는 곳은 domain.resolve_priority 하나고,
                sync 는 제출 시점에 도구가 정해지지 않아 늘 dsync 정책을 읽는다(_OP_POLICY). 편집해도 효과가 없는 칸이라 잠그고
                그 사실을 말한다 -- 최대 우선순위는 nsync 로 계획된 잡에 그대로 걸린다. */}
            <label className="block">기본 우선순위
              <select aria-label="기본 우선순위" className={field} value={defaultPriority}
                      disabled={policy.tool === "nsync"}
                      onChange={(e) => setDefaultPriority(e.target.value)}>
                <option value="low">low</option><option value="mid">mid</option><option value="high">high</option>
              </select>
              {policy.tool === "nsync" && (
                <span className="block text-xs text-muted mt-1">
                  sync 의 기본 우선순위는 dsync 정책 값을 씁니다 — nsync 에는 최대 우선순위만 적용됩니다.
                </span>
              )}
              {policy.tool === "dsync" && (
                <span className="block text-xs text-muted mt-1">nsync 로 실행되는 sync 에도 이 기본값이 적용됩니다.</span>
              )}</label>
            <label className="block">최대 우선순위
              <select aria-label="최대 우선순위" className={field} value={maxPriority}
                      onChange={(e) => setMaxPriority(e.target.value)}>
                <option value="low">low</option><option value="mid">mid</option><option value="high">high</option>
              </select></label>
          </div>
        </Group>
        {/* 사전 점검·실행 직전 재점검 파드는 정책과 무관한 고정 시한이다(stepper.PREFLIGHT_DEADLINE_SECONDS, 2026-11-04 결함 #5) --
            그래서 scan(미리보기 없음)에는 미리보기 타임아웃이 쓰이지 않는다. */}
        <Group title="타임아웃" caption="단계별 제한 시간(초)입니다 — 넘기면 작업이 TimedOut 으로 끝납니다. 미리보기 타임아웃은 미리보기에만 걸립니다(scan 은 미리보기가 없어 쓰지 않습니다). 사전 점검·실행 직전 재점검은 이 값과 무관하게 10분입니다.">
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">미리보기 타임아웃(초) — 비우면 타임아웃 없음
              <input aria-label="미리보기 타임아웃(초)" type="number" min={1} className={field} value={previewTimeout}
                     onChange={(e) => setPreviewTimeout(e.target.value)} />
              {hint(previewTimeout)}
              {errors.previewTimeout && <span className="block text-bad mt-1">{errors.previewTimeout}</span>}</label>
            <label className="block">실행 타임아웃(초)
              <input aria-label="실행 타임아웃(초)" type="number" min={1} className={field} value={executionTimeout}
                     onChange={(e) => setExecutionTimeout(e.target.value)} />
              {hint(executionTimeout)}
              {errors.executionTimeout && <span className="block text-bad mt-1">{errors.executionTimeout}</span>}</label>
          </div>
        </Group>
        <Group title="상태" caption="끄면 이 도구의 새 작업이 계획 단계에서 거부됩니다(진행 중 작업은 그대로).">
          <label className="flex items-center gap-2"><input type="checkbox" checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)} /> 활성</label>
        </Group>
        {m.isError && <p className="text-bad">{(m.error as ApiError).message}</p>}
        {staleServer && (
          <p role="alert" className="text-bad">서버가 아직 배치 지정 상한을 모르는 버전입니다(배포 중) — 잠시 뒤 다시 저장하세요</p>
        )}
        <div className="flex justify-end gap-2 pt-1">
          <Button variant="ghost" type="button" onClick={() => setOpen(false)}>취소</Button>
          <Button type="submit" disabled={m.isPending || invalid}>저장</Button>
        </div>
      </form>
    </Dialog>
  );
}
