// 배치 「소요 시간」 카드(2026-12-15 사용자 요청 「배치 작업이 얼마나 시간이 걸렸는지 요소별로(프리뷰, 실제 수행, 등등) 보고 싶어」).
// 재료는 서버 ?view=timing 하나(dms.batch_timing -- 이번 회차의 모든 시도), 진행 중이면 폴링 사이를 1초마다 이어 센다(tickOverview).
//
// 모양(dataviz 규칙):
//  - 머리 = 전체 걸린 시간 하나(큰 글자) + 시작·끝. 아무 작업도 없던 사이(다음 날 실패분 재실행)는 빼고 그 사실을 적는다.
//  - 단계별 흐름 = 한 시간축 위의 가로 막대(단계마다 한 줄): 항목들이 동시에 돌아 단계가 겹치므로 쌓은 막대로 그리면 거짓이다. 줄 끝의
//    시간은 그 단계에 작업이 하나라도 있던 시간이다(겹친 시간은 한 번만). 긴 쉼은 줄여 그리고 끊김 표시와 길이를 적는다(timingChart).
//  - 오래 걸린 항목 = 일한 시간이 긴 다섯 개, 누르면 아래 목록에서 그 항목을 펼친다. 항목 하나 안에서는 단계가 겹치지 않아 쌓은 막대다.
//  - 색은 무엇에 쓴 시간인가(점검·미리보기·실행, 기다림은 회색 -- tailwind.config phase 주석). 이름·시간은 늘 글자로도 있고, 같은 내용의
//    「표로 보기」가 있다.
import { useId, useState } from "react";
import { Card } from "../../components/ui/Card";
import { HelpTip } from "../../components/ui/HelpTip";
import { HoverTip, useHoverAnchor } from "../../components/ui/HoverTip";
import { Segmented } from "../../components/ui/Segmented";
import { kstStampBare } from "../../lib/datetime";
import { n0 } from "../../lib/format";
import { useNow } from "../../lib/useNow";
import { kstClock } from "../jobs/format";
import { itemTarget } from "./batchView";
import { PhaseBar, type BarPart } from "./PhaseBar";
import { axisOf, type Axis } from "./timingChart";
import { isWorking, PHASE_INFO, PHASES, secText, TICK_CAP_S, tickOverview, type BatchTimingView, type PhaseTiming, type SlowItem } from "./timingModel";
import { isBatchTerminal, useBatchTiming, useServerSkewMs } from "./useBatches";

const HELP = "이번 회차에서 만든 작업을 모두 셉니다(다시 돌린 것 포함). 단계의 시간은 그 단계에 있는 작업이 하나라도 있던 시간입니다 — "
  + "여러 항목이 동시에 돌므로 단계끼리 겹치고, 더해도 전체와 같지 않습니다. 상태는 몇 초 간격으로 확인해 그만큼 오차가 있습니다.";

type View = "chart" | "table";
const VIEW_OPTIONS: readonly { value: View; label: string }[] = [
  { value: "chart", label: "차트" }, { value: "table", label: "표로 보기" }];
const isoAt = (t: BatchTimingView, sec: number): string =>
  (t.started_at === null ? "" : new Date(Date.parse(t.started_at) + sec * 1000).toISOString());
const liveText = (sec: number, live: boolean): string => `${secText(sec)}${live ? "째" : ""}`;

/** 응답을 받은 뒤 흐른 초(서버 시계 기준, 상한 TICK_CAP_S). */
function useElapsed(batchId: string, asOf: string | undefined, live: boolean): number {
  const skew = useServerSkewMs(batchId);
  const now = useNow(1000, live);
  const at = asOf === undefined ? NaN : Date.parse(asOf);
  return Number.isNaN(at) ? 0 : Math.min(TICK_CAP_S, Math.max(0, Math.floor((now + skew - at) / 1000)));
}

