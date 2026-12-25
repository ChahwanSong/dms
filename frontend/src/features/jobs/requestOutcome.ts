// 요청 상세 맨 위 결과 배너(OutcomeCard)와 지표 4칸(KPI)의 순수 판정(2026-10-08 재설계). 배너는 첫 화면에서
// "무슨 일이 있었나 · 왜 · 무엇을 대상으로 · 다음에 무엇을 하나" 를 답한다 -- 그 문장을 컴포넌트에 흩지 않고 여기
// 한 곳에서 정한다(잡 카드의 단계 모델 stageModel 과 같은 근거를 읽어 둘이 서로 다른 이야기를 하지 않게).
//
// 제목·문장은 한국어만 쓴다. 영문 상태 문자열은 StatusPill 의 몫이다(e2e E6 의 Succeeded 배지 개수 계약, 스펙 C1).
import { REQUEST_TERMINAL_STATES, isTerminal, stoppedByPause } from "../../lib/jobState";
import { kstStamp } from "../../lib/datetime";
import type { DataJob, RequestDetail } from "../../lib/types";
import {
  abortedForSpace, hasFailureItems, isPreToolReason, kindsCountParts, kindsText, previewWarnings, readSummary, summaryTool, type ReadSummary,
} from "../../lib/toolSummary";
import { countText, humanBytes, isPlainObject, msText, spanText } from "./format";
import { exactBytes } from "../../lib/scanCounters";
import { STEP_COPY, isEstimated, isPathWaiting, normTransitions, type JobStagesModel, type StageId, type StepId } from "./stageModel";

export type Tone = "ok" | "bad" | "busy" | "action" | "neutral";
export type OutcomeIcon = "check" | "x" | "clock" | "loader" | "bell" | "ban" | "hourglass" | "help";
// confirm = 배너의 「컨펌하기」 -- 초점 잡의 컨펌 창을 바로 연다(2026-12-09 사용자 요청: 예전의 「컨펌하러 가기」는 관문 줄로
// 스크롤만 해 한 번 더 눌러야 했다). 창은 버튼과 떨어진 요청 상세의 한 자리(confirmHost)에 산다.
// cancelJob = 배너의 「작업 취소」/「컨펌하지 않고 취소」(2026-10-12 사용자 요청 -- Pending·ConfirmPending 에 취소 버튼): 초점 잡을
// 취소한다(잡 카드의 「취소」와 같은 API). 단건만 -- 배치 자식은 배너가 배치 안내를 한다(잡 카드에는 「취소」가 있다).
// openBatch = 배치 일시중단으로 꺼진 자식(2026-12-12)의 「배치로 가기」 -- 다시 돌리는 길은 배치의 「재시작」 하나다. 「새 작업 제출」을
// 두면 나중에 재시작했을 때 같은 대상을 두 번 돌린다.
export type NextAction = "confirm" | "showPreview" | "liveLog" | "failLog" | "newJob" | "cancelRequest" | "cancelJob" | "openBatch";
export interface NavTarget { jobId: string; stage: StageId; key: string }

export interface Outcome {
  tone: Tone; icon: OutcomeIcon; title: string; subtitle: string | null;
  focus: number | null;
  next: {
    text: string | null;
    batchNotice: boolean;     // 배치 자식 ConfirmPending: 기존 배치 안내 <p> 그대로(스펙 C10)
    expiry: boolean;          // 단건 ConfirmPending: 유효기간 줄(지금 시각이 필요해 컴포넌트가 그린다)
    actions: NextAction[];
  } | null;
  // 「컨펌하기」 버튼을 누가 갖나(2026-12-09): 배너가 초점 잡의 「컨펌하기」(NextAction "confirm")를 보이면 "banner" -- 관문 줄엔
  // 버튼이 없다(한 화면에 컨펌 버튼 하나). 비배치 컨펌 대기 잡이 있는데 배너가 갖지 못하면(초점이 실패 잡이거나 컨펌 대기가 둘
  // 이상) "gate" -- 그 잡들의 관문 줄마다 하나. 배치 자식이거나 컨펌 대기 잡이 없으면 "none"(서버 409
  // batch_child_confirm_via_batch -- 배치 확인 1회가 자식 전부를 대표한다). 소유가 배너↔관문 줄로 옮겨 가도 열린 창은
  // 사라지지 않는다 -- 창은 버튼이 아니라 요청 상세의 한 자리(confirmHost)에 산다(리뷰 N5 의 처방을 바꾼 것).
  confirmOwner: "banner" | "gate" | "none";
  liveTarget: NavTarget | null;
  failTarget: NavTarget | null;
}

const FAIL_STATES = new Set(["Failed", "Rejected", "TimedOut"]);
const VERB: Record<string, string> = {
  Failed: "실패했습니다", Rejected: "거부되었습니다", TimedOut: "시간이 초과되었습니다",
};
// 「…을/를 시작하지 못했습니다」의 목적격.
const START_OBJ: Record<StepId, string> = {
  preflight: "사전 점검을", preview: "미리보기를", confirm: "작업 컨펌을",
  exec_preflight: "실행 직전 재점검을", execution: "실행을",
};

type Cat = "fail" | "confirm" | "live" | "cancel" | "expired" | "ok";
function categoryOf(state: string): Cat {
  if (FAIL_STATES.has(state)) return "fail";
  if (state === "ConfirmPending") return "confirm";
  if (state === "Cancelled") return "cancel";
  if (state === "PreviewExpired") return "expired";
  if (state === "Succeeded") return "ok";
  return "live";                 // 비종단 + 모르는 상태(거짓 종단 금지)
}
// 잡이 여럿이면 사람이 가장 먼저 봐야 할 잡을 초점으로: 실패 > 컨펌 대기 > 진행 > 취소 > 만료 > 성공.
const CAT_ORDER: Cat[] = ["fail", "confirm", "live", "cancel", "expired", "ok"];
export function focusJob(jobs: DataJob[]): number | null {
  if (jobs.length === 0) return null;
  for (const c of CAT_ORDER) {
    const i = jobs.findIndex((j) => categoryOf(j.state) === c);
    if (i !== -1) return i;
  }
  return 0;
}

const isRequestTerminal = (s: string) => REQUEST_TERMINAL_STATES.has(s);
const lastTerminalAt = (job: DataJob): string | null => {
  const t = [...normTransitions(job.transitions)].reverse().find((x) => isTerminal(x.to_state));
  return t && typeof t.at === "string" ? t.at : null;
};

