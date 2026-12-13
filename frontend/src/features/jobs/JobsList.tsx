import { useEffect, useMemo, useRef, useState } from "react";
import type { ChangeEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Search } from "lucide-react";
import { batchJobsPath, useBatchDeletionsDone, useDeleteRequests, useInfiniteRequests, usePurgeStatus } from "./useJobs";
import type { RequestFilters } from "./useJobs";
import { DeleteRequestsDialog, isSucceededScan } from "./DeleteRequestsDialog";
import { useMe } from "../auth/useAuth";
import { Table } from "../../components/ui/Table";
import { Card } from "../../components/ui/Card";
import { StatusPill } from "../../components/ui/StatusPill";
import { Button } from "../../components/ui/Button";
import { ApiError, reasonText } from "../../lib/api";
import { kstStampBare } from "../../lib/datetime";
import { REQUEST_TERMINAL_STATES, requestPill, stoppedByPause } from "../../lib/jobState";
import { pathSummary } from "../../lib/storagePaths";
import type { DeleteRequestsResult, PurgeStatus, RequestRow } from "../../lib/types";
import { BATCH_BLOCK_LABEL, BATCH_ID_RE, MAX_DELETE_BATCHES, groupBatches, pickable as isPickable, splitBatchName } from "./batchGroups";
import { blockText, fallbackLimitsLine, limitsLine, parseLimits } from "../../lib/deleteLimits";
import type { BlockDetail, DeleteLimits } from "../../lib/deleteLimits";
import { n0 } from "../../lib/format";
import type { BatchGroup, BatchSummary } from "./batchGroups";

// h-10: select(40px)·글 칸(py-2 만이면 38px)·검색 칸을 한 높이로(2026-10-25 리뷰 -- 한 줄의 칸 높이가 2px 어긋났다).
const field = "h-10 rounded-lg border border-line px-3 py-2 text-sm";

// 필터 select 값(빈 문자열 = 전체). 연산·상태는 도메인 열거의 미러 -- 서버는
// 미지 값에 0건을 주므로 여기 목록이 곧 사용자에게 유효한 값 집합이다. 상태는 **요청** 상태(domain.RequestState
// 8종)다 -- 잡 상태인 Previewing·ConfirmPending 이 섞여 있어 고르면 늘 0건이던 결함을 2026-10-08 에 뺐다.
// 배치 일시중단으로 꺼진 작업(배지 「Stopped」, 2026-12-12)은 DB 상태가 Cancelled 라 따로 고르는 선택지가 없다 -- 「Cancelled」로
// 거르면 함께 나온다(「Stopped」를 넣으면 서버 정확 일치라 늘 0건이다).
const OPERATIONS = ["sync", "scan", "rm"];
const STATES = ["Pending", "Planned", "Running", "Succeeded", "Failed", "Rejected", "Cancelled", "Conflict"];

// 검색(2026-10-25 사용자 요청 「일부 단어라도 포함하거나 매치되면 그것도 보여주도록」): 서버 q 가 낱말마다 부분 일치
// (대소문자 무시)로 요청자·대상 경로·배치 이름·요청/배치 id 앞부분을 보고, 낱말 중 **하나라도** 맞으면 보인다. 서버
// 검색인 이유: 목록은 커서 무한 스크롤이라 불러온 쪽만 거르면 아래 쪽의 맞는 행이 숨고 「마지막입니다」가 거짓이 된다.
// 배치 이름은 비관리자 placeholder 에 적지 않는다 -- 그들의 목록엔 배치 칸이 없어 이름으로 맞은 이유가 보이지 않는다.
// 관리자 안내의 「ID」 = 요청·배치 id 둘 다. 「요청 ID」로 두던 문구(214px)는 검색 칸 안쪽이 좁은 폭(768 -- 사이드바 고정 --
// 208px, 가장 좁은 ~754 는 칸의 고유 폭 바닥 200px)에서 끝 글자가 잘렸다(2026-10-25 리뷰, 340~1600px 실측). 지금 문구는
// 185px -- 늘리면 e2e E14 의 잘림 검사가 문다.
const SEARCH_PLACEHOLDER_ADMIN = "요청자·배치 이름·경로·ID 검색";
const SEARCH_PLACEHOLDER_USER = "경로·요청 ID 검색";
// 설명(title -- 접근 가능한 설명으로도 읽힌다). id 는 **앞부분**만 맞는다(서버: 4~32자 16진 낱말만 request_id·batch_id 를
// '낱말%' 로 본다) -- 「부분 일치」만 적어 두면 상세에서 본 id 의 끝을 붙여 넣고 0건에 당황한다(2026-10-25 리뷰). /로 시작하는
// 낱말은 서버가 그 스토리지의 managed_root 기준 「스토리지:상대경로」로도 펼친다(routes_requests._search_terms -- 화면이
// 보이는 전체 경로(lib/storagePaths)와 같은 뿌리라 셸·화면에서 복사한 경로가 그대로 맞는다). 비관리자에겐 배치 id 를 말하지
// 않는다(위 placeholder 와 같은 이유 -- 그들 화면엔 배치 id 가 없다).
const searchHelp = (ids: string) =>
  `여러 단어는 하나라도 맞으면 표시 · 부분 일치 · 대소문자 무시 · ${ids} 는 앞부분 일치 · 경로는 /로 시작하는 전체 경로도 가능`;
const SEARCH_HELP_ADMIN = searchHelp("요청/배치 ID");
const SEARCH_HELP_USER = searchHelp("요청 ID");
// 타이핑마다 쿼리 키가 바뀌면 글자마다 요청(드문 낱말이면 표 전수 훑기)과 선택 비우기가 일어난다 -- 멈춘 뒤에 확정한다
// (UsageAnalysis 경로 검색과 같은 300ms). 한글 IME 조합 중이면 더 오래(1초) 멈춰야 확정한다 -- 아래 composing 주석.
const TEXT_FILTER_DEBOUNCE_MS = 300;
const COMPOSING_DEBOUNCE_MS = 1000;

// 작업(요청) 선택 삭제(2026-10-08, 관리자 전용 -- 일반 사용자에게는 체크 열·툴바를 그리지 않는다).
// 한 번에 지울 수 있는 수 = 서버 MAX_DELETE(목록 API 상한 le=200 과 같다).
//
// 배치 단위 삭제(2026-10-10): 배치 자식은 여전히 **개별로는** 지우지 않는다(서버 batch_child_not_deletable -- 살아 있는
// 배치의 자식 하나를 지우면 오케스트레이터 집계가 영구 정체한다). 대신 배치 자식 행의 체크박스가 「배치 전체」 토글이다
// -- 같은 배치의 불러온 행이 함께 체크되고, 툴바·확인 창은 **서버가 센** 그 배치의 자식 수(재실행 이력 포함)를 보인다
// (batchGroups.ts). 배치 화면의 「배치 삭제」는 배치 기록만 지우고 작업은 남긴다 -- 그렇게 남은 묶음(배치 행 없음)도
// 여기서 「기록 없음 xxxxxxxxxxxx」로 보이고 같은 방식으로 지운다. 헤더 「전체 선택」은 단일 작업만 고른다(체크 하나에
// 화면 밖 수천 건이 걸리는 묶음을 일괄로 켜지 않는다 -- 그 사실을 헤더 체크박스 이름이 말한다).
//
// 한 배치의 작업만 보기(2026-10-11): 주소의 ?batch=<id> 가 서버 batch_id 필터가 된다(useJobs batchJobsPath) -- 배치
// 상세의 「전체 작업에서 이 배치의 작업 보기」와 「기록 없음」 칸이 여기로 온다. 오래된 배치의 작업은 무한 스크롤 수십 쪽
// 아래라 이 길이 없으면 배치 단위 삭제를 시작할 행을 찾을 수 없었다(검증 지적).
const MAX_DELETE = 200;
// 미선택 안내(상태 줄)는 짧게, 선택 규칙은 **늘 있는** 별도 줄(RULE_HINT)로 -- 키보드(disabled 는 Tab 이 건너뛴다)·
// 터치(375px) 사용자는 비활성 체크박스의 title(마우스 hover)을 볼 수 없다(2026-10-09 검증 지적). 규칙을 상태 줄에 붙여
// 두면 좁은 폭에서 미선택 안내만 두 줄로 접혀 첫 체크 순간 툴바 높이가 바뀌고 표가 포인터 밑에서 튄다(2026-10-09 검증
// 지적) -- 바뀌지 않는 줄은 높이도 바뀌지 않는다. 고를 수 없는 **배치**는 사유가 상태 열에 보이지 않으므로(행은
// Succeeded 인데 묶음은 진행 중·삭제 상한 초과일 수 있다) 배치 칸 둘째 줄에 사유를 보이고(BATCH_BLOCK_LABEL, 체크박스의
// aria-describedby) 이 줄이 그 자리를 가리킨다 -- 예전 문구(「배치가 끝난 뒤 배치 단위로 선택」)는 끝난 것처럼 보이는
// 상한 초과 배치·다른 쪽에 Pending 자식이 남은 Cancelled 배치에서 사실과 반대였다(2026-10-11 검증 지적). 짧게 둔다:
// 늘 있는 줄이라 그 줄 수가 곧 표가 밀리는 높이다 -- 긴 문장(「…배치 항목은 배치 단위로 선택·삭제되고, 고를 수 없는
// 배치는 배치 칸에 이유가 보입니다」)은 375px 에서 세 줄로 접혀 툴바를 HEAD 보다 32px 키웠다(2026-10-11 검증 지적).
// lg 미만 모든 폭에서 두 줄 이하이고 768 에선 한 줄(HEAD 와 같은 툴바 높이 -- e2e E7 이 375·768 에서 잰다. 한 줄 폭
// ~446px, 768 의 줄 폭 462px).
const IDLE_HINT = "끝난 작업을 선택해 삭제할 수 있습니다";
const RULE_HINT = "진행 중인 작업은 선택할 수 없습니다 · 배치는 배치 단위로 선택(못 고르면 배치 칸에 이유)";
// 선택 불가 사유(title). 배치 자식은 배치 묶음의 판정(batchBlock)이 사유를 고른다. 「배치 화면에서 관리」로 보내지
// 않는다 -- 배치 화면의 「배치 삭제」는 배치 기록만 지우고 작업은 남긴다(작업까지 지우는 길은 여기 배치 단위뿐).
const ACTIVE_HINT = "진행 중인 작업은 삭제할 수 없습니다 — 끝난 뒤에 삭제하세요(필요하면 상세에서 먼저 취소)";
// 요약을 모르는 배치 자식(구형 응답·id 형식 이상) -- 묶음으로도 고를 수 없다(fail-closed). 「배치 단위로 선택해
// 삭제하세요」(batch_child_not_deletable)로 안내하면 그 행은 배치 단위로도 고를 수 없는데 그렇게 하라는 말이 된다
// (2026-10-10 검증 지적) -- 고를 수 없는 이유를 그대로 말한다.
const BATCH_UNKNOWN_HINT = "배치 정보를 확인할 수 없어 선택할 수 없습니다";
const BATCH_ACTIVE_HINT = "진행 중인 배치입니다 — 배치가 끝난 뒤에(필요하면 배치 상세에서 먼저 취소) 배치 단위로 삭제하세요";
// 확인 대기(PreviewReady)는 스스로 끝나지 않는다 -- 「끝난 뒤에」를 기다리라고 하지 않고 할 일(확인·취소)을 말한다.
const BATCH_AWAITING_HINT = "확인 대기 중인 배치입니다 — 배치 상세에서 확인하거나 취소한 뒤 끝나면 배치 단위로 삭제하세요";
// 일시중단(Pausing·Paused, 2026-12-12)도 스스로 끝나지 않는다.
const BATCH_PAUSED_HINT = "일시중단한 배치입니다 — 배치 상세에서 재시작하거나 취소한 뒤 끝나면 배치 단위로 삭제하세요";
const BATCH_LIVE_HINT = "끝나지 않은 작업이 남은 배치입니다 — 모두 끝난 뒤 배치 단위로 삭제하세요";
// 체크박스 표적(BatchesList 와 같은 20px). **td 안 래퍼 금지**(e2e L2)라 크기는 input 자신에게 준다.
const BOX = "h-5 w-5 cursor-pointer align-middle";

