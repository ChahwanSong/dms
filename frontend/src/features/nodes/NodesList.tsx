import { useRef, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { useNodes, useNodeReports } from "./useNodes";
import { PlacementBadges, PlacementCell, k8sNodeState } from "./NodePlacement";
import { ForgetNodeDialog, type ForgetTarget } from "./ForgetNodeDialog";
import { useStorages } from "../storages/useStorages";
import { Card } from "../../components/ui/Card";
import { Table } from "../../components/ui/Table";
import { Button } from "../../components/ui/Button";
import { Dialog } from "../../components/ui/Dialog";
import { ApiError } from "../../lib/api";
import { kstStamp } from "../../lib/datetime";
import type { ForgetNodeResult, NodeInfo, NodeMount, NodeTool, NodeDisk, NodeReport } from "../../lib/types";

// 에이전트 리포트는 스키마 검증 없이 저장된다 — 배열이어야 할 필드가 배열이
// 아닌 값(예: {})으로 와도 여기서 걸러야 목록 화면 전체가 죽지 않는다.
const asArray = <T,>(v: unknown): T[] => (Array.isArray(v) ? v : []);
const asObject = (v: unknown): Record<string, unknown> =>
  (v !== null && typeof v === "object" && !Array.isArray(v) ? v as Record<string, unknown> : {});
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
// CPU 사용률·I/O 대기%(2026-10-16, 에이전트가 /proc/stat 차분으로 계산): 최신 보고 원본이 그대로 오므로(/api/admin/
// nodes 는 검증 없이 report 를 싣는다) 여기서 0..100 만 받는다. 구형 에이전트(키 없음)·재시작 후 첫 보고(null)는
// null(모름) -- "—" 로 보이고 0% 로 뭉개지 않는다.
const pct = (v: unknown): number | null => {
  const n = num(v);
  return n !== null && n >= 0 && n <= 100 ? n : null;
};

/** 목록 칸 "CPU 사용률 · 부하"(2026-10-16 사용자 보고 「코어수가 128이어도 200이 넘어가고」): 예전 "128코어 · 213.45"
    는 load1 이 사용률처럼 읽혔다 -- 사용률을 앞에, 부하는 "부하 213.45 / 128코어" 로 따로 이름 붙인다. */
export function cpuLoadText(os: Record<string, unknown>): { usage: string; load: string } {
  const used = pct(os.cpu_used_pct);
  const load1 = num(os.load1);
  const cores = num(os.cpu_count);
  const coreText = cores !== null ? ` / ${cores}코어` : "";
  return {
    usage: used !== null ? `${used.toFixed(1)}%` : "—",
    load: `부하 ${load1 !== null ? load1.toFixed(2) : "—"}${coreText}`,
  };
}

// 부하(load)의 뜻 -- 상세 타일·목록 각주가 같은 문장을 쓴다(대시보드 NodeMetricsSection 의 LOAD_HELP 와 같은 취지).
const LOAD_HELP = "부하(load) = 실행 중·실행 대기·I/O 대기 스레드 수의 평균이라 코어 수를 넘을 수 있으며 CPU 사용률이 아닙니다.";

// 노드 도구는 **존재 확인만** 표시한다(2026-08-30 사용자 결정). 도구는 노드가
// 아니라 잡 파드(dms-mpifileutils 이미지)에서 실행되므로, 노드에선 바이너리가
// 설치돼 있는지만 의미가 있다 -- 버전·실행 프로브는 제거했다. status 와이어 값
// (Ready/Missing, placement 게이트 계약)을 화면 문구로만 옮긴다.
export function toolStatusText(status: string): string {
  if (status === "Ready") return "설치됨";
  if (status === "Missing") return "없음";
  return status;
}

// TiB/GiB/MiB만 다룬다 — 디스크 총량·사용량은 늘 MiB를 넘는다. 소수점 1자리.
const BYTE_UNITS: [string, number][] = [
  ["TiB", 1024 ** 4],
  ["GiB", 1024 ** 3],
  ["MiB", 1024 ** 2],
];
function humanBytes(bytes: unknown): string {
  if (!Number.isFinite(bytes)) return "—";
  const n = bytes as number;
  for (const [unit, size] of BYTE_UNITS) {
    if (n >= size) return `${(n / size).toFixed(1)} ${unit}`;
  }
  return `${n} B`;
}

function fmtDuration(sec: number): string {
  if (sec < 60) return `${sec}초`;
  const m = Math.floor(sec / 60);
  if (m < 60) return `${m}분`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}시간`;
  return `${Math.floor(h / 24)}일`;
}

/** "N초 전" 상대시각(표시 보조). 경고 판정은 이 값이 아니라 서버의 fresh 다 -- 브라우저
    시계가 틀려도 빨간불이 거짓말하지 않게(placement 가 쓰는 바로 그 판정). */
export function ageText(iso: string, nowMs: number): string | null {
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return null;
  const sec = Math.round((nowMs - ms) / 1000);
  if (sec < 0) return "방금";      // 브라우저 시계가 서버보다 늦다 -- 음수 나이를 지어내지 않는다
  if (sec < 10) return "방금";
  return `${fmtDuration(sec)} 전`;
}

/** 노드 시각 차이(초): 에이전트가 찍은 probed_at(노드 시계, **프로브 시작 전**) - 서버가 받은
    reported_at(서버 시계). "시간이 현재와 많이 다르면" 경고의 두 번째 축(첫째는 리포트 지연).
    정직한 한계(리뷰): probed_at 은 프로브(LDAP 그룹 열거·마운트 statvfs 등) 전에 찍혀 음수 차이는
    노드 시계가 늦은 것일 수도, 프로브가 오래 걸린 것일 수도 있다 -- 화면은 둘을 단정하지 않고
    "시계 또는 프로브 지연"으로 표기한다(양수 = 노드 시계가 빠름, 프로브 지연으로는 생기지 않는다). */
export const CLOCK_SKEW_WARN_SECONDS = 120;
export function clockSkewSeconds(node: Pick<NodeInfo, "reported_at" | "report">): number | null {
  const probed = Date.parse(String(asObject(node.report).probed_at ?? ""));
  const reported = Date.parse(node.reported_at);
  if (Number.isNaN(probed) || Number.isNaN(reported)) return null;
  return Math.round((probed - reported) / 1000);
}

const PILL = {
  ok: "text-ok bg-okbg", bad: "text-bad bg-badbg", busy: "text-busy bg-busybg",
  neutral: "text-muted bg-canvas",
} as const;
function Pill({ tone, children, title }: {
  tone: keyof typeof PILL; children: React.ReactNode; title?: string;
}) {
  return (
    <span title={title}
          className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap ${PILL[tone]}`}>
      {children}
    </span>
  );
}

