// 배치 소요 시간(2026-12-15 사용자 요청 「배치 작업이 얼마나 시간이 걸렸는지 요소별로(프리뷰, 실제 수행, 등등) 보고 싶어. 진행중인 것도
// 배치항목을 클릭하면 얼마나 걸리고 있는지」)의 순수 계산. 두 재료를 쓴다:
//  - 배치 전체 = 서버 ?view=timing(dms.batch_timing.overview) -- timingOf 가 모양을 거르고, tickOverview 가 폴링 사이를 이어 센다.
//  - 항목 하나 = 요청·잡 전이에서 화면이 직접(segmentsOf) -- 1초마다 늘어나야 해서 서버를 부르지 않는다.
// segmentsOf 는 서버 batch_timing.attempt_segments 의 거울이다 -- 규칙(단계의 뜻·모르는 시각·취소된 대기)은 그 모듈 docstring 이 원본이고,
// timingCases.json 을 양쪽 테스트가 같이 검사한다. 한쪽만 고치지 말 것.
import { isTerminal, REQUEST_TERMINAL_STATES } from "../../lib/jobState";
import type { DataJob } from "../../lib/types";
import { msText } from "../jobs/format";
import { normRefs, normTransitions } from "../jobs/stageModel";

export type PhaseKey = "start_wait" | "preflight" | "preview" | "confirm" | "path_wait" | "exec_preflight" | "sched_wait" | "execution";
export interface PhaseInfo {
  label: string;
  // 무엇에 쓴 시간인지 한 줄(툴팁·표).
  help: string;
  // 색은 tailwind 토큰만(theme.test). 기다린 단계는 모두 같은 회색이다(tailwind.config phase 주석).
  fill: string;
  // 일한 시간인가 기다린 시간인가 -- 「오래 걸린 항목」의 순위와 긴 대기 줄여 그리기(timingChart)가 가른다.
  work: boolean;
}
export const PHASE_INFO: Record<PhaseKey, PhaseInfo> = {
  start_wait: { label: "시작 대기", fill: "bg-phase-wait", work: false,
                help: "작업을 만들고 사전 점검을 시작하기까지 기다린 시간" },
  preflight: { label: "사전 점검", fill: "bg-phase-check", work: true, help: "경로와 마운트를 확인한 시간" },
  preview: { label: "미리보기", fill: "bg-phase-preview", work: true, help: "실제로 바꾸지 않고 바뀔 내용을 계산한 시간 — 미리보기를 시작하려고 클러스터에 자리가 나기를 기다린 시간도 들어갑니다" },
  confirm: { label: "확인·차례 대기", fill: "bg-phase-wait", work: false,
             help: "미리보기를 마치고 배치 확인이나 실행 차례를 기다린 시간 — 다른 항목의 미리보기가 끝나기를 기다린 시간도 들어갑니다" },
  path_wait: { label: "앞선 작업 대기", fill: "bg-phase-wait", work: false,
               help: "경로가 겹치는 다른 작업이 끝나고 클러스터에서 사라지기를(남아 있는지 모를 때는 확인되기를) 기다린 시간" },
  exec_preflight: { label: "실행 직전 재점검", fill: "bg-phase-check", work: true, help: "실행하기 바로 전에 대상을 다시 확인한 시간" },
  sched_wait: { label: "Volcano 대기", fill: "bg-phase-wait", work: false,
                help: "실행을 요청하고 클러스터에 자리가 나서 파드가 돌기까지 기다린 시간" },
  execution: { label: "실행", fill: "bg-phase-run", work: true, help: "스캔·동기화·삭제가 실제로 돈 시간" },
};
/** 흐름 순서(서버 batch_timing.PHASES 와 같다). */
export const PHASES = Object.keys(PHASE_INFO) as PhaseKey[];
const isPhase = (v: unknown): v is PhaseKey => typeof v === "string" && Object.prototype.hasOwnProperty.call(PHASE_INFO, v);