/** 배치 묶음의 선택 불가 사유(배치 칸 둘째 줄의 짧은 사유 BATCH_BLOCK_LABEL 의 긴 말 -- title(마우스)과 그 줄의 화면
 *  낭독기 전용 글자(체크박스 설명)). ok 면 undefined. */
function batchBlockHint(g: BatchGroup): string | undefined {
  switch (g.block) {
    case "ok": return undefined;
    case "active": return BATCH_ACTIVE_HINT;
    case "awaiting": return BATCH_AWAITING_HINT;
    case "paused": return BATCH_PAUSED_HINT;
    case "live": return BATCH_LIVE_HINT;
    // 상한 초과(2026-11-19): 고를 수는 있다(조용히 잠그지 않는다) -- 이유와 숫자를 서버 값으로(「삭제 불가 — 작업 N개가 …」).
    case "too_large": return g.over ? blockText(g.over.reason, g.over) : reasonText("batch_delete_too_large");
    case "deleting": return deletingHint(g.deleting ?? null);
    default: return BATCH_UNKNOWN_HINT;
  }
}
/** 백그라운드 배치 단위 삭제의 진행 문구(배치 칸 title·sr-only). */
function deletingHint(d: { expected: number; deleted: number; last_error: string | null } | null): string {
  if (d === null) return "백그라운드에서 배치 단위 삭제 중입니다";
  return `백그라운드에서 배치 단위 삭제 중 — 작업 ${n0(d.deleted)}/${n0(d.expected)}개 지움`
    + (d.last_error !== null ? ` · 지연: ${reasonText(d.last_error)}` : "");
}
/** 배치 칸의 「삭제 중 37%」/「삭제 지연」(expected 0 이면 「삭제 중」). */
function deletingLabel(d: { expected: number; deleted: number; last_error: string | null } | null | undefined): string {
  if (d == null) return BATCH_BLOCK_LABEL.deleting;
  if (d.last_error !== null) return "삭제 지연";
  if (!(d.expected > 0)) return BATCH_BLOCK_LABEL.deleting;
  return `삭제 중 ${Math.min(100, Math.floor((d.deleted / d.expected) * 100))}%`;
}
// 헤더 「전체 선택」은 단일 작업만 고른다(배치 묶음은 행의 체크박스로) -- 이름이 「삭제 가능한 것 전체」면 고를 수 있는
// 배치까지 켜지는 것처럼 읽히는데 헤더가 checked 로 보여도 배치는 남는다(2026-10-10 검증 지적). 이름(보조기기)과
// title(마우스)이 그 범위를 말한다. 「단일 작업」은 메뉴·제출 화면과 같은 말이다(「단건」은 화면 어디에도 없었다 --
// 2026-10-11 검증 지적).
const ALL_LABEL = "불러온 단일 작업 중 삭제 가능한 것 전체 선택(배치 제외)";
const ALL_TITLE = "불러온 단일 작업 중 삭제 가능한 것을 모두 선택합니다 — 배치는 행의 체크박스로 배치 단위로 고릅니다";
// 상한을 넘는 선택(2026-11-19 사용자 요청 「값을 넘어서는 요청에 대해서 삭제 불가 메시지」): 예전엔 상태 줄 끝에 짧은 꼬리(「배치는
// 10개까지」·「작업 합계 10000개까지」)를 붙이고 「선택 삭제」를 잠갔다. 이제 툴바의 **늘 있는 상한 줄**(예약 높이)의 내용이 role=alert
// 「삭제 불가 — …」로 바뀌고(숫자는 서버 limits), 상태 줄엔 「· 삭제 불가」만 붙고, 트리거는 잠그지 않는다(확인 창이 자세한 목록을
// 보이고 제출을 막는다). 새 줄을 끼워 넣지 않는다 -- 체크 순간 표가 포인터 밑에서 밀리지 않게(2026-10-09·10-10 검증 지적).
/** 작업 수 표기 -- 목록이 센 최대를 넘어 정확한 수를 모르면 「5,000개 이상」. */
function countText(g: Pick<BatchSummary, "request_count" | "request_count_at_least">): string {
  return g.request_count !== null ? `${n0(g.request_count)}개` : `${n0(g.request_count_at_least ?? 0)}개 이상`;
}
/** 고를 수 있는 배치 묶음의 안내(title) -- 체크 하나가 무엇을 지우는지(화면 밖 자식까지)를 미리 말한다. */
function batchPickHint(g: BatchSummary): string {
  return g.exists
    ? `배치 단위로 선택됩니다 — 이 배치의 작업 ${countText(g)}(재실행 이력 포함)와 배치 기록이 함께 삭제됩니다`
    : `배치 단위로 선택됩니다 — 배치 기록이 없는 묶음의 작업 ${countText(g)}(재실행 이력 포함)가 함께 삭제됩니다`;
}

/** 선택의 상한 문제(툴바 상한 줄·확인 창의 미리 판정). 서버 within_call_budget 과 같은 규칙 -- 첫 배치는 늘 담는다(합계 예산은 배치가
 *  둘 이상일 때만). limits 를 모르면(옛 서버) 기본 200·10 만 보고 합계는 판정하지 않는다(서버가 본다). */
export interface LimitProblem { reason: string; detail: BlockDetail; label?: string }
export function selectionProblems(n: number, batches: BatchSummary[], limits: DeleteLimits | null): LimitProblem[] {
  const out: LimitProblem[] = [];
  const reqLimit = limits?.requests_per_call ?? MAX_DELETE, batchLimit = limits?.batches_per_call ?? MAX_DELETE_BATCHES;
  if (n > reqLimit) out.push({ reason: "delete_selection_too_large", detail: { limit: reqLimit, count: n } });
  if (batches.length > batchLimit) {
    out.push({ reason: "delete_batch_selection_too_large", detail: { limit: batchLimit, count: batches.length } });
  }
  for (const b of batches) {
    if (b.over) out.push({ reason: b.over.reason, detail: b.over, label: b.label });
  }
  if (limits !== null && batches.length > 1) {
    const sum = batches.reduce((a, b) => a + (b.request_count ?? b.request_count_at_least ?? 0), 0);
    if (sum > limits.call_request_count) {
      out.push({ reason: "batch_delete_call_budget", detail: { limit: limits.call_request_count, count: sum } });
    }
  }
  return out;
}

/** 제외 목록 → [사유, request_id 목록] (사유가 처음 나온 순서). 결과 요약 아래 사유별 한 줄용. */
export function skippedGroups(skipped: { request_id: string; reason: string }[]): [string, string[]][] {
  const groups = new Map<string, string[]>();
  for (const s of skipped) {
    const ids = groups.get(s.reason);
    if (ids) ids.push(s.request_id); else groups.set(s.reason, [s.request_id]);
  }
  return [...groups];
}

/** 유령 정리로 선택에서 빠진 배치 수 -- gone = 목록(불러온 범위)에서 사라짐, blocked = 아직 보이지만 고를 수 없게 됨. */
interface DroppedBatches { gone: number; blocked: number }
const NO_DROPPED_BATCHES: DroppedBatches = { gone: 0, blocked: 0 };

/** 빠짐 알림 한 줄(단건 · 배치 사라짐 · 배치 고를 수 없게 됨, 있는 것만 「 · 」로). */
export function droppedText(rows: number, batches: DroppedBatches): string {
  return [
    rows > 0 ? `${rows}개는 목록에서 사라져 선택에서 뺐습니다` : "",
    // 배치 알림은 짧게(2026-10-11 검증 지적): 선택 문구 뒤에 붙으면 넓은 화면(1024~1440)에서도 툴바가 두 줄로 커져 표가
    // 포인터 밑에서 밀렸다. 자세한 이유는 배치 칸의 사유 줄·title 이 말한다.
    batches.gone > 0 ? `배치 ${batches.gone}개 빠짐(목록에서 사라짐)` : "",
    batches.blocked > 0 ? `배치 ${batches.blocked}개 빠짐(삭제 불가)` : "",
  ].filter(Boolean).join(" · ");
}

/** 표시용 삭제 가능 판정(서버가 재판정한다 -- 화면은 3초 낡은 스냅숏). 요청 종단 ∧ 배치 자식 아님. batch_id 는
 *  `== null`(null·부재)만 단건이다 -- 빈 문자열 같은 이상값은 배치 자식으로 보고 선택 불가(fail-closed). 배치 자식은
 *  이 판정이 아니라 배치 묶음(batchBlock)으로 고른다. */
export function deletable(r: Pick<RequestRow, "state" | "batch_id">): boolean {
  return REQUEST_TERMINAL_STATES.has(r.state) && r.batch_id == null;
}

