// 배치 사유 요약(2026-12-09 사용자 요청 「진행중이거나 완료된 배치작업 안에 실패/거부/취소된 항목들의 사유를 분류해서 모아서 예쁘게
// summary 및 visualization」). 실제 배치(1316 항목 중 Failed 237 -- destination_full 163·tool_aborted 61 …)에서 운영자가 항목을
// 하나씩 열어 사유를 손으로 모아야 했다. 재료는 서버 ?view=reasons(batch_reasons -- 집계만, 경로 없음) 하나다.
//
// 모양(dataviz 규칙):
//  - 머리 = 상태별 수 타일(성공·실패·거부·취소·(있으면)중단·진행 중 -- 수 + 전체 대비 %) + 얇은 분할 막대(8px, 조각 사이 2px 틈, 조각마다 마우스
//    툴팁, 막대 전체의 접근 이름이 모든 조각의 수·비율을 말한다). 타일이 범례다(색 견본 + 상태 아이콘 + 라벨 -- 색만으로 가르지 않는다).
//  - 상태(실패·거부·취소)마다 사유 순위 가로 막대: 한 차트 = 한 색(그 상태의 채움), 10px·끝 4px 둥글게·바닥 쪽 각지게, 막대 길이 =
//    그 상태 안의 비율. 행 전체가 버튼(맞히기 쉬운 크기)이고 마우스·포커스 툴팁이 전체 사유 문장·코드·예시 항목을 보인다 -- 툴팁은
//    더할 뿐 가리지 않는다(수·비율은 행에, 같은 내용은 「표로 보기」에). 누르면 항목 목록이 그 상태 + 사유로 걸리고 목록으로 스크롤.
//  - 접고 펼치기(2026-12-15 사용자 요청 「실패/거부/취소사유는 디테일한 것들은 접어놓고 펼칠수있게」): 카드는 수 타일·분할 막대와 상태마다
//    **한 줄**(수 · 사유 가짓수 · 가장 많은 사유)만 보이고, 그 줄을 누르면 사유 막대가, 그 안의 「실패 근거」를 누르면 오류 분포가
//    열린다. 사유 거르기가 걸려 있으면(막대를 눌렀거나 그 주소로 왔다) 그 상태는 펼친 채로 시작한다 -- 무엇으로 걸렸는지 보여야 한다.
//  - 실패 근거: 실패 잡 summary(v2)의 errno 분포(잡 수 -- 잡 하나는 같은 errno 를 한 번만), 중단 수·중단 연산, 실패 연산·도구, 분모 각주.
//  - 글자는 늘 글자 토큰(ink·muted) -- 상태색은 막대·견본·아이콘에만. 색은 tailwind 토큰만(화면은 hex 를 모른다 -- theme.test). 포탈엔
//    다크 모드가 없다(토큰이 생기면 같이 따른다).
// 상태 채움 검증(dataviz validate_palette, light): ok·bad·warn·muted·busy 는 띠 PASS, warn 은 대비 2.05:1(relief -- 라벨·표 보기),
// 성공·실패의 적록 색약 ΔE 6.7 은 6~8 하한대라 2px 틈 + 아이콘 + 라벨이 함께 간다(합법 조건), 취소의 회색(채도 0)은 일부러 중립이다.
// attn 은 bad 와 정상 시각 ΔE 6.1 이라 채움에서 뺐고, 아이콘에도 쓰지 않는다(attn 은 「운영자 행동 필요」 하나의 색 -- 머리 배지
// 「확인 대기」와 같은 앰버가 「거부」 아이콘에 오면 행동 필요로 읽힌다, 2026-12-09 리뷰). 거부 아이콘은 warn 의 어두운 단계 warnink.
// 중단(stopped, 2026-12-12)은 보라: 나머지 다섯 채움과의 최소 ΔE 가 적록 색약 13.0·정상 시각 19.2(busy), 흰 바탕 4.23:1(tailwind.config).
// 이 요약의 상태색은 **분할 막대 조각을 가르는 한 벌**이라 항목 목록 StatusPill(jobState.pillVariant -- 거부·취소 빨강, 대기 회색)과
// 다르다: 붙은 조각인 실패·거부·취소가 한 빨강이면 막대에서 갈리지 않는다. 그래서 색만으로 상태를 말하지 않고 늘 라벨·아이콘이
// 함께 가며, 카드 안에 「색은 이 요약의 구분용」이라고 적는다(LEGEND_NOTE).
import { useEffect, useId, useLayoutEffect, useMemo, useState, type ReactNode } from "react";
import { Ban, CheckCircle2, ChevronRight, CircleHelp, Hourglass, MinusCircle, PauseCircle, XCircle, type LucideIcon } from "lucide-react";
import { Card } from "../../components/ui/Card";
import { Segmented } from "../../components/ui/Segmented";
import { HoverTip, useHoverAnchor } from "../../components/ui/HoverTip";
import { reasonText } from "../../lib/api";
import { n0 } from "../../lib/format";
import { errnoName, errnoText, opLabel } from "../../lib/toolSummary";
import { useBatchReasons } from "./useBatches";
import { REASON_NONE, type BatchFailedDetail, type BatchReasonGroup, type BatchReasons } from "./batchView";

