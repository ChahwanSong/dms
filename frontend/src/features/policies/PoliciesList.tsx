import { usePolicies } from "./usePolicies";
import { PolicyDialog } from "./PolicyDialog";
import { SyncPairsPanel } from "./SyncPairsPanel";
import { Card } from "../../components/ui/Card";
import { Button } from "../../components/ui/Button";
import { ApiError } from "../../lib/api";
import { kstStampOrDash } from "../../lib/datetime";
import type { Policy } from "../../lib/types";
import { policyBatchLimit } from "../../lib/fanoutLimits";

export function humanSeconds(s: number | null): string {
  if (s === null) return "—";
  if (s % 86400 === 0) return `${s}s (${s / 86400}d)`;
  if (s % 3600 === 0) return `${s}s (${s / 3600}h)`;
  if (s % 60 === 0) return `${s}s (${s / 60}m)`;
  return `${s}s`;
}

// 도구별 용도(2026-09-30 정책 화면 개선): 정책 키(placement.TOOL_TO_POLICY)마다 무엇을 하는
// 도구인지 한 줄로 -- "scan / dsync / nsync / rm" 만으로는 운영자가 dsync 와 nsync 의 차이
// (같은 노드 공존 vs 노드 간)를 화면에서 알 수 없었다. 카드 제목은 정책 키 그대로다(사용자 결정
// 2026-10-01: "동기화·노드 간 동기화 등의 이름 대신 dsync, nsync 등으로") -- 수정 창 제목·감사
// 로그 대상과 같은 이름. 실행 도구 이름이 키와 다른 scan(dscan)·rm(drm)만 옆에 도구명을 단다.
export const TOOL_INFO: Record<string, { binary: string; help: string }> = {
  scan: { binary: "dscan",
          help: "디렉토리를 훑어 파일 수·용량·데이터 온도 리포트를 만듭니다." },
  dsync: { binary: "dsync",
           help: "소스·목적지를 함께 마운트한 노드가 있을 때 쓰는 sync 입니다(기본)." },
  nsync: { binary: "nsync",
           help: "소스·목적지를 함께 마운트한 노드가 없을 때, 서로 다른 노드 사이로 옮기는 sync 입니다." },
  rm: { binary: "drm",
        help: "대상 디렉토리를 병렬로 지웁니다 — 미리보기 확인 뒤에만 실행됩니다." },
};

function Metric({ label, value, sub }: { label: string; value: React.ReactNode; sub?: React.ReactNode }) {
  return (
    // break-keep: 칸이 좁아지면 한국어가 낱자 단위로 끊겼다("낮춰집/니다", "프로세/스") -- 단어 사이에서만 줄바꿈.
    <div className="rounded-lg border border-line px-3 py-2 break-keep">
      <div className="text-xs text-muted">{label}</div>
      <div className="mt-0.5 font-semibold tabular-nums">{value}</div>
      {sub && <div className="text-xs text-muted mt-0.5">{sub}</div>}
    </div>
  );
}

