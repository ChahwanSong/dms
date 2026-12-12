import { jobStateHelp, requestStateHelp, stoppedChildHelp } from "./stateHelp";

// 잡 종단 = domain.TERMINAL_DATA_JOB_STATES 6종. TimedOut 이 빠져 있던 동안(2026-10-08 까지) 시간 초과 잡은 상세
// 화면에서 영영 비종단으로 읽혀 잡 폴링이 멈추지 않고 이미 끝난 잡에 「취소」 버튼이 남았다.
export const TERMINAL_STATES = new Set([
  "Succeeded", "Failed", "TimedOut", "Rejected", "Cancelled", "PreviewExpired",
]);
export const isTerminal = (s: string) => TERMINAL_STATES.has(s);

// 요청 전용 종단 셋(대시보드 「완료시간」 판정): 요청에는 잡에 없는 종단 Conflict 가
// 있다(domain.TERMINAL_REQUEST_STATES). 공유 TERMINAL_STATES 에 Conflict 를 넣으면
// isTerminal 을 쓰는 잡 화면의 판정(상세 폴링 중지 등)까지 바뀌므로 buildPillVariant
// 와 같은 이유(M5 관례)로 별도 셋을 둔다. PreviewExpired 는 요청 상태엔 없지만
// 합집합에 남아도 요청 상태 문자열과 겹치지 않아 무해하다.
export const REQUEST_TERMINAL_STATES = new Set([...TERMINAL_STATES, "Conflict"]);

// action = 운영자 행동이 필요한 상태(주의색 앰버 -- busy 의 연파랑·버튼의 accent 와 구별된다). 지금은 배치 「확인 대기」와
// 「일시중단됨」(2026-12-12 -- 재시작·취소 중 하나를 사람이 눌러야 움직인다) 둘.
export type PillVariant = "ok" | "bad" | "busy" | "neutral" | "action";
// 2026-11-11: Conflict(요청 전용 종단 -- 다른 요청과 겹쳐 실행되지 않음)는 같은 성격의 Rejected 처럼 bad 다(잡 상태엔 없는
// 문자열이라 잡 화면 무영향; requestOutcome 도 tone bad). busy 의 옛 "Planning"·"Scheduled" 는 domain 에 없는 죽은 문자열이었고
// 실제로 도는 잡 단계 Preflight·PreviewRunning 이 회색(대기처럼)으로 떨어졌다. Pending·Running 은 테스트가 고정한 neutral
// 그대로다(요청 Running 과 문자열이 겹친다) -- 잡 Running 은 잡 배지 자리가 jobPillVariant 로 따로 칠한다.
export function pillVariant(state: string): PillVariant {
  if (state === "Succeeded") return "ok";
  if (["Failed", "TimedOut", "Rejected", "Cancelled", "PreviewExpired", "Conflict"].includes(state)) return "bad";
  if (["Executing", "ConfirmPending", "Preflight", "PreviewRunning"].includes(state)) return "busy";
  return "neutral";
}

// 잡 상태 배지(JobCard) 전용 매핑(2026-11-11): 잡 Running 은 scan 이 데이터를 훑는 실행 단계(stepper 가 RUNNING 으로 제출)라
// sync·rm 의 Executing 과 같은 busy 다. 공유 pillVariant 에서 neutral 로 두면 scan 잡 배지가 Preflight(파랑) → Running(회색)
// 으로 「대기로 돌아간」 것처럼 읽혔다. 요청 Running 과 문자열이 겹쳐 공유 매핑은 고치지 않는다(buildPillVariant 와 같은 M5 관례).
export function jobPillVariant(state: string): PillVariant {
  if (state === "Running") return "busy";
  return pillVariant(state);
}

// 배치 일시중단이 끈 자식 요청·잡(2026-12-12). DB 상태는 Cancelled 이고 이 사유로만 구별된다(batch_cancel.PAUSE_REASON).
export const PAUSE_STOP_REASON = "stopped_by_batch_pause";
// 꺼진 작업을 「Stopped」로 그릴지. 서버 불리언(stopped_by_pause)이 정본이다 -- 중단 뒤 배치를 취소하면 false 라 「Cancelled」로
// 보인다(사유 글자는 그대로 남아 있어 사유만 보면 어긋난다). 잡이 먼저 끝나고 요청이 아직 종단 기록 전인 몇 초는 잡 사유로 먼저 안다.
export function stoppedByPause(req: { state: string; stopped_by_pause?: boolean },
                               job?: { reason_code?: string | null } | null): boolean {
  return req.stopped_by_pause === true
    || (!REQUEST_TERMINAL_STATES.has(req.state) && job?.reason_code === PAUSE_STOP_REASON);
}
interface PillProps { state: string; variant?: PillVariant; label?: string; help: string | null }
// 요청·잡 배지의 StatusPill 속성 한 벌(작업 목록·요청 상세 배너·잡 카드 공용). 꺼진 작업은 글자만 「Stopped」로 바꾸고 원문 상태는
// 툴팁 머리(「상태 코드 Cancelled」)에 남긴다. 실패도 사람의 취소도 아니라 빨강이 아닌 중립이다.
const stoppedPill = (state: string, kind: "request" | "job"): PillProps =>
  ({ state, variant: "neutral", label: "Stopped", help: stoppedChildHelp(kind) });
