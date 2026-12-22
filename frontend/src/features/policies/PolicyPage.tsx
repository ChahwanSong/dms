import type { ReactNode } from "react";
import { usePolicies } from "./usePolicies";
import { PolicyDialog } from "./PolicyDialog";
import { PolicyHeader } from "./PolicyTabs";
import { SiteLimitsSection } from "./SiteLimitsSection";
import { TOOL_INFO, numText, secondsText, type PolicyTool } from "./policyText";
import { Card } from "../../components/ui/Card";
import { Button } from "../../components/ui/Button";
import { ApiError } from "../../lib/api";
import { kstStampOrDash } from "../../lib/datetime";
import type { Policy } from "../../lib/types";
import { policyBatchLimit } from "../../lib/fanoutLimits";

// 도구 하나의 정책 화면(2026-12-22 -- 도구 넷과 허용 쌍이 한 페이지에 다 있던 것을 탭 하나 = 도구 하나로).
// 짜임: 한 장의 시트다. 「수정」 하나가 바꾸는 값이 전부 이 시트 안에 있고, 왼쪽은 값(병렬 자원 → 스케줄링 · 타임아웃), 오른쪽 좁은 칸은
// 그 값을 읽는 데 필요한 설명(노드 CPU 상한 · 바꾼 값이 적용되는 때)이다 -- 예전 머리의 다섯 줄 문단과 지표 칸마다 붙던 설명을 값에서
// 떼어냈다. nsync 의 Site 쌍별 추가 한도는 「수정」이 바꾸는 값이 아니라 따로 더하고 지우는 행이라 시트 밖의 자기 카드다.

// 숫자 크기는 시트 하나에서 하나다: 가장 긴 숫자가 제 칸에 들어가는 크기를 두 식이 함께 쓴다(칸마다 고르면 8 은 크고 1,024 는 작아 크기가
// 곧 중요도처럼 읽힌다). 노드는 int4 상한까지 저장되므로 마지막 단은 아주 긴 값의 자리다.
// 이 시트가 앞세우는 값이라 좁은 폭에서도 아래 스케줄링·타임아웃 값(Fact 의 text-lg)보다 작게 하지 않는다 -- 375 에서 다섯 글자(1,024)면
// 16px 로 줄어 위계가 뒤집혔다(2026-12-22 리뷰). 마지막 단만 예외다(그 크기로는 칸에 들어가지 않는다).
const FIGURE_SIZE = ["text-2xl lg:text-3xl", "text-xl sm:text-2xl lg:text-3xl", "text-lg sm:text-xl lg:text-3xl",
                     "text-[11px] sm:text-xs lg:text-base"] as const;
type FigureSize = (typeof FIGURE_SIZE)[number];
const figureSize = (longest: number): FigureSize => FIGURE_SIZE[longest <= 3 ? 0 : longest <= 5 ? 1 : longest <= 7 ? 2 : 3];

/** 곱셈식의 한 칸: 라벨 위, 큰 숫자 아래. 연산자(× · =)는 칸 사이 여백의 의사 요소다(dl 안에는 dt·dd 만 둔다). */
function Figure({ label, value, size, op }: { label: string; value: string; size: FigureSize; op?: "×" | "=" }) {
  const opCls = op === undefined ? "" : `pl-5 sm:pl-8 before:absolute before:bottom-0 before:left-0.5 sm:before:left-1.5
    before:text-sm before:leading-8 sm:before:text-lg sm:before:leading-9 lg:before:leading-9 before:text-ink/60 ${
    op === "×" ? "before:content-['×']" : "before:content-['=']"}`;
  return (
    <div className={`relative flex min-w-0 flex-col justify-end ${opCls}`}>
      <dt className="break-keep text-xs text-ink/70">{label}</dt>
      <dd className={`mt-1 font-semibold leading-8 tabular-nums sm:leading-9 lg:leading-9 ${size} ${value === "?" ? "text-bad" : ""}`}>{value}</dd>
    </div>
  );
}

const totalOf = (nodes: number | null, procs: number | null, perSide: boolean): number | null =>
  nodes === null || procs === null ? null : (perSide ? 2 : 1) * nodes * procs;
// null = 저장된 값이 올바르지 않음(변조) -- 0 이나 기본값으로 지어내지 않고 「?」로 보인다.
const show = (n: number | null): string => (n === null ? "?" : numText(n));

