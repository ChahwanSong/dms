import { useState } from "react";
import { loadErrorText, useJobMetrics } from "./useMetrics";
import { WindowClampNote, WindowSelect } from "./WindowSelect";
import { Card } from "../../components/ui/Card";
import { Table } from "../../components/ui/Table";
import { BarChart, r2 } from "../../components/ui/BarChart";
import { reasonText } from "../../lib/api";
import { kstStampBare } from "../../lib/datetime";
import type { BreakdownRow, JobMetrics, SecondsSummary, StateCount } from "../../lib/types";

const asArray = <T,>(v: unknown): T[] => (Array.isArray(v) ? v : []);

// 종단 집합은 domain.TERMINAL_DATA_JOB_STATES와 동일한 6종. jobState.ts의 TERMINAL_STATES 도 2026-10-08 부터
// 같은 6종이지만, 이 카드는 서버 집계(by_state)의 축을 그대로 따라가야 해서 국소 사본을 유지한다(화면 판정이
// 바뀌어도 통계 분모가 따라 움직이지 않게).
const TERMINAL = new Set(
  ["Succeeded", "Failed", "TimedOut", "Cancelled", "Rejected", "PreviewExpired"]);

// 종단 잡이 없으면 null -- 0%(전패)도 100%(전승)도 아닌 "표본 없음"이다. 비율로
// 뭉개면 화면이 거짓말한다(null ≠ 0 규약).
export function successParts(byState: StateCount[]): { ok: number; terminal: number } | null {
  const terminal = byState.filter((r) => TERMINAL.has(r.state))
    .reduce((a, r) => a + r.count, 0);
  if (terminal === 0) return null;
  const ok = byState.find((r) => r.state === "Succeeded")?.count ?? 0;
  return { ok, terminal };
}

// 문자열 계약("N% (ok/terminal)" 또는 "—")은 유지한다 -- 기존 소비자 호환.
export function successRate(byState: StateCount[]): string {
  const p = successParts(byState);
  if (p === null) return "—";
  return `${Math.round((p.ok / p.terminal) * 100)}% (${p.ok}/${p.terminal})`;
}

// 큰 % 숫자의 톤. 임계(80/50)는 배치 잡 운영 감각의 절단이다: 8할 이상이면
// 건강(ok), 절반 이상이면 주의(busy), 절반 미만은 문제(bad). 클래스명
// text-ok/text-busy/text-bad 는 DS 계약 -- 값(색)만 바꿀 수 있다.
export function rateTone(pct: number): "text-ok" | "text-busy" | "text-bad" {
  if (pct >= 80) return "text-ok";
  if (pct >= 50) return "text-busy";
  return "text-bad";
}

// 성공률 = 큰 % 숫자 + 성공/비성공 스택 미터(슬라이스 20 시절 텍스트 한 줄의
// 대체). 세그먼트 폭은 반올림 전 원비율(r2) -- 표기 47% 와 기하 46.51% 는 다른
// 정밀도를 가져도 된다. 세그먼트 사이 2px 틈은 표면색 구분자(테두리 금지).
function SuccessRateBar({ byState }: { byState: StateCount[] }) {
  const p = successParts(byState);
  if (p === null) return <p className="text-muted text-sm">성공률 — 종단 잡 없음</p>;
  const pct = Math.round((p.ok / p.terminal) * 100);
  const okPct = r2((p.ok / p.terminal) * 100);
  const failed = p.terminal - p.ok;
  return (
    <div>
      <p className="flex items-baseline gap-2">
        <span className={`text-2xl font-semibold tabular-nums ${rateTone(pct)}`}>{pct}%</span>
        {/* "비성공"에는 Failed 외에 TimedOut·Cancelled·Rejected·PreviewExpired 가
            섞여 있어 "실패"라 쓰지 않는다 -- 분모 표기는 종단 총수. */}
        <span className="text-xs text-muted">성공률 · 성공 {p.ok} / 종단 {p.terminal}</span>
      </p>
      <div role="img" aria-label="성공률"
           className="mt-1 flex h-2 gap-0.5 overflow-hidden rounded-full">
        {p.ok > 0 &&
          <div className="bg-ok" style={{ width: `${okPct}%` }} title={`성공 ${p.ok}`} />}
        {failed > 0 &&
          <div className="bg-bad" style={{ width: `${r2(100 - okPct)}%` }}
               title={`비성공 ${failed}`} />}
      </div>
    </div>
  );
}