export function BatchTiming({ batchId, batchStatus, operation, onJump }: {
  batchId: string; batchStatus: string | undefined; operation: string | undefined;
  // 오래 걸린 항목을 누름 = 아래 목록에서 그 항목을 찾아 펼친다(index = 전체 목록의 자리 -- 쪽을 고르는 데 쓴다).
  onJump: (seq: number, index: number) => void;
}) {
  const q = useBatchTiming(batchId, batchStatus);
  const [view, setView] = useState<View>("chart");
  const titleId = useId();
  const raw = q.data ?? null;
  const dt = useElapsed(batchId, raw?.as_of, (raw?.live ?? 0) > 0);
  if (raw === null || raw.phases.length === 0) return null;       // 불러오는 중·옛 파드·아직 시작한 작업이 없는 배치
  const t = tickOverview(raw, dt);
  return (
    <Card role="region" aria-labelledby={titleId}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1">
          <h2 id={titleId} className="font-medium">소요 시간</h2>
          <HelpTip label="소요 시간 설명" head="소요 시간" help={HELP} />
        </div>
        <Segmented label="소요 시간 보기" options={VIEW_OPTIONS} value={view} onChange={setView} />
      </div>
      <Headline t={t} batchStatus={batchStatus} />
      {view === "chart" ? (
        <div className="mt-5 grid gap-x-10 gap-y-6 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <PhaseFlow t={t} />
          {t.slowest.length > 1 && <Slowest items={t.slowest} operation={operation} onJump={onJump} />}
        </div>
      ) : <TimingTable t={t} operation={operation} />}
    </Card>
  );
}

// --- 머리: 전체 걸린 시간 + 사실 한 줄 ---
function Headline({ t, batchStatus }: { t: BatchTimingView; batchStatus: string | undefined }) {
  const live = t.live > 0;
  const idle = t.span_s - t.wall_s;
  const facts = [
    t.round.seq > 0 ? `${t.round.via === "schedule" ? "스케줄" : "전체 재실행"} 회차` : null,
    `작업 ${n0(t.attempts)}개${t.retries > 0 ? `(다시 돌리거나 고치거나 지운 항목의 앞선 작업 ${n0(t.retries)}개 포함)` : ""}`,
    live ? `${n0(t.live)}개 진행 중` : null,
    // 확인을 기다린 밤처럼 일하는 단계에 아무도 없던 시간이 전체에 섞여 있으면 말한다 -- 큰 글자를 「일한 시간」으로 읽지 않게.
    t.wait_s >= 60 ? `그중 기다리기만 한 시간 ${secText(t.wait_s)}` : null,
    idle >= 60 ? `아무 작업도 없던 시간은 뺌(${secText(idle)})` : null,
    t.unknown > 0 ? `시각 기록이 없는 ${n0(t.unknown)}개는 빠짐` : null,
  ].filter((x) => x !== null);
  return (
    <div className="mt-2">
      <p className="flex flex-wrap items-baseline gap-x-3">
        <span className="text-3xl font-semibold tracking-tight text-ink">{liveText(t.wall_s, live)}</span>
        {t.started_at !== null && (
          <span className="text-sm text-ink">
            {`${kstStampBare(t.started_at)} 시작`}
            {!live && t.ended_at !== null
              && ` → ${kstClock(t.ended_at, t.started_at)} ${isBatchTerminal(batchStatus ?? "") ? "끝" : "마지막 작업 끝"}`}
          </span>
        )}
      </p>
      <p className="mt-1 text-sm text-muted">{facts.join(" · ")}</p>
    </div>
  );
}

// --- 단계별 흐름 ---
// 줄 = 이름 | 시간축 막대 | 걸린 시간. lg 아래에선 이름과 시간이 한 줄, 막대가 그 아래 온폭으로 온다 -- 사이드바가 있는 768 에서 세 칸으로
// 나누면 막대가 170px 남짓이라 축 글자가 겹친다(e2e 22 실측).
const ROW = "grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 lg:grid-cols-[8rem_minmax(0,1fr)_7.5rem]";