/** 「노드 × 노드당 프로세스 = 최대 프로세스」 한 줄. nsync 는 노드 한도가 면당(소스·목적지 각각 -- placement.resolve_fanout)이라 곱하기 2 를
 *  식에 드러낸다: 예전 「양쪽 합계 16노드 · 128개 프로세스」는 노드 칸의 8 과 어떻게 이어지는지 스스로 셈해야 했다.
 *  넓은 폭에서는 칸 폭을 고정한다: 남는 폭을 칸이 나눠 가지면 연산자와 숫자가 떨어져 식으로 읽히지 않는다. 앞 두 칸의 폭은 도구가 달라도
 *  같아 탭을 오갈 때 숫자가 제자리에 있다. 좁은 폭의 네 칸 비율은 360 에서 다섯 글자(1,024)가 프로세스·합계 칸에 text-xl 로 들어가는
 *  값이다(앞 칸은 연산자 자리가 없어 좁아도 된다). */
function Equation({ nodes, procs, perSide, size }: {
  nodes: number | null; procs: number | null; perSide: boolean; size: FigureSize;
}) {
  return (
    <dl className={`mt-3 grid items-stretch ${perSide ? "grid-cols-[1fr_1.27fr_1.13fr_1.4fr] lg:grid-cols-[7rem_9rem_9rem_10rem]"
      : "grid-cols-3 lg:grid-cols-[7rem_9rem_10rem]"}`}>
      <Figure label={perSide ? "노드(면당)" : "노드"} value={show(nodes)} size={size} />
      <Figure op="×" label="노드당 프로세스" value={show(procs)} size={size} />
      {perSide && <Figure op="×" label="면(소스·목적지)" value="2" size={size} />}
      <Figure op="=" label="최대 프로세스" value={show(totalOf(nodes, procs, perSide))} size={size} />
    </dl>
  );
}

function FanoutRow({ title, hint, children, note }: {
  title: string; hint: string; children: ReactNode; note?: ReactNode;
}) {
  return (
    <div role="group" aria-label={title}>
      <p className="break-keep text-sm">
        <span className="font-medium">{title}</span>
        <span className="ml-2 text-xs text-ink/70">{hint}</span>
      </p>
      {children}
      {note && <p className="mt-2 break-keep text-xs text-ink/70">{note}</p>}
    </div>
  );
}

/** 배치 지정 상한 줄 아래 한 문장. 상한이 기본값과 같아도 줄을 생략하지 않는다(2026-12-15 사고: 배치가 32 를 지정했는데 8 로 잘렸고
 *  「8 이 기본값이자 상한」이라는 사실이 화면 어디에도 없었다). */
function CapNote({ p, nodesCap, procsCap }: { p: Policy; nodesCap: number | null; procsCap: number | null }) {
  const bad = [nodesCap === null ? "노드" : null, procsCap === null ? "노드당 프로세스" : null].filter(Boolean);
  if (bad.length > 0) {
    return (
      <span className="text-bad">
        {`배치 지정 상한 값이 올바르지 않습니다(${bad.join("·")}) — 지정한 배치는 계획 때 거부됩니다`}
      </span>
    );
  }
  const same = [nodesCap === p.max_nodes ? "노드" : null, procsCap === p.procs_per_node ? "노드당 프로세스" : null].filter(Boolean);
  if (same.length === 2) return <>상한을 따로 정하지 않음 — 기본값과 같습니다. 배치가 더 크게 지정해도 기본값까지입니다.</>;
  return (
    <>
      배치가 더 크게 지정하면 이 상한으로 낮춰집니다.
      {same.length === 1 && ` ${same[0]}는 상한을 따로 정하지 않음 — 기본값과 같습니다.`}
    </>
  );
}

function Fact({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="min-w-0">
      <dt className="break-keep text-xs text-ink/70">{label}</dt>
      <dd className="mt-1 break-keep text-lg font-semibold leading-7 [overflow-wrap:anywhere]">{value}
        {sub && <span className="block break-keep text-xs font-normal leading-4 text-ink/70">{sub}</span>}
      </dd>
    </div>
  );
}

const H3 = "text-base font-semibold";

