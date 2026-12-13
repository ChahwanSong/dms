// 배치 상세의 서버 응답 → 화면 모양(2026-11-16 상세 쪽 조회). 상세는 이제 머리(?view=summary)·항목 한 쪽(?view=items)·
// 대화상자의 1회 조회(?view=all·payloads)로 나눠 받는다 -- 항목 1만 개 배치를 2.5초마다 통째로(수 MiB) 받아 전 행을 다시
// 그리던 것이 화면이 멈춘 원인이었다(지도 map-batch-detail). 롤링 중 옛 파드는 view 를 모르고 옛 전체 응답(items 포함)을
// 주므로 여기서 그 items 로 같은 모양을 파생해 물러선다 -- 화면은 어느 파드의 응답인지 모른 채 한 모양만 본다.
import { readSummary, summaryTool } from "../../lib/toolSummary";
import type { Batch, BatchDirectTools, BatchItem, BatchItemsPage, BatchPayloadItem, BatchSummary } from "../../lib/types";

// 항목 종단 중 「실행되지 않은 것」(거부·실패·취소) -- 확인 창의 미실행 원인·direct 안내의 「미정」 제외가 같은 한 벌을 쓴다
// (서버 routes_batches._ITEM_NOT_RUN 의 거울). Stopped(일시중단으로 멈춤, 2026-12-12)는 종단이 아니다 -- 재시작하면 돈다.
export const ITEM_NOT_RUN = ["Rejected", "Failed", "Cancelled"];

// 배치의 failed_count 를 부르는 이름(2026-12-09, dms-k8s 77486025 이식 -- k8s d57 실증: 머리 「실패 2」, 사유 카드 「실패 1·거부 1」).
// 서버 failed_count 는 Failed + Rejected 다(BatchesRepository._recount·reset_failed_items, batch_cancel.record_item_terminal -- 자식을
// 만들기 전에 거부된 항목도 실패 1). 같은 화면의 사유 카드(BatchReasonSummary)는 실패와 거부를 따로 세므로 그 수를 「실패」라고만
// 부르면 둘이 어긋난다 -- 상세 머리·스케줄 회차 기록이 이 한 이름을 쓴다. dms-ssc 목록은 「진행」 머리 아래 숫자만 보이고 그 수를
// 「실패」라 부르지 않아 그대로 둔다(열 이름·칸 title 을 바꾸는 k8s B80 은 이식하지 않았다).
export const FAILED_COUNT_LABEL = "실패·거부";

export const BATCH_ITEMS_PAGE_SIZE = 100;

// 화면이 보는 머리: 집계 키가 늘 있다(옛 파드면 items 에서 파생). items 는 싣지 않는다 -- 항목은 쪽 조회가 따로 받는다(머리에
// 남겨 두면 누군가 다시 「전 항목」으로 읽는다: hasItems·firstPayload 를 거른 쪽에서 파생하면 검색 0건이 「항목 없음」이 된다).
export interface BatchHeader extends Batch {
  item_total: number;
  status_counts: Record<string, number>;
  first_payload: Record<string, unknown> | null;
  executing_count: number | null;
  direct_tools: BatchDirectTools | null;
}

// direct 안내 재료 -- 서버 summary 의 direct_tools 와 같은 규칙(서버 _preview_tool 과 summaryTool 은 같은 순서: 자식 잡의 도구
// job_tool 먼저, 없으면 미리보기 summary v2 의 tool). options.direct 가 명시 true 일 때만 센다(아니면 null = 말할 것 없음).
// undecided = 도구를 모르는데 아직 돌 수 있는 항목(거부·실패·취소로 끝난 항목은 앞으로도 돌지 않아 미정에 넣지 않는다).
export function directToolsOf(options: Record<string, unknown> | undefined,
                              items: BatchItem[]): BatchDirectTools | null {
  if (options?.direct !== true) return null;
  let toolsKnown = 0, nsync = 0, undecided = 0;
  for (const it of items) {
    const tool = summaryTool(readSummary(it.preview_summary), it.job_tool);
    if (tool !== null) { toolsKnown += 1; if (tool === "nsync") nsync += 1; }
    else if (!ITEM_NOT_RUN.includes(it.status)) undecided += 1;
  }
  return { tools_known: toolsKnown, nsync, undecided };
}

// 미리보기 단계로 돌아온 배치에서도 이미 실행 중인 자식(Materialized + 잡 Executing)은 끝까지 돈다 -- 배너 재료.
const executingOf = (items: BatchItem[]) =>
  items.filter((it) => it.status === "Materialized" && it.job_state === "Executing").length;

