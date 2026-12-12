import { Link } from "react-router-dom";
import { loadErrorText, useInfraMetrics, useJobMetrics } from "./useMetrics";
import { NodeMetricsSection } from "./NodeMetricsSection";
import { JobStatsSection } from "./JobStatsSection";
import { QueueSection } from "./QueueSection";
import { MetricTile } from "../../components/ui/MetricTile";
import { Card } from "../../components/ui/Card";
import { StatusPill } from "../../components/ui/StatusPill";
import type { PillVariant } from "../../lib/jobState";
import type { InfraArtifactBase, InfraComponent, StateCount } from "../../lib/types";
import { reasonText } from "../../lib/api";
import { sameRepoTag, withoutDigest } from "../../lib/imageRef";

// KPI는 잡 상태의 집합 합산이다. 옛 스텁의 요청 목록 즉석 계산은 페이지네이션
// 상한(50건)에 걸려 총계가 거짓이 됐다 -- 백엔드 GROUP BY 집계로 바꾼다(설계 §4.1).
// 집합은 domain.DataJobState 기준: 비종단 중 Pending만 "대기", 나머지가 "실행 중".
const RUNNING_STATES = new Set(
  ["Preflight", "PreviewRunning", "ConfirmPending", "Executing", "Running"]);
// 「실패(24h)」 = Failed·TimedOut 만(2026-10-27 d192 에 서버 분해 표가 같은 정의로 맞춰졌다 -- metrics._FAILED_STATES,
// JobStatsSection Breakdown 주석). 거부(Rejected)·취소·만료(Cancelled·PreviewExpired)를 여기에 더하지 마라: 아래 잡 통계의
// 「실패」 열과 숫자가 어긋나고, 사람이 멈춘 잡이 실패 경보로 보인다.
const FAILED_STATES = new Set(["Failed", "TimedOut"]);

export function kpiFromStates(byState: StateCount[]) {
  const sum = (pred: (s: string) => boolean) =>
    byState.filter((r) => pred(r.state)).reduce((a, r) => a + r.count, 0);
  return {
    running: sum((s) => RUNNING_STATES.has(s)),
    pending: sum((s) => s === "Pending"),
    succeeded: sum((s) => s === "Succeeded"),
    failed: sum((s) => FAILED_STATES.has(s)),
  };
}

// 판정 배지: 릴리스 화면(releasePillVariant)과 같은 이유로 공용 pillVariant를
// 고치지 않는다 -- applied/progressing은 공용 매핑이 모르는 어휘다.
const VERDICT_VARIANT: Record<string, PillVariant> = {
  applied: "ok", progressing: "busy", failed: "bad",
};

// 아티팩트 경로 점검 경고 줄(2026-11-23 사고 -- API 파드가 공유 스토리지 미마운트 노드에 떠 작업 출력·scan 리포트가 「없음」으로만
// 보였고, 이 화면엔 아무 신호가 없었다). 실패일 때만 컴포넌트 행 아래 한 줄(드리프트 줄과 같은 모양) + 점검 화면 링크. 모름(null·
// 확인 대기)은 경고하지 않는다 -- 실패가 아니다. api_pods_failing = 보고가 살아 있는 다른 API 파드 중 실패 수(서버가 fresh 만 센다).
export function artifactBaseWarning(component: string, ab: InfraArtifactBase | null | undefined): string | null {
  if (!ab) return null;
  if (component === "dms-api") {
    const self = ab.api?.ok === false;
    const others = typeof ab.api_pods_failing === "number" && ab.api_pods_failing > 0 ? ab.api_pods_failing : 0;
    if (self) {
      const where = ab.api?.node_name ? `노드 ${ab.api.node_name}` : "노드 모름";
      return `API 파드(${where})가 아티팩트 경로를 읽지 못합니다 — 작업 출력·scan 리포트가 보이지 않을 수 있습니다`
        + (ab.api?.reason ? ` (${reasonText(ab.api.reason)})` : "");
    }
    if (others > 0) {
      // 시작 게이트에 막혀 Ready 를 기다리는 파드(서비스 밖)로는 조회가 가지 않는다 -- 그때 맞는 말은 「롤아웃이 멈춤」이다
      // (2026-11-23 d40 실증: 게이트 대기 새 파드에도 「그 파드로 간 조회는 …」이라고 했다).
      const waiting = typeof ab.api_pods_failing_waiting === "number" ? Math.min(ab.api_pods_failing_waiting, others) : 0;
      const serving = others - waiting;
      if (serving > 0) return `다른 API 파드 ${serving}개가 아티팩트 경로 점검에 실패했습니다 — 그 파드로 간 조회는 작업 출력이 보이지 않을 수 있습니다`;
      return `새 API 파드 ${waiting}개가 아티팩트 경로 점검에 실패해 Ready 를 기다립니다(서비스 밖 — 옛 파드가 계속 서비스) — 롤아웃이 멈춰 `
        + "있으니 그 노드의 공유 스토리지 마운트를 확인하세요";
    }
    return null;
  }
  if (component === "dms-controller") {
    const c = ab.controller;
    if (!c || c.pending || c.ok !== false) return null;
    const where = c.node_name ? `노드 ${c.node_name}` : "노드 모름";
    return `컨트롤러(${where})가 아티팩트 경로 점검에 실패했습니다${c.reason ? ` — ${reasonText(c.reason)}` : ""}`;
  }
  return null;
}