// NodesList.tsx의 humanBytes와 같은 로직의 국소 사본 -- 그쪽은 export하지 않고,
// 이 표시 하나를 위해 공용 모듈을 만드는 것은 이르다. 단 KiB 단계를 더한다(2026-11-11): NodesList 의 MiB 하한은 디스크
// 총량 전용 관례인데, sync 반영 합계는 짧은 창·작은 sync 에서 1 MiB 미만이 정상이라 「524288 B」 같은 원시 숫자로 나왔다
// (요청 상세 jobs/format.ts·NodeMetricsSection 과 같은 단위 집합).
const BYTE_UNITS: [string, number][] = [
  ["TiB", 1024 ** 4], ["GiB", 1024 ** 3], ["MiB", 1024 ** 2], ["KiB", 1024],
];
function humanBytes(bytes: number | null): string {
  if (bytes === null || !Number.isFinite(bytes)) return "—";
  for (const [unit, size] of BYTE_UNITS) {
    if (bytes >= size) return `${(bytes / size).toFixed(1)} ${unit}`;
  }
  return `${bytes} B`;
}

// humanBytes 와 같은 국소 헬퍼(공용 모듈은 이르다) -- 요약 수치(초)를 사람
// 단위로. 후행 .0 은 소음이라 떨군다("1.0h" 아닌 "1h").
const fmt1 = (n: number) => {
  const s = n.toFixed(1);
  return s.endsWith(".0") ? s.slice(0, -2) : s;
};
export function humanSeconds(s: number | null | undefined): string {
  // null/undefined = 표본 없음 -- 0("0s", 즉시 종료라는 정상값)과 뭉개지 않는다.
  if (s === null || s === undefined || !Number.isFinite(s)) return "—";
  if (s < 60) return `${Math.round(s)}s`;
  if (s < 3600) return `${fmt1(s / 60)}m`;
  if (s < 86400) return `${fmt1(s / 3600)}h`;
  return `${fmt1(s / 86400)}d`;
}

// 숫자 요약 한 행. summary 가 null(표본 없음)이면 세 칸 전부 "—" -- 0 요약으로
// 뭉개면 "즉시 끝났다"는 거짓말이 된다(null ≠ 0 규약). 행 구분선·여백은 boxed 표가 준다.
function SummaryRow({ name, summary }: {
  name: string; summary: SecondsSummary | null | undefined;
}) {
  return (
    <tr>
      <td className="font-medium">{name}</td>
      <td className="tabular-nums">{humanSeconds(summary?.mean_seconds ?? null)}</td>
      <td className="tabular-nums">{humanSeconds(summary?.p50_seconds ?? null)}</td>
      <td className="tabular-nums">{humanSeconds(summary?.p95_seconds ?? null)}</td>
    </tr>
  );
}

// 시간 버킷은 UTC 시간이라 KST 벽시계로 바꾼다: "2026-08-09T01" -> "10시"(2026-11-11 -- 예전엔 글자를 그대로 잘라 KST 10:15
// 잡이 「01시」 막대에 보였다; 화면 시각은 KST 로 통일, lib/datetime.ts). 일 버킷은 서버가 이미 KST 날짜로 접었다
// (metrics_series.kst_day_buckets): "2026-08-09" -> "08-09". 모양을 모르는 버킷은 지어내지 않고 원문 그대로.
export function bucketLabel(bucket: string, kind: "hour" | "day"): string {
  if (kind === "day") return bucket.slice(5);
  const iso = `${bucket}:00:00Z`;
  if (Number.isNaN(Date.parse(iso))) return bucket;
  return `${kstStampBare(iso).slice(11, 13)}시`;
}