/** 초 → 글자(「1분 30초」 · 「2시간 5분」, 하루를 넘으면 「1일 3시간」). 0 은 「0초」(정상값). */
export function secText(sec: number): string {
  if (sec < 86_400) return msText(sec * 1000) ?? "—";
  const h = Math.floor(sec / 3600);
  return h % 24 === 0 ? `${h / 24}일` : `${Math.floor(h / 24)}일 ${h % 24}시간`;
}

// --- 항목 하나 ---
export interface Segment { phase: PhaseKey; start: number; end: number }       // epoch 초
// unsplit = 마지막 실행 구간에 얼마인지 모르는 Volcano 대기가 섞였다(서버 docstring 「unsplit」).
export interface AttemptTiming { segments: Segment[]; live: boolean; unsplit: boolean }
export interface AttemptInput {
  requestCreatedAt: unknown; requestState: unknown; requestEndedAt: unknown;
  job: Pick<DataJob, "state"> & { reason_code?: unknown; exec_submitted_at?: unknown; sched_wait_seconds?: unknown; transitions?: unknown;
                                  path_hold_at?: unknown; path_hold_seconds?: unknown; phase_refs?: unknown } | null;
}
const secOrNull = (v: unknown): number | null => (typeof v === "number" && Number.isInteger(v) && v >= 0 ? v : null);
/** 실행 제출 바로 앞의 구간에서 앞선 작업을 기다린 시간을 떼어 낸다(서버 _split_path_wait). */
function splitPathWait(seg: Segment, job: NonNullable<AttemptInput["job"]>, submitted: boolean, live: boolean): Segment[] {
  const { phase, start, end } = seg;
  const since = epochSec(job.path_hold_at);
  const past = secOrNull(job.path_hold_seconds) ?? 0;
  if ((phase !== "preflight" && phase !== "exec_preflight") || (since === null && past === 0)) return [seg];
  if (since !== null && phase === "exec_preflight" && normRefs(job.phase_refs).exec_preflight === undefined) {
    return [{ phase: "path_wait", start, end }];
  }
  const waited = Math.min(past + (since === null ? 0 : Math.max(0, end - since)), end - start);
  return since !== null || (phase === "preflight" && (submitted || !live))
    ? [{ phase, start, end: end - waited }, { phase: "path_wait", start: end - waited, end }]
    : [{ phase: "path_wait", start, end: start + waited }, { phase, start: start + waited, end }];
}
// 실행을 요청했지만 첫 실행을 못 보고 끝난 잡이 자리를 기다리다 끝난 것인가(서버 _ended_in_queue: 취소 + 대기 중에만 거는 두 관문 -- 이
// 둘은 상태가 Failed 다).
const endedInQueue = (state: string, reason: unknown): boolean => state === "Cancelled" || state === "Rejected"
  || (state === "Failed" && (reason === "node_excluded_at_step" || reason === "node_cpu_insufficient_at_step"));
const UNSPLIT_OK_S = 30;                 // 서버 UNSPLIT_OK_S
// 서버 시각 모양(초 단위 UTC, 2000년대)만 읽는다 -- 그 밖은 모름(null). 달력에 없는 날·시(2월 30일, 24시)도 모름이다: Date.parse 는 넘겨서
// 받아 주지만(3월 2일) 서버(fromisoformat)는 거부한다 -- 되돌려 같은 글자가 나와야 읽은 것이다.
const STAMP = /^20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ$/;
export function epochSec(v: unknown): number | null {
  if (typeof v !== "string" || !STAMP.test(v)) return null;
  const ms = Date.parse(v);
  return Number.isNaN(ms) || new Date(ms).toISOString() !== `${v.slice(0, 19)}.000Z` ? null : ms / 1000;
}
// 서버는 상태마다 처음·마지막 전이를 SQL 의 문자열 MIN·MAX 로 고른 뒤 읽는다(repositories/batches.timing_overview -- 1만 항목의 전이를
// 다 받지 않으려고). 같은 답을 내려고 화면도 같은 모양(SQL LIKE '20__-__-__T__:__:__Z')의 글자 가운데서 고르고 나서 읽는다 -- 읽을 수 있는
// 것만 골라 읽으면, 모양만 맞는 엉터리 시각이 가장 이른 단계를 카드(서버)는 모르고 펼친 항목은 안다고 말한다.
const SHAPE = /^20..-..-..T..:..:..Z$/su;
const pickStamp = (values: readonly unknown[], last: boolean): number | null => {
  let best: string | null = null;
  for (const v of values) {
    if (typeof v === "string" && SHAPE.test(v) && (best === null || (last ? v > best : v < best))) best = v;
  }
  return epochSec(best);
};

