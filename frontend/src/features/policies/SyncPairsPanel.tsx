import { useMemo, useState } from "react";
import { useStorages } from "../storages/useStorages";
import { scopeMeta, scopeOf } from "../storages/storageScope";
import { siteOf } from "../storages/storageSite";
import { useAddSyncPair, useRemoveSyncPair, useSyncPairs } from "./useSyncPairs";
import { Card } from "../../components/ui/Card";
import { ApiError } from "../../lib/api";
import type { Storage } from "../../lib/types";

// 사용자 sync 허용 스토리지 쌍 편집기(2026-09-30 사용자 요청: "Sync 가능한 스토리지 쌍들에 대한
// policy -- 기본 전부 불가에 허용 쌍들을 추가"). 행 = 소스, 열 = 목적지인 체크 매트릭스이고 체크가
// 곧 저장이다(한 칸 = 한 쌍이라 "저장" 단계를 두면 여러 칸을 바꾸다 일부만 저장되는 모호함이 생긴다).
// 방향이 있어 A → B 와 B → A 는 다른 칸이고, 대각선(A → A)은 같은 스토리지 안의 sync 다.
//
// 관리자 전용·완전 비활성 스토리지도 행·열에 둔다: 사용 범위를 열기 전에 쌍을 미리 준비할 수 있고,
// 서버가 사용자 조회(/api/user/sync-pairs)에서 그런 쌍을 빼므로 허용해 둬도 사용자에겐 효과가 없다
// -- 화면은 그 칸을 흐리게 칠하고 이유를 적는다(숨기면 "왜 이 쌍이 사용자에게 안 보이나"를 못 푼다).

const keyOf = (src: string, dst: string) => JSON.stringify([src, dst]);
const INERT_NOTE_ID = "sync-pairs-inert-note";
// 격자 칸 공통 테두리: 오른쪽·아래만(바깥 상자가 위·왼쪽을 닫는다). border-collapse 는 쓰지 않는다 -- 고정 첫 열(sticky)이 가로로
// 밀릴 때 합쳐진 테두리는 칸을 따라오지 않아 선이 사라진다. 끝 열·끝 행은 바깥 상자의 선과 겹치므로 뺀다(GRID) -- 음수 여백으로 겹치면
// 상자가 1px 모자라, 스크롤바가 자리를 차지하는 브라우저에서 폭이 넉넉해도 가로·세로 막대가 함께 떴다(2026-12-22 리뷰).
const CELL = "border-b border-r border-line";
const GRID = "border-separate border-spacing-0 text-sm [&_tr>*:last-child]:border-r-0 [&_tbody_tr:last-child>*]:border-b-0";

function openToUsers(s: Storage): boolean { return scopeOf(s) === "all"; }

function ScopeTag({ s }: { s: Storage }) {
  const scope = scopeOf(s);
  if (scope === "all") return null;
  const meta = scopeMeta(scope);
  return <span className={`block text-[11px] font-normal ${meta.text}`}>{meta.label}</span>;
}

/** 행·열 머리: 이름 + (작게) Site + 사용 범위. Site 는 nsync 의 Site 쌍 한도가 보는 값이라 함께 보인다(2026-12-22) -- 적히지 않은
 *  스토리지는 생략한다(미지정 안내는 스토리지 화면·nsync 화면의 몫). 이름은 길 수 있어 폭을 묶고 아무 데서나 접는다 -- 한 줄로
 *  두면 긴 이름 하나가 그 열을 화면 밖까지 늘렸다. */
function HeadLabel({ s, className }: { s: Storage; className: string }) {
  const site = siteOf(s);
  return (
    <span className={`block w-max break-keep [overflow-wrap:anywhere] ${className}`}>
      {s.storage_name}
      {site !== null && <span className="block text-[11px] font-normal text-ink/70">{site}</span>}
      <ScopeTag s={s} />
    </span>
  );
}