export function JobsList() {
  const me = useMe();
  const isAdmin = me.data?.role === "admin";
  const [operation, setOperation] = useState("");
  const [state, setState] = useState("");
  // 글자 필터 둘(검색·관리자 요청자)은 입력값과 확정값(디바운스 + trim)을 따로 둔다 -- 쿼리 키·선택 비우기는 확정값만 본다.
  // 검색도 연산·상태처럼 화면 상태다(주소에 싣지 않는다 -- ?batch= 링크·주소 계약은 그대로).
  const [requesterInput, setRequesterInput] = useState("");
  const [requester, setRequester] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  // 한글 IME 조합 중엔 더 오래 멈춰야 확정한다(2026-10-25 리뷰): onChange 는 조합 도중에도 불려, 두벌식으로 「배치」를
  // 치다 「뱇」(ㅊ 이 아직 받침)에서 300ms 만 멈춰도 그 글자로 서버를 묻고(드문 낱말 = 표 전수 훑기) 선택을 비우고 「‘뱇’에
  // 맞는 작업이 없습니다」가 깜빡였다. 그렇다고 조합 중엔 아예 확정하지 않으면 마지막 글자는 Enter·스페이스·포커스 이동 전까지
  // 조합 중이라 「배치」를 치고 멈춰도 검색되지 않는다(배치 이름 검색이 고장 난 것처럼 보였다 -- 검증 지적). 그래서 조합 중엔
  // 1초, 아니면 300ms -- 빠른 타이핑 중의 중간 글자는 거르고, 멈추면 조합이 남아 있어도 확정한다. compositionend 는 표식을
  // 내리지만 Chrome 이 그것을 빠뜨리는 경로가 있어(조합 중 블러·IME 전환 등) 표식이 걸린 채 남으면 1초 확정만 남는다 --
  // 조합이 아닌 입력(InputEvent.isComposing === false -- 명시적 false 만; 값이 없으면 모름)과 blur 에서도 내린다. 칸 둘이 한
  // 표식을 나눈다 -- 조합은 포커스를 쥔 칸 하나에서만 일어난다. 표식이 바뀌면 effect 가 다시 돌아 대기 타이머도 새로 건다.
  const [composing, setComposing] = useState(false);
  const imeProps = {
    onCompositionStart: () => setComposing(true),
    onCompositionEnd: () => setComposing(false),
    onBlur: () => setComposing(false),
  };
  const endIfNotComposing = (e: ChangeEvent<HTMLInputElement>) => {
    if ((e.nativeEvent as InputEvent).isComposing === false) setComposing(false);
  };
  useEffect(() => {
    const t = setTimeout(() => {
      setSearch(searchInput.trim());
      setRequester(requesterInput.trim());
    }, composing ? COMPOSING_DEBOUNCE_MS : TEXT_FILTER_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [searchInput, requesterInput, composing]);
  const searchRef = useRef<HTMLInputElement>(null);
  // 「검색 지우기」(빈 결과 안내) -- 디바운스를 기다리지 않고 확정값까지 바로 비운다. 버튼은 안내와 함께 사라지므로
  // 포커스를 검색 칸으로 옮긴다(<body> 로 떨어지지 않게 -- 다음 입력 자리다).
  const clearSearch = () => {
    setSearchInput("");
    setSearch("");
    searchRef.current?.focus({ preventScroll: true });
  };
  // 한 배치의 작업만(?batch=<id>) -- 주소가 상태다(배치 상세·「기록 없음」 칸의 링크가 그대로 들어온다).
  const [params, setParams] = useSearchParams();
  const batch = params.get("batch") ?? "";
  // 필터 객체는 쿼리 키라 -- 매 렌더 새 객체면 키가 흔들려 재조회가 폭주한다.
  // 값이 실제로 바뀔 때만 새 객체를 만든다(useMemo).
  const filters: RequestFilters = useMemo(
    () => ({ operation: operation || undefined, state: state || undefined,
             requester: requester !== "" ? requester : undefined, search: search !== "" ? search : undefined,
             batch: batch || undefined }),
    [operation, state, requester, search, batch]);
  const q = useInfiniteRequests(filters);
  // q.data 를 그대로 dep 에 쓴다(react-query 구조적 공유 -- 내용이 같은 리페치는 같은 참조). 매 렌더 새 배열이면
  // 아래 유령 선택 정리 effect 가 무한 루프가 된다(BatchesList 관례).
  const rows = useMemo(() => q.data?.pages.flat() ?? [], [q.data]);
  // 검색 결과 알림(화면 낭독기 -- WCAG 4.1.3 상태 메시지, 2026-10-25 리뷰). 보이는 빈 결과 안내는 결과가 비어야 **새로
  // 생기는** 노드라 라이브 리전이 될 수 없고(내용이 바뀌기 전부터 DOM 에 있어야 읽힌다 -- 툴바 상태 줄 주석), 툴바 상태 줄은
  // 관리자 전용인 데다 검색 뒤에도 안내 문구 그대로라 비관리자에겐 들을 것이 아예 없었다. 그래서 누구에게나 **늘 있는** 숨은
  // 줄(필터 줄 안)이 확정된 검색어의 첫 결과가 정해지면 말한다. N 은 불러온 행 수다(다음 쪽이 있으면 「이상」 -- 전체 수를
  // 서버에 세게 하지 않는다: 드문 낱말의 COUNT 는 표 전수 훑기다). 폴링이 같은 결과를 다시 가져오면(구조적 공유 -- 같은
  // rows) 글자가 같아 다시 읽지 않는다. 결과가 아직 없으면(isPending -- isLoading 은 멈춘(오프라인) 쿼리에서 거짓이라 빈
  // rows 를 「없습니다」로 말한다) 비운다. 검색이 없으면 비운다(연산·상태만 바꾼 목록까지 매번 세어 읽지 않는다).
  const searchAnnounce = search === "" || q.isPending || q.isError ? ""
    : rows.length === 0 ? `‘${search}’에 맞는 작업이 없습니다`
    : `‘${search}’ 검색 결과 ${rows.length}건${q.hasNextPage ? " 이상" : ""}`;

  // --- 선택 삭제(관리자) ---
  const del = useDeleteRequests();
  const purge = usePurgeStatus(isAdmin);
  // 백그라운드 배치 삭제가 끝나면(정리 현황에서 빠지면) 목록·배치·스케줄·사용량 쿼리를 무효화한다(2026-11-19).
  useBatchDeletionsDone(purge.data);
  const [selected, setSelected] = useState<string[]>([]);
  // 유령 정리로 선택에서 빠진 수(사용자가 선택을 다시 만지면 0) -- 말없이 줄지 않게 상태 줄이 알린다(아래).
  const [dropped, setDropped] = useState(0);
  // 전체 선택 범위 = **불러온 모든 쪽**(무한 스크롤에는 쪽이 없다)의 삭제 가능 행.
  const deletableIds = useMemo(() => rows.filter(deletable).map((r) => r.request_id), [rows]);
  // 유령 선택 정리: 3초 폴링 리페치로 사라졌거나(다른 관리자가 지움, 새 제출에 밀려 불러온 범위 밖으로 나감) 삭제
  // 불가가 된 행을 선택에서 뺀다 -- 안 그러면 화면에 없는 id 를 보내 「제외」로 보고하거나 **보이지 않는 것을 지운다**
  // (필터 변경 시 선택을 비우는 것과 같은 원칙). 다만 관리자가 명시적으로 고른 것을 **말없이** 줄이지 않는다 -- 뺀 수를
  // 상태 줄에 알린다(2026-10-09 검증 지적: 전체 선택 50개가 새 제출 5건에 45개로 조용히 줄었다). 삭제 진행 중의 정리는
  // 알리지 않는다(onSettled 의 목록 재조회로 방금 지운 행이 빠지는 것 -- 곧 선택 전체가 비워진다). 부분집합이라 길이
  // 비교로 동일성을 판정해 재렌더 루프를 끊는다(BatchesList 관례).
  //
  // 갱신은 **함수형**이다(2026-10-09 검증 지적): 삭제 성공의 onDeleted(setSelected([]))는 기본 lane 으로 예약되는데
  // 목록 재조회 결과(useSyncExternalStore, SyncLane)가 먼저 렌더되면 이 effect 는 새 rows·옛 selected 를 본다 --
  // 값으로 setSelected(next) 하면 예약된 [] 를 덮어 서버가 제외한 행이 체크된 채 남고, 방금 지운 행을 「목록에서
  // 사라져 뺐다」로 잘못 세어 결과 요약(「N개 삭제됨 · M개 제외」)을 가렸다. 함수형이면 [] 위에 적용돼 [] 로 남는다.
  // 삭제 결과가 떠 있는 동안(isSuccess -- 새로 고르면 disarm 이 지운다)도 세지 않는다: 그 사라짐은 방금 지운 것이다.
  useEffect(() => {
    const ok = new Set(deletableIds);
    const next = selected.filter((id) => ok.has(id));
    if (next.length === selected.length) return;
    setSelected((p) => p.filter((id) => ok.has(id)));
    if (!del.isPending && !del.isSuccess) setDropped((d) => d + selected.length - next.length);
  }, [deletableIds, selected, del.isPending, del.isSuccess]);
  const selectedRows = useMemo(() => {
    const byId = new Map(rows.map((r) => [r.request_id, r]));
    return selected.flatMap((id) => { const r = byId.get(id); return r ? [r] : []; });
  }, [rows, selected]);

  // --- 배치 단위 선택(2026-10-10) ---
  // 선택 단위는 batch_id 다(행이 아니다). 묶음의 수·상태는 서버 요약(처음 나온 행의 값)이다.
  const [selectedBatches, setSelectedBatches] = useState<string[]>([]);
  // 유령 정리로 선택에서 빠진 배치 수(알림용 -- 단건 dropped 와 같은 규칙). 두 갈래를 따로 센다(아래 effect).
  const [droppedBatches, setDroppedBatches] = useState<DroppedBatches>(NO_DROPPED_BATCHES);
  const batchGroups = useMemo(() => groupBatches(rows), [rows]);
  // 고를 수 있는 묶음 = ok·too_large(2026-11-19 -- 상한 초과도 고를 수 있다: 툴바 상한 줄이 「삭제 불가」로 바뀌고 확인 창이 막는다).
  const deletableBatchIds = useMemo(
    () => [...batchGroups.values()].filter(isPickable).map((g) => g.batch_id), [batchGroups]);
  // 유령 배치 정리: 단건 effect 와 같은 패턴(함수형 갱신 · 삭제 진행 중·결과가 떠 있는 동안은 세지 않음). 배치가 목록
  // 에서 사라졌거나(새 제출에 밀려 불러온 범위 밖으로 나감·다른 관리자가 지움) 고를 수 없게 됐으면(재실행으로 다시 활성화
  // -- 확인 창이 보인 수와 달라진다) 선택에서 뺀다 -- 보지 않은 상태의 배치를 지우지 않는다. 알림은 두 갈래를 나눈다:
  // 목록에서 사라졌을 뿐인 배치를 「삭제할 수 없게 돼」로 말하면 관리자가 배치가 다시 돌기 시작했다고 오해해 원인을
  // 찾는다(2026-10-10 검증 지적 -- 단건 알림은 처음부터 「목록에서 사라져」였다).
  useEffect(() => {
    const ok = new Set(deletableBatchIds);
    const lost = selectedBatches.filter((id) => !ok.has(id));
    if (lost.length === 0) return;
    setSelectedBatches((p) => p.filter((id) => ok.has(id)));
    if (!del.isPending && !del.isSuccess) {
      const blocked = lost.filter((id) => batchGroups.has(id)).length;
      setDroppedBatches((d) => ({ gone: d.gone + lost.length - blocked, blocked: d.blocked + blocked }));
    }
  }, [deletableBatchIds, batchGroups, selectedBatches, del.isPending, del.isSuccess]);
  // 고를 수 있는 묶음만(유령 정리 effect 가 곧 나머지를 뺀다 -- 그 사이 한 번의 렌더도 수를 모르는 묶음을 싣지 않는다).
  const selectedBatchGroups = useMemo(
    () => selectedBatches.flatMap((id) => {
      const g = batchGroups.get(id);
      return isPickable(g) ? [g] : [];
    }), [batchGroups, selectedBatches]);
  const batchSel = new Set(selectedBatches);
  // 키보드 포커스를 쥔 배치 체크박스가 폴링으로 잠기면(다른 관리자가 재실행 → 배치 Running) 브라우저가 disabled 가 된
  // 요소에서 포커스를 빼 <body> 로 떨어뜨린다 -- 화면 낭독기는 자리를 잃는다(2026-10-11 검증 지적. 단일 작업 행은 종단이
  // 다시 비종단이 되지 않아 해당 없다). 그 묶음이 잠기거나 사라지면 포커스를 **같은 행의 요청 링크**로(행이 남아 있으면 --
  // 표 안의 자리를 지킨다, 다음 Tab 은 그 행의 다음 칸), 행이 사라졌으면 툴바 상태 줄로 옮긴다. 어느 쪽이든 스크롤하지
  // 않는다(preventScroll): 예전엔 상태 줄로 focus() 해 표 40번째 행을 읽던 화면이 맨 위로 튀었다(2026-10-11 검증 지적).
  // 무슨 일이 있었는지(「배치 1개 빠짐(삭제 불가)」)는 상태 줄의 라이브 리전이 포커스와 무관하게
  // 읽어 준다. **사용자가 일으킨 blur**(Tab·다른 칸 클릭·빈 곳 클릭 -- 빈 곳 클릭은 relatedTarget 이 null 이라 예전
  // 판정으로는 「disabled 로 빠짐」과 구별되지 않았다)면 기억을 지운다 -- 그 뒤의 잠김은 포커스를 건드리지 않는다.
  // 기억하는 것은 disabled 가 돼서 빠진 blur(브라우저에 따라 blur 자체가 없거나, 있으면 disabled 가 이미 참)뿐이다.
  const focusedBatch = useRef<{ batch: string; row: string } | null>(null);
  // 행별 요청 링크(위 포커스 복귀 자리) -- 같은 href 의 링크가 툴바 제외 줄에도 있어 href 로 찾지 않는다.
  const rowLinks = useRef(new Map<string, HTMLAnchorElement>());

  const selSet = new Set(selected);
  const allChecked = deletableIds.length > 0 && deletableIds.every((id) => selSet.has(id));
  // 배치만 골라도 헤더는 「일부 선택」이다(전체 선택은 단건만 다루지만 무엇인가 골라져 있다는 신호는 같다).
  const someChecked = (selected.length + selectedBatches.length) > 0 && !allChecked;
  // indeterminate 는 속성이 아니라 DOM 프로퍼티라 ref 로만 설정된다. **콜백 ref** 로 매 렌더 다시 건다 -- effect 로 걸면
  // 폴링 오류 동안 표가 오류 문구로 바뀌어 헤더 input 이 새로 마운트돼도 dep(someChecked)가 그대로라 다시 걸리지 않아,
  // 복구 뒤 일부 선택인데 빈 칸으로 보였다(2026-10-09 검증 지적).
  const setAllIndeterminate = (el: HTMLInputElement | null) => { if (el) el.indeterminate = someChecked; };
  // 성공해 확인 창이 닫히면 포커스를 둘 자리 -- 「선택 삭제」는 선택이 비어 잠기므로(Radix 기본 복귀가 <body> 로
  // 떨어진다) 늘 있는 결과 줄로 옮긴다. 다음 Tab 은 표(전체 선택)로 이어진다.
  const statusRef = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const fb = focusedBatch.current;
    if (fb === null) return;
    const g = batchGroups.get(fb.batch);
    if (isPickable(g)) return;
    focusedBatch.current = null;
    const ae = document.activeElement;
    if (ae === null || ae === document.body || (ae instanceof HTMLElement && ae.dataset.batchId === fb.batch)) {
      const link = rowLinks.current.get(fb.row);
      (link !== undefined && link.isConnected ? link : statusRef.current)?.focus({ preventScroll: true });
    }
  }, [batchGroups]);
  // 선택이 바뀌면 직전 결과 문구를 지운다. 진행 중에는 reset 하지 않는다(비행 중 mutation 의 결과를 삼킨다).
  const disarm = () => { if (!del.isPending) del.reset(); };
  // 사용자가 선택을 다시 만지면 빠짐 알림(단건·배치 둘 다)은 낡은 말이다 -- 지운다.
  const touch = () => { disarm(); setDropped(0); setDroppedBatches(NO_DROPPED_BATCHES); };
  const toggleRow = (id: string) => {
    touch();
    setSelected((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  };
  // 배치 묶음 토글(배치 자식 행의 체크박스) -- 같은 배치의 불러온 행이 함께 체크된다.
  const toggleBatch = (bid: string) => {
    touch();
    setSelectedBatches((p) => (p.includes(bid) ? p.filter((x) => x !== bid) : [...p, bid]));
  };
  // 헤더 전체 선택은 **단건만** 다룬다 -- 배치 선택은 그대로 둔다.
  const toggleAll = () => { touch(); setSelected(allChecked ? [] : deletableIds); };
  const clearAll = () => {
    setSelected([]); setDropped(0); setSelectedBatches([]); setDroppedBatches(NO_DROPPED_BATCHES);
  };
  // 필터를 바꾸면 선택을 비운다 -- 이전 필터에서 고른(이제 안 보이는) 행이 선택에 남으면 보이지 않는 것을 지운다.
  // 배치 선택도 함께 비운다(필터 밖으로 나간 묶음을 보지 않고 지우지 않게).
  const onFilter = (set: (v: string) => void, v: string) => { set(v); clearAll(); disarm(); };
  // 배치 필터는 주소가 바꾸고(링크·뒤로 가기 포함), 검색·요청자는 디바운스가 확정한다 -- 바뀌면 같은 이유로 선택을
  // 비운다. 확정값만 본다: 글자마다 비우면 고른 행이 타이핑 도중(아직 같은 목록인데) 사라진다.
  const seenFilters = useRef({ batch, search, requester });
  useEffect(() => {
    const s = seenFilters.current;
    if (s.batch === batch && s.search === search && s.requester === requester) return;
    seenFilters.current = { batch, search, requester };
    clearAll();
    disarm();
  }, [batch, search, requester]);  // eslint-disable-line react-hooks/exhaustive-deps
  // 「필터 해제」는 자기가 든 칩째 사라진다 -- 그대로 두면 포커스가 <body> 로 떨어져 키보드·화면 낭독기 사용자가 자리를
  // 잃었다(다음 Tab 이 우연히 표 머리 체크박스로 -- 2026-10-11 검증 지적). **키보드로 눌렀을 때만**(click 의 detail 0 --
  // Enter·Space, 보조기기의 기본 동작) 늘 있는 바로 앞 필터(상태 필터)로 옮긴다. 마우스로 누른 경우는 옮기지 않는다:
  // Chrome 은 프로그램 포커스를 받은 select 에 직전 입력과 무관하게 :focus-visible 링을 그려, 마우스 사용자에게도 상태
  // 필터에 굵은 링이 남았다(2026-10-11 검증 지적 -- 「select 는 키보드로 왔을 때만 링」이라던 예전 주석은 사실과 달랐다).
  // 마우스면 사라지는 버튼에서 <body> 로 떨어져도 다음 클릭이 자리를 정하므로 해가 없다.
  const stateFilterRef = useRef<HTMLSelectElement>(null);
  const clearBatchFilter = (byKeyboard: boolean) => {
    setParams((p) => {
      const next = new URLSearchParams(p);
      next.delete("batch");
      return next;
    });
    if (byKeyboard) stateFilterRef.current?.focus({ preventScroll: true });
  };
  const batchFilterLabel = batch === "" ? null : (batchGroups.get(batch)?.label ?? batch.slice(0, 12));

  // 무한 스크롤: 표 끝 감시 노드가 보이면 다음 쪽을 당긴다. IntersectionObserver
  // 는 스크롤 이벤트보다 싸고(오버헤드 최소화 요청), 화면 밖이면 발화하지 않는다.
  const sentinel = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = sentinel.current;
    if (!el) return;
    const io = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting && q.hasNextPage && !q.isFetchingNextPage)
        q.fetchNextPage();
    }, { rootMargin: "200px" });   // 바닥 200px 전에 미리 당겨 끊김을 줄인다
    io.observe(el);
    return () => io.disconnect();
  }, [q.hasNextPage, q.isFetchingNextPage, q]);

  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold">전체 작업</h1>
        <Link to="/jobs/new"><Button>작업 제출</Button></Link>
      </div>

      {/* 필터: 검색·연산·상태는 누구나, 요청자는 운영자만(사용자는 서버가 자기 것으로
          강제하므로 요청자 필터가 무의미하다). 검색 칸이 있는 줄이라 search 랜드마크다(랜드마크로 바로 온다 -- 아래 숨은
          결과 알림 줄도 이 안에 있다). */}
      <div role="search" aria-label="작업 검색·필터" className="flex flex-wrap items-center gap-2">
        {/* 검색 칸은 줄 맨 앞(StoragePanel 경로 검색 모양 -- 좁은 폭에선 자기 행, sm 이상은 최대 24rem). 맨 앞이라
            배치 칩의 「필터 해제」가 포커스를 돌려주는 「늘 있는 바로 앞 필터」는 그대로 상태 필터다. 높이는 h-10 으로
            select 와 같다(py-2 만으론 글 칸 38px 이 select 40px 보다 낮았다 -- 2026-10-25 리뷰 실측, e2e E14 가 잰다).
            설명(여러 단어 = 하나라도 · id 는 앞부분)은 title -- 접근 가능한 설명으로도 읽힌다. */}
        <label className="relative min-w-0 flex-1 basis-full sm:max-w-sm sm:basis-auto">
          <Search aria-hidden className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
          <input ref={searchRef} type="search" aria-label="작업 검색" maxLength={200}
                 title={isAdmin ? SEARCH_HELP_ADMIN : SEARCH_HELP_USER}
                 placeholder={isAdmin ? SEARCH_PLACEHOLDER_ADMIN : SEARCH_PLACEHOLDER_USER}
                 value={searchInput} onChange={(e) => { setSearchInput(e.target.value); endIfNotComposing(e); }} {...imeProps}
                 className="h-10 w-full rounded-lg border border-line bg-surface py-2 pl-8 pr-3 text-sm
                            placeholder:text-muted focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20" />
        </label>
        <select aria-label="연산 필터" className={field} value={operation}
                onChange={(e) => onFilter(setOperation, e.target.value)}>
          <option value="">연산 전체</option>
          {OPERATIONS.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
        <select aria-label="상태 필터" ref={stateFilterRef} className={field} value={state}
                onChange={(e) => onFilter(setState, e.target.value)}>
          <option value="">상태 전체</option>
          {STATES.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        {/* 요청자: 부분 일치(서버가 관리자에게만 -- 비관리자의 목록은 늘 정확히 자기 것). 검색과 함께 디바운스된다. */}
        {isAdmin && (
          <input aria-label="요청자 필터" className={field} placeholder="요청자 아이디(일부)"
                 value={requesterInput} onChange={(e) => { setRequesterInput(e.target.value); endIfNotComposing(e); }} {...imeProps} />
        )}
        {/* 한 배치의 작업만 보는 중(주소 ?batch=) -- 무엇으로 걸렀는지와 푸는 길을 늘 보인다(필터가 숨어 있으면 「작업이
            사라졌다」로 읽힌다). 이름은 불러온 행의 배치 이름, 없으면 id 앞 12자. 좁은 폭에선 이름이 말줄임으로 잘리므로
            title 은 전체 이름 + id 다(id 만이면 hover 로도 이름을 볼 수 없었다 -- 2026-10-11 검증 지적). */}
        {batchFilterLabel !== null && (
          <span className="inline-flex max-w-full items-center gap-2 rounded-lg border border-accent/40 bg-accent/5 px-3 py-1.5 text-sm">
            <span className="min-w-0 truncate" title={`${batchFilterLabel} · ${batch}`}>{`배치 ${batchFilterLabel}의 작업만`}</span>
            <button type="button" className="shrink-0 text-accent underline"
                    aria-label="배치 필터 해제" onClick={(e) => clearBatchFilter(e.detail === 0)}>필터 해제</button>
          </span>
        )}
        {/* 검색 결과 알림(위 searchAnnounce) -- 늘 있다. sr-only(absolute)라 flex 항목이 아니어서 줄 배치·간격이 그대로다. */}
        <p role="status" aria-live="polite" className="sr-only">{searchAnnounce}</p>
      </div>

      {isAdmin && (
        <DeleteToolbar selectedRows={selectedRows} selectedBatches={selectedBatchGroups} del={del} purge={purge.data}
                       rowLimits={rows.find((r) => typeof r.batch_request_count_limit === "number")}
                       dropped={dropped} droppedBatches={droppedBatches} statusRef={statusRef}
                       batchLabel={(bid) => batchGroups.get(bid)?.label ?? bid.slice(0, 12)}
                       onDeleted={clearAll}
                       onClear={() => { clearAll(); disarm(); }} />
      )}

      <Card>
        {q.isError ? <p className="text-bad">{(q.error as ApiError).message}</p> : (
          <>
          {/* 표 헤더는 항상 렌더한다 -- 빈 결과에도 헤더가 남아야 화면 구조가
              유지되고, e2e L2(표 셀 하한)도 지킨다. 로딩·빈 문구는 표 아래로. */}
          <Table>
            <thead>
              <tr className="text-muted whitespace-nowrap">
                {/* w-12 = 체크박스 20px + px-3 좌우(BatchesList 와 같은 열). 전체 선택은 **삭제 가능한 행만** 토글한다
                    -- 진행 중·배치 자식까지 켜면 지울 수 없는 것을 골라 둔 셈이 되어 매번 「제외」를 만든다. */}
                {isAdmin && (
                  <th className="px-3 py-2 w-12"><input ref={setAllIndeterminate} type="checkbox" className={BOX}
                      aria-label={ALL_LABEL} title={ALL_TITLE}
                      checked={allChecked} disabled={deletableIds.length === 0 || del.isPending}
                      onChange={toggleAll} /></th>
                )}
                {/* w-px(요청·생성·갱신): 「내용에 맞춤」 -- auto 표에서 지정 폭이 내용 최소 폭보다 작으면 열은 내용 폭이
                    된다(요청 = 링크 max-w, 시각 = nowrap 19자). 넓은 화면의 남는 폭이 이 열들로 퍼져 시각 칸에 40~60px
                    빈칸이 생기던 것을 나머지 열로 돌린다(2026-10-25 사용자 요청 -- 생성·갱신 열은 글자 폭에 맞춤). */}
                <th className="w-px py-2">요청</th>
                {/* 배치 열(관리자만 -- 비관리자 목록엔 배치 자식이 사실상 나타나지 않고 배치 상세는 관리자 화면이다).
                    폭은 머리칸이 **예약**한다(BATCH_TH -- 내용과 무관): 예전엔 배치 행이 없으면 「—」 폭(35px)으로 줄어
                    폴링으로 첫 배치 자식이 들어오는 순간 표 전체가 다시 배치돼 단일 작업 행이 포인터 밑에서 ~240px
                    내려갔다(2026-10-11 검증 지적). */}
                {isAdmin && <th className={BATCH_TH}>배치</th>}
                <th>요청자</th><th>작업</th>
                <th>대상</th><th>우선순위</th><th>상태</th>
                {/* 시간대는 머리줄이 한 번 말한다 -- 칸마다 붙던 「 KST」 4글자를 배치 열 폭으로 돌려줬다(2026-10-10).
                    이 표엔 칸 여백이 없어 그 접미사가 두 시각 사이의 구분자 노릇을 했다 -- 빼고 나니 생성·갱신이 2px 로
                    붙어 한 문자열로 읽혔다(2026-10-11 검증 지적). 생성 칸 오른쪽 여백(pr-2, 8px)이 그 자리다(12px 는 1280
                    에서 대상 열 폭을 더 깎았다 -- 2026-10-11 검증 지적). 두 칸 다 w-px 로 글자 폭(139·132px -- 1280~1920 같은 값, e2e 하네스 실측)에 맞춘다. */}
                <th className="w-px pr-2">생성(KST)</th><th className="w-px">갱신(KST)</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const group = r.batch_id != null ? batchGroups.get(r.batch_id) : undefined;
                const pickable = isPickable(group) ? group : null;
                const groupOn = group !== undefined && batchSel.has(group.batch_id);
                return (
                <tr key={r.request_id}
                    className={`border-t border-black/5 align-top ${groupOn ? "bg-accent/5" : ""}`}>
                  {/* 행 td 에는 <input> 하나만(래퍼 금지 -- e2e L2: td 의 computed display=table-cell). 선택 불가는
                      disabled 로 끝내지 않고 title 로 이유와 동선을 남긴다(진짜 차단은 서버 판정). 배치 자식 행은 「배치
                      전체」 토글이다 -- 체크 하나가 그 배치의 작업 전부(화면 밖 포함)를 고른다는 것을 이름·title 이 말하고,
                      같은 배치의 행이 함께 체크되고 옅은 배경이 깔리는 것이 묶음 선택의 시각 신호다. */}
                  {isAdmin && (group === undefined ? (
                    <td className="px-3 py-2"><input type="checkbox" className={BOX}
                         aria-label={`작업 ${r.request_id.slice(0, 12)} 선택`}
                         checked={selSet.has(r.request_id)}
                         disabled={!deletable(r) || del.isPending}
                         title={deletable(r) ? undefined : ACTIVE_HINT}
                         onChange={() => toggleRow(r.request_id)} /></td>
                  ) : pickable !== null ? (
                    <td className="px-3 py-2"><input type="checkbox" className={BOX}
                         aria-label={`작업 ${r.request_id.slice(0, 12)} 선택 — 배치 ${pickable.label} 전체(작업 ${countText(pickable)})`}
                         aria-describedby={pickable.block === "too_large" ? batchWhyId(r.request_id) : undefined}
                         checked={groupOn}
                         disabled={del.isPending}
                         title={pickable.block === "too_large" ? batchBlockHint(pickable) : batchPickHint(pickable)}
                         data-batch-id={pickable.batch_id}
                         onFocus={() => { focusedBatch.current = { batch: pickable.batch_id, row: r.request_id }; }}
                         onBlur={(e) => {
                           // disabled 가 돼서 빠진 blur 만 기억에 남긴다(위 focusedBatch 주석) -- 떼어진 노드의 blur 도 같다.
                           if (!e.currentTarget.disabled && e.currentTarget.isConnected) focusedBatch.current = null;
                         }}
                         onChange={() => toggleBatch(pickable.batch_id)} /></td>
                  ) : (
                    // 고를 수 없는 묶음: 사유는 배치 칸 둘째 줄에 **보인다**(aria-describedby -- title 은 마우스 전용).
                    <td className="px-3 py-2"><input type="checkbox" className={BOX}
                         aria-label={`작업 ${r.request_id.slice(0, 12)} 선택`}
                         aria-describedby={batchWhyId(r.request_id)}
                         checked={false} disabled title={batchBlockHint(group)} data-batch-id={group.batch_id}
                         onChange={() => {}} /></td>
                  ))}
                  <td className="py-2">
                    {/* 전체 request_id 를 DOM 에 둔다(textContent) -- e2e 가 전체 id 로
                        행을 찾고, 표시는 CSS truncate 로만 줄인다(잘라 렌더하면 e2e
                        의 hasText 전체-id 매칭이 깨진다). 관리자는 5rem(앞 10자 + 말줄임): 배치 열에 자리를 내줬다
                        (2026-10-25 사용자 요청 -- 배치 열이 좁아 요청 ID 열을 줄여 넓혔다. 6.5rem → 5rem 의 24px 이
                        배치 열 6rem → 8rem 의 대부분을 댄다. 아래 BATCH_W 주석). 확인 창·결과 줄·체크박스 이름은 그대로
                        12자이고 전체 id 는 title. 배치 열이 없는 일반 사용자는 예전 10rem 그대로(2026-10-11 검증 지적 --
                        이유 없이 줄었다). */}
                    <Link className={`text-accent font-mono text-xs block ${isAdmin ? "max-w-[5rem]" : "max-w-[10rem]"} truncate`}
                          ref={(el) => {
                            if (el !== null) rowLinks.current.set(r.request_id, el);
                            else rowLinks.current.delete(r.request_id);
                          }}
                          title={r.request_id} to={`/jobs/${r.request_id}`}>
                      {r.request_id}
                    </Link>
                  </td>
                  {isAdmin && <BatchCell row={r} group={group} />}
                  <td className="whitespace-nowrap">{r.requester_id}</td>
                  <td>{r.operation}</td>
                  {/* 대상 요약: sync 는 src→dst, scan/rm 은 storage:target (배치 항목
                      요약과 같은 규칙 -- pathSummary 공용). break-all 로 길어도 접는다. */}
                  {/* min-w: 좁은 폭(375px)에서 체크 열이 더해지면 이 열이 두어 글자 폭으로 짓눌려 행 하나가 화면 높이를
                      넘었다(2026-10-09 검증 지적) -- 최소 폭을 지키고 넘치는 만큼은 표의 가로 스크롤(Table)에 맡긴다. */}
                  <td className="text-muted break-all min-w-[8rem]">{pathSummary(r.operation, r.payload)}</td>
                  <td className="text-muted">{r.priority}</td>
                  <td><StatusPill {...requestPill(r.state, stoppedByPause(r))} /></td>
                  <td className="text-muted whitespace-nowrap pr-2">{kstStampBare(r.created_at)}</td>
                  <td className="text-muted whitespace-nowrap">{kstStampBare(r.updated_at)}</td>
                </tr>
                );
              })}
            </tbody>
          </Table>
          {/* 빈 결과: 검색 중이면 무엇으로 찾았는지와 푸는 길(「검색 지우기」 -- 표 **밖**이라 e2e L4 와 무관)을, 아니면
              예전 문구 그대로. 말하는 검색어는 결과를 낸 확정값이다(입력 중인 글자가 아니다). 같은 글자를 필터 줄의 숨은
              알림 줄(searchAnnounce)이 화면 낭독기에 읽어 준다 -- 여기는 새로 생기는 노드라 읽히지 않는다. */}
          {q.isLoading ? <p className="text-muted pt-3">불러오는 중…</p>
           : rows.length === 0 ? (search !== "" ? (
            <div className="flex flex-wrap items-center gap-2 pt-3">
              {/* 검색어는 공백 없는 경로일 수 있다(최대 200자) -- 좁은 폭을 뚫지 않게 아무 데서나 접는다(저장소 관례). */}
              <p className="min-w-0 break-keep text-muted [overflow-wrap:anywhere]">{`‘${search}’에 맞는 작업이 없습니다`}</p>
              <Button type="button" variant="ghost" className="py-1.5" onClick={clearSearch}>검색 지우기</Button>
            </div>
           ) : <p className="text-muted pt-3">조건에 맞는 작업이 없습니다</p>) : (
            /* 무한 스크롤 감시 노드 + 상태 문구(데이터 있을 때만). */
            <div ref={sentinel} className="pt-3 text-center text-xs text-muted">
              {q.isFetchingNextPage ? "더 불러오는 중…"
               : q.hasNextPage ? "스크롤하면 더 불러옵니다" : "마지막입니다"}
            </div>
          )}
          </>
        )}
      </Card>
    </section>
  );
}