/** 시도 하나 → 겹치지 않고 이어진 구간(합 = 전체 시간). 시작·끝을 모르면 null. nowSec = 지금(진행 중인 마지막 구간의 끝). */
export function segmentsOf(input: AttemptInput, nowSec: number): AttemptTiming | null {
  const start = epochSec(input.requestCreatedAt);
  if (start === null) return null;
  const { job } = input;
  const tr = job === null ? [] : normTransitions(job.transitions);
  const first = (state: string): number | null => pickStamp(tr.filter((t) => t.to_state === state).map((t) => t.at), false);
  const live = job === null ? !REQUEST_TERMINAL_STATES.has(String(input.requestState)) : !isTerminal(job.state);
  const ended = job === null ? epochSec(input.requestEndedAt)
    : pickStamp(tr.filter((t) => isTerminal(t.to_state)).map((t) => t.at), true);
  const rawEnd = live ? Math.floor(nowSec) : ended;
  if (rawEnd === null) return null;
  const end = Math.max(rawEnd, start);
  // 실행의 시작 = 실행 잡 제출 시각. 없으면(그 칸 이전의 옛 잡) Running 으로 들어간 시각.
  const submittedAt = job === null ? null : epochSec(job.exec_submitted_at);
  const marks: [PhaseKey, number | null][] = [
    ["start_wait", start], ["preflight", first("Preflight")], ["preview", first("PreviewRunning")],
    ["confirm", first("ConfirmPending")], ["exec_preflight", first("Executing")], ["execution", submittedAt ?? first("Running")],
  ];
  // 경계를 앞에서부터 단조로 맞추고(끝을 넘지도 않게) 이웃 경계 사이를 구간으로 만든다 -- 거꾸로 선 시각은 0초가 된다.
  let at = start;
  const bounds: { phase: PhaseKey; at: number }[] = [];
  for (const [phase, t] of marks) {
    if (t === null) continue;
    at = Math.min(Math.max(at, t), end);
    bounds.push({ phase, at });
  }
  const segments: Segment[] = bounds.map((b, i) => ({ phase: b.phase, start: b.at, end: bounds[i + 1]?.at ?? end }));
  const last = segments[segments.length - 1];
  if (job !== null) {
    const submitted = last.phase === "execution";
    const gate = segments.length - (submitted ? 2 : 1);
    segments.splice(gate, 1, ...splitPathWait(segments[gate], job, submitted, live));
  }
  const wait = submittedAt === null ? null : secOrNull(job?.sched_wait_seconds);
  if (job !== null && submittedAt !== null) {
    if (wait !== null) {
      const cut = Math.min(last.start + wait, last.end);
      segments.splice(-1, 1, { phase: "sched_wait", start: last.start, end: cut }, { phase: "execution", start: cut, end: last.end });
    } else if (live || endedInQueue(job.state, job.reason_code)) {
      segments.splice(-1, 1, { ...last, phase: "sched_wait" });
    }
  }
  const tail = segments[segments.length - 1];
  return { segments, live, unsplit: tail.phase === "execution" && wait === null && !live && tail.end - tail.start > UNSPLIT_OK_S };
}