// sync 실행이 데이터를 만졌을 수 있을 때의 말(포탈 괴리 [C1]): nsync 는 복사만 하지 않는다 -- 삭제(--delete)와 형식이 바뀐
// 항목의 교체(삭제 옵션과 무관, 다중 배치면 첫 배치 전에)도 실패·취소 전에 이미 일어났을 수 있다. 「복사됐을 수 있다」만
// 말하면 지워진·바뀐 목적지 항목을 찾아볼 생각을 하지 않는다(d189-C13: 복사 0, 삭제 5 뒤 실패).
const SYNC_TOUCHED = "일부 항목이 이미 복사·삭제됐거나 형식이 바뀌어 교체됐을 수 있습니다";

// 배치 일시중단으로 꺼진 자식의 말(2026-12-12) -- DB 상태는 Cancelled 지만 사람의 취소가 아니고, 다시 돌리는 길은 배치 재시작이다.
// 이 작업은 재시작 뒤에도 「Stopped」로 남고(새 작업이 이어 돈다) 요청 상세는 배치가 이미 재시작됐는지 모른다 -- 두 경우를 다 말한다.
const PAUSED_DID = "배치 일시중단으로 멈췄습니다";
const PAUSED_NEXT = "배치를 재시작하면 이 항목은 새 작업으로 처음부터 다시 실행됩니다 — 이미 재시작했다면 배치에서 새 작업을 확인하세요.";

// 도구가 시작되기 전에 멈췄나(포탈 괴리 [10]·[12]·[16]) -- 실행 단계 실패라도 이 사유면 「이미 복사·삭제됐을 수 있다」가
// 거짓이다(러너가 mpirun·도구 exec 전에 거부 -- 경로 봉쇄·워커 준비 실패, 제출 실패, 단계 관문). 큐 대기 관문만 예외: 실행
// vcjob 이 PENDING 일 때만 던지지만, 한 번이라도 RUNNING 이 관측된 뒤(파드 재시작으로 다시 PENDING)라면 도구가 이미 돌았을 수
// 있다. dms-k8s 의 그 관문은 stepper._poll_execution 의 PENDING 분기가 부르는 둘이다 -- _raise_if_blocked(노드 제외)·
// _raise_if_cpu_short(노드 CPU 부족). dms-ssc 의 _note_queued_recheck(LDAP 신원 재확인 → identity_changed·identity_missing)는
// 이 라인에 없다(2026-10-26 LDAP 코드 삭제) -- identity_missing_at_step 은 여기선 제출 직전(_build_spec)에만 나온다.
const QUEUE_GATE_REASONS = new Set(["node_excluded_at_step", "node_cpu_insufficient_at_step"]);
export function toolNeverStarted(job: DataJob, m: JobStagesModel): boolean {
  if (!isPreToolReason(job.reason_code)) return false;
  const prefix = (job.reason_code ?? "").split(":")[0];
  if (QUEUE_GATE_REASONS.has(prefix) && m.steps.find((s) => s.id === "execution")?.schedWaitSec != null) return false;
  return true;
}

// 실행 결과(summary v2)가 아는 「실제로 반영된 것」 한 문장. 모르면 null(호출측이 「…됐을 수 있습니다」로 말한다).
// 「실패 전까지」가 아니라 「끝나기 전까지」: nsync 는 항목별 실패 뒤에도 나머지를 계속 반영한다.
// - 비정상 종료(aborted)면 null(d192 리뷰 portal-jobs-12): 중단된 도구는 마지막 요약 블록을 찍지 못한다 -- dsync 의 남은
//   「Items:」는 복사 전 계획이라 그 수를 「복사 N개가 반영됐습니다」로 말하면 거짓이다.
// - dsync: 「반영된 항목은 없습니다」는 적용되는 수를 **전부** 알 때만(null≠0, 리뷰 portal-jobs-19). 삭제를 켰는데 지운 수를
//   모르면(Removed 줄이 없거나 두 번 -- 날 경로가 끼워 넣을 수 있어 러너가 버린다) 아는 수만 말하고 모르는 것을 밝히거나,
//   아는 반영이 하나도 없으면 null.
function appliedText(s: ReadSummary, tool: string | null, op: string, deleteOn: boolean): string | null {
  if (!s.detailed || s.aborted) return null;
  if (op === "rm" || tool === "drm") {
    if (s.removed === null) return null;
    const failed = s.removeFailed !== null && s.removeFailed > 0 ? ` ${countText(s.removeFailed)}는 지우지 못했습니다.` : "";
    return `실패로 끝나기 전까지 ${countText(s.removed)}를 삭제했습니다.${failed}`;
  }
  let parts: string[];
  const unknown: string[] = [];
  if (tool === "nsync") {
    if (s.done === null) return null;
    parts = kindsCountParts(s.done);
  } else {
    if (s.copiedItems === null && s.removed === null) return null;
    parts = [];
    if (s.copiedItems !== null && s.copiedItems > 0) parts.push(`복사 ${countText(s.copiedItems)}`);
    if (s.removed !== null && s.removed > 0) parts.push(`삭제 ${countText(s.removed)}`);
    if (s.copiedItems === null) unknown.push("복사");
    if (s.removed === null && deleteOn) unknown.push("삭제");
  }
  if (unknown.length > 0) {
    return parts.length > 0
      ? `실패로 끝나기 전까지 ${parts.join("·")}가 반영됐습니다(${unknown.join("·")} 수는 알 수 없습니다).` : null;
  }
  return parts.length > 0 ? `실패로 끝나기 전까지 ${parts.join("·")}가 반영됐습니다.` : "실패로 끝나기 전까지 반영된 항목은 없습니다.";
}

// 비정상 종료(MPI 중단)인가 -- summary 의 aborted 또는 승격된 사유. mfu_abort 의 「ABORT:」 줄과 mpirun 배너는 stderr 로만
// 나간다(stdout.log 가 아니다, d192 리뷰 portal-jobs-16·contract-34) -- 원인 위치 문장을 이것으로 가른다.
const isAborted = (job: DataJob, s: ReadSummary) => s.aborted || job.reason_code === "tool_aborted";

// 결과 파일이 보존 기간이 지나 지워졌나(dms-k8s 2026-10-26 결과 파일 자동 만료 -- 잡 행 artifacts_expired_at). 지운 것은 파일뿐이라
// 사유·결과 수치는 그대로 말하고, 파일을 가리키는 안내만 바꾼다(JobStages 의 「결과 파일 만료됨」 줄과 같은 사실).
export const artifactsExpired = (job: Pick<DataJob, "artifacts_expired_at">) =>
  typeof job.artifacts_expired_at === "string" && job.artifacts_expired_at !== "";