/** Ready n/m 요약 배지 -- 전부 Ready 초록, 일부 주의, 하나도 없으면 빨강, 0/0 은 중립. */
function ReadyRatio({ items }: { items: unknown }) {
  const arr = asArray<{ status: string }>(items);
  const ready = arr.filter((i) => i.status === "Ready").length;
  const tone = arr.length === 0 ? "neutral" : ready === arr.length ? "ok" : ready === 0 ? "bad" : "busy";
  return <Pill tone={tone}>{`Ready ${ready}/${arr.length}`}</Pill>;
}

function UsageBar({ pct }: { pct: number | null }) {
  if (pct === null) return <span className="text-muted">—</span>;
  const tone = pct >= 90 ? "bg-bad" : pct >= 80 ? "bg-busy" : "bg-ok";
  return (
    <div className="flex items-center gap-2 min-w-[7rem]">
      <div className="h-1.5 flex-1 rounded-full bg-canvas overflow-hidden">
        <div className={`h-full ${tone}`} style={{ width: `${Math.min(100, Math.max(0, pct))}%` }} />
      </div>
      <span className="tabular-nums text-xs">{`${pct.toFixed(1)}%`}</span>
    </div>
  );
}

function memoryPct(os: Record<string, unknown>): number | null {
  const total = num(os.memory_total_kb); const avail = num(os.memory_available_kb);
  return total && avail !== null ? ((total - avail) / total) * 100 : null;
}

