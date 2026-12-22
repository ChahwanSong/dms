import { useMemo, useRef, useState, useSyncExternalStore } from "react";
import { Link } from "react-router-dom";
import { useStorages } from "../storages/useStorages";
import { SiteLimitDialog } from "./SiteLimitDialog";
import { numText } from "./policyText";
import { effectNote, outcomeOf, storagesBySite, type FieldOutcome } from "./siteLimits";
import { siteOf } from "../storages/storageSite";
import { useRemoveSiteLimit, useSiteLimits, type NsyncSiteLimit } from "./useSiteLimits";
import { Card } from "../../components/ui/Card";
import { Button } from "../../components/ui/Button";
import { Dialog } from "../../components/ui/Dialog";
import { Table } from "../../components/ui/Table";
import { ApiError } from "../../lib/api";
import { kstStampBare } from "../../lib/datetime";
import type { Policy } from "../../lib/types";
import { SMALL_BTN } from "../jobs/ui";

// nsync 화면의 「Site 쌍별 추가 한도」(2026-12-22). 침묵하는 자리를 없애는 것이 이 표의 일이다 -- 한도를 걸어 두고도 안 걸리는 경우가
// 셋이고 모두 화면이 말한다: ① 정책이 이미 더 작다(칸 아래 「지금은 효과 없음」) ② 그 Site 를 쓰는 스토리지가 없다(이름을 바꿨거나
// 지웠다 -- 한도는 Site 이름에 걸려 따라 바뀌지 않는다) ③ Site 를 안 적은 옛 스토리지가 낀 작업(표 위 안내).

const linkCls = "font-medium text-accent hover:underline";
// 표 안 작은 버튼. leading-5: 글자 줄 높이만 키운다(버튼 크기는 고정 높이라 그대로) -- 375 의 h-8(32px)이 text-xs 줄 높이(16px)의 꼭 두 배라
// e2e 의 「표 안 버튼은 한 줄」 불변식(L4)이 두 줄로 읽는다.
const ROW_BTN = `${SMALL_BTN} leading-5`;
const pairText = (l: Pick<NsyncSiteLimit, "source_site" | "destination_site">) => `${l.source_site} → ${l.destination_site}`;

// 좁은 폭(1280 미만)에서는 표 대신 쌍마다 한 칸으로 그린다: 표의 여섯 열은 934px 아래로 줄지 않는데 카드 안은 1024 에서 702px, 768 에서
// 444px 다 -- 「노드당 프로세스」 열 끝에서 끊겨 표가 거기서 끝난 것처럼 보였고, 「실제 적용」과 수정·삭제 버튼이 숨었고, 밀면 쌍 이름이
// 사라졌다(2026-12-22 리뷰 실측). CSS 로 둘 다 그려 하나를 숨기면 같은 이름의 버튼이 둘이 되므로 하나만 그린다. matchMedia 가 없는
// 환경(jsdom)은 넓은 폭이다.
const narrowQuery = () => (typeof window.matchMedia === "function" ? window.matchMedia("(max-width: 1279.98px)") : null);
const watchNarrow = (onChange: () => void) => {
  const q = narrowQuery();
  q?.addEventListener("change", onChange);
  return () => q?.removeEventListener("change", onChange);
};
const useNarrow = () => useSyncExternalStore(watchNarrow, () => narrowQuery()?.matches === true);

type Open = { kind: "add" } | { kind: "edit"; row: NsyncSiteLimit } | { kind: "delete"; row: NsyncSiteLimit } | null;

/** 한도 한 칸: 큰 숫자(비면 「한도 없음」 -- 0 이 아니다) + 늘 걸리지 않으면 그 사실. */
function LimitValue({ limit, outcome }: { limit: number | null; outcome: FieldOutcome | null }) {
  const note = outcome === null ? null : effectNote(outcome);
  return (
    <>
      {limit === null ? <span className="whitespace-nowrap leading-6 text-ink/70">한도 없음</span>
        : <span className="text-base font-semibold leading-6 tabular-nums">{numText(limit)}</span>}
      {note && <span className={`mt-0.5 block min-w-[7.5rem] max-w-[14rem] break-keep text-xs ${outcome!.effect === "idle" ? "text-attn" : "text-ink/70"}`}>{note}</span>}
    </>
  );
}