// 「배치」 칸(관리자). 이 행이 어느 배치의 작업인지 -- 단일 작업은 「—」, 살아 있는 배치는 상세로 가는 링크(이름, 없으면
// id 앞 12자), 배치 기록만 지워진 묶음은 「기록 없음 xxxxxxxxxxxx」(상세는 404 라 보내지 않는다 -- 대신 그 묶음의 작업만
// 거른 이 목록으로 간다), id 형식 이상값은 그 사실을 그대로. 버튼 금지(e2e L4 표 버튼 한 줄 -- 링크·글자만).
//
// 폭(실측 예산, 2026-10-25 다시 맞춤): **모든 폭에서 8rem 고정**이고 그 폭은 머리칸(BATCH_TH)이 예약한다 -- 배치 행이
// 있든 없든 열 폭이 같아 폴링으로 첫 배치 행이 들어오거나 마지막 배치를 지워도 표가 다시 배치되지 않는다. 6rem(2026-10-11,
// 이름 한 줄 한글 ~5자)은 좁다는 사용자 요청(2026-10-25)으로 넓혔다(~7자): 그 32px 는 요청 열 6.5rem → 5rem(24px)이 대고
// 나머지가 대상 열에서 온다(같은 내용으로 잰 1280 비교: 배치 105 → 137px, 대상 206 → 198px, 표 래퍼 넘침 없음, 행 높이
// 그대로). 넓은 화면에선 요청·생성·갱신 머리칸의 w-px 가 남는 폭이 그 칸들의 빈칸으로 새지 않게 한다(1920: 시각 칸이
// 남는 폭을 받아 196·186px 이던 것이 139·132px 고정 -- 그만큼이 대상 등 나머지 열로 간다). 1440px 이상에 두던 12rem
// 은 짧은 이름(「e7 배치」)에도 열을 201px 로 넓혀 대상 열을 HEAD 보다 120px 깎았다(모든 sync 행 43 → 63px -- 2026-10-11
// 검증 지적) -- 그래서 넓은 화면도 같은 고정 폭이고 긴 이름은 두 줄을 받아들인다. 칸 오른쪽 여백(pr-2)은 이름 끝이 다음
// 칸(요청자)에 붙어 「이관(1차)mason」으로 읽히지 않게 한다.
// 이름 표시(2026-10-11 검증 지적): 예전의 「두 줄 line-clamp」는 이름 **앞** ~12자만 보여 접두가 같은 배치(「…이관(1차)」·
// 「…(2차)」, 「d161 … 1007c」)를 구별하지 못했다 -- 가르는 것은 대개 끝이다. 그래서 긴 이름은 앞 조각(text-sm 한 줄 말줄임)
// + 뒤 조각(이름의 끝, splitBatchName -- text-xs)의 두 줄로 나눠 **끝을 보인다**. 전체 이름은 title(마우스)과 링크
// 이름(aria-label). 고를 수 없는 묶음이면 **둘째 줄에 사유**(BATCH_BLOCK_LABEL -- 「배치 진행 중」·「배치 확인 대기」·「미완료
// 작업 있음」·「삭제 불가·상한」·「삭제 중 N%」)를 보인다: 묶음의 상태·수는 행의 상태 열에 없어 Succeeded 행의 잠긴 체크박스가 왜
// 잠겼는지 키보드·터치로는 알 길이 없었다(2026-10-11 검증 지적). 체크박스가 aria-describedby 로 이 줄을 가리키고, 줄
// 안의 화면 낭독기 전용 글자(sr-only)가 처방(긴 말)까지 읽힌다 -- describedby 가 있으면 title 은 설명으로 쓰이지 않아 「삭제
// 상한 초과」만 들리고 어떤 상한인지(작업·항목 상한 -- 행의 서버 값 batch_request_count_limit·batch_item_count_limit, 문구는
// reasonText("batch_delete_too_large"))는 마우스 전용이었다(2026-10-11 검증 지적). 읽혀야 하는 글자라 ink/70(AA).
//
// **칸은 상태와 무관하게 두 줄 이하**(2026-10-11 검증 지적): 첫 줄 = 이름(짧으면 전체, 길면 앞 조각)·「기록 없음」, 둘째
// 줄(text-xs) = 사유 **또는** 뒤 조각·id. 사유 줄을 덧붙이면(세 줄) 긴 이름 배치가 끝나거나(Running → Completed -- 관리자가
// 지우려고 기다리는 바로 그 순간) 다시 돌 때 그 배치의 모든 행이 59 ↔ 43px 로 바뀌어 표가 포인터 밑에서 수백 px 움직였다.
// 두 줄(text-sm 20 + text-xs 16)은 체크박스 행 높이(39px) 안이라 상태가 바뀌어도 행 높이가 그대로다(e2e E7 이 잰다).
// 막힌 동안 가려지는 뒤 조각·id 는 title·링크 이름에 그대로 있다.
const BATCH_W = "w-[8rem] min-w-[8rem]";
/** 배치 머리칸 -- 칸 내용 8rem(BATCH_W) + 오른쪽 여백 pr-2(0.5rem) + **UA 기본 왼쪽 여백 1px**(boxed 아닌 표의 td·th 는
 *  padding 1px 이 남는다)을 border-box 폭으로 예약한다(위 주석 -- 1 + 128 + 8 = 137px). 1px 을 빼먹으면 링크 칸보다 짧아,
 *  첫 배치 행이 들어오는 순간 열이 1px 넓어지고 대상 열이 줄어 경계 길이의 대상이 한 줄 늘었다(6rem 시절 104 → 105px,
 *  2026-10-11 검증 지적 -- 「표가 다시 배치되지 않는다」가 1px 차이로 거짓이었다). BATCH_W 를 바꾸면 둘을 함께 바꾼다. */