/** 마지막 리포트 셀/헤더: 상대시각 + KST 절대시각, 지연·시계 차이면 빨강 + 사유. */
function LastReport({ node, nowMs, compact }: { node: NodeInfo; nowMs: number; compact?: boolean }) {
  const age = ageText(node.reported_at, nowMs);
  const skew = clockSkewSeconds(node);
  const skewBad = skew !== null && Math.abs(skew) > CLOCK_SKEW_WARN_SECONDS;
  const bad = !node.fresh || skewBad;
  return (
    <div className={bad ? "text-bad" : ""}>
      <div className="flex items-center gap-1 font-medium whitespace-nowrap">
        {bad && <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden />}
        {age ?? "—"}
        {!node.fresh && <span className="text-xs">· 리포트 지연</span>}
        {skewBad && (
          <span className="text-xs">{skew! > 0
            ? ` · 노드 시계 +${fmtDuration(skew!)}`
            : ` · 시각 차이 -${fmtDuration(-skew!)}(시계 또는 프로브 지연)`}</span>
        )}
      </div>
      {/* 시각 줄도 nowrap(2026-12-10 dms-k8s 7434e1c5 #3 이식) -- 노드 표 맨 끝 칸이라 좁은 창(390·768·1024)에서
          「2026-12-10 07:10:04 KST」가 4줄로 쪼개졌다(라이브 d210 실측). */}
      {!compact && <div className={`text-xs whitespace-nowrap ${bad ? "" : "text-muted"}`}>{kstStamp(node.reported_at)}</div>}
    </div>
  );
}

function Section({ title, caption, children }: {
  title: string; caption?: string; children: React.ReactNode;
}) {
  return (
    <section className="rounded-card border border-line">
      <div className="border-b border-line bg-panel px-4 py-2 rounded-t-card">
        <h3 className="text-sm font-semibold">{title}</h3>
        {caption && <p className="text-xs text-muted mt-0.5">{caption}</p>}
      </div>
      <div className="px-4 py-3">{children}</div>
    </section>
  );
}

function Tile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-card border border-line px-4 py-3">
      <div className="text-xs text-muted">{label}</div>
      <div className="text-lg font-semibold mt-0.5 tabular-nums">{value}</div>
      {sub && <div className="text-xs text-muted mt-0.5">{sub}</div>}
    </div>
  );
}

const Empty = ({ text }: { text: string }) => <p className="text-sm text-muted">{text}</p>;

/** 새 이름 힌트(2026-11-25): 리포트 지연 행에서만, 서버가 낸 renamed_to 가 비어 있지 않은 문자열일 때만 그 이름. 판정(같은
    machine_key 의 정상 노드가 정확히 하나)은 서버 몫이고, 정상 행에 값이 와도 그리지 않는다(지금 보고 중인 노드는 개명되지 않았다). */
export function renameHint(node: Pick<NodeInfo, "fresh" | "renamed_to">): string | null {
  return !node.fresh && typeof node.renamed_to === "string" && node.renamed_to !== "" ? node.renamed_to : null;
}

const RENAME_HINT_TITLE = "같은 장비(machine-id)를 보고하는 정상 노드 — 노드 이름이 바뀐 것으로 보입니다";