/** 정책과 견준 결과: 비운 작업(기본값)과 배치 지정이 각각 면당 몇 노드 × 몇 프로세스를 받나. 쌍 한도가 줄인 수는 굵게. */
function AppliedValue({ policy, missing, l }: { policy: Policy | undefined; missing: boolean; l: NsyncSiteLimit }) {
  if (policy === undefined) {
    return <span className="block break-keep leading-6 text-ink/70">{missing ? "nsync 정책이 없어 견줄 수 없음" : "정책을 읽지 못해 견줄 수 없음"}</span>;
  }
  const { nodes, procs } = outcomeOf(l, policy);
  const idle = [nodes, procs].every((o) => o.effect === "none" || o.effect === "idle");
  if (idle) return <span className="block min-w-[9rem] break-keep leading-6">정책 그대로 — 지금은 줄이는 값 없음</span>;
  const num = (n: number | null, was: number | null) => (n === null ? <span className="text-bad">?</span>
    : <span className={n !== was ? "font-semibold" : "text-ink/70"}>{numText(n)}</span>);
  return (
    <dl className="grid w-max max-w-full grid-cols-[auto_auto] gap-x-3 leading-6 tabular-nums">
      <dt className="text-ink/70">기본</dt>
      <dd>{num(nodes.byDefault, nodes.def)}노드 × {num(procs.byDefault, procs.def)}프로세스</dd>
      <dt className="whitespace-nowrap text-ink/70">배치 최대</dt>
      <dd>{num(nodes.byBatch, nodes.cap)}노드 × {num(procs.byBatch, procs.cap)}프로세스</dd>
    </dl>
  );
}

/** 쌍 이름 아래: 그 Site 를 쓰는 스토리지가 없다는 사실(있을 때만). */
function OrphanNote({ sites }: { sites: string[] }) {
  if (sites.length === 0) return null;
  return (
    <span className="mt-0.5 block max-w-[24rem] break-keep text-xs font-normal text-attn [overflow-wrap:anywhere]">
      {`${sites.join(", ")} — 이 Site 를 쓰는 스토리지가 없어 지금은 걸리는 작업이 없음`}
    </span>
  );
}

function RemoveDialog({ row, onClose, onCloseAutoFocus }: {
  row: NsyncSiteLimit; onClose: () => void; onCloseAutoFocus: (e: Event) => void;
}) {
  const del = useRemoveSiteLimit();
  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }} title="Site 쌍 한도 삭제" busy={del.isPending}
            onCloseAutoFocus={onCloseAutoFocus}>
      <div className="space-y-3 text-sm">
        <p className="break-keep [overflow-wrap:anywhere]"><strong className="font-semibold">{pairText(row)}</strong> 한도를 지울까요?</p>
        <p className="break-keep text-ink/70">
          지우면 이 쌍의 nsync 도 정책 한도만 따릅니다 — 이후 계획되는 작업부터이고, 이미 계획된 작업은 그대로입니다.
        </p>
        {del.isError && <p role="alert" className="break-keep text-bad">{(del.error as ApiError).message}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>취소</Button>
          <Button variant="danger" disabled={del.isPending}
                  onClick={() => del.mutate({ source_site: row.source_site, destination_site: row.destination_site },
                                            { onSuccess: onClose })}>삭제 확인</Button>
        </div>
      </div>
    </Dialog>
  );
}

/** policyMissing: 정책 목록은 읽었는데 nsync 행이 없다(위 카드가 「nsync 정책이 없습니다」라고 말한다) -- 읽기 실패(policy 만 undefined)와
 *  같은 이유로 말하지 않는다. */