// 대시보드 잡 통계 레이아웃(2026-09-30 사용자 보고: "내용별 구분이 안 돼 헷갈리고
// 테이블 boundary 도 없어 보인다"): ① 요약 타일(성공률·상태별·처리 항목·계획 거부)
// ② 내용별 구획(처리량·소요 시간 / 대기 시간 / 분해 / 사유) -- 구획마다 제목과 한 줄 설명
// ③ 차트·표 하나하나를 테두리 박스(Box)로 감싸고 표는 boxed(머리줄 배경·행 구분선).
// Box 는 제목(h3)을 첫 자식으로 가진 div 라 "제목의 가장 가까운 div = 그 블록" 이 성립한다.
function Box({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    // min-w-0: grid 칸의 기본 최소 폭(auto)이 넓은 표의 내용 폭을 따라가 페이지를 가로로 밀었다(375 실측 445px) -- 칸이
    // 화면 폭을 따르고 넓은 표는 Table 래퍼(overflow-x-auto) 안에서 민다.
    <div className="min-w-0 rounded-card border border-line bg-surface p-4">
      <h3 className="font-medium mb-3 text-sm">{title}</h3>
      {children}
    </div>
  );
}

function Group({ title, caption, children }: {
  title: string; caption: string; children: React.ReactNode;
}) {
  return (
    <section className="mt-6" aria-label={title}>
      <div className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-line pb-2">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-ink">
          <span className="h-4 w-1 rounded bg-accent" aria-hidden />{title}
        </h3>
        <p className="text-xs text-muted">{caption}</p>
      </div>
      {children}
    </section>
  );
}

function StatTile({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="rounded-card border border-line bg-panel/60 px-4 py-3">
      <div className="text-xs text-muted">{label}</div>
      <div className="mt-1">{children}</div>
    </div>
  );
}

// 상태별 잡 수(선택한 기간): 많은 순 상위 6개. 성공 초록, 비성공 종단 빨강, 진행·대기 파랑 --
// "무엇이 쌓였나" 의 요약이다(전 상태 목록은 전체 작업 화면의 몫).
function StateCounts({ byState }: { byState: StateCount[] }) {
  if (byState.length === 0) return <p className="text-sm text-muted">잡 없음</p>;
  const rows = [...byState].sort((a, b) => b.count - a.count).slice(0, 6);
  const tone = (s: string) =>
    (s === "Succeeded" ? "text-ok" : TERMINAL.has(s) ? "text-bad" : "text-busy");
  return (
    <ul className="grid grid-cols-2 gap-x-3 gap-y-0.5 text-xs">
      {rows.map((r) => (
        <li key={r.state} className="flex justify-between gap-2">
          <span className={tone(r.state)}>{r.state}</span>
          <span className="tabular-nums font-semibold">{r.count}</span>
        </li>
      ))}
    </ul>
  );
}

// 분해 표의 결과 열(2026-10-27 d192 -- 서버 metrics 의 뜻별 묶음과 같은 한 벌): 실패 = Failed·TimedOut(도구·시스템이 끝내지
// 못함), 거부 = Rejected(점검이 막음), 취소·만료 = Cancelled·PreviewExpired(사람이 멈췄거나 확인하지 않음 -- 배치 일시중단이 끈 잡도 DB 상태가 Cancelled 라 여기 센다). 예전엔 「실패」가
// 종단 − 성공 전부라 취소·만료까지 실패로 보였다. 대시보드 KPI 「실패(24h)」도 같은 Failed·TimedOut 이다(Dashboard.kpiFromStates).
// 옛 서버는 rejected·cancelled 를 싣지 않는다 -- 0 으로 지어내지 않고 「—」(null≠0). 총에는 진행 중 잡도 들어 있어 넷의 합이
// 총보다 작을 수 있다.
const optCount = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

