import { useState } from "react";
import { Dialog } from "../../components/ui/Dialog";
import { Button } from "../../components/ui/Button";
import { ApiError } from "../../lib/api";
import type { Policy } from "../../lib/types";
import { field } from "../jobs/formFields";
import { INT4_MAX, MAX_PROCS_PER_NODE, optionalIntError } from "./PolicyDialog";
import { numText } from "./policyText";
import { fieldOutcome, samePair, type LimitField } from "./siteLimits";
import { useSaveSiteLimit, type NsyncSiteLimit } from "./useSiteLimits";

// Site 쌍 한도 추가·수정 창(2026-12-22). 추가는 두 Site 를 **등록된 스토리지의 Site 에서 고른다** -- 자유 입력이면 오타 난 쌍이 200 으로
// 저장돼 조용히 안 걸린다(서버도 422 unknown_site 로 막는다). 수정은 쌍을 바꾸지 않는다(쌍이 키다 -- 바꾸려면 지우고 새로 더한다).
// PUT 은 전체 치환이라, 추가 창에서 이미 있는 쌍을 고르면 남의 한도를 말없이 덮는다 -- 저장 전에 말하고 막는다.

const text = (n: number | null) => (n === null ? "한도 없음" : numText(n));
const toValue = (raw: string): number | null => (raw.trim() === "" ? null : Number(raw.trim()));

/** 숫자 칸 아래 한 줄: 비었으면 지금 정책 값, 넣었으면 그 값이 정책과 견줘 하는 일. */
function fieldHint(raw: string, policy: Policy | undefined, f: LimitField): { text: string; idle?: boolean } {
  const limit = toValue(raw);
  if (policy === undefined) return { text: limit === null ? "비우면 이 칸은 한도 없음" : "" };
  const o = fieldOutcome(limit, policy, f);
  const now = o.cap === null || o.cap === o.def ? `${numText(o.def)}` : `${numText(o.def)}, 배치 지정 시 ${numText(o.cap)}까지`;
  switch (o.effect) {
    case "none": return { text: `비우면 이 칸은 한도 없음 — 지금 정책은 ${now}` };
    case "always": return { text: `지금 정책(${now})보다 작아 늘 걸립니다` };
    case "batch": return { text: `지금 정책은 ${now} — 배치가 ${numText(limit!)}보다 크게 지정할 때만 줄어듭니다` };
    case "idle": return { text: `지금 정책(${now})보다 크거나 같아 효과가 없습니다`, idle: true };
    default: return { text: `지금 정책 기본값(${numText(o.def)})보다 크거나 같습니다 — 배치 지정 상한 값이 올바르지 않아 그 이상은 견줄 수 없습니다` };
  }
}