/** 요청의 최신 잡(생성 시각·id 순의 마지막 -- 서버 timing_overview 와 같은 규칙). 잡이 없으면 null. */
export function newestJob(jobs: readonly DataJob[]): DataJob | null {
  const key = (j: DataJob) => `${j.created_at ?? ""}\u0000${j.job_id}`;
  return jobs.reduce<DataJob | null>((acc, j) => (acc === null || key(j) > key(acc) ? j : acc), null);
}

// --- 배치 전체(?view=timing) ---
export interface PhaseTiming {
  key: PhaseKey; count: number; live: number;
  unsplit: number;                      // Volcano 대기와 실행을 가르지 못한 수(막대·합에는 들고 median·max 에서는 빠진다)
  wall_s: number;                       // 이 단계에 있는 작업이 하나라도 있던 시간(동시에 돈 시간은 한 번만)
  sum_s: number;                        // 작업마다의 시간을 모두 더한 것
  median_s: number | null;              // 끝난 것의 중앙값(잴 것이 없으면 null)
  max_s: number | null; max_seq: number | null; max_live: boolean;
  spans: [number, number][];            // started_at 부터의 초
}
export interface SlowItem {
  seq: number; index: number; request_id: string; live: boolean; unsplit: boolean; work_s: number; total_s: number;
  phase: PhaseKey | null;               // 지금(끝났으면 마지막에) 있는 단계. 옛 서버는 싣지 않는다(null)
  phases: Partial<Record<PhaseKey, number>>; payload: Record<string, unknown> | null;
}
export interface BatchTimingView {
  as_of: string; round: { seq: number; via: string | null };
  attempts: number; retries: number; live: number; unknown: number;
  started_at: string | null; ended_at: string | null; wall_s: number; span_s: number;
  wait_s: number;                       // wall_s 중 기다리기만 한 시간(일하는 단계에 아무도 없던 때)
  phases: PhaseTiming[]; slowest: SlowItem[];
}
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const isSec = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0;
const strOrNull = (v: unknown): string | null => (typeof v === "string" ? v : null);
// 읽을 수 있는 시각만 -- 못 읽는 글자를 그대로 두면 시각을 만드는 자리(toISOString)가 던져 화면 전체가 오류 경계로 간다(리뷰 재현).
const stampOrNull = (v: unknown): string | null => (epochSec(v) === null ? null : v as string);

function phaseOf(v: unknown): PhaseTiming[] {
  if (!isObj(v) || !isPhase(v.key) || !isSec(v.count) || !isSec(v.live) || !isSec(v.wall_s) || !isSec(v.sum_s)
      || !Array.isArray(v.spans)) return [];
  const spans = v.spans.filter((s): s is [number, number] => Array.isArray(s) && isSec(s[0]) && isSec(s[1]) && s[1] >= s[0]);
  return [{ key: v.key, count: v.count, live: v.live, unsplit: isSec(v.unsplit) ? v.unsplit : 0, wall_s: v.wall_s, sum_s: v.sum_s,
            median_s: isSec(v.median_s) ? v.median_s : null, max_s: isSec(v.max_s) ? v.max_s : null,
            max_seq: Number.isInteger(v.max_seq) ? v.max_seq as number : null, max_live: v.max_live === true, spans }];
}
function slowOf(v: unknown): SlowItem[] {
  if (!isObj(v) || !Number.isInteger(v.seq) || !isSec(v.index) || typeof v.request_id !== "string" || !isSec(v.work_s)
      || !isSec(v.total_s) || !isObj(v.phases)) return [];
  return [{ seq: v.seq as number, index: v.index, request_id: v.request_id, live: v.live === true, unsplit: v.unsplit === true,
            work_s: v.work_s, total_s: v.total_s, phase: isPhase(v.phase) ? v.phase : null,
            phases: Object.fromEntries(Object.entries(v.phases).filter(([k, n]) => isPhase(k) && isSec(n))),
            payload: isObj(v.payload) ? v.payload : null }];
}
/** ?view=timing 응답 → 화면 모양. 그 모양이 아니면(view 를 모르는 옛 파드) null -- 카드를 그리지 않는다. */
export function timingOf(r: unknown): BatchTimingView | null {
  if (!isObj(r) || typeof r.as_of !== "string" || !Array.isArray(r.phases) || !Array.isArray(r.slowest) || !isSec(r.attempts)
      || !isSec(r.live) || !isSec(r.wall_s) || !isSec(r.span_s)) return null;
  const round = isObj(r.round) ? r.round : {};
  return { as_of: r.as_of, round: { seq: isSec(round.seq) ? round.seq : 0, via: strOrNull(round.via) },
           attempts: r.attempts, retries: isSec(r.retries) ? r.retries : 0, live: r.live, unknown: isSec(r.unknown) ? r.unknown : 0,
           started_at: stampOrNull(r.started_at), ended_at: stampOrNull(r.ended_at), wall_s: r.wall_s, span_s: r.span_s,
           wait_s: isSec(r.wait_s) ? r.wait_s : 0,
           phases: r.phases.flatMap(phaseOf), slowest: r.slowest.flatMap(slowOf) };
}