const BATCH_TH = "pr-2 w-[calc(8.5rem_+_1px)] min-w-[calc(8.5rem_+_1px)]";
/** 배치 칸 사유 줄의 id(행마다 하나 -- 체크박스의 aria-describedby). */
const batchWhyId = (requestId: string) => `batch-why-${requestId}`;
/** 사유 줄 안의 화면 낭독기 전용 처방(위 주석) -- 보이는 줄의 높이는 그대로다(sr-only 는 흐름 밖). */
function WhyHint({ hint }: { hint: string | undefined }) {
  return hint === undefined ? null : <span className="sr-only">{` — ${hint}`}</span>;
}
function BatchCell({ row, group }: { row: RequestRow; group: BatchGroup | undefined }) {
  const bid = row.batch_id;
  if (bid == null) return <td className="pr-2 text-muted">—</td>;
  const whyId = batchWhyId(row.request_id);
  if (!BATCH_ID_RE.test(bid)) {
    return (
      <td className="pr-2">
        <span id={whyId} className="whitespace-nowrap text-attn" title={`배치 id 형식 이상: ${JSON.stringify(bid)}`}>
          배치(이상값)<WhyHint hint={group !== undefined ? batchBlockHint(group) : BATCH_UNKNOWN_HINT} />
        </span>
      </td>
    );
  }
  const blocked = group !== undefined && group.block !== "ok" ? group : null;
  // 사유 줄은 한 줄(truncate -- 짧은 말이라 실제로는 잘리지 않지만 두 줄로 접혀 행이 커지는 일은 구조로 막는다). 상한 초과는
  // text-bad(「삭제 불가·상한」), 삭제 중은 진행률(「삭제 중 37%」, 지연이면 「삭제 지연」 -- text-attn).
  const whyText = blocked === null ? "" : blocked.block === "deleting"
    ? deletingLabel("deleting" in blocked ? blocked.deleting : null)
    : (BATCH_BLOCK_LABEL as Record<string, string>)[blocked.block];
  const whyTone = blocked === null ? "" : blocked.block === "too_large" ? "text-bad"
    : blocked.block === "deleting" && "deleting" in blocked && blocked.deleting?.last_error != null ? "text-attn"
    : "text-ink/70";
  const why = blocked !== null ? (
    <span id={whyId} className={`block truncate text-xs ${whyTone}`} title={batchBlockHint(blocked)}>
      {whyText}<WhyHint hint={batchBlockHint(blocked)} />
    </span>
  ) : null;
  if (row.batch_exists === false) {
    // 기록이 없는 묶음 -- 상세(404) 대신 그 묶음의 작업만 거른 목록으로(재실행 이력까지 한자리에서 보고 고른다). id 는
    // 확인 창·결과 줄과 같은 12자(「기록 없음」 다음 줄로 접힌다). 「삭제됨」은 좁은 칸에서 작업 자체가 지워졌다는 말로
    // 읽혔다(2026-10-11 검증 지적). 막혔으면 id 줄 자리에 사유가 선다(링크 이름은 id 를 그대로 품는다).
    const short = bid.slice(0, 12);
    return (
      <td className="pr-2">
        <Link to={batchJobsPath(bid)} title={`배치 기록 없음 · ${bid} — 이 묶음의 작업만 보기`}
              aria-label={blocked !== null ? `기록 없음 ${short}` : undefined}
              className={`block ${BATCH_W} break-keep text-xs text-accent`}>
          {blocked !== null ? "기록 없음" : <>기록 없음 <span className="font-mono">{short}</span></>}
        </Link>
        {why}
      </td>
    );
  }
  // 살아 있는 배치, 또는 요약이 없는 구형 응답(있는지 모른다 -- 링크를 두고 상세가 판정한다).
  const name = typeof row.batch_name === "string" && row.batch_name.trim() !== "" ? row.batch_name : null;
  const parts = name !== null ? splitBatchName(name) : null;
  return (
    <td className="pr-2">
      <Link to={`/admin/batches/${bid}`} title={`${name ?? "이름 없음"} · ${bid}`}
            aria-label={parts !== null ? (name as string) : undefined}
            className={`block ${BATCH_W} text-accent ${parts !== null ? ""
              : `truncate ${name !== null ? "" : "font-mono text-xs"}`}`}>
        {parts === null ? (name ?? bid.slice(0, 12)) : (
          <>
            <span className="block truncate">{parts.head}</span>
            {blocked === null && <span className="block truncate text-xs">{parts.tail}</span>}
          </>
        )}
      </Link>
      {why}
    </td>
  );
}