const isCount = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const toolsShape = (v: unknown): BatchDirectTools | null => {
  if (typeof v !== "object" || v === null) return null;
  const t = v as Record<string, unknown>;
  return isCount(t.tools_known) && isCount(t.nsync) && isCount(t.undecided)
    ? { tools_known: t.tools_known, nsync: t.nsync, undecided: t.undecided } : null;
};

export function headerOf(r: BatchSummary): BatchHeader {
  const { items, ...row } = r;
  if (isCount(r.item_total)) {
    return {
      ...row, item_total: r.item_total,
      status_counts: typeof r.status_counts === "object" && r.status_counts !== null ? r.status_counts : {},
      first_payload: typeof r.first_payload === "object" && r.first_payload !== null ? r.first_payload : null,
      // null = 서버가 세지 않았다(확인 단계가 아님) -- 0 으로 접지 않는다.
      executing_count: isCount(r.executing_count) ? r.executing_count : null,
      direct_tools: toolsShape(r.direct_tools),
    };
  }
  // 옛 파드(view 무시 → 옛 전체 응답): 지금까지 화면이 items 로 하던 계산을 그대로 한다. items 마저 없으면(있을 수 없는 모양)
  // 항목 수는 배치 행의 카운터(서버 _recount 가 행에서 다시 센 값)로 둔다 -- 0 을 지어내 「항목 없음」을 말하지 않는다.
  const list = Array.isArray(items) ? items : [];
  const counts: Record<string, number> = {};
  for (const it of list) counts[it.status] = (counts[it.status] ?? 0) + 1;
  return {
    ...row, item_total: Array.isArray(items) ? list.length : r.item_count, status_counts: counts,
    first_payload: list[0]?.payload ?? null,
    executing_count: executingOf(list),
    direct_tools: directToolsOf(r.options, list),
  };
}

// 쪽 조회 조건. status = 항목 status 정확 일치(null = 전체), q = 경로 부분 문자열(빈 글자 = 거르지 않음).
// reason(2026-12-09 사유 요약의 막대 클릭, dms-k8s 이식) = 항목 reason_code 정확 일치, REASON_NONE 은 사유 기록 없음, null·생략 = 전체.
export interface BatchItemsParams { page: number; q: string; status: string | null; reason?: string | null }

// 「사유 기록 없음(reason_code null)」 거르기의 표지 -- 서버 batch_reasons.REASON_NONE 의 거울(정상 사유 코드는 식별자라 「-」와 겹치지
// 않는다 -- 글자 그대로 「-」인 변조 행은 아래 reasonPickable 이 거르기에서 뺀다).
export const REASON_NONE = "-";
// 서버 view=items 의 reason 길이 상한(Query max_length 512) -- 넘는 값을 그대로 보내면 422 로 항목 목록이 굳는다.
export const REASON_PARAM_MAX = 512;
// 이 사유로 항목 목록을 거를 수 있는가(사유 요약의 막대가 누를 수 있는 행인지). ssc 는 거르기를 URL 이 아니라 화면 상태로 들어 주소를
// 읽는 판정(dms-k8s parseReason)은 없지만, 값이 서버로 가는 것은 같다 -- 서버가 그 코드 그대로 거를 수 없는 값은 거르지 않는다:
// 상한을 넘는 코드(DB 변조·아주 긴 복합 코드), 빈 코드(서버가 「거르지 않음」으로 읽어 칩과 목록이 어긋난다), 글자 그대로 「-」인
// 코드(서버가 REASON_NONE = 사유 기록 없음으로 읽어 누른 사유가 아닌 항목이 걸린다 -- DB 가 신뢰 경계라 변조 행이 있을 수 있다,
// 2026-12-09 리뷰). null = 사유 기록 없음(REASON_NONE 으로 보낸다).
export const reasonPickable = (code: string | null): boolean =>
  code === null || (code !== "" && code !== REASON_NONE && code.length <= REASON_PARAM_MAX);

// 서버 view=items 의 거르기와 같은 규칙(옛 파드 물러서기 전용): q 는 target·source·destination 의 부분 문자열(대소문자 구분 --
// 사용량 경로 검색과 같다), status 는 정확 일치. 문자열이 아닌 경로는 맞지 않는다(지어내지 않는다). reason 은 서버
// batch_reasons.reason_matches 와 같다(REASON_NONE = null, 그 밖 정확 일치).
export function itemMatches(it: BatchItem, q: string, status: string | null, reason: string | null = null): boolean {
  if (status !== null && it.status !== status) return false;
  if (reason !== null && (reason === REASON_NONE ? it.reason_code != null : it.reason_code !== reason)) return false;
  if (q === "") return true;
  return ["target", "source", "destination"].some((k) => {
    const v = it.payload?.[k];
    return typeof v === "string" && v.includes(q);
  });
}

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null;