// 실행 실패의 「다음 할 일」 문장(sync·rm). 순서: 무엇이 바뀌었나 → 원인이 어디에 있나.
// 원인은 결과의 「실패 항목」과 실행 출력(stdout.log)이다 -- nsync·dsync·drm 의 실패 줄은 stdout 으로 나간다(stderr.log 에는
// mpirun 소음뿐, 포탈 괴리 [19]). 예외는 비정상 종료: 그 원인(ABORT 줄)은 stderr 에만 있다. quiet 실행은 도구가 아무 줄도
// 남기지 않아 원인을 로그에서 찾을 수 없다(괴리 [9]·[13]).
function execFailureText(job: DataJob, m: JobStagesModel, op: string): string {
  const s = m.resultStage === "exec" ? readSummary(job.result_summary) : readSummary(null);
  const tool = summaryTool(s, job.tool);
  const applied = appliedText(s, tool, op, job.options?.delete === true)
    ?? (op === "rm" ? "실패 전에 일부 파일이 이미 삭제됐을 수 있습니다." : `실패 전에 ${SYNC_TOUCHED}.`);
  const quiet = s.quiet || job.options?.quiet === true;
  // 결과 파일 만료(dms-k8s 2026-10-26, 410 artifact_expired): stdout.log·stderr.log 는 지워졌다 -- 없는 파일을 가리키지 않는다.
  // 결과 수치(summary)·「실패 항목」 예시·실행 로그(파드 로그·보관된 진단)는 그대로라 그쪽만 가리킨다.
  const gone = artifactsExpired(job);
  // 「실패 항목」은 결과 화면에 그 구획이 실제로 있을 때만 가리킨다(같은 hasFailureItems -- 없는 구획을 가리키지 않는다).
  // 공간·쿼터 부족 쓰기로 멈춘 중단(2026-12-09)은 원인을 이미 안다 -- 결과 카드의 abortedNote 와 같은 판정(abortedForSpace)으로
  // 같은 이야기를 한다(파일을 가리키지 않아 만료와 무관).
  const where = abortedForSpace(s)
    ? "목적지 공간 또는 쿼터가 가득 차 파일을 쓰는 도중 도구가 멈췄습니다 — 쓰던 파일은 덜 쓰인 채 남았을 수 있습니다. 공간을 확보한 뒤 다시 실행하세요(크기가 다른 파일은 다시 복사됩니다)."
    : isAborted(job, s)
    ? (gone ? "도구가 비정상 종료했습니다 — 원인은 실행 로그의 stderr 발췌에 있습니다(stderr.log 는 보존 기간이 지나 만료됐습니다)."
      : "도구가 비정상 종료했습니다 — 원인은 실행 로그의 stderr 발췌나 stderr.log 의 ABORT 줄에 있습니다.")
    : quiet ? "quiet 로 실행돼 도구가 오류·실패 항목을 남기지 않았습니다 — 원인을 보려면 quiet 를 끄고 다시 실행하세요."
    : hasFailureItems(s, tool)
      ? (gone ? "원인은 아래 실행 결과의 「실패 항목」에 있습니다(전체 목록이 있던 실행 출력 stdout.log 는 보존 기간이 지나 만료됐습니다)."
        : "원인은 아래 실행 결과의 「실패 항목」과 실행 출력(stdout.log)에 있습니다.")
    : gone ? "실행 로그에서 원인을 찾으세요(실행 출력 stdout.log 는 보존 기간이 지나 만료됐습니다)."
    : "실행 로그와 실행 출력(stdout.log)에서 원인을 찾으세요.";
  return `${applied} ${where}`;
}

// jobsLoading: 잡 목록을 아직 모르는데 실패 문구도 없다(캐시에 데이터 없는 실패가 남은 채 다시 들어와 재조회 중 --
// RequestDetail 의 잡 구획이 중립 골격 「작업 정보를 불러오는 중…」을 그리는 바로 그 경우). 이때 배너가 「불러오지
// 못해…」라고 하면 한 화면이 실패와 로딩을 동시에 말한다(리뷰 3차) -- 중립 문구로 바꾼다.
export function deriveOutcome(req: RequestDetail, jobs: DataJob[] | null, models: JobStagesModel[],
                              opts: { jobsLoading?: boolean } = {}): Outcome {
  const out = outcomeBody(req, jobs, models, opts);
  // 컨펌 버튼 소유는 갈래마다 정하지 않고 결과에서 한 번에 가른다 -- 배너가 「컨펌하기」를 보이는지가 기준이라 둘이 어긋날 수 없다.
  const pending = req.batch_id || jobs === null ? 0 : jobs.filter((j) => j.state === "ConfirmPending").length;
  const confirmOwner: Outcome["confirmOwner"] = out.next?.actions.includes("confirm") ? "banner"
    : pending > 0 ? "gate" : "none";
  return { ...out, confirmOwner };
}