function PhaseFlow({ t }: { t: BatchTimingView }) {
  const axis = axisOf(t);
  const tip = useHoverAnchor<string>();
  const active = t.phases.find((p) => p.key === tip.active?.key);
  const end = t.live > 0 ? "지금" : kstClock(isoAt(t, t.span_s), null);      // 시:분:초만 -- 날짜는 머리와 툴팁에 있고 여기엔 자리가 없다
  const skipped = axis.breaks.reduce((acc, b) => acc + (b.to - b.from), 0);
  return (
    <section aria-label="단계별 흐름" className="min-w-0">
      <h3 className="text-sm font-semibold text-ink">단계별 흐름</h3>
      <ul className="mt-2">
        {t.phases.map((p) => {
          const info = PHASE_INFO[p.key];
          return (
            <li key={p.key} className={`${ROW} py-1`}>
              <span className="flex min-w-0 items-center gap-2 text-sm">
                <span aria-hidden className={`h-2.5 w-2.5 shrink-0 rounded-sm ${info.fill}`} />
                <span className={info.work ? "font-medium text-ink" : "text-muted"}>{info.label}</span>
              </span>
              <span className="order-last col-span-2 lg:order-none lg:col-span-1" {...tip.bind(p.key)}>
                <Lane p={p} axis={axis} active={tip.active?.key === p.key} nowS={t.span_s} />
              </span>
              <span className="text-right leading-tight">
                <span className={`block text-sm tabular-nums ${info.work ? "font-semibold text-ink" : "text-muted"}`}>
                  {liveText(p.wall_s, p.live > 0)}</span>
                {p.count > 1 && p.median_s !== null && (
                  <span className="block text-xs tabular-nums text-muted">{`항목당 보통 ${secText(p.median_s)}`}</span>)}
                {p.unsplit > 0 && p.unsplit === p.count && (
                  <span className="block text-xs text-muted">Volcano 대기 포함</span>)}
              </span>
            </li>
          );
        })}
      </ul>
      <div aria-hidden className={`${ROW} mt-0.5`}>
        <span className="hidden lg:block" />
        <span className="relative col-span-2 block h-5 text-xs tabular-nums text-muted lg:col-span-1">
          <span className="absolute left-0">{kstClock(isoAt(t, 0), null)}</span>
          {axis.ticks.filter((k) => k.label).map((k) => (
            <span key={k.epoch} className="absolute -translate-x-1/2 whitespace-nowrap" style={{ left: `${k.left}%` }}>{tickText(k.epoch, axis.step)}</span>))}
          <span className="absolute right-0">{end}</span>
        </span>
      </div>
      {axis.breaks.length > 0 && (
        <p className="mt-1 text-xs text-muted">
          {`끊긴 자리(//)는 확인·차례나 앞선 작업을 기다리거나 쉰 시간(${secText(skipped)})을 줄여 그린 것입니다.`}</p>)}
      {tip.active && active && (
        <HoverTip anchor={tip.active.rect} onClose={tip.close}><PhaseTip p={active} t={t} /></HoverTip>)}
    </section>
  );
}
// 눈금 글자: 하루 이상 간격이면 날짜, 1분 미만이면 초까지, 그 밖은 시:분.
function tickText(epoch: number, step: number): string {
  const s = kstStampBare(new Date(epoch * 1000).toISOString());
  return step >= 86_400 ? s.slice(5, 10) : step < 60 ? s.slice(11, 19) : s.slice(11, 16);
}

function Lane({ p, axis, active, nowS }: { p: PhaseTiming; axis: Axis; active: boolean; nowS: number }) {
  const fill = PHASE_INFO[p.key].fill;
  return (
    <span aria-hidden className="relative block h-7">
      <span className={`absolute inset-x-0 top-1/2 h-4 -translate-y-1/2 rounded ${active ? "bg-line/70" : "bg-panel"}`} />
      {axis.ticks.map((k) => <span key={k.epoch} className="absolute inset-y-0 w-px bg-line" style={{ left: `${k.left}%` }} />)}
      {p.spans.map(([s, e], i) => {
        const left = axis.at(s);
        const running = p.live > 0 && e >= nowS;
        return (
          // 아주 짧은 구간도 3px 은 남긴다(0 으로 사라지면 없던 일이 된다). 오른쪽 끝에 붙은 것은 안쪽으로 그린다.
          <span key={i} className={`absolute top-1/2 h-4 min-w-[3px] -translate-y-1/2 rounded ${fill}`}
                style={{ left: `min(${left}%, calc(100% - 3px))`, width: `${axis.at(e) - left}%` }}>
            {running && <span className={`absolute -right-1 top-1/2 h-2.5 w-2.5 -translate-y-1/2 rounded-full ring-2 ring-surface ${fill}
                                          motion-safe:animate-pulse`} />}
          </span>
        );
      })}
      {axis.breaks.map((b) => (
        <span key={b.from} className="absolute inset-y-0 flex -translate-x-1/2 items-center gap-[3px]" style={{ left: `${b.left + b.width / 2}%` }}>
          <span className="h-full w-[3px] -skew-x-[20deg] bg-surface" /><span className="h-full w-[3px] -skew-x-[20deg] bg-surface" />
        </span>
      ))}
    </span>
  );
}

// 가장 오래 걸린 작업을 부르는 이름. 지금 항목이 가리키지 않는 작업(다시 돌리기 전 등)은 번호가 없다.
const longestOf = (p: PhaseTiming): string => (p.max_seq === null ? "지금 목록에 없는 작업" : `항목 ${p.max_seq}`);
// 대기와 실행을 가르지 못한 작업이 섞였다는 사실(서버 batch_timing 「unsplit」).
const unsplitNote = (p: PhaseTiming): string | null => (p.unsplit === 0 ? null
  : `${n0(p.unsplit)}개는 도는 것을 보기 전에 끝나 Volcano 대기와 실행을 가르지 못했습니다 — 대기까지 들어 있고, 항목당 보통·가장 오래에서는 뺐습니다.`);