/** 제외 사유 줄의 작업 id -- 앞 12자를 보이는 상세 링크(전체 id 는 title). 표 **밖**(툴바 아래 문단)이라 e2e L2·L4 와
 *  무관하다. */
function RequestLink({ id }: { id: string }) {
  return (
    <Link to={`/jobs/${id}`} title={id} className="font-mono text-xs text-accent hover:underline">{id.slice(0, 12)}</Link>
  );
}

// 일괄 작업 툴바(관리자). **늘 렌더된다**(자리 예약 -- BatchesList 관례): 조건부로 나타나면 체크 한 번에 표가
// 밀려 방금 조준한 행이 커서 밑에서 도망간다. 버튼도 늘 렌더해 높이를 구조로 고정하고, 미선택이면 disabled.
// 표 **밖**이다 -- td 안에 버튼·flex 를 넣으면 e2e L2 가 문다.
/** 선택 중 문구. n = 단건 수, batches = 배치 묶음 수, children = 배치 자식 수 합(서버 수), scans = 성공 scan 수
 *  (단건 + 배치 자식). 단건만이면 기존 문구 그대로(e2e 06). */
export function selectionText(n: number, batches: number, children: number, scans: number, more = false): string {
  // more = 목록이 센 최대를 넘은 배치가 있다(정확한 합을 모름 -- 「작업 5,000개 이상」, 정확한 수는 확인 창).
  const kids = `작업 ${n0(children)}개${more ? " 이상" : ""}`;
  const sc = n0(scans);
  if (batches === 0) return `${n0(n)}개 선택됨${scans > 0 ? `(성공 scan ${sc}개)` : ""}`;
  if (n === 0) return `배치 ${batches}개 선택됨(${kids}${scans > 0 ? ` · 성공 scan ${sc}개` : ""})`;
  return `${n0(n)}개 + 배치 ${batches}개(${kids}) 선택됨${scans > 0 ? ` · 성공 scan ${sc}개` : ""}`;
}

