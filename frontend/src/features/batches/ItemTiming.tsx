// 항목 펼침의 「소요 시간」(2026-12-15 사용자 요청 「진행중인 것도 배치항목을 클릭하면 얼마나 걸리고 있는지 보고싶어」): 이 항목의 지금 작업이
// 단계마다 얼마나 걸렸나. 재료는 이미 받는 자식 잡의 전이(useRequestJobs -- 도구 줄과 같은 조회)라 서버를 더 부르지 않고, 진행 중이면
// 1초마다 늘어난다. 규칙은 timingModel.segmentsOf(서버 집계와 한 규칙).
import { kstClock } from "../jobs/format";
import { useRequestJobs } from "../jobs/useJobs";
import { REQUEST_TERMINAL_STATES } from "../../lib/jobState";
import { useNow } from "../../lib/useNow";
import { kstStampBare } from "../../lib/datetime";
import type { BatchItem } from "../../lib/types";
import { PhaseBar } from "./PhaseBar";
import { newestJob, PHASE_INFO, secText, segmentsOf, TICK_CAP_S } from "./timingModel";
import { isBatchTerminal, useServerSkewMs } from "./useBatches";

// 아직 자식 요청이 없는 대기 항목의 한 줄 -- 차례가 저절로 오는지는 배치가 도는 중인지에 달렸다(일시중단·끝난 배치의 대기 항목은 사람이
// 눌러야 시작한다). 그 밖에 요청이 없는 것(만들기 전에 취소·거부)은 잴 것이 없다.
const notStarted = (itemStatus: string, batchStatus: string): string =>
  itemStatus !== "Queued" ? "실행하지 않은 항목이라 걸린 시간이 없습니다."
    : batchStatus === "Paused" || batchStatus === "Pausing" ? "아직 시작하지 않았습니다 — 배치가 일시중단돼 있어 재시작해야 차례가 옵니다."
      : isBatchTerminal(batchStatus) ? "아직 시작하지 않았습니다 — 끝난 배치라 다시 실행해야 시작합니다."
        : "아직 시작하지 않았습니다 — 앞 항목이 끝나는 대로 차례가 옵니다.";

export function ItemTiming({ it, batchId, batchStatus }: { it: BatchItem; batchId: string; batchStatus: string }) {
  // 요청이 끝나지 않은 동안은 잡이 아직 없어도 다시 읽는다 -- 펼쳐 둔 채로 사전 점검이 시작되는 것이 보이게.
  const done = REQUEST_TERMINAL_STATES.has(it.request_state ?? "");
  const q = useRequestJobs(it.request_id ?? "", it.request_id !== null, { requestTerminal: done });
  if (it.request_id === null) {
    return <p className="text-sm text-muted">{notStarted(it.status, batchStatus)}</p>;
  }
  if (q.data === undefined) {
    return <p className="text-sm text-muted">{q.isError ? "걸린 시간을 읽지 못했습니다." : "불러오는 중…"}</p>;
  }
  return <Timed it={it} batchId={batchId} jobs={q.data} readAt={q.dataUpdatedAt} stale={q.isError} />;
}

function Timed({ it, batchId, jobs, readAt, stale }: {
  it: BatchItem; batchId: string; jobs: Parameters<typeof newestJob>[0]; readAt: number; stale: boolean;
}) {
  const skew = useServerSkewMs(batchId);
  const job = newestJob(jobs);
  // request_created_at 은 새 서버만 싣는다(롤링 배포 창) -- 없으면 잡을 만든 때부터 잰다.
  const input = { requestCreatedAt: it.request_created_at ?? job?.created_at, requestState: it.request_state,
                  requestEndedAt: it.completed_at, job };
  const live = segmentsOf(input, 0)?.live === true;
  const now = useNow(1000, live);
  const t = segmentsOf(input, (Math.min(now, readAt + TICK_CAP_S * 1000) + skew) / 1000);
  if (t === null) return <p className="text-sm text-muted">시각 기록이 없어 걸린 시간을 알 수 없습니다.</p>;
  const parts = t.segments.map((s, i) => ({ phase: s.phase, sec: s.end - s.start, live: t.live && i === t.segments.length - 1,
                                             unsplit: t.unsplit && s.phase === "execution" }));
  const start = t.segments[0].start;
  const end = t.segments[t.segments.length - 1].end;
  const iso = (sec: number) => new Date(sec * 1000).toISOString();
  const cur = t.live ? parts[parts.length - 1] : null;
  const name = (p: { phase: keyof typeof PHASE_INFO }): string =>
    `${PHASE_INFO[p.phase].label}${t.unsplit && p.phase === "execution" ? "(Volcano 대기 포함)" : ""}`;
  const sentence = parts.map((p) => `${name(p)} ${secText(p.sec)}`).join(", ");
  return (
    <div className="max-w-3xl">
      <p className="flex flex-wrap items-baseline gap-x-2 text-sm text-muted">
        <span className="text-xl font-semibold text-ink">{`${secText(end - start)}${t.live ? "째" : ""}`}</span>
        {cur !== null && <span className="text-ink">{`지금 ${PHASE_INFO[cur.phase].label} 중`}</span>}
        <span>{`${kstStampBare(iso(start))} 시작${t.live ? "" : ` → ${kstClock(iso(end), iso(start))} 끝`}`}</span>
      </p>
      <PhaseBar parts={parts} label={`단계별 소요 시간: ${sentence}`} />
      <ul className="mt-1 flex flex-wrap gap-x-5 gap-y-1 text-sm" aria-label="단계별 소요 시간">
        {parts.map((p) => (
          <li key={p.phase} className="flex items-center gap-1.5" aria-current={p.live ? "step" : undefined}>
            <span aria-hidden className={`h-2.5 w-2.5 shrink-0 rounded-sm ${PHASE_INFO[p.phase].fill} ${
              p.live ? "motion-safe:animate-pulse" : ""}`} />
            <span className="text-muted">{name(p)}</span>
            <span className={`tabular-nums text-ink ${p.live || PHASE_INFO[p.phase].work ? "font-semibold" : ""}`}>
              {`${secText(p.sec)}${p.live ? "째" : ""}`}</span>
          </li>
        ))}
      </ul>
      {it.status === "Stopped" && (
        <p className="mt-1 text-sm text-muted">배치 일시중단으로 멈춘 작업입니다 — 재시작하면 처음부터 다시 잽니다.</p>)}
      {t.live && stale && <p className="mt-1 text-sm text-muted">갱신이 끊겼습니다 — 마지막으로 확인한 상태입니다.</p>}
    </div>
  );
}