// 사유 거르기를 모르는 파드(2026-12-09 이전 -- 롤링 배포의 짧은 창)가 reason 을 무시하고 준 쪽. 그 쪽은 사유로 거르지 않은 수·행이라
// 「사유: …」 칩 밑에 그대로 보이면 거짓이다 -- 쪽 하나만으로는 화면이 다시 거를 수도 없다(total 이 틀린다). 오류로 말하고 다음
// 폴링(새 파드)이 맞춘다.
export const REASON_FILTER_UNSUPPORTED = "이 서버는 아직 사유 거르기를 모릅니다 — 잠시 뒤 다시 보거나 사유 거르기를 지우세요";

export function pageOf(r: unknown, params: BatchItemsParams): BatchItemsPage {
  const o = isObj(r) ? r : {};
  const reason = params.reason ?? null;
  // 새 파드: 봉투(total·items). 사유로 거른 조회는 거르기 메아리(filters)의 reason 이 **보낸 값과 같아야** 믿는다(위 문구) -- 메아리
  // 자체가 없는 봉투(사유 거르기 이전 ssc 파드)도, 키는 있는데 값이 다른 봉투(파라미터를 떨군 채 reason:null 을 메아리하는 서버·
  // 프록시)도 거르지 않은 쪽이다. 서버 get_batch 는 받은 값을 그대로 메아리한다(2026-12-09 리뷰 -- 키만 보면 후자를 놓친다). 사유로
  // 거르지 않은 조회는 메아리 없이도 그대로 읽는다.
  if (isCount(o.total) && Array.isArray(o.items)) {
    const echo = isObj(o.filters) ? o.filters : {};
    if (reason !== null && echo.reason !== reason) throw new Error(REASON_FILTER_UNSUPPORTED);
    return o as unknown as BatchItemsPage;
  }
  // 옛 파드는 view 를 무시하고 전체 배치를 준다 -- 같은 규칙으로 거르고 자른다.
  if (!Array.isArray(o.items)) throw new Error("항목 목록을 읽지 못했습니다");
  const hits = (o.items as BatchItem[]).filter((it) => itemMatches(it, params.q, params.status, reason));
  const offset = (params.page - 1) * BATCH_ITEMS_PAGE_SIZE;
  return { total: hits.length, offset, limit: BATCH_ITEMS_PAGE_SIZE,
           items: hits.slice(offset, offset + BATCH_ITEMS_PAGE_SIZE) };
}

// ?view=payloads -- 옛 파드의 전체 응답도 items 가 (seq, payload, status) 를 품으므로 같은 자리에서 읽는다. 목록이 아니면
// 오류다: 빈 목록으로 접으면 현재 항목 CSV 가 「항목 없음」을, rm 겹침 즉답이 「겹침 없음」을 지어낸다.
export function payloadsOf(r: unknown): BatchPayloadItem[] {
  const items = typeof r === "object" && r !== null ? (r as { items?: unknown }).items : undefined;
  if (!Array.isArray(items)) throw new Error("항목 목록을 읽지 못했습니다");
  return items as BatchPayloadItem[];
}

// --- 사유 요약(?view=reasons, 2026-12-09 dms-k8s 이식 -- 서버 batch_reasons · BatchesRepository.reason_overview) ---
// 실패·거부·취소 항목의 reason_code 를 상태별로 센 그룹 + 실패 항목의 근거(항목이 Failed 로 끝날 때 남긴 failure_evidence, 근거가 없는
// 옛 항목은 자식 최신 잡 summary v2). 경로는 싣지 않는다.
export interface BatchReasonGroup { status: string; reason_code: string | null; count: number; seqs: number[] }
export interface BatchFailedDetail {
  // jobs_total = 자식 잡이 있는 Failed 항목 수, jobs_scanned = 실제로 살핀 수, jobs_read = 그중 summary v2 를 읽은 수.
  // errnos·ops 의 비율 분모는 jobs_read 다(읽지 못한 잡의 근거는 모름 -- 0 이 아니다).
  // 항목 근거(서버 batch_reasons 「항목 근거」): 항목이 Failed 로 끝날 때 남긴 근거는 상한 없이 전부 센다. 상한 cap 은 근거가 없는
  // 옛 항목(legacy_total -- 그 기능 전에 끝난 항목)에만 걸리고, legacy_scanned 는 그중 실제로 읽은 수, capped 는 「옛 항목 중 상한
  // 밖은 읽지 않았다」. legacy_* null = 옛 파드(롤링 배포 창 -- 그때 cap 은 실패 항목 전체에 걸린 상한이다).
  jobs_total: number; jobs_scanned: number; jobs_read: number; aborted: number;
  abort_ops: Record<string, number>; errnos: Record<string, number>; ops: Record<string, number>;
  tools: Record<string, number>; capped: boolean; cap: number;
  legacy_total: number | null; legacy_scanned: number | null;
}
export interface BatchReasons {
  item_total: number;
  status_counts: Record<string, number>;
  groups: BatchReasonGroup[];
  // 상태당 그룹 상한(group_cap)을 넘어 싣지 않은 그룹의 수·항목 수 -- 지우지 않고 말한다.
  groups_omitted: Record<string, { groups: number; count: number }>;
  group_cap: number;
  failed_detail: BatchFailedDetail | null;
}