export function SiteLimitDialog({ row, limits, sites, policy, onClose, onCloseAutoFocus }: {
  row: NsyncSiteLimit | null;                 // null = 추가
  limits: NsyncSiteLimit[]; sites: Map<string, string[]>; policy: Policy | undefined;
  onClose: () => void; onCloseAutoFocus: (e: Event) => void;
}) {
  const [src, setSrc] = useState(row?.source_site ?? "");
  const [dst, setDst] = useState(row?.destination_site ?? "");
  // 숫자 칸은 문자열 상태다(PolicyDialog 와 같은 이유 -- 지우는 순간 0 이 되지 않게). type=number 가 아니라 숫자 자판의 글 칸이다:
  // number 칸은 「1e」 같은 반쪽 입력을 빈 값으로 돌려줘, 여기서는 「한도 없음」으로 조용히 저장된다.
  const [nodes, setNodes] = useState(row?.max_nodes == null ? "" : String(row.max_nodes));
  const [procs, setProcs] = useState(row?.procs_per_node == null ? "" : String(row.procs_per_node));
  const save = useSaveSiteLimit();

  const key = { source_site: src, destination_site: dst };
  const picked = src !== "" && dst !== "";
  const existing = row === null && picked ? limits.find((l) => samePair(l, key)) : undefined;
  const nodesError = optionalIntError("노드(면당)", nodes, INT4_MAX);
  const procsError = optionalIntError("노드당 프로세스", procs, MAX_PROCS_PER_NODE);
  const empty = nodes.trim() === "" && procs.trim() === "";
  const blocked = !picked || existing !== undefined || nodesError !== null || procsError !== null || empty || save.isPending;

  const submit = () => {
    // blocked 면 여기까지 오지 않는다 -- 「저장」이 꺼져 있으면 Enter 제출도 브라우저가 막는다(기본 제출 버튼이 disabled)
    save.mutate({ ...key, max_nodes: toValue(nodes), procs_per_node: toValue(procs) }, { onSuccess: onClose });
  };

  const sitePicker = (label: string, value: string, set: (v: string) => void) => (
    <label className="block min-w-0">{label}
      <select aria-label={label} className={field} value={value} onChange={(e) => { save.reset(); set(e.target.value); }}>
        <option value="">선택하세요</option>
        {[...sites.keys()].map((s) => <option key={s} value={s}>{s}</option>)}
      </select>
      <span className="mt-1 block text-xs text-ink/70 [overflow-wrap:anywhere]">
        {value === "" ? "등록된 스토리지의 Site" : `스토리지 ${(sites.get(value) ?? []).join(", ")}`}
      </span>
    </label>
  );
  const numberField = (label: string, raw: string, set: (v: string) => void, error: string | null, f: LimitField) => {
    const hint = fieldHint(raw, policy, f);
    return (
      <label className="block min-w-0">{label}
        <input aria-label={label} type="text" inputMode="numeric" autoComplete="off" className={`${field} tabular-nums`} value={raw}
               placeholder="비우면 한도 없음" aria-invalid={error !== null}
               onChange={(e) => { save.reset(); set(e.target.value); }} />
        {error !== null
          ? <span className="mt-1 block break-keep text-bad">{error}</span>
          : <span className={`mt-1 block break-keep text-xs ${hint.idle ? "text-attn" : "text-ink/70"}`}>{hint.text}</span>}
      </label>
    );
  };

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }} size="lg" busy={save.isPending} onCloseAutoFocus={onCloseAutoFocus}
            title={row === null ? "Site 쌍 한도 추가" : "Site 쌍 한도 수정"}>
      <form className="space-y-4 text-sm" onSubmit={(e) => { e.preventDefault(); submit(); }}>
        {row === null ? (
          <div>
            <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">
              {sitePicker("소스 Site", src, setSrc)}
              <span aria-hidden className="hidden pt-8 text-base text-ink/60 sm:block">→</span>
              {sitePicker("목적지 Site", dst, setDst)}
            </div>
            {existing && (
              <p role="alert" className="mt-3 break-keep rounded-lg bg-attnbg px-3 py-2 text-attn">
                {`이미 한도가 있는 쌍입니다(노드 ${text(existing.max_nodes)} · 노드당 프로세스 ${text(existing.procs_per_node)}) — 목록의 「수정」에서 바꾸세요.`}
              </p>
            )}
            {picked && src === dst && !existing && (
              <p className="mt-3 break-keep text-xs text-ink/70">
                같은 Site 안의 쌍입니다 — 함께 마운트한 노드가 없어 nsync 로 도는 작업에만 걸립니다.
              </p>
            )}
          </div>
        ) : (
          <p className="break-keep rounded-lg bg-panel px-3 py-2 font-medium [overflow-wrap:anywhere]">{`${src} → ${dst}`}</p>
        )}
        <fieldset className="border-t border-line pt-4">
          <legend className="sr-only">추가 한도</legend>
          {/* 가로 여백 = 위 줄의 화살표 칸 + 여백 둘 -- 두 줄의 칸이 같은 세로선에 선다 */}
          <div className="grid gap-x-10 gap-y-3 sm:grid-cols-2">
            {numberField("노드(면당)", nodes, setNodes, nodesError, "node_count")}
            {numberField("노드당 프로세스", procs, setProcs, procsError, "procs_per_node")}
          </div>
          {empty && (
            <p className="mt-3 break-keep text-ink/80">둘 중 하나는 입력하세요 — 둘 다 비우면 걸리는 한도가 없습니다.</p>
          )}
        </fieldset>
        <p className="break-keep text-xs text-ink/70">
          노드는 소스·목적지 각각의 한도입니다. 저장하면 이후 계획되는 작업부터 걸리고, 이미 계획된 작업은 그대로입니다.
        </p>
        {save.isError && <p role="alert" className="break-keep text-bad">{(save.error as ApiError).message}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" type="button" onClick={onClose}>취소</Button>
          <Button type="submit" disabled={blocked}>{save.isPending ? "저장 중…" : "저장"}</Button>
        </div>
      </form>
    </Dialog>
  );
}