/** 이어 세기의 상한(초): 폴링이 끊기면(오류·오프라인) 실제로는 끝났을 수 있는 시간을 계속 늘리지 않는다 -- 카드와 항목이 같은 값을 쓴다. */
export const TICK_CAP_S = 60;
/** 서버 시계 − 이 브라우저 시계(ms)의 지금까지 값(prev)에 새로 잰 값을 얹는다. 서버 시각은 초 아래를 버리고 오는 길에도 시간이 들어 잴
 *  때마다 1~2초씩 뒤로 흔들린다 -- 본 것 중 가장 앞선 값을 쓰면 화면의 시간이 거꾸로 가지 않는다. 5초 넘게 뒤처지면 시계가 바뀐 것이라
 *  새로 잡는다. */
export const steadySkew = (prev: number | null, measured: number): number =>
  (prev === null || measured > prev || prev - measured > 5000 ? measured : prev);

/** 시도가 지금(끝났으면 마지막에) 있는 단계. 서버가 말하지 않으면(옛 서버) 흐름 순으로 마지막 단계다 -- 앞선 작업 대기는 점검 앞에도 뒤에도 온다. */
const lastPhase = (s: SlowItem): PhaseKey | undefined => s.phase ?? [...PHASES].reverse().find((p) => s.phases[p] !== undefined);
/** 그 단계가 일하는 단계인가(기다림이 아니라) -- 일한 시간이 늘고 있는지를 가른다. */
export const isWorking = (s: SlowItem): boolean => {
  const p = lastPhase(s);
  return p !== undefined && PHASE_INFO[p].work;
};

/** 응답을 받은 뒤 dt 초가 지난 모양 -- 진행 중인 것만 늘린다(다음 폴링이 실제 값으로 바꾼다). */
export function tickOverview(t: BatchTimingView, dt: number): BatchTimingView {
  if (t.live === 0 || dt <= 0) return t;
  const working = t.phases.some((p) => p.live > 0 && PHASE_INFO[p.key].work);
  return { ...t, wall_s: t.wall_s + dt, span_s: t.span_s + dt, wait_s: t.wait_s + (working ? 0 : dt),
    phases: t.phases.map((p) => (p.live === 0 ? p : {
      ...p, wall_s: p.wall_s + dt, sum_s: p.sum_s + dt * p.live, max_s: p.max_live && p.max_s !== null ? p.max_s + dt : p.max_s,
      spans: p.spans.map(([s, e]): [number, number] => [s, e >= t.span_s ? t.span_s + dt : e]) })),
    slowest: t.slowest.map((s) => {
      if (!s.live) return s;
      const cur = lastPhase(s);                      // 기다리는 중이면 일한 시간은 그대로다
      if (cur === undefined) return s;
      return { ...s, total_s: s.total_s + dt, work_s: s.work_s + (PHASE_INFO[cur].work ? dt : 0),
               phases: { ...s.phases, [cur]: (s.phases[cur] ?? 0) + dt } };
    }) };
}