function PhaseTip({ p, t }: { p: PhaseTiming; t: BatchTimingView }) {
  const info = PHASE_INFO[p.key];
  const first = p.spans[0]?.[0];
  const last = p.spans[p.spans.length - 1]?.[1];
  const rows: [string, string][] = [
    ["걸린 시간", liveText(p.wall_s, p.live > 0)],
    ["거친 작업", `${n0(p.count)}개${p.live > 0 ? ` · ${n0(p.live)}개 진행 중` : ""}`],
  ];
  if (p.count > 1) {
    if (p.median_s !== null) rows.push(["항목당 보통", secText(p.median_s)]);
    if (p.max_s !== null) rows.push(["가장 오래", `${liveText(p.max_s, p.max_live)} (${longestOf(p)})`]);
    rows.push(["모두 더하면", secText(p.sum_s)]);
  }
  if (first !== undefined && last !== undefined) {
    rows.push(["시각", `${kstClock(isoAt(t, first), t.started_at)} ~ ${p.live > 0 ? "지금" : kstClock(isoAt(t, last), t.started_at)}`]);
  }
  return (
    <div className="max-w-xs">
      <p className="font-semibold">{info.label}</p>
      <p className="mt-0.5 break-keep text-muted">{info.help}</p>
      {p.unsplit > 0 && <p className="mt-0.5 break-keep text-muted">{unsplitNote(p)}</p>}
      <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 tabular-nums">
        {rows.map(([k, v]) => <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd>{v}</dd></div>)}
      </dl>
    </div>
  );
}

// --- 오래 걸린 항목 ---
// 대기와 섞여 얼마인지 모르는 실행(unsplit)은 일한 시간에도 막대에도 넣지 않고 글자로 말한다.
const partsOf = (s: SlowItem): BarPart[] =>
  PHASES.flatMap((phase) => (s.phases[phase] === undefined || !PHASE_INFO[phase].work || (s.unsplit && phase === "execution") ? [] : [{ phase, sec: s.phases[phase] as number }]));
// 「째」는 일한 시간이 지금 늘고 있을 때만 -- 확인·차례를 기다리는 항목의 일한 시간은 멈춰 있다.
const growing = (s: SlowItem): boolean => s.live && isWorking(s);
// 목록에서 찾을 이름: 경로만(스토리지는 배치가 하나라 모두 같다). 전체 대상은 title.
const pathOf = (s: SlowItem): string => String(s.payload?.source ?? s.payload?.target ?? "—");
/** 모든 경로가 함께 가진 앞 디렉터리(끝 「/」 포함). 길면 「…/」로 줄인다 -- 뒤를 자르면(말줄임) 항목을 가르는 부분이 사라져 다섯 줄이 같아
 *  보인다(리뷰 실측). 짧으면 그대로 둔다. 끝 「/」는 떼고 나눈다: payload 는 받은 그대로라 「…/data/」 표기가 남고, 그대로 나누면 마지막 이름까지
 *  디렉터리로 쳐서 「…/」만 남는다(재검토 재현). */
export function sharedDir(paths: readonly string[]): string {
  const heads = paths.map((p) => p.replace(/\/+$/, "").split("/").slice(0, -1));
  let n = 0;
  while (heads.length > 1 && heads.every((h) => n < h.length && h[n] === heads[0][n])) n += 1;
  const dir = n === 0 ? "" : `${heads[0].slice(0, n).join("/")}/`;
  return dir.length > 16 ? dir : "";
}