// 상태 구성(분할 막대·타일)의 조각. 진행 중 = 아직 끝나지 않은 항목(Queued·Materialized). 순서 = 막대의 순서: 실패와 거부를 붙이되
// 거부는 노랑(warn)이라 빨강과 정상 시각 ΔE 가 넉넉하다(검증기 22 이상). icon 은 그 상태의 3:1 이상 토큰(비글자 그래픽 대비) --
// warn 자체는 2.05:1 이라 같은 계열의 어두운 단계 warnink(4.77:1)를 쓴다(attn 재사용 금지 -- 위 머리 주석).
export interface StatusPart {
  key: string; label: string; statuses: readonly string[]; icon: LucideIcon; fill: string; iconCls: string;
}
export const STATUS_PARTS: readonly StatusPart[] = [
  { key: "Succeeded", label: "성공", statuses: ["Succeeded"], icon: CheckCircle2, fill: "bg-ok", iconCls: "text-ok" },
  { key: "Failed", label: "실패", statuses: ["Failed"], icon: XCircle, fill: "bg-bad", iconCls: "text-bad" },
  { key: "Rejected", label: "거부", statuses: ["Rejected"], icon: Ban, fill: "bg-warn", iconCls: "text-warnink" },
  { key: "Cancelled", label: "취소", statuses: ["Cancelled"], icon: MinusCircle, fill: "bg-muted", iconCls: "text-muted" },
  // 일시중단으로 멈춘 항목(2026-12-12) -- 실패가 아니라 아래 사유 막대(REASON_PARTS)에는 넣지 않는다(재시작하면 다시 돈다).
  { key: "Stopped", label: "중단", statuses: ["Stopped"], icon: PauseCircle, fill: "bg-stopped", iconCls: "text-stopped" },
  { key: "Active", label: "진행 중", statuses: ["Queued", "Materialized"], icon: Hourglass, fill: "bg-busy",
    iconCls: "text-busy" },
];
// 사유를 세는 상태(서버 batch_reasons.REASON_STATUSES 의 거울 -- 그리는 순서도 같다).
const REASON_PARTS = STATUS_PARTS.filter((p) => p.key === "Failed" || p.key === "Rejected" || p.key === "Cancelled");
// 알려진 상태 밖(DB 변조·새 상태)의 항목 -- 합이 전체와 어긋나면 그 차이를 「기타 상태」 조각으로 말한다(지우지 않는다).
const OTHER_PART: StatusPart = { key: "Other", label: "기타 상태", statuses: [], icon: CircleHelp, fill: "bg-line",
                                 iconCls: "text-muted" };

/** 비율 글자 -- 분모 0 은 「—」(0/0 은 0% 가 아니다), 0 은 「0%」(정상값), 아주 작으면 「<0.1%」(0 처럼 보이지 않게). */
export function pctText(n: number, total: number): string {
  if (total <= 0) return "—";
  if (n === 0) return "0%";
  const p = (n / total) * 100;
  if (p < 0.1) return "<0.1%";
  if (p > 99.9 && n < total) return ">99.9%";
  return `${p.toFixed(1).replace(/\.0$/, "")}%`;
}

/** 짧은 사유 -- 사유 문장의 「 — 」 앞(조치 안내를 뺀 사실, k8sTerms.shortReasonText 와 같은 방식 -- 그 모듈은 dms-k8s 전용이라
 *  가져오지 않는다). null = 사유 기록 없음. 모르는 코드는 reasonText 가 원문을 보인다(사유 코드를 새로 만들지 않는다). */
export function shortReason(code: string | null): string {
  return code === null ? "사유 기록 없음" : reasonText(code).split(" — ")[0];
}

// 막대 길이(%) -- 0 이 아닌 값은 최소 1.5%(극소값이 픽셀 0 으로 사라지면 「없음」으로 거짓말한다 -- BarChart MIN_PCT 와 같은 이유),
// 최대 100%(서버는 키마다 잡 수 ≤ jobs_read 로 내지만 -- batch_reasons._fold -- 옛 파드·변조 값이 칸 밖으로 넘치지 않게).
const barPct = (n: number, total: number): number =>
  (n <= 0 || total <= 0 ? 0 : Math.min(100, Math.max(1.5, (n / total) * 100)));

// batchStatus(2026-12-12): 일시중단된 배치(Paused)에서 남은 항목은 도는 것이 없다 -- 「진행 중」이 아니라 「대기」라고 부른다. 「중단」
// 조각은 있을 때만 낸다: 일시중단한 적 없는 배치(대부분)의 요약에 늘 0인 타일이 하나 더 서지 않게.
export function statusPartsOf(r: BatchReasons, batchStatus?: string): { part: StatusPart; count: number }[] {
  const rows = STATUS_PARTS.map((part) => ({
    part: part.key === "Active" && batchStatus === "Paused" ? { ...part, label: "대기" } : part,
    count: part.statuses.reduce((acc, s) => acc + (r.status_counts[s] ?? 0), 0) }))
    .filter((x) => x.part.key !== "Stopped" || x.count > 0);
  const known = rows.reduce((acc, x) => acc + x.count, 0);
  if (r.item_total > known) rows.push({ part: OTHER_PART, count: r.item_total - known });
  return rows;
}