function outcomeBody(req: RequestDetail, jobs: DataJob[] | null, models: JobStagesModel[],
                     opts: { jobsLoading?: boolean }): Outcome {
  const base = { focus: null, next: null, confirmOwner: "none" as const, liveTarget: null, failTarget: null, subtitle: null };
  const next = (text: string | null, actions: NextAction[], extra: Partial<NonNullable<Outcome["next"]>> = {}) =>
    ({ text, actions, batchNotice: false, expiry: false, ...extra });
  // 잡 모름(잡 조회 실패·재조회 중): 요청 상태만으로 말하고 단계 이야기는 하지 않는다.
  if (jobs === null) {
    const subtitle = opts.jobsLoading === true ? "작업 정보를 불러오는 중입니다"
      : "작업 정보를 불러오지 못해 단계별 결과를 보일 수 없습니다";
    if (!isRequestTerminal(req.state)) return { ...base, tone: "busy", icon: "clock", title: "요청을 처리하고 있습니다", subtitle };
    if (req.state === "Succeeded") return { ...base, tone: "ok", icon: "check", title: "요청이 완료되었습니다", subtitle };
    if (req.state === "Cancelled" && stoppedByPause(req)) {
      return { ...base, tone: "neutral", icon: "ban", title: PAUSED_DID, subtitle, next: next(PAUSED_NEXT, ["openBatch"]) };
    }
    if (req.state === "Cancelled") return { ...base, tone: "neutral", icon: "ban", title: "요청이 취소되었습니다", subtitle };
    if (req.state === "Conflict") return { ...base, tone: "bad", icon: "x", title: "요청이 다른 요청과 겹쳐 실행되지 않았습니다", subtitle };
    return { ...base, tone: "bad", icon: "x", title: `요청이 ${VERB[req.state] ?? "끝났습니다"}`, subtitle };
  }

  if (jobs.length === 0) {
    if (!isRequestTerminal(req.state)) {
      return { ...base, tone: "busy", icon: "clock", title: "작업을 준비하고 있습니다",
        next: next("플래너가 실행 노드를 고르면 작업이 만들어집니다 — 이 화면은 자동으로 갱신됩니다.", ["cancelRequest"]) };
    }
    if (req.state === "Rejected") {
      return { ...base, tone: "bad", icon: "x", title: "계획 단계에서 거부되었습니다",
        next: next("사유를 해소한 뒤 다시 제출하세요.", ["newJob"]) };
    }
    if (req.state === "Conflict") {
      return { ...base, tone: "bad", icon: "x", title: "같은 대상의 다른 요청과 겹쳐 실행되지 않았습니다",
        next: next("진행 중인 요청이 끝난 뒤 다시 제출하세요.", ["newJob"]) };
    }
    if (req.state === "Cancelled" && stoppedByPause(req)) {
      return { ...base, tone: "neutral", icon: "ban", title: `작업이 만들어지기 전에 ${PAUSED_DID}`,
        next: next(PAUSED_NEXT, ["openBatch"]) };
    }
    if (req.state === "Cancelled") {
      return { ...base, tone: "neutral", icon: "ban", title: "작업이 만들어지기 전에 취소되었습니다" };
    }
    return { ...base, tone: "neutral", icon: "help", title: "작업 없이 종료되었습니다" };
  }

  const fi = focusJob(jobs)!;
  const job = jobs[fi];
  const m = models[fi];
  const cat = categoryOf(job.state);
  const sameCat = jobs.filter((j) => categoryOf(j.state) === cat).length;
  const tail = jobs.length >= 2 ? ` (작업 ${jobs.length}개 중 ${sameCat}개)` : "";
  const op = req.operation;
  const scan = m.flow === "scan";
  const endAt = lastTerminalAt(job) ?? req.completed_at ?? null;
  const target = (stage: StageId, phase: string): NavTarget => ({ jobId: job.job_id, stage, key: `log:${phase}` });
  const running = m.steps.find((s) => s.status === "running" && s.phase !== null && s.logAvailable);
  const liveTarget = running && running.stage !== "gate" ? target(running.stage, running.phase!) : null;
  const failTarget = m.autoOpen ? { jobId: job.job_id, ...m.autoOpen } : null;
  const waitText = scan ? "사전 점검이 끝나면 바로 실행됩니다 — 이 화면은 자동으로 갱신됩니다."
    : "미리보기가 끝나면 컨펌을 요청합니다 — 이 화면은 자동으로 갱신됩니다.";
  const execText = "실행이 끝나면 결과가 여기에 표시됩니다 — 이 화면은 자동으로 갱신됩니다.";
  const withLive = (acts: NextAction[]) => (liveTarget ? ["liveLog" as const, ...acts] : acts);
  // 비배치 컨펌 대기 수 -- 실패 > 컨펌 대기 순이라 실패 잡이 초점이어도 컨펌을 기다리는 잡이 있으면 배너가 그 일을 말한다
  // (리뷰 V2). 버튼 소유(confirmOwner)는 deriveOutcome 이 이 결과를 보고 정한다.
  const pendingConfirm = req.batch_id ? 0 : jobs.filter((j) => j.state === "ConfirmPending").length;
  const o = { ...base, focus: fi, liveTarget, failTarget };

  if (!m.known) {
    return { ...o, tone: "neutral", icon: "help", title: `알 수 없는 상태입니다${tail}` };
  }
  // 앞선 작업을 기다리는 동안은 도는 점검이 없다 -- 「점검 중」이라고 하면 점검이 느린 것으로 읽힌다(단계 행은 이미 이렇게 말한다).
  if (isPathWaiting(m)) {
    return { ...o, tone: "busy", icon: "clock", title: `앞선 작업이 끝나기를 기다리고 있습니다${tail}`,
      next: next("경로가 겹치는 다른 작업이 끝나 클러스터에서 사라지면 자동으로 이어집니다 — 이 화면은 자동으로 갱신됩니다.", []) };
  }
  switch (job.state) {
    case "Pending":
      return { ...o, tone: "busy", icon: "loader", title: `작업이 실행을 기다리고 있습니다${tail}`,
        next: next(waitText, req.batch_id ? [] : ["cancelJob"]) };
    case "Preflight":
      return { ...o, tone: "busy", icon: "loader", title: `사전 점검 중입니다${tail}`, next: next(waitText, withLive([])) };
    case "PreviewRunning":
      return { ...o, tone: "busy", icon: "loader", title: `미리보기(dry-run)를 실행하고 있습니다${tail}`,
        next: next(waitText, withLive([])) };
    case "Executing":
    case "Running": {
      // 실행 vcjob 이 Volcano 큐·gang 대기 중(RUNNING 관측 전) -- 「실행 중」이라고 하면 큐 시간이 실행 시간처럼 읽힌다(리뷰 V8).
      if (m.steps.find((s) => s.id === "execution")?.queued) {
        return { ...o, tone: "busy", icon: "clock", title: `실행 대기열에서 기다리고 있습니다${tail}`,
          next: next("실행 파드들이 함께 배치될 자원을 기다리고 있습니다(스케줄 대기) — 배치되면 실행이 시작되고, "
            + "이 화면은 자동으로 갱신됩니다.", []) };
      }
      const recheck = m.steps.find((s) => s.id === "exec_preflight")?.status === "running";
      return { ...o, tone: "busy", icon: "loader",
        title: `${recheck ? "실행 직전 재점검 중입니다" : "실행 중입니다"}${tail}`, next: next(execText, withLive([])) };
    }
    case "ConfirmPending": {
      if (req.batch_id) {
        return { ...o, tone: "action", icon: "bell", title: `컨펌을 기다리고 있습니다${tail}`,
          next: next(null, ["showPreview"], { batchNotice: true }) };
      }
      if (sameCat >= 2) {
        return { ...o, tone: "action", icon: "bell", title: `컨펌을 기다리는 작업이 ${sameCat}개 있습니다`,
          next: next("각 작업의 「작업 컨펌」 줄에 있는 「컨펌하기」로 진행하세요.", []) };
      }
      // "confirm" = 「컨펌하기」(이 잡의 컨펌 창을 바로 연다). 이때 관문 줄엔 버튼이 없다(confirmOwner "banner").
      // 미리보기가 이미 아는 위험(삭제 예정·타입 교체 실패 예고 등, 괴리 [6])이 있으면 그 수를 먼저 말한다 -- 문장 자체는
      // 미리보기 결과·컨펌 창에 있다(같은 previewWarnings).
      const ps = readSummary(job.preview_summary);
      const warn = previewWarnings(ps, { op, tool: summaryTool(ps, job.tool), deleteOn: job.options?.delete === true }).length;
      const warnLead = warn > 0 ? `미리보기에 컨펌 전에 확인할 점이 ${warn}가지 있습니다 — 「미리보기 결과 보기」에서 확인하세요. ` : "";
      return { ...o, tone: "action", icon: "bell", title: `컨펌을 기다리고 있습니다${tail}`,
        next: next(`${warnLead}미리보기 결과를 검토한 뒤 컨펌하면 실제 실행이 시작됩니다. 실행하지 않으려면 컨펌하지 않고 취소하세요.`,
          ["confirm", "showPreview", "cancelJob"], { expiry: true }) };
    }
    case "Succeeded":
      return { ...o, tone: "ok", icon: "check", title: `작업이 완료되었습니다${tail}`,
        // 단계 나열은 아래 단계 구획이 이미 말한다 -- 부제는 언제 끝났나만.
        subtitle: endAt ? `${kstStamp(endAt)} 완료` : null };
    case "PreviewExpired":
      return { ...o, tone: "action", icon: "hourglass", title: `미리보기가 만료되어 실행되지 않았습니다${tail}`,
        next: next("같은 조건으로 다시 제출하세요 — 데이터는 변경되지 않았습니다.", ["newJob"]) };
  }
  const ended = endAt ? `${kstStamp(endAt)} 종료` : null;
  const f = m.failure;
  if (job.state === "Cancelled") {
    // 배치 일시중단으로 꺼진 잡(2026-12-12)은 같은 사실(어디서 멈췄나·무엇이 바뀌었을 수 있나)을 「멈춤」으로 말하고, 다음 할 일이 다르다.
    const stopped = stoppedByPause(req, job);
    const did = stopped ? PAUSED_DID : "취소되었습니다";
    const where = !f ? (stopped ? PAUSED_DID : "작업이 취소되었습니다")
      : f.queued ? `${STEP_COPY[f.step]} 대기 중에 ${did}`
      : f.notStarted ? (f.step === "preflight" ? `시작 전에 ${did}` : `${STEP_COPY[f.step]} 전에 ${did}`)
      : f.step === "confirm" ? `컨펌 전에 ${did}`
      : `${STEP_COPY[f.step]} 중에 ${did}`;
    const [ends, by, justBefore] = stopped ? ["멈췄습니다", "멈춰", "멈추기 직전에"] : ["취소되었습니다", "취소되어", "취소 직전에"];
    // 스케줄 대기 중 취소: 서버가 마지막으로 본 것은 대기였지만 폴링 사이에 시작됐을 수 있다 -- "시작됐다면" 까지만 말한다.
    // sync 는 복사만이 아니라 삭제·교체도 이미 일어났을 수 있다(SYNC_TOUCHED, 괴리 [C1]).
    const text = f?.queued
      ? (op === "scan" ? `스케줄 대기 중에 ${ends} — scan 은 데이터를 바꾸지 않습니다.`
        : op === "rm" ? `스케줄 대기 중에 ${ends} — ${justBefore} 실행이 시작됐다면 일부 파일이 이미 삭제됐을 수 있습니다.`
        : `스케줄 대기 중에 ${ends} — ${justBefore} 실행이 시작됐다면 ${SYNC_TOUCHED}.`)
      : m.executionStarted
      ? (op === "rm" ? `실행 중에 ${by} 일부 파일이 이미 삭제됐을 수 있습니다.`
        : op === "sync" ? `실행 중에 ${by} ${SYNC_TOUCHED}.`
        : `실행 중에 ${ends} — scan 은 데이터를 바꾸지 않습니다.`)
      : `실행 전에 ${by} 데이터는 변경되지 않았습니다.`;
    return { ...o, tone: "neutral", icon: "ban", title: `${where}${tail}`, subtitle: ended,
      next: stopped ? next(`${text} ${PAUSED_NEXT}`, ["openBatch"]) : next(text, ["newJob"]) };
  }
  // 실패류(Failed·Rejected·TimedOut).
  const verb = VERB[job.state] ?? "실패했습니다";
  const failLog: NextAction[] = failTarget ? ["failLog"] : [];
  // 실패 잡이 초점을 가져가도 다른 잡이 컨펌을 기다리면 그 일을 배너에서 놓치지 않게 덧붙인다(버튼은 각 관문 줄).
  const others = pendingConfirm > 0 && job.state !== "ConfirmPending"
    ? ` 다른 작업 ${pendingConfirm}개가 컨펌을 기다립니다 — 각 작업의 「작업 컨펌」 줄에 있는 「컨펌하기」로 진행하세요.` : "";
  const bad = (title: string, text: string, actions: NextAction[]): Outcome =>
    ({ ...o, tone: "bad", icon: "x", title: `${title}${tail}`, subtitle: ended, next: next(`${text}${others}`, actions) });
  // 관문 문구는 파드 로그가 아니라 사유와 진단 이벤트를 가리킨다 -- 그 단계 파드는 돌지 않았고(_fail_closed 는 박제하지
  // 않는다) 막힌 이유(노드·신원·권한)는 이벤트에 남는다.
  const gateNext = "사유와 아래 「진단 이벤트」를 확인한 뒤 다시 제출하세요. 데이터는 변경되지 않았습니다.";
  // 점검(사전·재점검) 파드 시한 초과의 다음 행동 -- 점검은 몇 초짜리라 넘겼다면 스토리지·노드 쪽이 먼저다(사유 문구와 같은 뜻).
  const CHECK_TIMED_OUT_NEXT = "스토리지 응답·노드 상태를 확인한 뒤 다시 제출하세요. 데이터는 변경되지 않았습니다.";
  if (f?.evidence === "gate_ambiguous") {
    // 노드 제외는 앞 파드의 스케줄 대기 재검사에서도, 다음 제출 직전에서도 나온다 -- 단계를 단정하지 않는다.
    return bad(`작업이 ${verb}`, `실행 노드 점검에서 막혀 중단되었습니다 — ${gateNext}`, ["newJob"]);
  }
  if (!f || isEstimated(f.evidence)) {
    // 추정이면 단계를 단정하지 않는다(전이 기록이 없어 "OO 단계에서 중단" 이 거짓일 수 있다).
    return bad(`작업이 ${verb}`, "아래 단계별 로그에서 원인을 찾으세요.", []);
  }
  if (f.submitFailed) {
    return bad(`${START_OBJ[f.step]} 시작하지 못했습니다`,
      `작업 파드를 만들지 못했습니다 — 「${f.step} 로그」의 거부 원문을 관리자에게 전달하세요. 데이터는 변경되지 않았습니다.`,
      failLog);
  }
  if (f.queued) {
    // 스케줄 대기 중 관문(노드 제외·신원 변경)이 끊었다 -- 파드가 돈 적이 없어 「실행 로그·stderr.log」도, "이미
    // 복사/삭제됐을 수 있다" 도 거짓이다(리뷰 V8).
    return bad(`${STEP_COPY[f.step]} 대기 중에 ${verb}`,
      `${STEP_COPY[f.step]} 파드가 스케줄되기 전에 점검에서 막혀 중단되었습니다 — ${gateNext}`, ["newJob"]);
  }
  if (f.notStarted) {
    if (f.step === "preflight") {
      return bad(`시작 전에 ${verb}`, "사유를 해소한 뒤 다시 제출하세요. 데이터는 변경되지 않았습니다.", ["newJob"]);
    }
    // 앞 단계 파드는 통과했고(또는 컨펌 직후) 다음 파드를 만들기 전에 막혔다 -- 통과한 단계를 탓하지 않고, 없는 로그를
    // 가리키지 않는다(리뷰 V6·V7).
    const why = f.step === "exec_preflight"
      ? "컨펌 뒤 재점검 파드를 만들기 전에 중단되어 이 단계의 로그는 없습니다"
      : "앞 단계는 통과했지만 다음 단계를 제출하기 전 점검에서 막혔습니다";
    return bad(`${START_OBJ[f.step]} 시작하기 전에 ${verb}`, `${why} — ${gateNext}`, ["newJob"]);
  }
  switch (f.step) {
    case "preflight":
      // 점검 파드의 시한 초과(preflight_timed_out, 2026-11-04 결함 #5)는 실패한 검사(마커)가 없다 -- 고칠 검사를 가리키지 않는다.
      if (job.state === "TimedOut") {
        return bad(`사전 점검 단계에서 ${verb}`,
          `점검이 제한 시간 안에 끝나지 않았습니다 — ${CHECK_TIMED_OUT_NEXT}`, [...failLog, "newJob"]);
      }
      return bad(`사전 점검 단계에서 ${verb}`,
        "사전 점검 로그에서 실패한 검사를 확인하고 고친 뒤 다시 제출하세요. 데이터는 변경되지 않았습니다.",
        [...failLog, "newJob"]);
    case "preview": {
      // 도구의 실패 줄은 stdout.log 에 있다(괴리 [19]). summary v2 가 실패 항목을 알면 결과의 「실패 항목」을 먼저 가리킨다.
      const ps = m.resultStage === "pre" ? readSummary(job.result_summary) : readSummary(null);
      // 결과 파일이 만료됐으면(dms-k8s) stdout.log·stderr.log 를 가리키지 않는다(execFailureText 와 같은 규칙).
      const gone = artifactsExpired(job);
      const why = toolNeverStarted(job, m)
        ? "도구가 시작되기 전에 멈췄습니다 — 사유를 확인한 뒤 다시 제출하세요."
        : isAborted(job, ps)
          ? (gone ? "도구가 비정상 종료했습니다 — 원인은 미리보기 로그의 stderr 발췌에 있습니다(stderr.log 는 보존 기간이 지나 만료됐습니다)."
            : "도구가 비정상 종료했습니다 — 원인은 미리보기 로그의 stderr 발췌나 stderr.log 의 ABORT 줄에 있습니다.")
        : hasFailureItems(ps, summaryTool(ps, job.tool))
          ? (gone ? "원인은 미리보기 결과의 「실패 항목」에 있습니다(전체 목록이 있던 미리보기 출력 stdout.log 는 보존 기간이 지나 만료됐습니다)."
            : "원인은 미리보기 결과의 「실패 항목」과 미리보기 출력(stdout.log)에 있습니다.")
          : gone ? "미리보기 로그에서 원인을 찾으세요(미리보기 출력 stdout.log 는 보존 기간이 지나 만료됐습니다)."
          : "미리보기 로그와 미리보기 출력(stdout.log)에서 원인을 찾으세요.";
      return bad(`미리보기 단계에서 ${verb}`, `${why} 미리보기는 dry-run 이라 데이터는 변경되지 않았습니다.`,
        [...failLog, "newJob"]);
    }
    case "confirm":
      return bad(`작업 컨펌 단계에서 ${verb}`,
        "사유를 해소한 뒤 다시 제출하세요. 실행 전이라 데이터는 변경되지 않았습니다.", ["newJob"]);
    case "exec_preflight":
      if (job.state === "TimedOut") {
        return bad(`실행 직전 재점검 단계에서 ${verb}`,
          `재점검이 제한 시간 안에 끝나지 않아 실행하지 않았습니다 — ${CHECK_TIMED_OUT_NEXT}`, [...failLog, "newJob"]);
      }
      return bad(`실행 직전 재점검 단계에서 ${verb}`,
        "미리보기 이후 경로나 권한이 바뀌었을 수 있습니다 — 재점검 로그를 보고 다시 제출하세요. 데이터는 변경되지 않았습니다.",
        [...failLog, "newJob"]);
    case "execution":
      if (op === "scan") return bad(`실행 단계에서 ${verb}`, "실행 로그에서 원인을 찾으세요. scan 은 데이터를 바꾸지 않습니다.", failLog);
      // 도구 시작 전 거부(워커 셸·러너의 경로 봉쇄, 워커 준비 실패 등) -- 데이터는 그대로다(괴리 [10]·[12]·[16]).
      if (toolNeverStarted(job, m)) {
        return bad(`실행 단계에서 ${verb}`,
          "도구가 시작되기 전에 멈춰 데이터는 바뀌지 않았습니다 — 사유를 확인한 뒤 다시 제출하세요.", [...failLog, "newJob"]);
      }
      return bad(`실행 단계에서 ${verb}`, execFailureText(job, m, op), failLog);
  }
}