export function requestPill(state: string, stopped: boolean): PillProps {
  return stopped && state === "Cancelled" ? stoppedPill(state, "request") : { state, help: requestStateHelp(state) };
}
export function jobPill(state: string, { stopped = false, batchChild = false }:
                          { stopped?: boolean; batchChild?: boolean } = {}): PillProps {
  return stopped && state === "Cancelled" ? stoppedPill(state, "job")
    : { state, variant: jobPillVariant(state), help: jobStateHelp(state, { batchChild }) };
}

// M5: 빌드 상태(Pending/Running/Succeeded/Failed)만을 위한 별도 매핑이다. 빌드의
// "Pending"/"Running"은 잡/요청의 동명 상태와 문자열이 같지만(도메인의 StrEnum 값이
// 겹친다), 공유 pillVariant를 고치면 잡/요청 화면의 Pending/Running 배지(테스트로
// neutral이 고정돼 있다)까지 바뀐다 -- 그래서 빌드 전용 함수를 따로 둔다.
export function buildPillVariant(state: string): PillVariant {
  if (state === "Succeeded") return "ok";
  if (state === "Failed") return "bad";
  if (state === "Pending" || state === "Running") return "busy";
  return "neutral";
}

// 배치 상태(Running/Previewing/PreviewReady/Pausing/Paused/Completed/Cancelled)만을 위한 별도
// 매핑이다. Running·Cancelled 는 잡/요청 상태와 문자열이 겹친다 — 공유 pillVariant
// 를 고치면 잡/요청 배지까지 바뀌므로 별도 함수(buildPillVariant 와 같은 M5 관례).
// Cancelled 를 bad(적색)가 아니라 neutral 로 두는 이유: 배치 취소는 운영자의
// 의도된 중지지 실패가 아니다 — 적색은 "실패"라는 거짓말이 되고, 실제 실패 수는
// 헤더의 성공/실패 카운터가 따로 말한다. 항목 상태(Queued/Materialized/Succeeded/
// Failed/Cancelled — 요청/잡 판정 축)는 이 함수의 도메인이 아니다: 그쪽은 공유
// pillVariant 를 그대로 쓴다(항목 Cancelled 는 실행이 끊긴 것이라 bad 가 정직 --
// 일시중단으로 멈춘 항목 Stopped 는 재시작하면 다시 도는 대기라 neutral 이다).
// PreviewReady 는 action(2026-10-07): 운영자가 「배치 확인」을 눌러야만 실행되는 유일한 상태인데, Running 과 같은
// busy 연파랑에 영문 그대로라 "이미 도는 중"으로 읽혔다(적대적 조사). 라벨도 batchStatusLabel 이 한글로 바꾼다.
export function batchPillVariant(status: string): PillVariant {
  if (status === "Completed") return "ok";
  if (status === "PreviewReady") return "action";
  // Paused(2026-12-12): 사람이 재시작·취소를 눌러야 움직인다 -- 회색이면 끝난 배치(Cancelled)처럼 읽혀 멈춘 채 잊힌다.
  if (status === "Paused") return "action";
  // Pausing(2026-12-12): 일시중단을 받아 진행 중이던 작업을 종료하는 중(비종단).
  // Cancelling(2026-10-16): 취소를 받아 남은 작업을 종료하는 중 -- 아직 끝나지 않았다(비종단).
  // Deleting(2026-11-19): 백그라운드 배치 단위 삭제 중(묘비) -- 끝나면 배치가 사라진다(비종단, 되돌리기 없음).
  if (["Running", "Previewing", "Pausing", "Cancelling", "Deleting"].includes(status)) return "busy";
  return "neutral";
}

// 배치 상태 표시 문자열. 행동이 필요한 PreviewReady 는 「확인 대기」·Paused 는 「일시중단됨」, 처리 중인 잠깐의 상태(Cancelling·
// Pausing -- 영문 그대로면 Cancelled·Paused 와 헷갈린다)는 「취소 중」·「일시중단 중」으로 바꾸고, 나머지는 서버 상태
// 그대로다(다른 화면의 영문 상태 표기와 같은 축 -- 원문은 StatusPill 의 title 로 남는다).
export function batchStatusLabel(status: string): string {
  if (status === "PreviewReady") return "확인 대기";
  if (status === "Cancelling") return "취소 중";
  if (status === "Pausing") return "일시중단 중";
  if (status === "Paused") return "일시중단됨";
  if (status === "Deleting") return "삭제 중";
  return status;
}

// 슬라이스 26: 스토리지 상태(Ready/Degraded/Unknown — reconciler.py:20-27)만을 위한
// 별도 매핑이다. 공유 pillVariant를 고치면 잡/요청 배지까지 바뀌므로 건드리지 않는다
// (buildPillVariant 와 같은 M5 관례). Degraded 를 bad(적색)가 아니라 busy(황색 주의)로
// 두는 이유: planner 는 Degraded 스토리지에도 잡을 보낸다(planner.py:149) --
// "죽음"이 아니라 "주의"가 정직하다. Unknown(증거 없음)은 그 외와 함께 neutral.
export function storagePillVariant(status: string): PillVariant {
  if (status === "Ready") return "ok";
  if (status === "Degraded") return "busy";
  return "neutral";
}