// 사유를 세는 항목(실패·거부·취소)의 수. 「실행되지 않은 항목」이 아니다 -- Failed 에는 도구가 돌다 멈춘 실행 실패(destination_full·
// tool_aborted -- 일부 파일이 이미 복사·삭제됐을 수 있다)도 들어 있다(toolSummary 의 「시작 전 사유」만 「데이터는 바뀌지 않았다」고
// 말한다). batchView.ITEM_NOT_RUN 은 확인 창(미리보기 단계)의 뜻이라 이 카드의 문구로 옮기지 않는다(2026-12-09 리뷰).
export const reasonItemCount = (r: BatchReasons): number =>
  REASON_PARTS.reduce((acc, p) => acc + (r.status_counts[p.key] ?? 0), 0);

// 사유 그룹의 식별 키 -- 사유 기록 없음(null)과 어떤 사유 코드(변조 행의 「-」·빈 글자 포함)도 겹치지 않는다. 툴팁 앵커·목록 key 가
// 배열 순번이 아니라 이 키를 쓴다(폴링으로 순위가 바뀌면 순번이 다른 사유를 가리킨다 -- 2026-12-09 리뷰).
const groupKey = (g: BatchReasonGroup): string => (g.reason_code === null ? "none" : `code:${g.reason_code}`);

// 이 요약의 색이 항목 목록의 상태 표시(StatusPill)와 다르다는 각주(위 머리 주석) -- 색만 보고 목록의 같은 색 pill 을 찾지 않게.
const LEGEND_NOTE = "색은 이 요약 안의 상태 구분용입니다 — 아래 항목 목록의 상태 표시 색과 다릅니다";
// 표 보기의 비율 각주 -- 소수 한 자리로 하나씩 반올림한다(한 상태 안의 합을 억지로 100.0% 에 맞추면 어떤 행은 반올림이 틀린다).
const ROUNDING_NOTE = "비율은 소수 한 자리로 반올림해, 한 상태 안의 합이 100%와 조금 다를 수 있습니다";

// errno 분포 키 → 라벨. 「other」 = 상위 키 밖을 서버가 접은 것(batch_reasons.DETAIL_KEY_CAP).
function errnoLabel(key: string): { main: string; sub: string | null } {
  if (key === "other") return { main: "기타 오류", sub: "많은 순 상위 밖" };
  const n = Number(key);
  if (!Number.isInteger(n)) return { main: key, sub: null };
  const name = errnoName(n);
  return { main: errnoText(n), sub: name === null ? `errno ${n}` : `${name} · errno ${n}` };
}
// 연산·도구 이름 → 라벨(unknown = 서버가 이름으로 읽지 못한 값).
const opText = (op: string): string => (op === "unknown" ? "알 수 없음" : opLabel(op));
const ABORT_OP_TEXT: Record<string, string> = { write: "쓰기 중", read: "읽기 중", other: "기타", unknown: "알 수 없음" };
const abortOpText = (op: string): string =>
  (Object.prototype.hasOwnProperty.call(ABORT_OP_TEXT, op) ? ABORT_OP_TEXT[op] : op);
const toolText = (t: string): string => (t === "unknown" ? "알 수 없음" : t === "other" ? "기타" : t);
const entries = (m: Record<string, number>): [string, number][] =>
  Object.entries(m).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
const listText = (m: Record<string, number>, label: (k: string) => string): string =>
  entries(m).map(([k, n]) => `${label(k)} ${n0(n)}`).join(" · ");

type View = "chart" | "table";
const VIEW_OPTIONS: readonly { value: View; label: string }[] = [
  { value: "chart", label: "차트" }, { value: "table", label: "표로 보기" }];