/** 직전 삭제 결과 한 줄. 단건만 보낸 응답이면 기존 세 문구(「N개 삭제됨」「삭제된 작업 없음 · N개 제외」「N개 삭제됨 ·
 *  M개 제외」)와 글자 단위로 같다(e2e 06). 배치는 「배치 B개(작업 M개)」로 지운 자식 수까지 말한다. */
export function deleteResultText(r: DeleteRequestsResult): string {
  const d = r.deleted.length, s = r.skipped.length;
  const bd = r.deleted_batches ?? [], bs = r.skipped_batches ?? [];
  const children = bd.reduce((a, x) => a + x.request_ids.length, 0);
  // 백그라운드 몫(2026-11-19 -- deleting_batches): 새로 시작한 것과 이미 삭제 중이던 것을 나눠 말한다(자식 수 = 묘비가 센 수).
  const started = (r.deleting_batches ?? []).filter((x) => !x.already);
  const already = (r.deleting_batches ?? []).filter((x) => x.already);
  const bg = [
    started.length > 0
      ? `배치 ${started.length}개(작업 ${n0(started.reduce((a, x) => a + x.request_count, 0))}개) 백그라운드 삭제 시작` : "",
    already.length > 0 ? `배치 ${already.length}개 이미 삭제 중` : "",
  ].filter(Boolean);
  const done = [d > 0 ? `${n0(d)}개` : "", bd.length > 0 ? `배치 ${bd.length}개(작업 ${n0(children)}개)` : ""].filter(Boolean);
  const head = done.length > 0 ? [`${done.join(" · ")} 삭제됨`] : bg.length > 0 ? [] : ["삭제된 작업 없음"];
  const tail = [s > 0 ? `${n0(s)}개 제외` : "", bs.length > 0 ? `배치 ${bs.length}개 제외` : ""].filter(Boolean);
  return [...head, ...bg, ...tail].join(" · ");
}