// 수 칸 판정: 0 이상 유한수(서버 값 불신 -- 음수는 수가 아니다). 위 isCount 는 머리(headerOf)의 옛 판정이라 음수를 막지 않는다 -- 머리의
// 동작을 바꾸지 않으려고 사유 요약은 따로 둔다(dms-k8s 는 isCount 자체가 0 이상이다).
const isTally = (v: unknown): v is number => isCount(v) && v >= 0;
const isInt = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v);
// 0 이상 정수 또는 null(키 없음·이상한 값 -- 모름; 0 을 지어내지 않는다).
const countOrNull = (v: unknown): number | null => (isTally(v) && Number.isInteger(v) ? v : null);
// {키: 0 이상 정수} 만 남긴다(서버 값 불신 -- 이상한 칸은 빼고 지어내지 않는다).
const countMap = (v: unknown): Record<string, number> => {
  if (!isObj(v)) return {};
  return Object.fromEntries(Object.entries(v).filter((e): e is [string, number] => isTally(e[1]) && Number.isInteger(e[1])));
};
const groupOf = (v: unknown): BatchReasonGroup[] => {
  if (!isObj(v) || typeof v.status !== "string" || !isTally(v.count)) return [];
  const code = v.reason_code;
  if (code !== null && typeof code !== "string") return [];
  return [{ status: v.status, reason_code: code, count: v.count,
            seqs: Array.isArray(v.seqs) ? v.seqs.filter(isInt) : [] }];
};
const detailOf = (v: unknown): BatchFailedDetail | null => {
  if (!isObj(v)) return null;
  const { jobs_total: total, jobs_scanned: scanned, jobs_read: read, aborted, cap } = v;
  if (!isTally(total) || !isTally(scanned) || !isTally(read) || !isTally(aborted) || !isTally(cap)) return null;
  return { jobs_total: total, jobs_scanned: scanned, jobs_read: read, aborted, cap, capped: v.capped === true,
           abort_ops: countMap(v.abort_ops), errnos: countMap(v.errnos), ops: countMap(v.ops), tools: countMap(v.tools),
           legacy_total: countOrNull(v.legacy_total), legacy_scanned: countOrNull(v.legacy_scanned) };
};

// ?view=reasons 응답 → 화면 모양. 사유 요약 모양이 아니면 null: 2026-11-16 이전 파드는 view 를 무시하고 전체 배치 응답을 주고, 직전
// 파드는 422(view 패턴 밖)를 준다 -- 둘 다 롤링 배포의 짧은 창이라 카드를 그리지 않는다(항목 목록의 상태 칩·사유 칸이 그대로 말한다).
export function reasonsOf(r: unknown): BatchReasons | null {
  if (!isObj(r) || !isTally(r.item_total) || !Array.isArray(r.groups) || "batch_id" in r) return null;
  const omitted: Record<string, { groups: number; count: number }> = {};
  if (isObj(r.groups_omitted)) {
    for (const [k, v] of Object.entries(r.groups_omitted)) {
      if (isObj(v) && isTally(v.groups) && isTally(v.count)) omitted[k] = { groups: v.groups, count: v.count };
    }
  }
  return {
    item_total: r.item_total, status_counts: countMap(r.status_counts), groups: r.groups.flatMap(groupOf),
    groups_omitted: omitted, group_cap: isTally(r.group_cap) ? r.group_cap : 0, failed_detail: detailOf(r.failed_detail),
  };
}