export function BatchReasonSummary({ batchId, batchStatus, activeStatus, activeReason, onPick, onClear }: {
  batchId: string;
  batchStatus: string | undefined;
  // 지금 항목 목록에 걸린 거르기(주소 ?status=&reason=) -- 같은 행을 「눌림」으로 보인다.
  activeStatus: string | null;
  activeReason: string | null;
  // 행을 누름 = 항목 목록을 이 상태 + 사유로(reason null = 사유 기록 없음).
  onPick: (status: string, reason: string | null) => void;
  // 눌린 행을 다시 누름 = 사유 거르기만 푼다(상태 거르기는 남는다 -- 항목 카드의 사유 칩 ✕ 와 같다). 행은 aria-pressed 토글이다.
  onClear: () => void;
}) {
  const q = useBatchReasons(batchId, batchStatus);
  const [view, setView] = useState<View>("chart");
  // 펼친 구획: 상태 키(Failed·Rejected·Cancelled)와 실패 근거(EVIDENCE). 폴링으로 수가 바뀌어도 그대로다.
  const [openKeys, setOpenKeys] = useState<ReadonlySet<string>>(() => new Set());
  const filteredStatus = activeReason === null ? null : activeStatus;
  useEffect(() => {
    if (filteredStatus !== null) setOpenKeys((cur) => (cur.has(filteredStatus) ? cur : new Set([...cur, filteredStatus])));
  }, [filteredStatus]);
  const toggle = (key: string) => setOpenKeys((cur) => {
    const next = new Set(cur);
    if (!next.delete(key)) next.add(key);
    return next;
  });
  const titleId = useId();
  const data = q.data ?? null;
  if (data === null) return null;            // 불러오는 중·옛 파드(422·전체 응답) -- 항목 표의 상태 칩이 그대로 말한다
  const counted = reasonItemCount(data);
  if (counted === 0) return null;            // 실패·거부·취소가 없으면 그리지 않는다(0 은 정상값 -- 말할 사유가 없다)
  const shownKeys = REASON_PARTS.filter((p) => (data.status_counts[p.key] ?? 0) > 0).map((p) => p.key);
  const allKeys = shownKeys.includes("Failed") && data.failed_detail !== null ? [...shownKeys, EVIDENCE] : shownKeys;
  const allOpen = allKeys.every((k) => openKeys.has(k));
  return (
    <Card role="region" aria-labelledby={titleId}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={titleId} className="font-medium">실패·거부·취소 사유</h2>
        <div className="flex flex-wrap items-center gap-2">
          {view === "chart" && (
            <button type="button" onClick={() => setOpenKeys(new Set(allOpen ? [] : allKeys))}
                    className="rounded-lg px-2 py-1 text-xs text-accent hover:bg-panel focus-visible:outline-none focus-visible:ring-2
                               focus-visible:ring-accent">{allOpen ? "모두 접기" : "모두 펼치기"}</button>)}
          <Segmented label="사유 요약 보기" options={VIEW_OPTIONS} value={view} onChange={setView} />
        </div>
      </div>
      <p className="mt-1 text-sm text-muted">
        {`실패·거부·취소 항목 ${n0(counted)}개 — 전체 ${n0(data.item_total)}개의 ${pctText(counted, data.item_total)}`}
      </p>
      <StatusOverview r={data} batchStatus={batchStatus} />
      {view === "chart" ? (
        <div className="mt-3 divide-y divide-line border-y border-line">
          {REASON_PARTS.map((part) => (
            <ReasonChart key={part.key} part={part} r={data} activeStatus={activeStatus} activeReason={activeReason}
                         openKeys={openKeys} onToggle={toggle} onPick={onPick} onClear={onClear} />))}
        </div>
      ) : <ReasonTable r={data} />}
    </Card>
  );
}

// 펼침 상태 키 -- 실패 근거(상태 이름과 겹치지 않는다).
const EVIDENCE = "evidence";

// 접고 펼치는 한 줄(WAI-ARIA disclosure). 접힌 본문은 그리지 않되 감싼 칸은 늘 있다(aria-controls 가 가리키는 것이 있게).
function Disclosure({ open, onToggle, summary, className = "", children }: {
  open: boolean; onToggle: () => void; summary: ReactNode; className?: string; children: ReactNode;
}) {
  const id = useId();
  return (<>
    <button type="button" aria-expanded={open} aria-controls={id} onClick={onToggle}
            className={`flex w-full items-center gap-2 rounded-lg text-left hover:bg-panel focus-visible:outline-none focus-visible:ring-2
                        focus-visible:ring-accent ${className}`}>
      <ChevronRight aria-hidden className={`h-4 w-4 shrink-0 text-muted motion-safe:transition-transform ${open ? "rotate-90" : ""}`} />
      {summary}
    </button>
    <div id={id} hidden={!open}>{open && children}</div>
  </>);
}

// --- 머리: 상태별 타일 + 얇은 분할 막대 ---
function StatusOverview({ r, batchStatus }: { r: BatchReasons; batchStatus: string | undefined }) {
  const parts = statusPartsOf(r, batchStatus);
  const tip = useHoverAnchor<string>();
  const shown = parts.filter((x) => x.count > 0);
  const label = `항목 상태 구성: ${parts.map((x) =>
    `${x.part.label} ${n0(x.count)}개(${pctText(x.count, r.item_total)})`).join(", ")}`;
  const active = shown.find((x) => x.part.key === tip.active?.key);
  return (
    <div className="mt-3">
      <ul className={`grid grid-cols-2 gap-2 sm:grid-cols-3 ${parts.length > 5 ? "lg:grid-cols-6" : "lg:grid-cols-5"}`} aria-label="상태별 항목 수">
        {parts.map(({ part, count }) => {
          const Icon = part.icon;
          return (
            <li key={part.key} className="min-w-0 rounded-lg border border-line px-3 py-2">
              <div className="flex items-center gap-1.5 text-xs text-muted">
                <span aria-hidden className={`h-2.5 w-2.5 shrink-0 rounded-sm ${part.fill}`} />
                <Icon aria-hidden className={`h-3.5 w-3.5 shrink-0 ${part.iconCls}`} />
                <span className="truncate">{part.label}</span>
              </div>
              <div className="mt-0.5 flex flex-wrap items-baseline gap-x-1.5">
                <span className="text-lg font-semibold text-ink">{n0(count)}</span>
                <span className="text-xs text-muted">{pctText(count, r.item_total)}</span>
              </div>
            </li>
          );
        })}
      </ul>
      {/* 얇은 분할 막대(dataviz 「Segmented bar -- thin」): 8px, 조각마다 둥근 끝, 글자 없음, 조각 사이 2px 틈(gap-0.5). 조각은
          탭 정지가 아니다 -- 같은 수·비율을 위 타일(범례)과 막대 전체의 접근 이름이 말한다. 극소 조각은 최소 4px. 마우스 툴팁의
          맞히기 상자는 조각마다 24px 높이(h-6)이고 8px 막대는 그 가운데에 그린다(dataviz 「hit target 은 표식보다 크게」 -- 8px 띠는
          맞히기 어렵다, 2026-12-09 리뷰). 올린 조각은 살짝 옅어진다(반응을 보인다). */}
      {r.item_total > 0 && (
        <div role="img" aria-label={label} className="mt-2 flex h-6 w-full items-center gap-0.5">
          {shown.map(({ part, count }) => (
            <div key={part.key} {...tip.bind(part.key)} className="flex h-full min-w-1 items-center"
                 style={{ flexGrow: count, flexBasis: 0 }}>
              <div className={`h-2 w-full rounded-full ${part.fill} ${
                tip.active?.key === part.key ? "opacity-80" : ""}`} />
            </div>
          ))}
        </div>
      )}
      <p className="mt-1 text-xs text-muted">{LEGEND_NOTE}</p>
      {tip.active && active && (
        <HoverTip anchor={tip.active.rect} onClose={tip.close}>
          <p><strong className="font-semibold">{`${n0(active.count)}개 · ${pctText(active.count, r.item_total)}`}</strong></p>
          <p className="text-muted">{active.part.label}</p>
        </HoverTip>
      )}
    </div>
  );
}

// --- 상태 하나: 접힌 한 줄(수 · 사유 가짓수 · 가장 많은 사유) → 펼치면 사유 순위 막대 ---
function ReasonChart({ part, r, activeStatus, activeReason, openKeys, onToggle, onPick, onClear }: {
  part: StatusPart; r: BatchReasons; activeStatus: string | null; activeReason: string | null;
  openKeys: ReadonlySet<string>; onToggle: (key: string) => void;
  onPick: (status: string, reason: string | null) => void; onClear: () => void;
}) {
  const total = r.status_counts[part.key] ?? 0;
  const groups = useMemo(() => r.groups.filter((g) => g.status === part.key), [r.groups, part.key]);
  // 툴팁 앵커는 사유 키(groupKey)로 잡는다. 툴팁 자리는 열 때 잰 행의 화면 사각형이라, 폴링으로 순위가 바뀌어 행이 움직이면 닫는다
  // (같은 자리에 다른 사유의 툴팁이 남지 않게 -- 다시 올리거나 포커스하면 새 자리에서 연다). 순위가 그대로면 수만 새로 보인다.
  const tip = useHoverAnchor<string>();
  const order = groups.map(groupKey).join("\n");
  const closeTip = tip.close;
  useLayoutEffect(() => { closeTip(); }, [order, closeTip]);
  const descBase = useId();
  if (total === 0) return null;
  const omitted = r.groups_omitted[part.key];
  const Icon = part.icon;
  const kinds = groups.length + (omitted?.groups ?? 0);
  const activeGroup = tip.active === null ? undefined : groups.find((g) => groupKey(g) === tip.active?.key);
  const activePressed = activeGroup !== undefined && isPressed(activeGroup, part.key, activeStatus, activeReason);
  const open = openKeys.has(part.key);
  const top = groups[0];
  return (
    <section aria-label={`${part.label} 사유`}>
      {/* 접힌 줄의 「가장 많은 사유」는 펼치면 첫 막대가 되므로 펼친 동안은 뺀다(같은 문장을 두 번 말하지 않게). */}
      <Disclosure open={open} onToggle={() => onToggle(part.key)} className="px-2 py-2.5" summary={(
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-0.5 text-sm">
          <span className="flex shrink-0 items-center gap-1.5 font-semibold text-ink">
            <span aria-hidden className={`h-2.5 w-2.5 rounded-sm ${part.fill}`} />
            <Icon aria-hidden className={`h-4 w-4 ${part.iconCls}`} />
            {`${part.label} ${n0(total)}개`}
          </span>
          <span className="shrink-0 text-muted">{`사유 ${n0(kinds)}가지`}</span>
          {!open && top !== undefined && (
            // 좁은 화면에선 다음 줄로 내려 한 줄로 자른다(전체는 펼치면 나온다).
            <span className="min-w-0 basis-full truncate text-muted sm:flex-1 sm:basis-0">
              {`${kinds > 1 ? "가장 많은 사유: " : ""}${shortReason(top.reason_code)}${
                kinds > 1 ? ` (${n0(top.count)}개 · ${pctText(top.count, total)})` : ""}`}
            </span>)}
        </span>)}>
        {/* 폭 상한(max-w-4xl): 넓은 화면(본문 1440)에서 행이 1200px 로 늘면 사유 글자와 수가 화면 양 끝으로 갈라져 한 행으로 읽히지
            않는다(2026-12-09 하네스 스크린숏 확인). 타일·분할 막대는 카드 폭 그대로. */}
        <div className="max-w-4xl pb-3 pl-6">
          <p className="px-2 text-xs text-muted">사유를 누르면 아래 항목 목록이 그 사유로 걸러집니다</p>
          <ul className="mt-1 space-y-0.5">
            {groups.map((g, i) => {
              const pressed = isPressed(g, part.key, activeStatus, activeReason);
              const short = shortReason(g.reason_code);
              // 눌린 행을 다시 누르면 사유 거르기만 푼다(aria-pressed 토글 -- 상태 거르기는 남는다).
              const action = pressed ? "사유 거르기 풀기" : "항목 목록을 이 사유로 거르기";
              return (
                <li key={groupKey(g)}>
                  <button type="button" {...tip.bind(groupKey(g))}
                          onClick={() => (pressed ? onClear() : onPick(part.key, g.reason_code))}
                          aria-pressed={pressed} aria-describedby={`${descBase}-${i}`}
                          aria-label={`${short} ${n0(g.count)}개(${part.label}의 ${pctText(g.count, total)}) — ${action}`}
                          className={`w-full rounded-lg px-2 py-1.5 text-left hover:bg-panel focus-visible:outline-none
                                      focus-visible:ring-2 focus-visible:ring-accent ${pressed ? "bg-panel" : ""}`}>
                    <span className="flex items-baseline justify-between gap-3 text-sm">
                      <span className={`min-w-0 break-words text-ink ${pressed ? "font-semibold" : ""}`}>{short}</span>
                      <span className="shrink-0 whitespace-nowrap tabular-nums">
                        <span className="font-semibold text-ink">{n0(g.count)}</span>
                        <span className="ml-1.5 text-xs text-muted">{pctText(g.count, total)}</span>
                      </span>
                    </span>
                    <span aria-hidden className="mt-1 block h-2.5 w-full">
                      <span className={`block h-full rounded-r ${part.fill}`} style={{ width: `${barPct(g.count, total)}%` }} />
                    </span>
                  </button>
                  <span id={`${descBase}-${i}`} hidden>{reasonTip(g)}</span>
                </li>
              );
            })}
          </ul>
          {omitted && (
            <p className="mt-1 px-2 text-xs text-muted">
              {`그 밖의 사유 ${n0(omitted.groups)}가지(항목 ${n0(omitted.count)}개)는 싣지 않았습니다 — 많은 순 상위 ${n0(r.group_cap)}가지만`}
            </p>
          )}
          {part.key === "Failed" && r.failed_detail !== null && (
            <FailedEvidence d={r.failed_detail} failed={total} open={openKeys.has(EVIDENCE)} onToggle={() => onToggle(EVIDENCE)} />
          )}
        </div>
      </Disclosure>
      {tip.active && activeGroup && (
        <HoverTip anchor={tip.active.rect} onClose={tip.close}>
          <div className="max-w-xs">
          <p><strong className="font-semibold">
            {`${n0(activeGroup.count)}개 · ${part.label}의 ${pctText(activeGroup.count, total)} · 전체의 ${
              pctText(activeGroup.count, r.item_total)}`}
          </strong></p>
          <p className="mt-0.5">{activeGroup.reason_code === null ? "사유 기록 없음" : reasonText(activeGroup.reason_code)}</p>
          {activeGroup.reason_code !== null && <p className="mt-0.5 font-mono text-muted">{activeGroup.reason_code}</p>}
          {activeGroup.seqs.length > 0 && (
            <p className="mt-0.5 text-muted">{`예: 항목 ${activeGroup.seqs.join(", ")}`}</p>)}
          <p className="mt-0.5 text-muted">
            {activePressed ? "다시 누르면 사유 거르기를 풉니다" : "누르면 아래 항목 목록을 이 사유로 거릅니다"}
          </p>
          </div>
        </HoverTip>
      )}
    </section>
  );
}

// 행이 지금 항목 목록에 걸린 거르기(주소 ?status=&reason=)와 같은가.
function isPressed(g: BatchReasonGroup, status: string, activeStatus: string | null, activeReason: string | null): boolean {
  return activeStatus === status && activeReason === (g.reason_code ?? REASON_NONE);
}

// 스크린 리더의 설명(aria-describedby) -- 마우스 툴팁과 같은 사실(전체 문장·코드·예시 항목).
function reasonTip(g: BatchReasonGroup): string {
  const parts = [g.reason_code === null ? "사유 기록 없음" : reasonText(g.reason_code)];
  if (g.reason_code !== null) parts.push(`코드 ${g.reason_code}`);
  if (g.seqs.length > 0) parts.push(`예: 항목 ${g.seqs.join(", ")}`);
  return parts.join(" · ");
}

// --- 실패 근거(실패 잡의 결과 요약 v2) ---
// 상한 각주(2026-12-09 항목 근거): 서버는 항목이 Failed 로 끝날 때 남긴 근거를 상한 없이 전부 세고, 상한은 근거가 없는 옛 항목(그
// 기능 전에 끝난 항목 -- legacy_total)에만 건다. 그래서 「가장 최근 N개만」은 옛 항목의 말이다. legacy_* 가 없으면(null -- 롤링 배포 중
// 옛 파드) 그 파드의 뜻 그대로 실패 항목 전체에 걸린 상한으로 말한다.
function cappedNote(d: BatchFailedDetail): string {
  if (!d.capped) return "";
  if (d.legacy_total === null || d.legacy_scanned === null) {
    return ` · 그중 가장 최근 ${n0(d.jobs_scanned)}개만 살폈습니다(상한 ${n0(d.cap)})`;
  }
  return ` · 그중 근거가 저장되기 전에 끝난 옛 항목 ${n0(d.legacy_total)}개는 가장 최근 ${n0(d.legacy_scanned)}개만 `
    + `살폈습니다(옛 항목 상한 ${n0(d.cap)})`;
}

function evidenceNote(d: BatchFailedDetail, failed: number): string {
  const base = `Failed 항목 ${n0(failed)}개 중 잡이 있는 ${n0(d.jobs_total)}개`;
  return `${base}${cappedNote(d)} · 결과 요약을 읽은 ${n0(d.jobs_read)}개 기준 — 잡 하나가 여러 오류를 가질 수 있어 비율의 합은 `
    + "100%를 넘을 수 있습니다";
}

// 실패 근거가 비었을 때의 한 줄(차트·표 보기 공용) -- 잡이 없음 · 읽은 요약 없음(0% 를 지어내지 않는다). 그 밖은 null.
function evidenceEmpty(d: BatchFailedDetail): string | null {
  if (d.jobs_total === 0) return "실패 항목에 실행된 잡이 없어 결과 요약이 없습니다.";
  if (d.jobs_read === 0) return `잡 ${n0(d.jobs_scanned)}개를 살폈지만 읽을 수 있는 결과 요약이 없습니다(요약 없음·옛 형식).`;
  return null;
}
const NO_ERRNO = "결과 요약에 기록된 오류 번호(errno)가 없습니다.";

// 실패 근거의 중단·연산·도구 -- 차트 보기 FailedEvidence 의 dl·도구 줄과 같은 사실을 표 보기의 행으로(표로 바꿔도 사라지지 않게,
// 2026-12-09 리뷰). 중단·연산은 읽은 요약에서만 나온다(jobs_read 0 이면 모름 -- 행을 만들지 않는다), 도구는 살핀 잡 전부.
interface EvidenceRow { id: string; kind: string; name: string; n: number }
function evidenceRows(d: BatchFailedDetail): EvidenceRow[] {
  const rows: EvidenceRow[] = [];
  if (d.jobs_read > 0) {
    rows.push({ id: "aborted", kind: "도구 중단(MPI abort)", name: "전체", n: d.aborted });
    for (const [k, n] of entries(d.abort_ops)) rows.push({ id: `abort:${k}`, kind: "중단 연산", name: abortOpText(k), n });
    for (const [k, n] of entries(d.ops)) rows.push({ id: `op:${k}`, kind: "실패한 연산", name: opText(k), n });
  }
  for (const [k, n] of entries(d.tools)) rows.push({ id: `tool:${k}`, kind: "도구", name: toolText(k), n });
  return rows;
}

function FailedEvidence({ d, failed, open, onToggle }: {
  d: BatchFailedDetail; failed: number; open: boolean; onToggle: () => void;
}) {
  const errnos = entries(d.errnos);
  const empty = evidenceEmpty(d);
  const top = errnos[0];
  return (
    <div className="mt-2">
      <Disclosure open={open} onToggle={onToggle} className="px-2 py-1.5" summary={(
        <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-3 text-sm">
          <span className="shrink-0 font-semibold text-ink">실패 근거</span>
          <span className="min-w-0 text-muted">
            {open || empty !== null || top === undefined ? "잡 결과 요약에서 본 오류"
              : `가장 많은 오류: ${errnoLabel(top[0]).main} (잡 ${n0(top[1])}개)`}
          </span>
        </span>)}>
      <div className="ml-6 rounded-lg bg-panel px-3 py-2.5">
      {empty !== null ? (
        <p className="mt-1 text-sm text-muted">{empty}</p>
      ) : (<>
        {errnos.length > 0 ? (
          <ul className="mt-1.5 space-y-1" aria-label="오류(errno)별 잡 수">
            {errnos.map(([key, n]) => {
              const l = errnoLabel(key);
              return (
                <li key={key} className="px-0.5">
                  <span className="flex items-baseline justify-between gap-3 text-sm">
                    <span className="min-w-0 break-words text-ink">
                      {l.main}
                      {l.sub !== null && <span className="ml-1.5 text-xs text-muted">{l.sub}</span>}
                    </span>
                    <span className="shrink-0 whitespace-nowrap tabular-nums">
                      <span className="font-semibold text-ink">{`잡 ${n0(n)}`}</span>
                      <span className="ml-1.5 text-xs text-muted">{pctText(n, d.jobs_read)}</span>
                    </span>
                  </span>
                  <span aria-hidden className="mt-1 block h-2 w-full">
                    <span className="block h-full rounded-r bg-muted" style={{ width: `${barPct(n, d.jobs_read)}%` }} />
                  </span>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="mt-1 text-sm text-muted">{NO_ERRNO}</p>
        )}
        <dl className="mt-2 space-y-0.5 text-sm">
          <div className="flex flex-wrap gap-x-2">
            <dt className="text-muted">도구 중단(MPI abort)</dt>
            <dd className="text-ink">
              {`${n0(d.aborted)}개`}
              {Object.keys(d.abort_ops).length > 0 && ` — ${listText(d.abort_ops, abortOpText)}`}
            </dd>
          </div>
          {Object.keys(d.ops).length > 0 && (
            <div className="flex flex-wrap gap-x-2">
              <dt className="text-muted">실패한 연산</dt>
              <dd className="text-ink">{listText(d.ops, opText)}</dd>
            </div>
          )}
        </dl>
      </>)}
      {Object.keys(d.tools).length > 0 && (
        <p className="mt-1 text-sm"><span className="text-muted">도구 </span>{listText(d.tools, toolText)}</p>
      )}
      {d.jobs_total > 0 && <p className="mt-1.5 text-xs text-muted">{evidenceNote(d, failed)}</p>}
      </div>
      </Disclosure>
    </div>
  );
}

// --- 표로 보기(같은 데이터 -- 차트의 접근 가능한 쌍둥이). 칸은 글자만(버튼·flex 없음 -- e2e L2 표 칸 불변식). ---
function ReasonTable({ r }: { r: BatchReasons }) {
  const d = r.failed_detail;
  const errnos = d === null ? [] : entries(d.errnos);
  const facts = d === null ? [] : evidenceRows(d);
  const empty = d === null || (r.status_counts.Failed ?? 0) === 0 ? null : evidenceEmpty(d);
  // 머리 칸은 한 줄(390 폭에서 「항목 수」가 음절마다 꺾였다 -- 표는 가로로 민다), 예시 seq 도 한 줄.
  const th = "whitespace-nowrap px-2 py-1.5 text-left font-medium text-muted";
  const td = "px-2 py-1.5 align-top";
  return (
    <div className="mt-4 space-y-4">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[22rem] text-sm">
          <caption className="sr-only">실패·거부·취소 사유별 항목 수</caption>
          <thead className="border-b border-line">
            <tr><th className={th}>상태</th><th className={th}>사유</th>
                <th className={`${th} text-right`}>항목 수</th><th className={`${th} text-right`}>비율</th>
                <th className={th}>예시 항목</th></tr>
          </thead>
          <tbody>
            {REASON_PARTS.flatMap((part) => {
              const total = r.status_counts[part.key] ?? 0;
              if (total === 0) return [];
              const rows = r.groups.filter((g) => g.status === part.key).map((g) => (
                <tr key={`${part.key}:${groupKey(g)}`} className="border-b border-line/60">
                  <td className={`${td} whitespace-nowrap`}>{part.label}</td>
                  <td className={td}>
                    {shortReason(g.reason_code)}
                    {g.reason_code !== null && <span className="block font-mono text-xs text-muted">{g.reason_code}</span>}
                  </td>
                  <td className={`${td} text-right tabular-nums`}>{n0(g.count)}</td>
                  <td className={`${td} text-right tabular-nums`}>{pctText(g.count, total)}</td>
                  <td className={`${td} whitespace-nowrap tabular-nums text-muted`}>{g.seqs.join(", ")}</td>
                </tr>));
              const omitted = r.groups_omitted[part.key];
              if (omitted) {
                rows.push(
                  <tr key={`${part.key}:omitted`} className="border-b border-line/60">
                    <td className={`${td} whitespace-nowrap`}>{part.label}</td>
                    <td className={`${td} text-muted`}>{`그 밖의 사유 ${n0(omitted.groups)}가지`}</td>
                    <td className={`${td} text-right tabular-nums`}>{n0(omitted.count)}</td>
                    <td className={`${td} text-right tabular-nums`}>{pctText(omitted.count, total)}</td>
                    <td className={td} />
                  </tr>);
              }
              return rows;
            })}
          </tbody>
        </table>
      </div>
      {d !== null && errnos.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[18rem] text-sm">
            <caption className="sr-only">실패 잡의 오류(errno)별 잡 수</caption>
            <thead className="border-b border-line">
              <tr><th className={th}>오류(실패 근거)</th><th className={`${th} text-right`}>잡 수</th>
                  <th className={`${th} text-right`}>읽은 잡 중</th></tr>
            </thead>
            <tbody>
              {errnos.map(([key, n]) => {
                const l = errnoLabel(key);
                return (
                  <tr key={key} className="border-b border-line/60">
                    <td className={td}>{l.main}{l.sub !== null && <span className="ml-1.5 text-xs text-muted">{l.sub}</span>}</td>
                    <td className={`${td} text-right tabular-nums`}>{n0(n)}</td>
                    <td className={`${td} text-right tabular-nums`}>{pctText(n, d.jobs_read)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {empty !== null && <p className="text-sm text-muted">{empty}</p>}
      {d !== null && empty === null && errnos.length === 0 && (r.status_counts.Failed ?? 0) > 0 && (
        <p className="text-sm text-muted">{NO_ERRNO}</p>
      )}
      {d !== null && facts.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[18rem] text-sm">
            <caption className="sr-only">실패 잡의 중단·연산·도구별 잡 수</caption>
            <thead className="border-b border-line">
              <tr><th className={th}>실패 근거</th><th className={th}>항목</th>
                  <th className={`${th} text-right`}>잡 수</th></tr>
            </thead>
            <tbody>
              {facts.map((f) => (
                <tr key={f.id} className="border-b border-line/60">
                  <td className={`${td} whitespace-nowrap`}>{f.kind}</td>
                  <td className={td}>{f.name}</td>
                  <td className={`${td} text-right tabular-nums`}>{n0(f.n)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="space-y-1">
        {d !== null && d.jobs_total > 0 && (
          <p className="text-xs text-muted">{evidenceNote(d, r.status_counts.Failed ?? 0)}</p>
        )}
        <p className="text-xs text-muted">{ROUNDING_NOTE}</p>
      </div>
    </div>
  );
}