function DeleteToolbar({ selectedRows, selectedBatches, del, purge, rowLimits, dropped, droppedBatches, statusRef,
                         batchLabel, onDeleted, onClear }: {
  selectedRows: RequestRow[];
  /** 옛 서버(정리 현황에 limits 없음)의 상한 줄 재료 -- 배치 상한을 실은 목록 행 하나(없으면 undefined). */
  rowLimits?: RequestRow;
  /** 고른 배치 묶음(전부 고를 수 있는 것 -- 유령 정리가 보장). */
  selectedBatches: BatchSummary[];
  del: ReturnType<typeof useDeleteRequests>;
  purge: PurgeStatus | undefined;
  /** 유령 정리로 선택에서 빠진 수(알림용). */
  dropped: number;
  /** 유령 정리로 선택에서 빠진 배치 수(알림용 -- 사라짐·고를 수 없게 됨을 나눈다). */
  droppedBatches: DroppedBatches;
  statusRef: React.RefObject<HTMLSpanElement>;
  /** 배치 제외 줄의 이름(지금 목록의 묶음 이름, 없으면 id 앞 12자). */
  batchLabel: (batchId: string) => string;
  onDeleted: () => void;
  onClear: () => void;
}) {
  const n = selectedRows.length;
  const nb = selectedBatches.length;
  const none = n === 0 && nb === 0;
  // 상한(2026-11-19 -- 서버 값으로만): 정리 현황의 limits, 없으면(옛 서버) 목록 행의 배치 상한 + 기본 200·10.
  const limits = parseLimits(purge?.limits);
  const children = selectedBatches.reduce((a, b) => a + (b.request_count ?? b.request_count_at_least ?? 0), 0);
  const more = selectedBatches.some((b) => b.request_count === null);
  const problems = selectionProblems(n, selectedBatches, limits);
  const blocked = problems.length > 0;
  const scans = selectedRows.filter(isSucceededScan).length + selectedBatches.reduce((a, b) => a + (b.scans ?? 0), 0);
  const r = del.data;
  const droppedNote = droppedText(dropped, droppedBatches);
  // 한 줄은 넷 중 하나다(선택 > 직전 결과 > 선택에서 빠짐 알림 > 안내). 새로 고르기 시작하면 disarm() 이 결과를 지우므로
  // 실제로는 배타적이다. 성공 scan 수는 확인 창 경고의 예고다(사용량 분석 지점이 사라진다 -- 0 이면 소음이라 생략).
  // 배치는 서버가 센 자식 수(재실행 이력 포함)를 말한다 -- 체크 하나에 화면 밖 작업까지 걸린다는 것이 여기서 보인다.
  const barText = !none
    ? selectionText(n, nb, children, scans, more)
      + (droppedNote ? ` · ${droppedNote}` : "")
      + (blocked ? " · 삭제 불가" : "")
    : r ? deleteResultText(r)
    : droppedNote ? (dropped > 0 ? `선택한 작업 중 ${droppedNote}` : droppedNote)
    : IDLE_HINT;
  // 안내도 읽혀야 하는 글자다 -- text-muted(#888, 흰 3.54:1)는 장식 전용이라 ink/70(4.94:1, AA)(2026-10-09 검증 지적).
  const skippedBatches = r?.skipped_batches ?? [];
  const barTone = !none ? (blocked ? "text-bad" : droppedNote ? "text-attn" : "")
    : r ? (r.skipped.length + skippedBatches.length > 0 ? "text-bad" : "text-ok")
    : droppedNote ? "text-attn" : "text-ink/70";
  // 정리 상태(결과 파일·파드 -- 컨트롤러가 비동기로). 바 안에는 **짧은 건수만**(「결과 파일·파드 정리 중 N건 · 지연
  // M건」) -- 넓은 화면에서 툴바가 두 줄로 접히지 않게. 지연 사유는 긴 문장이라 바 **아래** 한 줄로(지연은 운영자 확인이
  // 필요한 드문 상태라 나타날 때 한 번 늘어나는 것은 알림으로 받아들인다 -- 제외 사유 줄과 같은 규칙). 사유는 **지연된**
  // 첫 행(오래된 순)의 것이다 -- items[0] 은 정상 대기일 수 있다. 대기 0건이면 글자가 없다(평소 화면에 소음 0) -- 자리는
  // 남는다(아래 정리 자리 주석).
  const stalledItem = purge?.items.find((i) => i.last_error !== null);
  const pendingNow = purge !== undefined && purge.pending > 0;
  // 진행 중인 백그라운드 배치 삭제(2026-11-19 -- 정리 현황의 batch_deletions). 지연(last_error)은 배치 칸·배치 상세가 사유를 말한다.
  const deletingNow = purge?.batch_deletions?.length ?? 0;
  // 늘 있는 상한 줄(예약 높이 -- 375·414 두 줄, 768 이상 한 줄): 평소엔 상한, 선택이 상한을 넘으면 같은 자리가 role=alert 「삭제 불가 —
  // …」로 바뀐다(문제 1건이면 그 문구, 여러 건이면 요약 -- 자세한 목록은 확인 창). 불러오기 전에는 자리 문구(높이는 같다).
  const limitsText = limits !== null ? limitsLine(limits)
    : purge === undefined ? "상한을 불러오는 중…"
    : fallbackLimitsLine(MAX_DELETE, MAX_DELETE_BATCHES, rowLimits?.batch_request_count_limit,
                         rowLimits?.batch_item_count_limit);
  // 배치 이름은 붙이지 않는다(긴 이름이 줄 수를 늘린다 -- 어느 배치인지는 배치 칸의 「삭제 불가·상한」과 확인 창이 말한다).
  const alertText = !blocked ? null : problems.length === 1
    ? blockText(problems[0].reason, problems[0].detail)
    : `삭제 불가 — 상한을 넘는 선택 ${problems.length}건 · 「선택 삭제」에서 자세히 보세요`;
  return (
    <>
      <div role="toolbar" aria-label="작업 일괄 처리"
           className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-sm">
        {/* role="status" 는 **늘 있는** 노드에 -- 라이브 리전은 내용이 바뀌기 전부터 DOM 에 있어야 읽힌다. tabIndex -1:
            삭제가 끝나 확인 창이 닫히면 포커스가 여기로 온다(결과를 읽고 다음 Tab 은 표로).
            높이 고정(자리 예약, 2026-10-09 검증 지적): lg 미만에선 상태 줄이 **늘 자기 행**(basis-full)이고 두 줄 높이를
            예약한다 -- 문구 길이에 따라 버튼과 한 행/두 행을 오가면 체크 한 번에 툴바가 48px 줄어 표가 포인터 밑에서
            튀었다(414~768px). lg 이상은 한 행에 다 들어간다(문구가 짧다). */}
        <span role="status" ref={statusRef} tabIndex={-1}
              className={`mr-auto flex min-h-[2.5rem] basis-full items-center break-keep rounded lg:min-h-0 lg:basis-auto ${barTone} focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent`}>
          {barText}
        </span>
        {/* 정리 자리(**늘 렌더** -- 자리 예약, 2026-10-09 검증 지적). 정리 대기는 누가 지웠든 삭제마다 생기고 컨트롤러가
            끝내면 다음 폴링에 사라진다(전역). lg 미만에서 이 글자가 버튼 행에 끼면 360~393px 에서 「선택 해제」가 다음
            줄로 밀려 툴바가 46px 늘었다 줄었다 했고, 다음 행을 고르던 손가락 밑에서 표가 튀었다. 넓은 화면(1024~1150px)도
            선택 문구와 정리 문구가 한 행을 나누면 두 행으로 접혀 28px 튀었다 -- 그래서 **모든 폭에서** 자기 행(맨 아래 --
            order-last, 비어 있어도 한 줄 높이)이다. */}
        <span className="order-last min-h-[1rem] basis-full break-keep text-xs text-ink/70">
          {deletingNow > 0 && `배치 삭제 중 ${n0(deletingNow)}건${pendingNow ? " · " : ""}`}
          {pendingNow && `결과 파일·파드 정리 중 ${n0(purge.pending)}건`}
          {pendingNow && purge.stalled > 0 && <span className="text-attn">{` · 지연 ${n0(purge.stalled)}건`}</span>}
        </span>
        {/* 두 버튼은 한 덩어리(줄바꿈 없음) -- 좁은 폭에서도 「선택 삭제」와 「선택 해제」가 두 행으로 갈라지지 않는다. */}
        <div className="flex shrink-0 items-center gap-2">
          {/* 상한을 넘어도 트리거는 잠그지 않는다(2026-11-19) -- 창이 자세한 이유를 보이고 제출을 막는다. */}
          <DeleteRequestsDialog rows={selectedRows} batches={selectedBatches}
                                disabled={none || del.isPending} del={del} limits={limits}
                                limitsFallback={limitsText}
                                onDeleted={onDeleted} focusAfterDelete={() => statusRef.current?.focus()} />
          <Button variant="ghost" disabled={none || del.isPending} onClick={onClear}>선택 해제</Button>
        </div>
        {/* 선택 규칙(늘 있다 -- 위 IDLE_HINT 주석). 자기 행이라 상태 문구가 바뀌어도 높이가 그대로다. */}
        <p className="basis-full break-keep text-xs text-ink/70">{RULE_HINT}</p>
        {/* 상한 줄(늘 있다 -- 2026-11-19 사용자 요청 「상한 값도 삭제 시 보여지고」). 규칙 줄 **뒤**(e2e 가 규칙 줄을 툴바의 첫 p 로
            찾는다). role=alert 는 안쪽 span 을 넣을 때 읽힌다(자리 p 는 늘 있다). */}
        {/* 높이: lg 미만은 두 줄(768 의 줄 폭은 ~460px 라 상한 문구가 두 줄이다), lg 이상은 한 줄을 예약하고, 어떤 문구도 두 줄을
            넘지 않게 접는다(line-clamp-2 -- 체크 순간 툴바 높이가 바뀌지 않는다, e2e E7; 전문은 title·화면 낭독기·확인 창). */}
        <p className="line-clamp-2 min-h-[2rem] basis-full break-keep text-xs text-ink/70 lg:min-h-[1rem]"
           data-testid="delete-limits" title={alertText ?? limitsText}>
          {alertText !== null ? <span role="alert" className="text-bad">{alertText}</span> : limitsText}
        </p>
      </div>
      {purge !== undefined && purge.stalled > 0 && stalledItem && (
        <p className="break-keep text-sm text-attn">{`정리 지연: ${reasonText(stalledItem.last_error)}`}</p>
      )}
      {/* 제외 사유는 바 **아래**다(부분 실패를 뭉개지 않는다 -- 어느 작업이 왜). 줄 수가 건수만큼 달라 예약 높이
          안에 넣을 수 없지만, 사용자가 삭제를 **명시적으로 실행한** 뒤 한 번만 늘고 그때 행도 함께 사라진다. */}
      {r && r.skipped.length + skippedBatches.length > 0 && (
        // 사유별로 묶는다(사유 한 줄 + 개수 + 앞 3개 id) -- 대부분 제외되면 건마다 한 줄이 표를 한두 화면 아래로 밀었다.
        // 배치는 배치마다 한 줄(최대 10개 -- 서버 상한): 「배치 X: 사유 (작업 abc…)」. 자식 게이트 사유(끝나지 않은 작업·
        // 방금 끝남 등)면 문제가 된 자식 id 를 붙인다 -- 그 작업의 상세에서 취소하거나 잠시 뒤 다시 시도하면 된다.
        // id 는 상세 **링크**다(2026-10-10 검증 지적): 상세 URL 엔 전체 id 가 필요한데 보이는 건 12자이고, 그 자식은 대개
        // 불러온 범위 밖이며, 찾으려고 필터를 바꾸면 이 줄이 지워진다. 없는 요청(request_not_found)은 링크가 죽은 상세라
        // 글자로만 둔다.
        <div className="text-sm break-keep">
          {skippedGroups(r.skipped).map(([reason, ids]) => (
            <p key={reason} className="text-ink/70">
              {`${reasonText(reason)} (${ids.length}개: `}
              {ids.slice(0, 3).map((i, n) => (
                <span key={i}>
                  {n > 0 && ", "}
                  {reason === "request_not_found" ? i.slice(0, 12) : <RequestLink id={i} />}
                </span>
              ))}
              {`${ids.length > 3 ? ` 외 ${ids.length - 3}개` : ""})`}
            </p>
          ))}
          {skippedBatches.map((s) => (
            <p key={`batch-${s.batch_id}`} className="text-ink/70">
              {/* 서버 거절도 미리 판정과 같은 문구(blockText -- 상한 사유면 서버가 실은 limit·count 를 끼운다, 2026-11-19). */}
              {`배치 ${batchLabel(s.batch_id)}: ${blockText(s.reason, s, { server: true })}`}
              {typeof s.request_id === "string" && <>{" (작업 "}<RequestLink id={s.request_id} />{")"}</>}
            </p>
          ))}
        </div>
      )}
    </>
  );
}