export function SiteLimitsSection({ policy, policyMissing = false }: { policy: Policy | undefined; policyMissing?: boolean }) {
  const limitsQ = useSiteLimits();
  const storagesQ = useStorages();
  const [open, setOpen] = useState<Open>(null);
  // 창은 표 밖에서 하나만 그린다(행 안에 두면 삭제 뒤 재조회로 행째 사라져 닫힘 처리가 끊긴다). 그래서 닫힌 뒤 포커스도 직접
  // 돌려준다: 연 버튼이 남아 있으면 그 버튼, 지운 행의 버튼이면 제목으로(없는 버튼이면 <body> 로 떨어진다).
  const opener = useRef<HTMLElement | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const show = (next: Exclude<Open, null>) => (e: React.MouseEvent<HTMLButtonElement>) => {
    opener.current = e.currentTarget;
    setOpen(next);
  };
  const close = () => setOpen(null);
  const restoreFocus = (e: Event) => {
    e.preventDefault();
    (opener.current?.isConnected ? opener.current : heading.current)?.focus();
  };

  const limits = limitsQ.data ?? [];
  const storages = storagesQ.data;
  const sites = useMemo(() => storagesBySite(storages ?? []), [storages]);
  const unassigned = (storages ?? []).filter((s) => siteOf(s) === null).map((s) => s.storage_name);
  const loading = limitsQ.isLoading || storagesQ.isLoading;
  const limitsError = limitsQ.error as ApiError | null;
  // 목록을 한 번이라도 읽은 뒤에만 추가를 연다: 추가 창의 「이미 있는 쌍」 검사가 이 목록을 보는데, 모르는 채(읽는 중·실패) 열면 있는 쌍을
  // 경고 없이 저장하고 PUT 이 전체 치환이라 비운 칸의 기존 한도까지 지운다(2026-12-22 리뷰 실증). 재조회만 실패했으면 직전 목록으로 본다.
  const canAdd = sites.size > 0 && limitsQ.data !== undefined;
  const narrow = useNarrow();
  // 스토리지 목록을 못 읽었으면 판정하지 않는다(모름을 「없음」으로 말하지 않는다)
  const orphansOf = (l: NsyncSiteLimit) => (storages === undefined ? []
    : [...new Set([l.source_site, l.destination_site])].filter((s) => !sites.has(s)));
  const actions = (l: NsyncSiteLimit) => (
    <div className="flex shrink-0 gap-1.5">
      <button type="button" className={ROW_BTN} aria-label={`${pairText(l)} 한도 수정`}
              onClick={show({ kind: "edit", row: l })}>수정</button>
      <button type="button" className={ROW_BTN} aria-label={`${pairText(l)} 한도 삭제`}
              onClick={show({ kind: "delete", row: l })}>삭제</button>
    </div>
  );

  return (
    <section aria-labelledby="site-limits-title">
      <Card className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1 basis-80">
            <h2 id="site-limits-title" ref={heading} tabIndex={-1} className="text-base font-semibold focus:outline-none">
              Site 쌍별 추가 한도
            </h2>
            <p className="mt-1 max-w-3xl break-keep text-sm text-ink/70">
              소스·목적지 스토리지의 Site 가 아래 쌍이면 위 정책에 더해 이 한도가 걸립니다. 방향이 있어{" "}
              <span className="whitespace-nowrap">A → B</span> 와 <span className="whitespace-nowrap">B → A</span> 는 따로 정하고, 배치
              지정 상한보다도 우선합니다. dsync 로 도는 sync 에는 걸리지 않습니다.
            </p>
          </div>
          {canAdd && (
            <Button className="shrink-0 whitespace-nowrap" onClick={show({ kind: "add" })}>쌍 추가</Button>
          )}
        </div>

        {loading ? <p className="text-sm text-ink/70">불러오는 중…</p> : (
          <>
            {storages === undefined ? (
              <p role="alert" className="break-keep text-sm text-bad">
                {`스토리지 목록을 불러오지 못해 쌍을 추가하거나 Site 를 쓰는 스토리지를 확인할 수 없습니다: ${(storagesQ.error as ApiError | null)?.message ?? ""}`}
              </p>
            ) : sites.size === 0 ? (
              <p className="break-keep rounded-lg bg-attnbg/50 px-3 py-2 text-sm text-ink/80">
                Site 가 적힌 스토리지가 없어 쌍을 고를 수 없습니다 —{" "}
                <Link to="/admin/storages" className={linkCls}>스토리지 화면</Link>에서 스토리지의 Site(위치)를 먼저 채우세요.
              </p>
            ) : unassigned.length > 0 && (
              <p className="break-keep rounded-lg bg-attnbg/50 px-3 py-2 text-sm text-ink/80">
                Site 가 없는 스토리지 <strong className="font-semibold tabular-nums">{unassigned.length}</strong>개(
                <span className="[overflow-wrap:anywhere]">
                  {`${unassigned.slice(0, 3).join(", ")}${unassigned.length > 3 ? ` 외 ${unassigned.length - 3}개` : ""}`}
                </span>
                )가 낀 작업에는 이 한도가 걸리지 않습니다 —{" "}
                <Link to="/admin/storages" className={linkCls}>스토리지 화면</Link>에서 Site 를 채우세요.
              </p>
            )}

            {limitsQ.data === undefined ? (
              <p role="alert" className="break-keep text-sm text-bad">
                {`Site 쌍 한도를 불러오지 못했습니다: ${limitsError?.message ?? ""} — 이미 있는 쌍인지 확인할 수 없어 목록을 읽을 때까지 쌍을 추가할 수 없습니다.`}
              </p>
            ) : (
              <>
                {limitsError && (
                  <p role="alert" className="break-keep text-sm text-bad">{`최신 목록을 다시 읽지 못했습니다(표시는 직전 값): ${limitsError.message}`}</p>
                )}
                {limits.length === 0 ? (
                  <p className="break-keep rounded-lg border border-dashed border-line px-3 py-6 text-center text-sm text-ink/70">
                    정한 쌍이 없습니다 — nsync 는 어느 Site 사이든 위 정책 한도만 따릅니다.
                  </p>
                ) : narrow ? (
                  <ul aria-label="Site 쌍 한도 목록" className="divide-y divide-line rounded-lg border border-line text-sm">
                    {limits.map((l) => {
                      const o = policy === undefined ? null : outcomeOf(l, policy);
                      return (
                        <li key={JSON.stringify([l.source_site, l.destination_site])} className="px-3 py-3">
                          <div className="flex items-start justify-between gap-3">
                            <div className="min-w-0">
                              <h3 className="break-keep font-medium leading-6 [overflow-wrap:anywhere]">{pairText(l)}</h3>
                              <OrphanNote sites={orphansOf(l)} />
                            </div>
                            {actions(l)}
                          </div>
                          <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-3 lg:grid-cols-3">
                            <div className="min-w-0"><dt className="text-xs text-ink/70">노드(면당)</dt>
                              <dd><LimitValue limit={l.max_nodes} outcome={o?.nodes ?? null} /></dd></div>
                            <div className="min-w-0"><dt className="text-xs text-ink/70">노드당 프로세스</dt>
                              <dd><LimitValue limit={l.procs_per_node} outcome={o?.procs ?? null} /></dd></div>
                            <div className="col-span-2 min-w-0 lg:col-span-1"><dt className="text-xs text-ink/70">실제 적용(면당)</dt>
                              <dd><AppliedValue policy={policy} missing={policyMissing} l={l} /></dd></div>
                          </dl>
                          {l.updated_at && (
                            <p className="mt-2 text-xs text-ink/70">
                              {`마지막 수정 ${kstStampBare(l.updated_at)} KST${l.updated_by ? ` · ${l.updated_by}` : ""}`}
                            </p>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                ) : (
                  <Table boxed>
                    <thead>
                      <tr className="whitespace-nowrap text-ink/70">
                        {/* 첫 열 고정(불투명 바탕): 아주 긴 수(int4)로 이 폭에서도 표가 넘치면, 밀어도 어느 쌍의 행인지 남는다 */}
                        <th scope="col" className="sticky left-0 bg-panel">소스 Site → 목적지 Site</th>
                        <th scope="col">노드(면당)</th>
                        <th scope="col">노드당 프로세스</th>
                        <th scope="col">실제 적용(면당)</th>
                        <th scope="col">마지막 수정(KST)</th>
                        <th scope="col">작업</th>
                      </tr>
                    </thead>
                    <tbody>
                      {limits.map((l) => {
                        const o = policy === undefined ? null : outcomeOf(l, policy);
                        return (
                          <tr key={JSON.stringify([l.source_site, l.destination_site])}>
                            <th scope="row" className="sticky left-0 bg-surface align-top">
                              <span className="block min-w-[8.5rem] max-w-[24rem] break-keep font-medium leading-6 [overflow-wrap:anywhere]">{pairText(l)}</span>
                              <OrphanNote sites={orphansOf(l)} />
                            </th>
                            <td className="align-top"><LimitValue limit={l.max_nodes} outcome={o?.nodes ?? null} /></td>
                            <td className="align-top"><LimitValue limit={l.procs_per_node} outcome={o?.procs ?? null} /></td>
                            <td className="align-top"><AppliedValue policy={policy} missing={policyMissing} l={l} /></td>
                            <td className="whitespace-nowrap align-top text-xs leading-6 text-ink/70">
                              {l.updated_at ? kstStampBare(l.updated_at) : "—"}
                              {l.updated_by && <span className="block">{l.updated_by}</span>}
                            </td>
                            {/* nowrap: 한글은 글자 사이에서도 줄이 나뉘어, 없으면 칸의 최소 폭이 버튼보다 좁게 잡혀 「삭제」가 잘린다 */}
                            <td className="whitespace-nowrap align-top">{actions(l)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </Table>
                )}
              </>
            )}
          </>
        )}
      </Card>
      {(open?.kind === "add" || open?.kind === "edit") && (
        <SiteLimitDialog row={open.kind === "edit" ? open.row : null} limits={limits} sites={sites} policy={policy}
                         onClose={close} onCloseAutoFocus={restoreFocus} />
      )}
      {open?.kind === "delete" && <RemoveDialog row={open.row} onClose={close} onCloseAutoFocus={restoreFocus} />}
    </section>
  );
}