// --- KPI ------------------------------------------------------------------------------------------------------------
export interface KpiTile {
  key: string; label: string; value: string; sub: string | null;
  // 비종단 수행시간: 컴포넌트가 이 시각부터 1초 틱으로 다시 센다(value 는 nowMs 기준 첫 값).
  elapsedFrom?: string;
  // 정확한 값(마우스를 올리면 -- 2026-10-26: 크기 칸은 사람 표기가 반올림이라 바이트 원값을 함께 둔다. scan 의 「사용량」은
  // 새 dscan 의 summary.total_bytes 정확값이다).
  title?: string;
}

// 실행 결과(result_summary)의 판독. 결과가 ② 실행 구획 몫일 때만 센다 -- 미리보기 실패 때의 result_summary 는
// 미리보기 summary 라(stepper _surface_failed_artifact) 「반영한 항목」으로 세면 거짓이다.
function execSummary(job: DataJob, m: JobStagesModel): ReadSummary | null {
  if (m.resultStage !== "exec" || !isPlainObject(job.result_summary)) return null;
  return readSummary(job.result_summary);
}
function previewOf(job: DataJob): ReadSummary | null {
  return isPlainObject(job.preview_summary) ? readSummary(job.preview_summary) : null;
}
const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);

// 미리보기 수의 이름(도구별 뜻, 2026-10-27 d192 -- 포탈 괴리 [2]·[4]): nsync 의 미리보기 files 는 실행과 같은 뜻의 「계획」
// (변경 예정 합)이라 실행 수와 나란히 비교할 수 있다. dsync 의 미리보기 files 는 소스 전체 walk 수라 「미리보기 N」으로 붙이면
// 「N 개 중 일부만 복사됐다」로 읽힌다 -- 뜻 그대로 「소스 전체」. drm 은 「삭제 대상」. 상세가 없는 옛 잡은 「미리보기」.
function previewWord(s: ReadSummary, jobTool: unknown, op: string): string {
  if (op === "rm") return "삭제 대상";
  if (!s.detailed) return "미리보기";
  const tool = summaryTool(s, jobTool);
  return tool === "nsync" ? "계획" : tool === "dsync" ? "소스 전체" : "미리보기";
}