function Sheet({ p, tool }: { p: Policy; tool: PolicyTool }) {
  const info = TOOL_INFO[tool];
  const on = p.enabled === 1;
  const perSide = tool === "nsync";
  const nodesCap = policyBatchLimit(p, "node_count");
  const procsCap = policyBatchLimit(p, "procs_per_node");
  const size = figureSize(Math.max(...[p.max_nodes, p.procs_per_node, totalOf(p.max_nodes, p.procs_per_node, perSide),
                                       nodesCap, procsCap, totalOf(nodesCap, procsCap, perSide)].map((n) => show(n).length)));
  return (
    <article aria-label={`${tool} 정책`}
             className={`overflow-hidden rounded-card border bg-surface shadow-soft ${on ? "border-line" : "border-bad/40"}`}>
      <header className="flex items-start justify-between gap-3 px-5 pb-4 pt-5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <h2 className="font-mono text-xl font-semibold leading-7">{tool}</h2>
            <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
              on ? "bg-okbg text-ok" : "bg-badbg text-bad"}`}>{on ? "활성" : "비활성"}</span>
            {info.binary !== tool && (
              <span className="text-xs text-ink/70">실행 도구 <code className="rounded bg-panel px-1.5 py-0.5">{info.binary}</code></span>
            )}
          </div>
          <p className="mt-1 break-keep text-sm text-ink/70">{info.help}</p>
        </div>
        <PolicyDialog policy={p} trigger={<Button variant="ghost" className="shrink-0 whitespace-nowrap">수정</Button>} />
      </header>
      {!on && (
        <p className="mx-5 mb-4 break-keep rounded-lg bg-badbg px-3 py-2 text-sm text-bad">
          비활성 — 이 도구의 새 작업은 계획 단계에서 거부됩니다(policy_disabled).
        </p>
      )}
      <div className="grid border-t border-line xl:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0">
          <section className="space-y-5 px-5 py-5">
            <h3 className={H3}>병렬 자원</h3>
            <FanoutRow title="기본값" hint="단건 작업과 노드·프로세스를 비운 배치">
              <Equation nodes={p.max_nodes} procs={p.procs_per_node} perSide={perSide} size={size} />
            </FanoutRow>
            <div className="border-t border-line" />
            <FanoutRow title="배치 지정 상한" hint="배치가 노드·프로세스를 지정할 때 올라갈 수 있는 끝"
                       note={<CapNote p={p} nodesCap={nodesCap} procsCap={procsCap} />}>
              <Equation nodes={nodesCap} procs={procsCap} perSide={perSide} size={size} />
            </FanoutRow>
          </section>
          <div className="grid border-t border-line lg:grid-cols-2">
            <section className="px-5 py-5">
              <h3 className={H3}>스케줄링</h3>
              {/* sync 의 기본 우선순위는 늘 dsync 정책 값이다(domain.resolve_priority -- 제출 시점엔 도구가 정해지지 않는다,
                  2026-11-11). nsync 행의 기본값은 어디에서도 읽히지 않으니 값 대신 그 사실을 보이고, dsync 쪽엔 nsync 실행에도
                  적용됨을 단다. */}
              <dl className="mt-3 grid grid-cols-[1fr_1.15fr_.8fr] gap-x-3">
                <Fact label="큐(Volcano)" value={p.queue} />
                <Fact label="기본 우선순위" value={perSide ? "dsync 따름" : p.default_priority} />
                <Fact label="최대 우선순위" value={p.max_priority} />
              </dl>
              <p className="mt-3 break-keep text-xs text-ink/70">
                {perSide ? "기본값은 dsync 정책 값을 씁니다. " : tool === "dsync" ? "기본값은 nsync 로 실행되는 sync 에도 적용됩니다. " : ""}
                요청이 최대보다 높으면 최대로 낮춰집니다.
              </p>
            </section>
            <section className="border-t border-line px-5 py-5 lg:border-l lg:border-t-0">
              <h3 className={H3}>타임아웃</h3>
              {/* scan 은 미리보기가 없어 이 값이 쓰이지 않는다(stepper: 사전 점검 뒤 바로 실행, 사전 점검·재점검은 고정 10분 --
                  2026-11-04 결함 #5). 수정 창 캡션과 같게 값 대신 「쓰지 않음」(2026-11-11). null 은 「없음」(제한 없음)이다. */}
              <dl className="mt-3 grid grid-cols-2 gap-x-4">
                {tool === "scan"
                  ? <Fact label="미리보기" value="쓰지 않음" sub="scan 은 미리보기가 없습니다" />
                  : p.preview_timeout_seconds === null
                    ? <Fact label="미리보기" value="없음" sub="제한 시간을 두지 않습니다" />
                    : <Fact label="미리보기" value={secondsText(p.preview_timeout_seconds)} sub={`${numText(p.preview_timeout_seconds)}초`} />}
                <Fact label="실행" value={secondsText(p.execution_timeout_seconds)} sub={`${numText(p.execution_timeout_seconds)}초`} />
              </dl>
            </section>
          </div>
        </div>
        <Notes tool={tool} />
      </div>
      {(p.updated_at || p.updated_by) && (
        <p className="border-t border-line px-5 py-3 text-xs text-ink/70">
          마지막 수정 {kstStampOrDash(p.updated_at)}{p.updated_by ? ` · ${p.updated_by}` : ""}
        </p>
      )}
    </article>
  );
}

/** 값 옆의 설명 칸. 예전 화면 머리에 한 문단으로 있던 두 사실(노드 CPU 상한, 적용 시점)이다 -- 적용 시점은 칸마다 달라 표로 가른다. */
function Notes({ tool }: { tool: PolicyTool }) {
  return (
    <div className="grid content-start gap-x-10 gap-y-5 border-t border-line bg-panel/60 px-5 py-5 text-sm md:grid-cols-2
                    xl:grid-cols-1 xl:border-l xl:border-t-0">
      <section>
        <h3 className="font-medium">노드 CPU 상한</h3>
        <p className="mt-1.5 break-keep leading-relaxed text-ink/80">
          워커는 노드당 프로세스 수만큼 CPU 코어를 요청합니다. 노드가 담을 수 있는 만큼(노드 CPU 상한)을 넘으면 계획 때 그 상한으로
          줄어들고, 1코어도 못 담는 노드는 후보에서 빠집니다.
        </p>
      </section>
      <section>
        <h3 className="font-medium">바꾼 값이 적용되는 때</h3>
        <dl className="mt-1.5 space-y-2.5 break-keep leading-relaxed">
          <div>
            <dt className="text-ink/70">노드·프로세스, 큐, 최대 우선순위</dt>
            <dd className="text-ink/80">이후 계획되는 작업부터. 진행 중인 배치의 아직 시작하지 않은 항목도 포함하고, 이미 계획된 항목은 그대로입니다.</dd>
          </div>
          {/* nsync 의 기본 우선순위는 이 화면에서 바뀌지 않는다(dsync 정책 값) -- 적용 시점도 dsync 화면이 말한다 */}
          {tool !== "nsync" && (
            <div><dt className="text-ink/70">기본 우선순위</dt><dd className="text-ink/80">이후 제출되는 작업부터.</dd></div>
          )}
          <div><dt className="text-ink/70">타임아웃</dt><dd className="text-ink/80">진행 중 작업의 다음 단계부터.</dd></div>
        </dl>
      </section>
    </div>
  );
}

export function PolicyPage({ tool }: { tool: PolicyTool }) {
  const q = usePolicies();
  const p = q.data?.find((x) => x.tool === tool);
  const err = q.error as ApiError | null;
  return (
    <section className="space-y-4">
      <PolicyHeader />
      {q.isLoading ? <p className="text-ink/70">불러오는 중…</p> : (
        <>
          {q.data === undefined ? <Card><p role="alert" className="break-keep text-bad">{`정책을 불러오지 못했습니다: ${err?.message ?? ""}`}</p></Card> : (
            <>
              {/* 이미 받은 정책은 재조회가 잠깐 실패해도 그대로 둔다(SyncPairsPanel 과 같은 규칙) */}
              {err && <p role="alert" className="text-sm text-bad">{`최신 정책을 다시 읽지 못했습니다(표시는 직전 값): ${err.message}`}</p>}
              {p === undefined
                ? <Card><p className="break-keep text-bad">{`${tool} 정책이 없습니다 — 이 도구의 작업은 계획 단계에서 거부됩니다(missing_policy).`}</p></Card>
                : <Sheet p={p} tool={tool} />}
            </>
          )}
          {/* 정책을 못 읽어도(또는 nsync 행이 없어도) 쌍 한도 목록·수정은 된다(별개 조회) -- 그때는 「실제 적용」만 견줄 수 없다 */}
          {tool === "nsync" && <SiteLimitsSection policy={p} policyMissing={q.data !== undefined && p === undefined} />}
        </>
      )}
    </section>
  );
}