function PolicyCard({ p }: { p: Policy }) {
  const info = TOOL_INFO[p.tool];
  const on = p.enabled === 1;
  return (
    <article className={`rounded-card border bg-surface p-4 ${on ? "border-line" : "border-bad/40"}`}
             aria-label={`${p.tool} 정책`}>
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <span className="font-mono text-base font-semibold">{p.tool}</span>
            {info && info.binary !== p.tool && (
              <span className="text-xs text-muted">도구 <code className="rounded bg-panel px-1.5 py-0.5">{info.binary}</code></span>
            )}
            <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
              on ? "text-ok bg-okbg" : "text-bad bg-badbg"}`}>{on ? "활성" : "비활성"}</span>
          </div>
          {info && <p className="mt-1 text-xs text-muted">{info.help}</p>}
          {!on && (
            <p className="mt-1 text-xs text-bad">비활성 — 이 도구의 새 작업은 계획 단계에서 거부됩니다(policy_disabled).</p>
          )}
        </div>
        <PolicyDialog policy={p} trigger={<Button variant="ghost">수정</Button>} />
      </header>
      {/* 지표 여섯 칸(노드·노드당 프로세스·우선순위·큐·타임아웃 둘 -- 2026-12-15 병렬 한 칸을 둘로)은 한 격자(사용자 요청 2026-10-02: "한 줄에 다 들어갈 것 같은데
          두 줄에 걸쳐 있다 -- 부족하면 자연스럽게 두 줄로"). auto-fit + 최소 폭 11rem: 넓으면 한 줄에 다,
          좁아지면 칸 수가 줄며 줄바꿈된다(고정 3열+2열 두 격자였다). */}
      <div aria-label="정책 지표" className="mt-3 grid gap-2 grid-cols-[repeat(auto-fit,minmax(11rem,1fr))]">
        {/* 노드·노드당 프로세스는 「기본 / 배치 지정 상한」 두 지표(2026-12-15 사용자 결정 「정책을 기본값·상한 둘로」 -- 옆의
            「우선순위(기본 / 최대)」 모양). 상한이 기본값과 같아도 생략하지 않는다: 이번 사고(배치가 32 를 지정했는데 8 로 잘림)는
            「8 이 기본값이자 상한」이라는 사실이 안 보여서 났다. nsync 는 노드가 **면당**(소스·목적지 각각) 한도다
            (placement.resolve_fanout) -- 합계는 2배. dsync·scan·rm 은 한 노드 집합이라 1배. */}
        {(() => {
          const nodesCap = policyBatchLimit(p, "node_count");
          const procsCap = policyBatchLimit(p, "procs_per_node");
          const capSub = (cap: number | null, def: number) => cap === null
            ? "배치 지정 상한 값이 올바르지 않습니다 — 지정한 배치는 계획 때 거부됩니다"
            : cap === def ? "배치 지정 상한을 따로 정하지 않음 — 기본값과 같음" : "배치가 더 크게 지정하면 상한으로 낮춰집니다";
          const side = p.tool === "nsync" ? 2 : 1;
          const total = (n: number, ppn: number) => (side === 2
            ? `양쪽 합계 ${2 * n}노드 · ${2 * n * ppn}개 프로세스` : `${n * ppn}개 프로세스`);
          // 배치 지정 시 최대는 상한이 기본값보다 클 때만(같으면 같은 수를 되풀이할 뿐이다)
          const raised = nodesCap !== null && procsCap !== null
            && (nodesCap !== p.max_nodes || procsCap !== p.procs_per_node) ? total(nodesCap, procsCap) : null;
          return (<>
            <Metric label="노드(기본 / 배치 지정 상한)"
                    value={`${p.max_nodes} / ${nodesCap ?? "?"}`}
                    sub={`${side === 2 ? "소스·목적지 각각 · " : ""}${capSub(nodesCap, p.max_nodes)}`} />
            <Metric label="노드당 프로세스(기본 / 배치 지정 상한)"
                    value={`${p.procs_per_node} / ${procsCap ?? "?"}`}
                    sub={<>
                      <span className="block">{capSub(procsCap, p.procs_per_node)}</span>
                      <span className="block">{`기본 최대 ${total(p.max_nodes, p.procs_per_node)}${raised === null
                        ? "" : ` · 배치 지정 시 최대 ${raised}`}`}</span>
                    </>} />
          </>);
        })()}
        {/* sync 의 기본 우선순위는 늘 dsync 정책 값이다(domain.resolve_priority -- 제출 시점엔 도구가 정해지지 않는다, 2026-11-11).
            nsync 행의 기본값은 어디에서도 읽히지 않으니 값 대신 그 사실을 보이고, dsync 쪽엔 nsync 실행에도 적용됨을 단다. */}
        <Metric label="우선순위(기본 / 최대)"
                value={p.tool === "nsync" ? `dsync 따름 / ${p.max_priority}` : `${p.default_priority} / ${p.max_priority}`}
                sub={p.tool === "nsync" ? "기본값은 dsync 정책 값을 씁니다 · 요청이 최대보다 높으면 최대로 낮춰집니다"
                  : p.tool === "dsync" ? "기본값은 nsync 로 실행되는 sync 에도 적용 · 요청이 최대보다 높으면 최대로 낮춰집니다"
                  : "요청이 최대보다 높으면 최대로 낮춰집니다"} />
        <Metric label="큐" value={p.queue} sub="Volcano 큐" />
        {/* scan 은 미리보기가 없어 이 값이 쓰이지 않는다(stepper: 사전 점검 뒤 바로 실행, 사전 점검·재점검은 고정 10분 --
            2026-11-04 결함 #5). 수정 창 캡션과 같게 값 대신 「쓰지 않음」(2026-11-11). */}
        <Metric label="미리보기 타임아웃"
                value={p.tool === "scan" ? "쓰지 않음"
                  : p.preview_timeout_seconds === null ? "없음" : humanSeconds(p.preview_timeout_seconds)}
                sub={p.tool === "scan" ? "scan 은 미리보기가 없습니다" : undefined} />
        <Metric label="실행 타임아웃" value={humanSeconds(p.execution_timeout_seconds)} />
      </div>
      {(p.updated_at || p.updated_by) && (
        <p className="mt-3 text-xs text-muted">
          마지막 수정 {kstStampOrDash(p.updated_at)}{p.updated_by ? ` · ${p.updated_by}` : ""}
        </p>
      )}
    </article>
  );
}

export function PoliciesList() {
  const q = usePolicies();
  return (
    <section className="space-y-4">
      <div>
        <h1 className="text-2xl font-bold">정책</h1>
        <p className="mt-1 text-sm text-muted">
          도구별 실행 한도입니다 — 작업이 쓸 노드·프로세스 수, 스케줄링 큐·우선순위, 타임아웃을 정합니다.
          노드·프로세스는 기본값을 쓰고, 배치가 지정하면 배치 지정 상한까지 올라갈 수 있습니다.
          노드·프로세스(기본값·배치 지정 상한)·큐·최대 우선순위는 이후 계획되는 작업부터(진행 중인 배치의 아직 시작하지 않은 항목
          포함 — 이미 계획된 항목은 그대로), 기본 우선순위는 이후 제출되는 작업부터, 타임아웃은 진행 중 작업의 다음 단계부터
          적용됩니다.
          워커는 노드당 프로세스 수만큼 CPU 코어를 요청합니다 — 노드가 담을 수 있는 만큼(노드 CPU 상한)을 넘으면 계획 때
          그 상한으로 줄어들고, 1코어도 못 담는 노드는 후보에서 빠집니다.
        </p>
      </div>
      {q.isLoading ? <p className="text-muted">불러오는 중…</p> : q.isError ? (
        <Card><p className="text-bad">{(q.error as ApiError).message}</p></Card>
      ) : (
        /* 한 줄에 카드 하나(사용자 결정 2026-10-01) -- 두 열 격자는 카드 높이가 달라 눈이 지그재그로 돈다. */
        <div className="space-y-4">
          {(q.data ?? []).map((p) => <PolicyCard key={p.tool} p={p} />)}
        </div>
      )}
      <SyncPairsPanel />
    </section>
  );
}