function Breakdown<R extends BreakdownRow>({ title, rows, nameOf }: {
  title: string;
  rows: R[];
  nameOf: (r: R) => string | null;
}) {
  return (
    <Box title={title}>
      {rows.length === 0 ? <p className="text-sm text-muted">해당 기간 잡 없음</p> : (
        <Table boxed>
          <thead>
            {/* 375 폭(2026-10-27 실측): 여섯 열을 칸 폭에 욱여넣으면 머리글이 한 글자씩(「이/름」) 접히고 이름이 세로로
                섰다 -- 머리글은 한 줄로 두고 이름 칸에 최소 폭을 줘, 좁으면 표 래퍼(overflow-x-auto) 안에서 가로로 민다. */}
            <tr className="text-muted [&_th]:whitespace-nowrap">
              <th>이름</th><th className="text-right">총</th>
              <th className="text-right">성공</th><th className="text-right">실패</th>
              <th className="text-right">거부</th><th className="text-right">취소·만료</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => {
              const rejected = optCount(r.rejected);
              const cancelled = optCount(r.cancelled);
              return (
                <tr key={i}>
                  <td className="min-w-[6rem] font-medium break-all">{nameOf(r) ?? "—"}</td>
                  <td className="text-right tabular-nums">{r.count}</td>
                  <td className="text-right tabular-nums text-ok">{r.succeeded}</td>
                  <td className={`text-right tabular-nums ${r.failed > 0 ? "text-bad" : ""}`}>{r.failed}</td>
                  <td className={`text-right tabular-nums ${rejected !== null && rejected > 0 ? "text-attn" : ""}`}>
                    {rejected ?? "—"}
                  </td>
                  <td className="text-right tabular-nums text-muted">{cancelled ?? "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      )}
    </Box>
  );
}

// 처리 항목 타일(2026-10-27 d192): 연산별로 나눈다 -- 예전 「처리 항목/바이트」는 sync 반영 항목과 rm 삭제 수를 한 숫자로
// 더했고 성공 잡만 셌다. 이제 서버가 sync(반영 항목·크기)와 rm(삭제 항목)을 따로, **모든 종단** 잡 중 수를 아는 실행만 더한다
// (files_count 는 실행 결과만 담는다 -- 실패·중단된 실행이 이미 반영·삭제한 것도 실제 처리다). null = 아는 행 없음 → 「—」.
// 실패·시간초과·취소 행은 서버가 summary v2(d192 이후 러너) 행만 더한다(metrics.job_stats -- d192 전 실패 행의 files_count 는
// 계획 합 등 옛 뜻이다). 그래서 캡션의 「부분 처리 포함」은 d192 이후 실행에 대해서만 참이고, 옛 실패 행은 빠진 쪽(모르면 더하지
// 않는다)이라 수가 부풀지는 않는다 -- 창(최대 30일)이 지나면 그 차이도 사라진다.
function ProcessedTile({ d }: { d: JobMetrics }) {
  const syncItems = optCount(d.sync_items_total);
  const syncBytes = optCount(d.sync_bytes_total);
  const rmItems = optCount(d.rm_items_total);
  const n = (v: number | null) => (v === null ? "—" : v.toLocaleString("ko-KR"));
  return (
    <div className="rounded-card border border-line bg-panel/60 px-4 py-3">
      <div className="text-xs text-muted">처리 항목(실행 결과)</div>
      <dl className="mt-1 grid grid-cols-[max-content_minmax(0,1fr)] items-baseline gap-x-3 gap-y-0.5">
        <dt className="text-xs text-muted">sync 반영</dt>
        <dd className="text-lg font-semibold tabular-nums">
          {n(syncItems)}<span className="text-sm font-normal text-muted">{` 항목 · ${humanBytes(syncBytes)}`}</span>
        </dd>
        <dt className="text-xs text-muted">rm 삭제</dt>
        <dd className="text-lg font-semibold tabular-nums">
          {n(rmItems)}<span className="text-sm font-normal text-muted"> 항목</span>
        </dd>
      </dl>
      <p className="mt-1 text-xs text-muted">실패·중단된 실행의 부분 처리 포함 · scan 제외</p>
    </div>
  );
}

function ReasonTable({ rows }: { rows: { reason_code: string; count: number }[] }) {
  return (
    <Table boxed>
      <thead>
        <tr className="text-muted"><th>사유</th><th className="text-right whitespace-nowrap w-16">건수</th></tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.reason_code}>
            <td>{reasonText(r.reason_code)}</td>
            <td className="text-right tabular-nums align-top">{r.count}</td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

export function JobStatsSection() {
  const [windowH, setWindowH] = useState(24);
  const q = useJobMetrics(windowH);
  const d = q.data;
  const byState = asArray<StateCount>(d?.by_state);
  const bucketKind = d?.bucket === "day" ? "day" : "hour";
  const throughput = asArray<{ bucket: string; count: number }>(d?.throughput)
    .map((b) => ({ label: bucketLabel(b.bucket, bucketKind), value: b.count }));
  const durations = asArray<{ bucket: string; count: number }>(d?.duration_histogram)
    .map((b) => ({ label: b.bucket, value: b.count }));
  const submitWaits = asArray<{ bucket: string; count: number }>(d?.submit_wait_histogram)
    .map((b) => ({ label: b.bucket, value: b.count }));
  const schedWaits = asArray<{ bucket: string; count: number }>(d?.sched_wait_histogram)
    .map((b) => ({ label: b.bucket, value: b.count }));
  const execRuntimes = asArray<{ bucket: string; count: number }>(d?.exec_runtime_histogram)
    .map((b) => ({ label: b.bucket, value: b.count }));
  const reasons = asArray<{ reason_code: string; count: number }>(d?.failure_reasons);
  const rejections = asArray<{ reason_code: string; count: number }>(d?.plan_rejection_reasons);
  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="font-medium">잡 통계</h2>
          {/* 위치(「오른쪽에서」)에 기대지 않는다 -- 좁은 폭에선 기간 선택이 설명 아래 왼쪽으로 내려간다(2026-11-11). */}
          <p className="text-xs text-muted">선택한 기간에 생성된 잡 기준 — 기간 버튼(1h·6h·24h·7d)으로 바꿉니다</p>
        </div>
        <WindowSelect value={windowH} onChange={setWindowH} />
      </div>
      {/* 기간 전환 중엔 앞 기간 값(placeholder)을 두고 이 줄을 함께 낸다(useJobMetrics 주석). 창 클램프 판정도 그동안 미룬다
          -- 앞 기간의 window_hours 를 새로 고른 기간과 견주면 없는 클램프를 알린다. */}
      {(q.isLoading || q.isPlaceholderData) && <p className="text-muted text-sm mt-3">불러오는 중…</p>}
      {q.isError && !d && <p className="text-bad text-sm mt-3">{loadErrorText("잡 통계를", q.error)}</p>}
      {d && !q.isPlaceholderData && <WindowClampNote selected={windowH} served={d.window_hours} />}
      {/* ① 요약. 로딩 중(d 없음)은 "모름"이라 요약 블록 자체를 내지 않는다 -- 착지 후
          종단 0건일 때만 "종단 잡 없음"(정상값)을 명시한다. ②~⑤ 구획도 같다(2026-11-11): 예전엔 d 없이도 그려 첫 조회
          실패·기간 전환 중에 「집계된 잡 없음」·「집계 0건」·「해당 기간 잡 없음」이 정상값처럼 떴다. */}
      {d && (
        <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <StatTile label="성공률"><SuccessRateBar byState={byState} /></StatTile>
          <StatTile label="상태별 잡 수"><StateCounts byState={byState} /></StatTile>
          <ProcessedTile d={d} />
          <StatTile label="계획 거부">
            <span className="text-lg font-semibold tabular-nums">{d?.plan_rejected ?? 0}</span>
            <span className="ml-1 text-xs text-muted">건 — 잡이 되기 전 거부(아래 사유)</span>
          </StatTile>
        </div>
      )}

      {d && (<>
      {/* ② 처리량·소요 시간. 라벨 정직화(슬라이스 31): created_at→updated_at 는 실행이
          아니라 제출·확인(사람)·스케줄 대기까지 전부 합산한 수명이다 -- 「수행시간」이라
          부르면 실행이 느려 보인다. API 필드명(duration_histogram)은 소비자 호환으로 유지. */}
      <Group title="처리량 · 소요 시간" caption="얼마나 처리했고, 잡 하나가 끝나기까지 얼마나 걸렸나">
        <div className="grid md:grid-cols-2 gap-4">
          <Box title="처리량">
            <BarChart data={throughput} label="처리량" />
          </Box>
          <Box title="전체 수명 분포">
            <BarChart data={durations} label="전체 수명 분포" />
            <p className="text-muted text-xs mt-2">
              {`created_at→updated_at 전체 수명 — 제출·확인(사람)·스케줄 대기를 모두 포함합니다. 실행시간 분포가 순수 실행 구간입니다`}
            </p>
          </Box>
          <Box title="실행시간 분포">
            <BarChart data={execRuntimes} label="실행시간 분포" />
            {/* 실행시간 = updated_at − exec_submitted_at − sched_wait 의 파생 계산(스키마
                무변경, 슬라이스 31) -- 순수 실행 구간의 근사. 제외에는 앵커 없는 과거 잡·
                첫 RUNNING 관측 전에 끝난 한 틱 완료·실행 미도달이 들어간다 -- 도입 직후
                "집계 0건 · 제외 N건"이 정상이고, 이 수가 보여야 공백이 숨지 않는다. */}
            <p className="text-muted text-xs mt-2">
              {`집계 ${d?.exec_runtime_counted ?? 0}건 · 제외(앵커 없음·한 틱 완료·실행 미도달) ${d?.exec_runtime_excluded ?? 0}건 — 첫 RUNNING 관측→종단의 근사입니다(스테퍼 틱 오차 ±10초)`}
            </p>
          </Box>
          <Box title="숫자 요약">
            <Table boxed>
              <thead>
                <tr className="text-muted">
                  <th>구간</th><th>평균</th><th>중앙값</th><th>p95</th>
                </tr>
              </thead>
              <tbody>
                <SummaryRow name="전체 수명" summary={d?.duration_summary} />
                <SummaryRow name="실행시간" summary={d?.exec_runtime_summary} />
              </tbody>
            </Table>
            {/* p50/p95 는 백엔드 nearest-rank 실측값(보간 없음) -- 표본 없음(null)은
                SummaryRow 가 "—" 로 낸다(0 과 뭉개지 않는다). */}
            <p className="text-muted text-xs mt-2">
              각 분포와 같은 표본의 평균·중앙값·p95(실측값)입니다
            </p>
          </Box>
        </div>
      </Group>

      {/* ③ 대기 시간: 두 "대기" 는 다른 것을 잰다(설계 §2.2) -- 제출 대기 = created_at→첫
          비-Pending(DMS 픽업 지연), 스케줄 대기(Volcano) = execution 제출→첫 RUNNING. */}
      <Group title="대기 시간" caption="잡이 실제로 돌기 전에 어디서 기다렸나 — DMS 픽업 지연과 Volcano 큐 대기">
        <div className="grid md:grid-cols-2 gap-4">
          <Box title="제출 대기 분포">
            <BarChart data={submitWaits} label="제출 대기 분포" />
            {/* 전체 수명(created_at -> updated_at)은 이 대기를 포함한다(설계 §2.4). 제외
                건수(NULL)는 백필 공백 -- 숨기지 않는다(설계 §3). 한 개의 템플릿 리터럴 =
                한 개의 텍스트 노드(getByText 가 통으로 찾도록). */}
            <p className="text-muted text-xs mt-2">
              {`집계 ${d?.submit_wait_counted ?? 0}건 · 제외(기록 없음) ${d?.submit_wait_excluded ?? 0}건 — 전체 수명 분포는 이 대기를 포함합니다`}
            </p>
          </Box>
          <Box title="스케줄 대기(Volcano) 분포">
            <BarChart data={schedWaits} label="스케줄 대기(Volcano) 분포" />
            {/* 근사 오차 명시(설계 §2.2: 스테퍼 틱 5s + vcjob status 지연이 더해진 근사).
                제외에는 과거 잡·Running 미도달·한 틱 완료·스텁 백엔드가 모두 들어간다. */}
            <p className="text-muted text-xs mt-2">
              {`집계 ${d?.sched_wait_counted ?? 0}건 · 제외(기록 없음) ${d?.sched_wait_excluded ?? 0}건 — 제출 대기(DMS 픽업 지연)와 달리 Volcano 큐 대기의 근사입니다(스테퍼 틱 5초 오차)`}
            </p>
          </Box>
        </div>
      </Group>

      {/* 결과 열이 여섯이라(Breakdown 주석) 세 표를 한 줄에 두면 md 폭에서 표마다 가로 스크롤이 생긴다 -- 넓은 화면(xl)에서만
          셋을 나란히, 그 아래는 쌓는다. */}
      <Group title="분해" caption="도구·스토리지·사용자별 잡 수 — 실패 = Failed·TimedOut, 거부 = Rejected, 취소·만료 = Cancelled·PreviewExpired(배치 일시중단으로 멈춘 작업 포함, 총에는 진행 중 포함)">
        {/* 여섯 열(d192 거부·취소·만료 열 추가) 표 셋을 xl(1280)부터 나란히 두면 1440 화면에서도 칸 폭이 모자라 마지막 열이
            표 안 가로 스크롤로 잘렸다(d192 실화면) -- 둘씩(lg) 놓고 아주 넓을 때(2xl)만 셋. */}
        <div className="grid lg:grid-cols-2 2xl:grid-cols-3 gap-4">
          <Breakdown title="도구별" rows={asArray<JobMetrics["by_tool"][number]>(d?.by_tool)}
                     nameOf={(r) => r.tool} />
          <Breakdown title="스토리지별" rows={asArray<JobMetrics["by_storage"][number]>(d?.by_storage)}
                     nameOf={(r) => r.storage} />
          <Breakdown title="사용자별" rows={asArray<JobMetrics["by_requester"][number]>(d?.by_requester)}
                     nameOf={(r) => r.requester_id} />
        </div>
      </Group>

      {/* 실패 사유(잡 실패)와 계획 거부 사유(results 집계)는 별도 표다 -- 섞으면 라벨이
          거짓말이 된다. 사유 한글화는 같은 reasonText 재사용. */}
      {(reasons.length > 0 || rejections.length > 0) && (
        <Group title="사유" caption="무엇 때문에 실패하거나 거부됐나 — 많은 순">
          <div className="grid md:grid-cols-2 gap-4">
            {/* 서버가 Failed·TimedOut·Rejected 의 사유만 센다(d192 -- 취소·만료의 정해진 사유가 상위를 채우지 않게). */}
            {reasons.length > 0 && (
              <Box title="실패·거부 사유 상위">
                <ReasonTable rows={reasons} />
              </Box>
            )}
            {rejections.length > 0 && (
              <Box title="계획 거부 사유 상위">
                <ReasonTable rows={rejections} />
                {/* 정직화: 계획 거부는 data_jobs 가 생기기 전의 종단이라 위의 모든 분포·
                    분해 표(전부 data_jobs 집계)에 안 잡힌다. 한 개의 템플릿 리터럴. */}
                <p className="text-muted text-xs mt-2">
                  {`계획 거부 ${d?.plan_rejected ?? 0}건 — 계획 단계 거부는 잡이 되지 못해 잡 통계 밖입니다. 이 표가 그 구간입니다`}
                </p>
              </Box>
            )}
          </div>
        </Group>
      )}
      </>)}
    </Card>
  );
}