function NodeDetail({ node }: { node: NodeInfo }) {
  // "최근 리포트"를 누르기 전에는 요청이 나가지 않는다 — enabled는 showHistory 그 자체다.
  const [showHistory, setShowHistory] = useState(false);
  const reportsQ = useNodeReports(node.node_name, showHistory);
  // 마운트 표의 「관리 디렉토리」(2026-11-25 사용자 요청): 에이전트 마운트 보고엔 managed_root 가 없어 지금 등록된 스토리지 행
  // (GET /api/admin/storages, 스토리지 화면과 같은 캐시)을 이름으로 맞붙인다. 창 내용은 열 때만 마운트돼 상세를 열 때만 요청한다.
  // 불러오는 중·실패·등록에 없는 이름(삭제·개명)은 「—」 -- 경로를 지어내지 않는다.
  const storagesQ = useStorages();
  const managedRootOf = new Map<string, string>();
  for (const st of asArray<{ storage_name?: unknown; managed_root?: unknown }>(storagesQ.data)) {
    if (typeof st.storage_name === "string" && typeof st.managed_root === "string")
      managedRootOf.set(st.storage_name, st.managed_root);
  }
  const hint = renameHint(node);

  const report = node.report ?? {};
  const mounts = asArray<NodeMount & { writable?: boolean }>(report.mounts);
  const tools = asArray<NodeTool>(report.tools);
  const os = asObject(report.os);
  const disks = asArray<NodeDisk>(os.disks);
  const identities = asArray<unknown>(report.identities);
  const artifact = asObject((report as Record<string, unknown>).artifact_base);
  const directory = asObject((report as Record<string, unknown>).directory);
  const probeMode = (report as Record<string, unknown>).probe_mode;
  const nowMs = Date.now();
  const memPct = memoryPct(os);
  const cpu = cpuLoadText(os);
  const iowait = pct(os.cpu_iowait_pct);
  const cpuSub = [iowait !== null ? `I/O 대기 ${iowait.toFixed(1)}%` : null,
                  num(os.cpu_count) !== null ? `${os.cpu_count}코어` : null]
    .filter((x): x is string => x !== null).join(" · ");
  const yesNo = (v: unknown) => (v === true ? "예" : v === false ? "아니오" : "—");

  return (
    <div className="space-y-4 text-sm">
      {/* 상태 줄: 신선도·마지막 리포트(지연·시계 차이 경고)·프로브 방식 */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Pill tone={node.fresh ? "ok" : "bad"}>{node.fresh ? "정상 보고" : "리포트 지연"}</Pill>
        <PlacementBadges node={node} />
        <LastReport node={node} nowMs={nowMs} />
        {typeof probeMode === "string" && <span className="text-xs text-muted">프로브: {probeMode}</span>}
        {hint !== null && <span className="text-xs text-muted" title={RENAME_HINT_TITLE}>{`새 이름: ${hint}`}</span>}
      </div>
      {/* 배치 상태(2026-10-02): 관리자 배치 제외(사유·누가·언제)와 k8s 스케줄 가능 여부(에이전트 보고). k8s 를
          모르면(조회 실패·옛 에이전트) "모름" -- 막지 않는다(서버 fail-open). */}
      <p className="text-xs text-muted">
        {`배치: ${node.exclusion
          ? `제외됨 — 사유 ${node.exclusion.reason ?? "(없음)"} · ${node.exclusion.created_by} · ${kstStamp(node.exclusion.created_at)}`
          : "포함"} · k8s 스케줄: ${(() => {
            const k = k8sNodeState(node);
            return k.schedulable === true ? "가능"
              : k.schedulable === false ? `${k.transient ? "일시 불가" : "불가"}(${k.reason ?? "사유 모름"})`
              : `모름${k.reason ? `(${k.reason})` : ""}`;
          })()}`}
      </p>

      <div>
        <div className="grid gap-3 grid-cols-2 lg:grid-cols-4">
          {/* CPU 사용률과 부하는 다른 타일(2026-10-16): 사용률은 직전 보고 대비 %, 부하는 스레드 수 평균이라
              코어 수를 넘는다. 코어 수는 사용률 쪽 보조 줄에 둔다. */}
          <Tile label="CPU 사용률" value={cpu.usage} sub={cpuSub || undefined} />
          <Tile label="부하(load 1·5·15분)"
                value={num(os.load1) !== null ? `${num(os.load1)!.toFixed(2)}` : "—"}
                sub={num(os.load5) !== null && num(os.load15) !== null
                  ? `${num(os.load5)!.toFixed(2)} · ${num(os.load15)!.toFixed(2)}` : undefined} />
          <Tile label="메모리 사용" value={memPct !== null ? `${memPct.toFixed(1)}%` : "—"}
                sub={num(os.memory_total_kb) !== null
                  ? `전체 ${humanBytes(num(os.memory_total_kb)! * 1024)}` : undefined} />
          <Tile label="네트워크 누적(수신/송신)"
                value={num(os.network_rx_bytes) !== null ? humanBytes(os.network_rx_bytes) : "—"}
                sub={num(os.network_tx_bytes) !== null ? `송신 ${humanBytes(os.network_tx_bytes)}` : undefined} />
        </div>
        <p className="mt-2 text-xs text-muted">{LOAD_HELP}</p>
      </div>

      <Section title="마운트"
               caption={"스토리지 마운트 상태 — Ready 가 아니면 그 노드엔 해당 스토리지 작업이 배치되지 않습니다. "
                 + "관리 디렉토리는 지금 등록된 스토리지 값입니다(마운트 경로는 이 노드의 마지막 보고)."}>
        {mounts.length === 0 ? <Empty text="보고된 마운트가 없습니다" /> : (
          <Table>
            <thead>
              <tr className="text-muted">
                <th className="py-2">스토리지</th><th>마운트 경로</th><th>관리 디렉토리</th><th>상태</th><th>쓰기</th><th>사유</th>
              </tr>
            </thead>
            <tbody>
              {/* 경로 두 열은 최소 9rem + 필요할 때만 줄바꿈([overflow-wrap:anywhere]) -- break-all 이면 열이 한 글자 폭까지 줄어
                  390 에서 경로가 글자마다 세로로 꺾였다(2026-11-25 dms-k8s d44 실증). 좁은 화면은 Table 래퍼(overflow-x-auto) 안에서
                  가로로 민다. 상태·쓰기는 nowrap(「아니 오」 꺾임), 사유 코드도 필요할 때만 줄바꿈. */}
              {mounts.map((m, i) => (
                <tr key={i} className="border-t border-line">
                  <td className="py-2 font-medium whitespace-nowrap">{m.storage_name}</td>
                  <td className="min-w-[9rem] [overflow-wrap:anywhere]">{m.mount_path}</td>
                  <td className="min-w-[9rem] [overflow-wrap:anywhere] text-muted">
                    {(typeof m.storage_name === "string" ? managedRootOf.get(m.storage_name) : undefined) ?? "—"}
                  </td>
                  <td className="whitespace-nowrap"><Pill tone={m.status === "Ready" ? "ok" : "bad"}>{m.status}</Pill></td>
                  <td className="whitespace-nowrap">{yesNo(m.writable)}</td>
                  <td className="min-w-[7rem] [overflow-wrap:anywhere] text-muted">{m.reason ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>

      <Section title="디스크">
        {disks.length === 0 ? <Empty text="보고된 디스크 사용량이 없습니다" /> : (
          <Table>
            <thead>
              <tr className="text-muted"><th className="py-2">스토리지</th><th>사용</th><th>전체</th><th>사용률(%)</th></tr>
            </thead>
            <tbody>
              {disks.map((d, i) => {
                const pct = Number.isFinite(d.used_bytes) && Number.isFinite(d.total_bytes) && d.total_bytes !== 0
                  ? (d.used_bytes / d.total_bytes) * 100 : null;
                return (
                  <tr key={i} className="border-t border-line">
                    <td className="py-2 font-medium">{d.storage_name}</td>
                    <td>{humanBytes(d.used_bytes)}</td>
                    <td>{humanBytes(d.total_bytes)}</td>
                    <td><UsageBar pct={pct} /></td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </Section>

      <div className="grid gap-4 lg:grid-cols-2">
        {/* 노드엔 바이너리 설치 여부만 표시한다 -- 실제 실행은 잡 파드에서.
            버전·실행 프로브는 노드에서 의미가 없어 제거했다(2026-08-30). */}
        <Section title="도구" caption="도구는 잡 파드에서 실행됩니다 — 여기선 노드에 설치돼 있는지만 확인합니다.">
          {tools.length === 0 ? <Empty text="보고된 도구가 없습니다" /> : (
            <Table>
              <thead><tr className="text-muted"><th className="py-2">이름</th><th>상태</th><th>경로</th></tr></thead>
              <tbody>
                {tools.map((t, i) => (
                  <tr key={i} className="border-t border-line">
                    <td className="py-2 font-medium">{t.name}</td>
                    <td><Pill tone={t.status === "Ready" ? "ok" : "bad"}>{toolStatusText(t.status)}</Pill></td>
                    <td className="text-muted text-xs break-all">{t.path ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Section>

        <Section title="아티팩트 · LDAP 디렉터리">
          <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1.5">
            <dt className="text-muted">아티팩트 base</dt>
            <dd className="break-all">{typeof artifact.path === "string" ? artifact.path : "—"}</dd>
            <dt className="text-muted">존재 · 쓰기</dt>
            <dd>{`${yesNo(artifact.exists)} · ${yesNo(artifact.writable)}`}</dd>
            <dt className="text-muted">디렉터리 설정</dt>
            <dd>{typeof directory.source === "string" ? directory.source : "—"}
              {directory.start_tls === true && <span className="text-muted"> · StartTLS</span>}</dd>
            <dt className="text-muted">적용 시각</dt>
            <dd>{typeof directory.applied_at === "string" ? kstStamp(directory.applied_at) : "—"}</dd>
            <dt className="text-muted">오류</dt>
            <dd className={typeof directory.error === "string" && directory.error ? "text-bad" : ""}>
              {typeof directory.error === "string" && directory.error ? directory.error : "없음"}</dd>
          </dl>
        </Section>
      </div>

      {identities.length > 0 && (
        <Section title="신원" caption="에이전트가 노드에서 확인한 실행 신원(LDAP 조회 결과).">
          <Table>
            <thead><tr className="text-muted"><th className="py-2">사용자</th><th>uid</th><th>gid</th><th>상태</th></tr></thead>
            <tbody>
              {identities.map((raw, i) => {
                const id = asObject(raw);
                return (
                  <tr key={i} className="border-t border-line">
                    <td className="py-2">{String(id.username ?? JSON.stringify(raw))}</td>
                    <td className="tabular-nums">{String(id.uid ?? "—")}</td>
                    <td className="tabular-nums">{String(id.gid ?? "—")}</td>
                    <td>{typeof id.status === "string"
                      ? <Pill tone={id.status === "Ready" ? "ok" : "bad"}>{id.status}</Pill> : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        </Section>
      )}

      <Section title="최근 리포트">
        {!showHistory ? (
          <Button variant="ghost" onClick={() => setShowHistory(true)}>최근 리포트</Button>
        ) : reportsQ.isLoading ? (
          <p className="text-muted">불러오는 중…</p>
        ) : reportsQ.isError ? (
          <p className="text-bad">{(reportsQ.error as ApiError).message}</p>
        ) : (
          <ul className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
            {asArray<NodeReport>(reportsQ.data).map((r, i) => (
              <li key={i} className="tabular-nums">{kstStamp(r.reported_at)}</li>
            ))}
          </ul>
        )}
      </Section>
    </div>
  );
}

export function NodesList() {
  const q = useNodes();
  const nodes = q.data ?? [];
  const nowMs = Date.now();
  // 노드 기록 삭제(2026-11-25): 창은 페이지에 하나(ForgetNodeDialog 머리 주석), 행 버튼은 연 순간의 스냅숏만 넘긴다.
  const [forgetTarget, setForgetTarget] = useState<ForgetTarget | null>(null);
  const [forgetResult, setForgetResult] = useState<ForgetNodeResult | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const resultLine = useRef<HTMLParagraphElement>(null);
  const openForget = (el: HTMLButtonElement, n: NodeInfo) => {
    opener.current = el;
    setForgetResult(null);
    setForgetTarget({ node_name: n.node_name, reported_at: n.reported_at, exclusion: n.exclusion ?? null,
                      renamed_to: renameHint(n) });
  };
  const staleCount = nodes.filter((n) => !n.fresh).length;
  const excludedCount = nodes.filter((n) => n.exclusion
    || (k8sNodeState(n).schedulable === false && !k8sNodeState(n).transient)).length;

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h1 className="text-2xl font-bold">노드</h1>
        {!q.isLoading && !q.isError && (
          <p className={`text-sm ${staleCount > 0 ? "text-bad font-medium" : "text-muted"}`}>
            {staleCount > 0 ? `리포트 지연 ${staleCount}대 / 전체 ${nodes.length}대` : `전체 ${nodes.length}대 정상 보고`}
            {excludedCount > 0 && ` · 배치 제외·cordon ${excludedCount}대`}
          </p>
        )}
      </div>
      {/* 기록 삭제 결과 줄 -- 늘 그려 둔다: 성공 뒤 포커스가 여기로 오고, 마지막 노드를 지워도 남는다. 비었을 땐 sr-only(자리
          차지 없음) -- display:none 이면 포커스를 받지 못하고, 숨었다 나타난 live region 은 읽히지 않을 수 있다. */}
      <p role="status" tabIndex={-1} ref={resultLine}
         className={forgetResult ? "text-sm text-ok focus:outline-none" : "sr-only"}>
        {forgetResult ? `${forgetResult.deleted} 기록을 지웠습니다(보고 이력 ${forgetResult.reports_deleted}건`
          + `${forgetResult.exclusion_deleted ? "·배치 제외" : ""}).` : ""}
      </p>
      <ForgetNodeDialog target={forgetTarget} onClose={() => setForgetTarget(null)} onDone={setForgetResult}
                        focusAfterDone={() => resultLine.current?.focus()}
                        returnFocus={() => {
                          const el = opener.current;
                          if (el !== null && el.isConnected) el.focus(); else resultLine.current?.focus();
                        }} />
      {/* Card 구획(2026-08-19): 다른 목록 화면들과 같은 서피스 */}
      <Card>
      {q.isLoading ? (
        <p className="text-muted">불러오는 중…</p>
      ) : q.isError ? (
        <p className="text-bad">{(q.error as ApiError).message}</p>
      ) : (
        <>
        {/* 열 순서(사용자 요청 2026-09-30): 마지막 리포트는 맨 끝 -- 상태 판단(무엇이
            Ready 인가)을 먼저 읽고, 언제 보고됐는지는 마지막에 확인한다. */}
        <Table>
          <thead>
            <tr className="text-muted">
              <th className="py-2">노드</th><th>상태</th><th>배치</th><th>마운트</th><th>도구</th>
              <th>CPU 사용률 · 부하</th><th>메모리</th><th>상세</th><th>마지막 리포트</th>
            </tr>
          </thead>
          <tbody>
            {nodes.map((n) => {
              const os = asObject(asObject(n.report).os);
              const cpu = cpuLoadText(os);
              return (
                <tr key={n.node_name} className={`border-t border-line ${n.fresh ? "" : "bg-badbg/40"}`}>
                  {/* 노드명·「상세」 버튼은 nowrap(9fbef86 규약, 2026-12-10 dms-k8s 7434e1c5 #3 이식) -- 창 폭 1240 미만에서 열이
                      min-content 로 줄면 이름이 하이픈에서, 버튼은 음절마다 꺾였다(라이브 d210). 가로 넘침은 Table 래퍼
                      (overflow-x-auto)가 맡는다. */}
                  <td className="py-2 font-medium whitespace-nowrap">{n.node_name}</td>
                  {/* 리포트 지연 행만: 새 이름 힌트(서버 renamed_to) + 「기록 삭제」(2026-11-25 -- 이름이 바뀌었거나 클러스터에서 뺀 노드의
                      옛 행 정리). 정상 행은 지워도 다음 보고에 다시 생겨(서버 409 node_fresh) 버튼을 그리지 않는다. pr-3 = 옆
                      「배치 제외」 버튼과 간격. */}
                  <td className="pr-3">{n.fresh
                    ? <Pill tone="ok">fresh</Pill>
                    : (
                      <div className="flex flex-col items-start gap-1 py-1">
                        <span className="text-bad font-semibold">stale</span>
                        {renameHint(n) !== null && (
                          <span className="text-xs text-muted whitespace-nowrap" title={RENAME_HINT_TITLE}>
                            {`새 이름: ${renameHint(n)}`}
                          </span>
                        )}
                        <Button variant="ghost" className="whitespace-nowrap" aria-label={`${n.node_name} 기록 삭제`}
                                onClick={(e) => openForget(e.currentTarget, n)}>기록 삭제</Button>
                      </div>
                    )}</td>
                  {/* 배치 제외·다시 포함·cordon(NodePlacement) */}
                  <td className="pr-3"><PlacementCell node={n} /></td>
                  <td><ReadyRatio items={asObject(n.report).mounts} /></td>
                  <td><ReadyRatio items={asObject(n.report).tools} /></td>
                  <td className="whitespace-nowrap tabular-nums pr-3">
                    {cpu.usage}
                    <span className="text-muted">{` · ${cpu.load}`}</span>
                  </td>
                  <td className="pr-6"><UsageBar pct={memoryPct(os)} /></td>
                  <td className="py-2">
                    <Dialog title={`${n.node_name} 상세`} size="xl"
                            trigger={<Button variant="ghost" className="whitespace-nowrap">상세</Button>}>
                      <NodeDetail node={n} />
                    </Dialog>
                  </td>
                  <td><LastReport node={n} nowMs={nowMs} /></td>
                </tr>
              );
            })}
          </tbody>
        </Table>
        <p className="mt-3 text-xs text-muted">
          빨간색 = 에이전트 리포트가 기준 시간(DMS_AGENT_REPORT_STALE_SECONDS, 기본 5분)을 넘겨 오지 않았거나,
          노드가 찍은 시각과 서버 수신 시각이 {CLOCK_SKEW_WARN_SECONDS / 60}분 넘게 다른 노드입니다(노드 시계 오차 또는
          프로브가 오래 걸림) — 리포트가 지연된 노드엔 잡이 배치되지 않습니다.
        </p>
        <p className="mt-1 text-xs text-muted">
          배치 제외 = 관리자가 이 화면에서 뺀 노드(다시 포함으로 해제). cordon = k8s 에서 스케줄 불가(cordon·taint)로 보고된
          노드(kubectl uncordon 으로 해제). 둘 다 새 작업이 배치되지 않고, 이미 그 노드로 계획됐거나 대기 중인 작업은
          종료되며, 그 노드에서 이미 실행 중인 작업은 그대로 둡니다. 일시 불가 = 노드 압박·준비 안 됨 같은 k8s 일시
          상태 — 새 작업만 다른 노드로 보내고 이미 계획된 작업은 기다립니다.
        </p>
        <p className="mt-1 text-xs text-muted">
          {`CPU 사용률 = 직전 보고 대비 CPU 가 일한 시간 비율(에이전트 재시작 직후·구형 에이전트는 —). ${LOAD_HELP}`}
        </p>
        <p className="mt-1 text-xs text-muted">
          리포트 지연 노드의 「기록 삭제」 = 이름이 바뀌었거나 클러스터에서 뺀 노드의 옛 행 정리(포탈에 로그인한 관리자만 — 같은
          이름으로 다시 보고하면 다시 생깁니다). 「새 이름」 = 같은 장비로 보고하는 정상 노드의 이름입니다.
        </p>
        </>
      )}
      </Card>
    </section>
  );
}
