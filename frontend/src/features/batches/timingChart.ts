// 배치 소요 시간 흐름 막대(2026-12-15 -- BatchTiming)의 시간축: 처음부터의 초 → 가로 자리(%).
//
// 왜 그냥 비례가 아닌가: 배치 확인을 사람이 다음 날 누르면 「미리보기 3분 → 기다림 20시간 → 실행 5분」이 되고, 비례로 그리면 정작 보고
// 싶은 미리보기·실행이 한 점으로 사라진다. 그래서 **작업이 돌지 않은 사이가 일한 시간 전체보다 길면** 그 사이만 좁게 줄이고 끊김 표시와
// 실제 길이를 적는다. 그 밖의 사이는 비례 그대로다(줄일수록 길이가 거짓말에 가까워진다).
import { PHASE_INFO, type BatchTimingView } from "./timingModel";

export interface AxisBreak { from: number; to: number; left: number; width: number }     // 초, 초, %, %
// label = 이 눈금의 글자를 적을 자리가 있다(금은 늘 긋는다 -- 글자만 양 끝·이웃 글자와 겹치지 않게 뺀다).
export interface AxisTick { left: number; epoch: number; label: boolean }
export interface Axis { at: (sec: number) => number; breaks: AxisBreak[]; ticks: AxisTick[]; step: number }

const MIN_BREAK_S = 300;                 // 5분 미만의 사이는 줄이지 않는다
const BREAK_PCT = 8;                     // 줄인 사이 하나의 폭(%)
const BREAK_TOTAL_PCT = 40;              // 줄인 사이를 모두 합친 폭의 상한(%)
const STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800, 2592000];
const LINE_EDGE_PCT = 3;                 // 양 끝·줄인 사이에 너무 붙은 금은 긋지 않는다
// 글자 자리(%): 막대 칸이 가장 좁을 때(320px 화면의 238px)의 글자 폭으로 잡는다 -- 시:분 30px, 시:분:초 48px. 양 끝에는 시작·끝 시각(시:분:초)이
// 있으므로 그 폭 + 눈금 글자의 반 + 틈만큼 비운다. 2026-12-15 화면 실측: 12% 로는 끝 글자와 겹쳤다.
const room = (step: number) => (step < 60 ? { gap: 22, edge: 32 } : { gap: 16, edge: 28 });
const KST_OFFSET_S = 9 * 3600;

/** 일한 단계들의 구간을 합친 것의 여집합 = 작업이 돌지 않은 사이. */
function quietGaps(t: BatchTimingView): { gaps: [number, number][]; worked: number } {
  const spans = t.phases.filter((p) => PHASE_INFO[p.key].work).flatMap((p) => p.spans).sort((a, b) => a[0] - b[0]);
  const gaps: [number, number][] = [];
  let at = 0;
  let worked = 0;
  for (const [s, e] of spans) {
    if (s > at) gaps.push([at, s]);
    if (e > at) { worked += e - Math.max(at, s); at = e; }
  }
  if (t.span_s > at) gaps.push([at, t.span_s]);
  return { gaps, worked };
}

export function axisOf(t: BatchTimingView): Axis {
  const total = Math.max(t.span_s, 1);
  const { gaps, worked } = quietGaps(t);
  const cut = worked > 0 ? gaps.filter(([s, e]) => e - s >= MIN_BREAK_S && e - s > worked) : [];
  const breakPct = cut.length === 0 ? 0 : Math.min(BREAK_PCT, BREAK_TOTAL_PCT / cut.length);
  const drawn = total - cut.reduce((acc, [s, e]) => acc + (e - s), 0);
  const perSec = (100 - breakPct * cut.length) / Math.max(drawn, 1);
  const at = (sec: number): number => {
    const x = Math.min(Math.max(sec, 0), total);
    let left = x * perSec;
    for (const [s, e] of cut) {
      if (x <= s) break;
      left += (Math.min(x, e) - s) * (breakPct / (e - s) - perSec);
    }
    return Math.min(100, Math.max(0, left));
  };
  const breaks = cut.map(([from, to]) => ({ from, to, left: at(from), width: breakPct }));
  // 눈금 = 한국시간 벽시계로 떨어지는 시각(10:10, 10:20 …). 줄인 사이에는 두지 않는다.
  // 목록보다 긴 축도 눈금 수는 폭이 정한다(상한 없는 눈금은 화면을 얼린다).
  const step = STEPS.find((s) => s * perSec >= room(s).gap) ?? Math.ceil(room(86_400).gap / perSec / 86_400) * 86_400;
  const startMs = t.started_at === null ? NaN : Date.parse(t.started_at);
  const ticks: AxisTick[] = [];
  const { gap, edge } = room(step);
  let lastLabel = -Infinity;
  if (!Number.isNaN(startMs)) {
    const origin = startMs / 1000;
    const firstTick = Math.ceil((origin + KST_OFFSET_S) / step) * step - KST_OFFSET_S;
    for (let epoch = firstTick; epoch < origin + total; epoch += step) {
      const sec = epoch - origin;
      const inBreak = cut.find(([s, e]) => sec >= s && sec <= e);
      if (inBreak) { epoch += Math.max(0, Math.floor((inBreak[1] - sec) / step) * step); continue; }   // 긴 사이의 눈금을 하나씩 세지 않는다
      const left = at(sec);
      if (left < LINE_EDGE_PCT || left > 100 - LINE_EDGE_PCT) continue;
      if (breaks.some((b) => left > b.left - LINE_EDGE_PCT && left < b.left + b.width + LINE_EDGE_PCT)) continue;
      const label = left >= edge && left <= 100 - edge && left - lastLabel >= gap;
      if (label) lastLabel = left;
      ticks.push({ left, epoch, label });
    }
  }
  return { at, breaks, ticks, step };
}