// 반영한 항목의 종류별 내역(단건 sync 만 -- 여러 잡의 내역을 섞으면 읽을 수 없다). nsync = 반영된 종류(「복사 3 · 삭제 2」),
// dsync = 삭제를 켰을 때 그 수(값은 복사한 항목이라 삭제는 따로 말한다). 모르면 null.
function breakdownOf(s: ReadSummary, jobTool: unknown): string | null {
  if (!s.detailed) return null;
  const tool = summaryTool(s, jobTool);
  if (tool === "nsync") return s.done !== null ? kindsText(s.done) : null;
  if (s.removed !== null) return `복사 기준 · 삭제 ${countText(s.removed)} 별도`;
  return null;
}

export function deriveKpi(req: RequestDetail, jobs: DataJob[] | null, models: JobStagesModel[], nowMs: number): KpiTile[] {
  const tiles: KpiTile[] = [];
  const op = req.operation;
  const list = jobs ?? [];
  if (list.length > 0 && (op === "sync" || op === "rm" || op === "scan")) {
    const fmt = { files: countText, bytes: (n: number) => humanBytes(n) };
    const single = list.length === 1;
    const anyLive = list.some((j) => !isTerminal(j.state));
    const anyStarted = models.some((m) => m.executionStarted);
    const exec = list.map((j, i) => execSummary(j, models[i]));
    // files·bytes 는 summary v2 에서 도구별로 「실제로 한 일」이다(nsync = 반영한 종류 합, dsync = 복사한 항목, drm = 지운 수).
    // 옛 요약(상세 없음 -- d192 이전 잡·롤아웃 중 옛 러너)의 sync files 는 그 뜻이 아니다(nsync = 계획 합, dsync = 실패한 복사
    // 포함) -- 하나라도 섞이면 「반영한」이라 하지 않고 실행 결과 타일(StageResults.executionTiles)과 같은 중립 라벨(리뷰
    // portal-jobs-20·contract-37: 같은 화면의 두 곳이 같은 수를 다른 이름으로 불렀다).
    const legacy = exec.some((s) => s !== null && !s.detailed);
    // scan 의 files 는 러너 parse_scan_counts 가 싣는 summary.total_entries -- 디렉터리·링크까지 합한 **전체 항목 수**다
    // (data_jobs.set_artifact: files 는 「항목」 뜻으로 통일). 「스캔한 파일」로 부르면 파일 8·디렉터리 3 인 트리가 「11개」로
    // 보여 사용량 분석의 「파일 수」(total_files)와 어긋났다(2026-11-11) -- 배치 펼친 행(BatchDetail)과 같은 이름 「스캔한 항목」
    // (rm 「삭제한 항목」·sync 「반영한 항목」과 같은 동사형; scan 의 실행 결과는 원 키 타일이라 이름이 겹칠 타일은 없다).
    const labels = op === "sync" ? (legacy ? { files: "항목 수", bytes: "크기" } : { files: "반영한 항목", bytes: "복사한 크기" })
      : op === "rm" ? { files: "삭제한 항목", bytes: "크기" }
      : { files: "스캔한 항목", bytes: "사용량" };
    const pre = list.map((j) => previewOf(j));
    for (const key of ["files", "bytes"] as const) {
      const vals = exec.map((s) => (s === null ? null : s[key]));
      const known = vals.filter((v): v is number => v !== null);
      const pvals = pre.map((s) => (s === null ? null : key === "bytes" && s.plannedBytes !== null ? s.plannedBytes : s[key]));
      const pAll = pvals.every((v) => v !== null) ? sum(pvals as number[]) : null;
      if (known.length === vals.length) {
        // 미리보기 보조 줄은 모든 잡의 미리보기 뜻이 같을 때만(nsync 계획과 dsync 소스 전체를 더하면 아무 뜻도 아니다).
        const words = pre.map((s, i) => (s === null ? null : previewWord(s, list[i].tool, op)));
        const word = words.every((w) => w !== null && w === words[0]) ? words[0] : null;
        // 크기의 미리보기는 nsync 계획 크기만 뜻이 맞다(dsync·drm 미리보기는 크기를 세지 않는다 -- 옛 잡은 그대로 「미리보기」).
        const pSub = op === "scan" || pAll === null || word === null || (key === "bytes" && word === "소스 전체") ? null
          : `${word} ${fmt[key](pAll)}`;
        const breakdown = single && key === "files" && op === "sync" && exec[0] !== null ? breakdownOf(exec[0], list[0].tool) : null;
        // scan 항목 수는 무엇을 셌는지 보조 줄로 밝힌다(위 labels 주석 -- 「파일 수」와 다른 수다).
        const scanNote = op === "scan" && key === "files" ? "디렉터리·링크 포함" : null;
        tiles.push({ key, label: labels[key], value: fmt[key](sum(known)),
          sub: breakdown !== null ? (pSub !== null ? `${breakdown} (${pSub})` : breakdown) : scanNote ?? pSub,
          ...(key === "bytes" ? { title: exactBytes(sum(known)) } : {}) });
        continue;
      }
      // 실행 전 단건: 미리보기 값을 그 뜻의 라벨로(실행 결과인 척하지 않는다). nsync = 변경 예정(종류별), dsync = 소스 전체.
      const p0 = pre[0];
      if (single && op !== "scan" && !isTerminal(list[0].state) && !models[0].executionStarted && pvals[0] !== null && p0 !== null) {
        const tool = summaryTool(p0, list[0].tool);
        if (op === "rm") {
          // rm 의 0 은 「빈 대상」이 아니라 대상 경로를 찾지 못한 것(drm walk 는 대상 자신을 센다 -- 빈 디렉터리도 1, 2026-10-12).
          const notFound = key === "files" && pvals[0] === 0;
          tiles.push({ key, label: key === "files" ? "삭제 대상" : "대상 크기", value: fmt[key](pvals[0]!),
                       sub: notFound ? "미리보기: 대상 경로를 찾지 못함" : "미리보기 기준 · 실행 전" });
        } else if (tool === "nsync") {
          const kinds = key === "files" && p0.planned !== null ? kindsText(p0.planned) : null;
          tiles.push({ key, label: key === "files" ? "변경 예정" : "복사할 크기", value: fmt[key](pvals[0]!),
                       sub: kinds !== null ? `${kinds} (미리보기)` : "미리보기 기준 · 실행 전" });
        } else if (tool === "dsync") {
          tiles.push({ key, label: key === "files" ? "소스 전체" : "대상 크기", value: fmt[key](pvals[0]!),
                       sub: key === "files" ? "변경 수는 실행 후 확정" : "미리보기 기준 · 실행 전" });
        } else {
          tiles.push({ key, label: key === "files" ? "미리보기 항목" : "대상 크기", value: fmt[key](pvals[0]!),
                       sub: "미리보기 기준 · 실행 전" });
        }
        continue;
      }
      // rm 은 도구가 바이트를 보고하지 않아(bytes: null 이 정상) 모르는 크기 칸을 아예 두지 않는다.
      if (op === "rm" && key === "bytes") continue;
      tiles.push({ key, label: labels[key], value: "—",
        sub: !single && known.length > 0 ? "일부 작업은 아직 집계 전"
          : anyLive ? "실행 후 집계"
          : !anyStarted ? "실행되지 않음" : null });
    }
    // rm 의 「못 지운 항목」(d192 -- drm 이 「Remove failed for F of T」를 찍고 0 이 아닌 코드로 끝난다). 아는 잡이 있을 때만
    // 칸을 둔다(성공한 drm 은 그 키가 없다 -- 0 을 지어내지 않는다).
    if (op === "rm") {
      const failed = exec.map((s) => (s === null ? null : s.removeFailed));
      const fk = failed.filter((v): v is number => v !== null);
      if (fk.length > 0) {
        tiles.push({ key: "remove_failed", label: "못 지운 항목", value: countText(sum(fk)),
          sub: fk.length < failed.length ? "일부 작업은 모름" : sum(fk) > 0 ? "결과의 「실패 항목」 참고" : null });
      }
    }
  }
  // 수행시간: 종단이면 created_at → 마지막 요청 전이(없으면 updated_at), 비종단이면 지금까지 경과.
  const tr = normTransitions(req.transitions);
  const terminal = isRequestTerminal(req.state);
  const single = list.length === 1 ? models[0] : null;
  const execSpan = single ? spanText(single.exec.start, single.exec.end) : null;
  // 컨펌 대기 중엔 기계가 돌지 않는다 -- 「진행 중」이라 하면 사람이 기다린 시간을 실행 시간처럼 읽힌다(d164 실 화면).
  const awaitingHuman = list.some((j) => j.state === "ConfirmPending");
  const durSub = execSpan !== null ? `실행 단계 소요 ${execSpan}` : terminal ? null
    : awaitingHuman ? "컨펌 대기 중 (대기 시간 포함)" : "진행 중";
  if (terminal) {
    const end = tr.length ? tr[tr.length - 1].at : req.updated_at;
    tiles.push({ key: "duration", label: "수행시간", value: spanText(req.created_at, end) ?? "—", sub: durSub });
  } else {
    const ms = Date.parse(req.created_at);
    const d = Number.isNaN(ms) ? null : msText(nowMs - ms);
    // 시계가 서버보다 뒤라 지금은 음수여도 기준 시각은 넘긴다 -- 틱이 시계를 따라잡으면 그때부터 센다.
    tiles.push({ key: "duration", label: "수행시간", value: d === null ? "—" : `${d}째`, sub: durSub,
      elapsedFrom: Number.isNaN(ms) ? undefined : req.created_at });
  }
  // 제출 대기(슬라이스 17 정정): 요청 Pending → 첫 비-Pending 전이(플래너 픽업)의 지연이지 Volcano 큐 대기가 아니다.
  // Cancelled 로 가는 전이는 픽업이 아니다(2026-11-11): 계획 전 취소(cancel_if_pending)는 Pending→Cancelled 를 사용자
  // actor 로 남겨, 예전엔 제출→취소 시간을 「플래너 배정까지」로 보였다. 배정 없이 취소됐으면 값은 「—」, 보조 줄이 그 사실을.
  const pickup = tr.find((t) => t.to_state !== "Pending" && t.to_state !== "Cancelled");
  const cancelledBeforePickup = pickup === undefined && tr.some((t) => t.to_state === "Cancelled");
  tiles.push({ key: "submit_wait", label: "제출 대기", value: spanText(req.created_at, pickup?.at) ?? "—",
    sub: cancelledBeforePickup ? (stoppedByPause(req) ? "배정 전 멈춤" : "배정 전 취소") : "플래너 배정까지" });
  return tiles;
}