export function SyncPairsPanel() {
  const storagesQ = useStorages();
  // dms-k8s 설계 D14: 양쪽이 PV 주소인 sync 는 이 목록이 아니라 PV 권한(k8s rolebinding)으로 판정한다(제출·계획·컨펌이 같은
  // 술어로 면제) -- 비면제 사용자는 PV 주소만 쓸 수 있어 사실상 이 목록이 적용되지 않는다(그래서 「허용 쌍 0개」 경보도 없다).
  const pairsQ = useSyncPairs();
  const add = useAddSyncPair();
  const remove = useRemoveSyncPair();
  // 요청 중인 칸 → 원하는 값. 응답(과 재조회)이 올 때까지 그 값을 그리고 칸을 잠근다.
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);

  const storages = useMemo(() => [...(storagesQ.data ?? [])]
    .sort((a, b) => a.storage_name.localeCompare(b.storage_name)), [storagesQ.data]);
  const byName = useMemo(() => new Map(storages.map((s) => [s.storage_name, s])), [storages]);
  const pairs = useMemo(() => [...(pairsQ.data ?? [])].sort((a, b) =>
    a.source_storage.localeCompare(b.source_storage)
    || a.destination_storage.localeCompare(b.destination_storage)), [pairsQ.data]);
  const allowed = useMemo(() => new Set(pairs.map((p) => keyOf(p.source_storage, p.destination_storage))),
                          [pairs]);
  const effective = (src: string, dst: string) => {
    const s = byName.get(src), d = byName.get(dst);
    return s !== undefined && d !== undefined && openToUsers(s) && openToUsers(d);
  };
  const effectiveCount = pairs.filter((p) => effective(p.source_storage, p.destination_storage)).length;

  async function toggle(src: string, dst: string, next: boolean) {
    const k = keyOf(src, dst);
    setError(null);
    setPending((p) => ({ ...p, [k]: next }));
    try {
      await (next ? add : remove).mutateAsync({ source_storage: src, destination_storage: dst });
    } catch (e) {
      setError(`${src} → ${dst} ${next ? "허용" : "해제"} 실패: ${(e as ApiError).message}`);
    } finally {
      setPending((p) => { const rest = { ...p }; delete rest[k]; return rest; });
    }
  }

  const loading = storagesQ.isLoading || pairsQ.isLoading;
  // 데이터가 아예 없을 때의 실패만 매트릭스를 대신한다 -- 토글 뒤 재조회가 잠깐 실패해도 이미 받은
  // 목록은 그대로 두고(react-query 는 실패한 재조회에서도 이전 data 를 유지한다) 경고만 얹는다.
  // 이 화면은 이 구역이 본문의 전부라, 무엇을 못 읽었는지까지 말한다(둘 다면 둘 다).
  const loadErrors = [["스토리지 목록을", storagesQ] as const, ["허용 쌍을", pairsQ] as const]
    .filter(([, q]) => q.data === undefined && q.error !== null)
    .map(([what, q]) => `${what} 불러오지 못했습니다: ${(q.error as ApiError).message}`);
  const refreshError = (storagesQ.error ?? pairsQ.error) as ApiError | null;

  return (
    <section aria-labelledby="sync-pairs-title">
      <Card className="space-y-4">
        <div>
          <h2 id="sync-pairs-title" className="text-base font-semibold">사용자 Sync 허용 스토리지 쌍</h2>
          <p className="mt-1 max-w-3xl break-keep text-sm text-ink/70">
            사용자는 여기서 허용한 <strong className="font-medium text-ink">소스 → 목적지</strong> 조합으로만 sync 할 수 있습니다.
            기본은 전부 불가입니다. 방향이 있어 A → B 와 B → A 는 따로 허용하고, 같은 스토리지 안의 sync(A → A)도 하나의
            쌍입니다. 체크하면 바로 저장됩니다.
          </p>
        </div>
        <ul className="list-disc space-y-1 rounded-lg bg-panel py-3 pl-8 pr-4 text-sm text-ink/80">
          <li className="break-keep">관리자와 배치 작업은 이 목록과 관계없이 모든 조합을 쓸 수 있습니다.</li>
          <li className="break-keep">
            PV 주소는 PV 권한으로 판정 — 양쪽이 PV 주소인 sync 는 이 목록을 보지 않고, 요청자의 namespace 권한(rolebinding{" "}
            <span className="[overflow-wrap:anywhere]">&lt;ID&gt;-clusterrole-edit|admin</span>)으로 판정합니다.
          </li>
        </ul>
        {loading ? <p className="text-sm text-ink/70">불러오는 중…</p> : loadErrors.length > 0 ? (
          <div className="space-y-1">
            {loadErrors.map((m) => <p key={m} role="alert" className="break-keep text-sm text-bad">{m}</p>)}
          </div>
        ) : storages.length === 0 ? (
          <p className="text-sm text-ink/70">등록된 스토리지가 없습니다.</p>
        ) : (
          <>
            <p className="text-sm" aria-live="polite">
              허용된 쌍 <strong className="tabular-nums">{pairs.length}</strong>개
              {effectiveCount !== pairs.length && (
                <span className="text-ink/70"> · 사용자에게 적용 중 {effectiveCount}개</span>
              )}
            </p>
            {error && <p role="alert" className="text-sm text-bad">{error}</p>}
            {!error && refreshError && (
              <p role="alert" className="break-keep text-sm text-bad">{`최신 목록을 다시 읽지 못했습니다(표시는 직전 값): ${refreshError.message}`}</p>
            )}
            {/* 첫 열(소스)은 가로로 밀려도 남는다 -- 스토리지가 많으면 오른쪽 칸이 어느 소스의 것인지 알 수 없었다 */}
            <div className="w-fit max-w-full overflow-x-auto rounded-lg border border-line">
              <table className={GRID}>
                <caption className="sr-only">행은 소스 스토리지, 열은 목적지 스토리지입니다</caption>
                <thead>
                  <tr>
                    <th scope="col" className={`${CELL} sticky left-0 z-10 bg-panel px-3 py-2 text-left text-xs font-medium text-ink/70`}>
                      <span className="whitespace-nowrap">소스 ↓ · 목적지 →</span>
                    </th>
                    {storages.map((d) => (
                      <th key={d.storage_name} scope="col" className={`${CELL} bg-panel px-3 py-2 text-center align-bottom font-medium`}>
                        <HeadLabel s={d} className="mx-auto min-w-[4rem] max-w-[9rem]" />
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {storages.map((s) => (
                    <tr key={s.storage_name}>
                      <th scope="row" className={`${CELL} sticky left-0 z-10 bg-panel px-3 py-2 text-left font-medium`}>
                        <HeadLabel s={s} className="max-w-[8rem] sm:max-w-[18rem]" />
                      </th>
                      {storages.map((d) => {
                        const k = keyOf(s.storage_name, d.storage_name);
                        const busy = k in pending;
                        const checked = busy ? pending[k] : allowed.has(k);
                        const inert = !effective(s.storage_name, d.storage_name);
                        return (
                          <td key={d.storage_name} className={`${CELL} p-0 text-center ${
                            inert ? "bg-panel" : checked ? "bg-okbg" : ""}`}>
                            {/* 칸 전체가 누르는 자리다(16px 체크 상자만으로는 작다) */}
                            <label className={`flex min-h-[2.75rem] items-center justify-center px-3 py-2 ${busy ? "" : "cursor-pointer"}`}>
                              <input type="checkbox" className="h-4 w-4 cursor-pointer accent-accent"
                                     aria-label={`${s.storage_name} → ${d.storage_name} 허용`}
                                     aria-describedby={inert ? INERT_NOTE_ID : undefined}
                                     checked={checked} disabled={busy}
                                     onChange={(e) => toggle(s.storage_name, d.storage_name, e.target.checked)} />
                            </label>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p id={INERT_NOTE_ID} className="max-w-3xl break-keep text-xs text-ink/70">
              회색 칸: 관리자 전용·완전 비활성 스토리지가 낀 조합 — 허용해 두어도 사용자에게는 적용되지
              않습니다(스토리지 사용 범위를 「전체 사용」으로 바꾸면 그때부터 적용).
            </p>
            {pairs.length > 0 && (
              <div className="border-t border-line pt-4">
                <h3 className="text-sm font-medium">허용된 쌍</h3>
                <ul aria-label="허용된 쌍 목록" className="mt-2 flex flex-wrap gap-2">
                  {pairs.map((p) => {
                    const on = effective(p.source_storage, p.destination_storage);
                    return (
                      <li key={keyOf(p.source_storage, p.destination_storage)}
                          className={`break-keep rounded-lg border px-2.5 py-1 text-xs [overflow-wrap:anywhere] ${
                            on ? "border-ok/30 bg-okbg text-ok" : "border-line bg-panel text-ink/70"}`}>
                        {p.source_storage} → {p.destination_storage}{!on && <>{" "}<span className="whitespace-nowrap">(사용자 미적용)</span></>}
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </>
        )}
      </Card>
    </section>
  );
}