export function Dashboard() {
  const jobsQ = useJobMetrics(24);
  const infraQ = useInfraMetrics();
  // 방어적 정규화 -- 배열 아닌 페이로드 하나가 화면을 죽이면 안 된다. 배열이 아니면(로딩·조회 실패·구 서버) null(모름)이고
  // 타일은 0 이 아니라 「—」다(2026-11-11 -- 예전엔 [] 로 접어 첫 조회가 실패해도 「실행 중 0 · 대기 0 …」이 정상값처럼 떴다).
  // 「실행 중」·「대기」는 창 없는 비종단 집계(live_by_state)다 -- 24h 창(by_state)으로 세면 이틀째 도는 sync·하루 넘게
  // 확인을 기다리는 잡이 빠져 위 큐 현황과 다른 「실행 중 0」이 됐다(2026-11-11). 성공·실패는 창 그대로(라벨에 24h).
  const live = Array.isArray(jobsQ.data?.live_by_state) ? kpiFromStates(jobsQ.data.live_by_state) : null;
  const win = Array.isArray(jobsQ.data?.by_state) ? kpiFromStates(jobsQ.data.by_state) : null;
  const components = Array.isArray(infraQ.data?.components)
    ? infraQ.data.components : [];
  const jobImage = infraQ.data?.job_image;
  const artifactBase = infraQ.data?.artifact_base;
  // 드리프트 = live(워크로드 파드템플릿)와 동봉 매니페스트가 "둘 다 있고" 다르다.
  // 어느 한쪽이 null 이면 비교하지 않는다 -- 추측 금지(설계 §4).
  // 비교는 repo:tag 로 한다(2026-12-12): 릴리스가 digest 로 고정되는데 동봉 매니페스트엔 digest 가 없어, 글자 그대로 비교하면
  // 같은 태그로 배포해도 늘 드리프트다.
  const drifted = (c: InfraComponent) =>
    c.image != null && c.manifest_image != null && !sameRepoTag(c.image, c.manifest_image);
  return (
    <section className="space-y-5">
      <h1 className="text-2xl font-bold">대시보드</h1>
      {/* 큐 흐름이 맨 위 대표 카드다(2026-10-16 사용자 지시 「3번의 내용이 대시보드의 제일 위에 대표적으로 보여지게
          해줘」) -- KPI 타일보다 먼저. 잡 통계와 달리 DB 집계 창이 아니라 라이브 단계·PodGroup 을 본다(설계 §3). */}
      <QueueSection />
      {/* 5타일: md 폭에서 5열은 타일당 ~130px -- MetricTile(라벨 한 줄 + 숫자)이
          충분히 읽힌다(실측). 좁은 폭은 2열 그대로. */}
      {jobsQ.isError && !jobsQ.data && (
        <p className="text-bad text-sm">{loadErrorText("잡 집계를", jobsQ.error)}</p>
      )}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <MetricTile label="실행 중" value={live?.running ?? "—"} />
        <MetricTile label="대기" value={live?.pending ?? "—"} />
        <MetricTile label="성공(24h)" value={win?.succeeded ?? "—"} />
        <MetricTile label="실패(24h)" value={win?.failed ?? "—"} />
        {/* 계획 거부는 data_jobs 가 생기기 전의 종단이라 위 4타일(전부 by_state
            = data_jobs 집계) 밖이다 -- results 집계 필드가 유일한 원천. 0 은
            0 으로 표기한다(null≠0 -- 거부 없음은 정상값). 응답이 없으면(로딩·실패) 모름이라 「—」. */}
        <MetricTile label="계획 거부(24h)"
                    value={typeof jobsQ.data?.plan_rejected === "number" ? jobsQ.data.plan_rejected : "—"} />
      </div>
      {/* grid 에 홀로 남은 컴포넌트 카드는 md 반폭이 어색해 전폭으로 편다. */}
      <Card>
        <h2 className="font-medium mb-3">컴포넌트</h2>
        {infraQ.isLoading && <p className="text-muted text-sm">불러오는 중…</p>}
        {infraQ.isError && !infraQ.data && (
          <p className="text-bad text-sm">{loadErrorText("컴포넌트 상태를", infraQ.error)}</p>
        )}
        <ul className="space-y-2 text-sm">
          {components.map((c) => (
            <li key={c.component} className="space-y-1">
              <div className="flex items-center gap-2">
                <span className="shrink-0">{c.component}</span>
                <span className="text-muted text-xs truncate grow" title={c.image ?? undefined}>
                  {c.image != null ? withoutDigest(c.image) : "—"}
                </span>
                {/* neutral 이다: 드리프트는 포탈 롤아웃 직후 반드시 생기는 정상
                    상태이고, 같은 행의 bad 는 이미 verdict=failed 를 뜻한다.
                    빨강을 겹치면 정상 롤아웃마다 "고장" 으로 오독돼 알람 피로가
                    구조적으로 생긴다. 긴급함은 아래 문장(미래형 + 되돌림 결과)이
                    진다 -- 배지는 눈을 그 문장으로 끌기만 하면 된다. */}
                {drifted(c) && <StatusPill state="드리프트" variant="neutral" />}
                <span className="text-xs tabular-nums shrink-0">
                  {`${c.ready ?? "—"}/${c.desired ?? "—"}`}
                </span>
                <StatusPill state={c.verdict ?? "unknown"}
                            variant={c.verdict ? VERDICT_VARIANT[c.verdict] : "neutral"} />
              </div>
              {/* 롤아웃이 성공(applied)해도 뜨는 줄이다 -- 고장이 아니라 "매니페스트가
                  아직 옛 태그"라는 뜻이며, 문장은 그 결과(다음 apply의 되돌림)를
                  미래형으로 말한다. 한 개의 템플릿 리터럴 = 한 개의 텍스트 노드. */}
              {drifted(c) && (
                <p className="text-xs text-bad">
                  {`매니페스트 ${c.manifest_image} — 다음 kubectl apply가 이 태그로 되돌립니다`}
                </p>
              )}
              {artifactBaseWarning(c.component, artifactBase) !== null && (
                <p className="text-xs text-bad break-keep">
                  {artifactBaseWarning(c.component, artifactBase)}{" "}
                  <Link to="/admin/artifact-base" className="whitespace-nowrap text-accent hover:underline">점검 결과 보기</Link>
                </p>
              )}
            </li>
          ))}
        </ul>
        {jobImage?.live && jobImage?.manifest && !sameRepoTag(jobImage.live, jobImage.manifest) && (
          <p className="mt-3 text-xs text-bad">
            {/* source=db(릴리스의 job-image 오버라이드)면 apply 는 되돌리지 못한다
                -- 같은 문구를 쓰면 거짓 경고가 된다(슬라이스 35). */}
            {jobImage.source === "db"
              ? `잡 이미지 ${withoutDigest(jobImage.live)} · 매니페스트 ${jobImage.manifest} — 릴리스 오버라이드가 우선이라 kubectl apply 로 되돌아가지 않습니다`
              : `잡 이미지 ${withoutDigest(jobImage.live)} · 매니페스트 ${jobImage.manifest} — 다음 kubectl apply가 매니페스트 값으로 되돌립니다`}
          </p>
        )}
      </Card>
      <NodeMetricsSection />
      <JobStatsSection />
      {/* 「최근 작업」 카드는 제거됐다(2026-08-23 사용자 결정): 작업 메뉴의
          「전체 작업」 화면(요청자 열·필터·무한 스크롤)과 중복이었다 -- 대시보드는
          개요(KPI·컴포넌트·큐·통계)만 남긴다. */}
    </section>
  );
}