function Slowest({ items, operation, onJump }: {
  items: readonly SlowItem[]; operation: string | undefined; onJump: (seq: number, index: number) => void;
}) {
  const longest = Math.max(1, ...items.map((s) => s.work_s));
  const dir = sharedDir(items.map(pathOf));
  return (
    <section aria-label="오래 걸린 항목" className="min-w-0">
      <h3 className="text-sm font-semibold text-ink">오래 걸린 항목
        <span className="ml-1.5 font-normal text-muted">대기 단계 제외 · 누르면 아래에서 펼칩니다</span></h3>
      <ul className="mt-2 space-y-0.5">
        {items.map((s) => {
          const parts = partsOf(s);
          const words = [...parts.map((p) => `${PHASE_INFO[p.phase].label} ${secText(p.sec)}`),
                         ...(s.unsplit ? ["실행 시간 모름"] : [])].join(", ");
          return (
            <li key={s.request_id}>
              <button type="button" onClick={() => onJump(s.seq, s.index)}
                      title={s.payload === null ? undefined : itemTarget(operation, s.payload)}
                      aria-label={`항목 ${s.seq} ${pathOf(s)} — ${liveText(s.work_s, growing(s))} (${words}) — 목록에서 펼치기`}
                      className="-mx-2 block w-[calc(100%+1rem)] rounded-lg px-2 py-1 text-left hover:bg-panel focus-visible:outline-none
                                 focus-visible:ring-2 focus-visible:ring-accent">
                <span className="flex items-baseline gap-2 text-sm">
                  <span className="shrink-0 text-xs tabular-nums text-muted">{s.seq}</span>
                  <span className="min-w-0 flex-1 truncate font-mono text-ink">{dir === "" ? pathOf(s) : `…/${pathOf(s).slice(dir.length)}`}</span>
                  {s.unsplit && <span className="shrink-0 text-xs text-muted">실행 시간 모름</span>}
                  <span className="shrink-0 font-semibold tabular-nums text-ink">{liveText(s.work_s, growing(s))}</span>
                </span>
                <PhaseBar parts={parts} label={words} widthPct={(s.work_s / longest) * 100} size="sm" />
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// --- 표로 보기(차트의 접근 가능한 쌍둥이). 칸은 글자만(e2e L2 표 칸 불변식). ---
function TimingTable({ t, operation }: { t: BatchTimingView; operation: string | undefined }) {
  const th = "whitespace-nowrap px-2 py-1.5 text-left font-medium text-muted";
  const td = "whitespace-nowrap px-2 py-1.5 align-top tabular-nums";
  return (
    <div className="mt-4 space-y-4">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[56rem] text-sm">
          <caption className="sr-only">단계별 소요 시간</caption>
          <thead className="border-b border-line">
            <tr>{["단계", "걸린 시간", "거친 작업", "항목당 보통", "가장 오래", "모두 더하면", "시작", "끝"].map((h) =>
              <th key={h} className={th}>{h}</th>)}</tr>
          </thead>
          <tbody>
            {t.phases.map((p) => {
              const first = p.spans[0]?.[0] ?? 0;
              const last = p.spans[p.spans.length - 1]?.[1] ?? 0;
              return (
                <tr key={p.key} className="border-b border-line/60">
                  {/* 뜻은 여기에도 적는다 -- 막대의 툴팁은 마우스로만 열린다. */}
                  <td className="min-w-[14rem] px-2 py-1.5 align-top">
                    {PHASE_INFO[p.key].label}
                    <span className="block break-keep text-xs text-muted">{PHASE_INFO[p.key].help}{p.unsplit > 0 && ` ${unsplitNote(p)}`}</span>
                  </td>
                  <td className={`${td} font-semibold`}>{liveText(p.wall_s, p.live > 0)}</td>
                  <td className={td}>{`${n0(p.count)}개${p.live > 0 ? ` (${n0(p.live)}개 진행 중)` : ""}`}</td>
                  <td className={td}>{p.median_s === null ? "—" : secText(p.median_s)}</td>
                  <td className={td}>{p.max_s === null ? "—" : `${liveText(p.max_s, p.max_live)} · ${longestOf(p)}`}</td>
                  <td className={td}>{secText(p.sum_s)}</td>
                  <td className={td}>{kstClock(isoAt(t, first), t.started_at)}</td>
                  <td className={td}>{p.live > 0 ? "진행 중" : kstClock(isoAt(t, last), t.started_at)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {t.slowest.length > 1 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[40rem] text-sm">
            <caption className="sr-only">오래 걸린 항목</caption>
            <thead className="border-b border-line">
              <tr>{["오래 걸린 항목", "대상", "일한 시간", "점검", "미리보기", "실행", "기다린 시간 포함"].map((h) =>
                <th key={h} className={th}>{h}</th>)}</tr>
            </thead>
            <tbody>
              {t.slowest.map((s) => (
                <tr key={s.request_id} className="border-b border-line/60">
                  <td className={td}>{s.seq}</td>
                  <td className="break-all px-2 py-1.5 align-top font-mono text-xs">{s.payload === null ? "—" : itemTarget(operation, s.payload)}</td>
                  <td className={`${td} font-semibold`}>{liveText(s.work_s, growing(s))}</td>
                  <td className={td}>{s.phases.preflight === undefined && s.phases.exec_preflight === undefined ? "—"
                    : secText((s.phases.preflight ?? 0) + (s.phases.exec_preflight ?? 0))}</td>
                  <td className={td}>{s.phases.preview === undefined ? "—" : secText(s.phases.preview)}</td>
                  <td className={td}>{s.phases.execution === undefined ? "—" : s.unsplit ? "모름" : secText(s.phases.execution)}</td>
                  <td className={td}>{liveText(s.total_s, s.live)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
