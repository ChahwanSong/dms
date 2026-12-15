import { useState } from "react";
import { Dialog } from "../../components/ui/Dialog";
import { Button } from "../../components/ui/Button";
import { field } from "../jobs/formFields";
import {
  BATCH_FANOUT_MAX, CHMOD_RE, chownFieldError, DIRECT_HELP, directBufsizeError, fanoutClampNote, intFieldError, OPEN_NOATIME_HELP,
  QUIET_HELP, scanIntFieldError, syncIntFieldError, SCAN_INT_FIELDS, SYNC_INT_FIELDS, SYNC_OPTION_HELP,
} from "../jobs/optionRules";
import { usePolicies } from "../policies/usePolicies";
import { ApiError } from "../../lib/api";
import type { Batch } from "../../lib/types";
import { autoConfirmable, skipPreviewable, skipPreviewLive, useUpdateBatchExecution, type BatchExecutionBody } from "./useBatches";
import { isDestructiveBatch, scheduleEnabled } from "../../lib/batchSchedule";
import { useMe } from "../auth/useAuth";
import { SKIP_ACK_TEXT_RM, SKIP_ACK_TEXT_SYNC, SKIP_BINDING_NOTE, SKIP_RM_KIND_NOTE } from "./skipPreviewText";

// 종단(완료·취소) 배치의 실행 설정 변경(사용자 요청 2026-10-02: 배치를 취소한 뒤 재실행할 때 노드·프로세스 수·
// 옵션 등을 바꿀 수 있어야 한다). 서버 PATCH /execution — 바뀐 값은 **다음 재실행**의 자식부터 적용되고 이미 끝난
// 항목의 기록은 그대로다(orchestrator 가 자식을 만들 때 배치 행을 읽는다). 실행 신원·연산·항목은 여기 없다.
//
// 입력 규칙은 배치 생성 폼(BatchCreate)과 같은 출처(optionRules)다 — 노드 수·노드당 프로세스 1..1024(서버 위생 상한 -- 실제
// 한도는 정책 배치 지정 상한, 2026-12-15), 동시 실행 1..64 필수, 옵션 범위·chmod·chown(숫자 uid:gid). 최종 심판은 서버 422.
// options 는 통째 교체 계약이다. 아래 키 집합은 서버 옵션 스펙(domain._OPTION_SPECS)과 **같다**(계약 테스트
// test_batch_execution_dialog_contract 가 고정) — 그래서 이 화면이 모르는 키는 서버가 unknown_option 으로 거부하는
// 옛 옵션(예: scan top_k)뿐이고, 남겨 보내면 저장이 늘 422 다. 모르는 키는 "저장하면 빠집니다"로 보여 주고 뺀다
// (이 화면이 그런 옛 배치를 다시 돌릴 수 있게 고치는 길이다).

// rm(2026-10-21): 키 집합을 넣지 않으면 opOf 가 rm 을 scan 으로 접어, 저장할 때 recursive 를 「지원하지 않는 옛 옵션」으로
// 빼고 scan 옵션을 보낸다(서버 422 — 고치더라도 재실행 전부 rm_recursive_required). 그래서 rm 도 서버 스펙 그대로 둔다.
const BOOLS = { scan: ["verbose", "quiet"], sync: ["delete", "contents", "direct", "quiet", "open_noatime"],
                rm: ["recursive", "stat", "lite", "quiet"] } as const;
const INTS = { scan: ["batch_files", "broken_limit"], sync: ["batch_files", "bufsize"], rm: [] } as const;
const STRS = { scan: [], sync: ["chmod", "chown"], rm: [] } as const;
type Op = "scan" | "sync" | "rm";
const opOf = (b: Batch): Op => (b.operation === "sync" ? "sync" : b.operation === "rm" ? "rm" : "scan");
const knownKeys = (op: Op): string[] => [...BOOLS[op], ...INTS[op], ...STRS[op]];
// 체크 칸 설명(2026-10-27 d192, 괴리 [9]·[22]): 생성 폼과 **같은 문구**(optionRules) -- 예전 이 창은 이름만 있는 체크 칸이라
// nsync 로 도는 배치에서 direct 를 켜도 무시된다는 것, quiet 가 실패 원인까지 지운다는 것을 말하지 않았다. scan 의 verbose·quiet
// 와 rm 의 recursive·stat·lite 는 dscan·drm 고유 옵션이라 생성 폼에도 설명이 없다(같은 수준을 지킨다).
const BOOL_HELP: Record<Op, Partial<Record<string, string>>> = {
  scan: {},
  sync: { delete: SYNC_OPTION_HELP.delete, contents: SYNC_OPTION_HELP.contents, direct: DIRECT_HELP,
          quiet: QUIET_HELP.sync, open_noatime: OPEN_NOATIME_HELP },
  rm: { quiet: QUIET_HELP.rm },
};

interface Form {
  mc: string; priority: string; nodeCount: string; procsPerNode: string;
  bools: Record<string, boolean>; ints: Record<string, string>; strs: Record<string, string>;
  // 자동 확인(sync 2026-10-11, rm 2026-10-21) — 지금 배치 값에서 시작한다(부재 = 꺼짐).
  auto: boolean;
  // rm 을 꺼짐 → 켜짐으로 바꿀 때의 「되돌릴 수 없음」 동의(필수) — 열 때마다·자동 실행 체크를 바꿀 때마다 풀린다. 미리보기 생략의
  // 「미리보기 없이 되돌릴 수 없음」 동의도 같은 칸 하나다(상자는 늘 하나 -- 생성 화면과 같은 규칙).
  ack: boolean;
  // 미리보기 생략(2026-12-09 dms-k8s 이식) — 「미리보기 후 자동 실행」의 자식 체크. 지금 **유효한** 생략에서 시작한다(부재·
  // skip_preview_by 만 남은 낡은 행 = 꺼짐 — useBatches.skipPreviewLive, 서버 _skip_preview_change 의 「켜짐」과 같은 판정).
  // 부모를 끄면 함께 꺼진다.
  skip: boolean;
}

// 폼 초기값 = 지금 배치 행. 키가 없는 정수 옵션은 "" (= 서버 기본) — 생성 폼처럼 기본값을 프리필하지 않는다: 그
// 배치가 실제로 무엇을 저장했는지(키 없음)를 그대로 보여 주는 편이 정직하다. null 실행 제어도 "" (= 정책 기본값).
function initialForm(b: Batch): Form {
  const op = opOf(b);
  const o = b.options ?? {};
  const str = (v: unknown) => (v === undefined || v === null ? "" : String(v));
  return {
    mc: String(b.max_concurrency), priority: b.priority ?? "",
    nodeCount: str(b.node_count), procsPerNode: str(b.procs_per_node),
    bools: Object.fromEntries(BOOLS[op].map((k) => [k, o[k] === true])),
    ints: Object.fromEntries(INTS[op].map((k) => [k, str(o[k])])),
    strs: Object.fromEntries(STRS[op].map((k) => [k, str(o[k])])),
    auto: b.auto_confirm === true,
    ack: false,
    skip: skipPreviewLive(b),
  };
}

// 노드·프로세스 칸의 늘 참인 규칙(정책을 못 읽어도) -- 숫자 경고는 정책을 읽었을 때만 칸 아래에 붙는다.
export const EXEC_FANOUT_NOTE = "비우면 정책 기본값, 지정한 값은 정책의 배치 지정 상한까지만 적용됩니다 — 노드당 프로세스는 계획 때 "
  + "노드 CPU 상한으로 더 줄어들 수 있습니다.";

// 서버가 거부하는 옛 옵션 키(저장하면 빠진다)
const droppedKeys = (b: Batch): string[] =>
  Object.keys(b.options ?? {}).filter((k) => !knownKeys(opOf(b)).includes(k));

// 이 저장이 자동 확인을 꺼짐 → 켜짐으로 바꾸는가(rm 동의가 필요한 유일한 경우 — 이미 켜진 배치는 켤 때 동의했다).
const turningOn = (b: Batch, f: Form) => f.auto && b.auto_confirm !== true;

// 미리보기 생략의 동의 판정 -- 서버 실행 설정 규칙(_skip_preview_change·_check_skip_preview_enable)의 화면 쪽. me = 저장하는 관리자
// (모르면 null -- 넘겨받기로 본다: 동의를 더 받는 쪽이 안전하다).
//   skipOn        : 결과로 생략이 켜져 있다(자동 실행도 켜져 있을 때만 -- 부모를 끄면 자식도 꺼진다)
//   skipTurningOn : 꺼짐 → 켜짐(「켜짐」 = 지금 유효한 생략 — skip_preview_by 만 남은 낡은 행은 꺼짐이라, 다시 켜면 동의를 받는다)
//   needSkipAck   : 결과가 파괴적(rm·delete sync)이고, 생략을 켜거나 생략이 켜진 채 delete 를 켠다 → acknowledge_skip_preview
//   ownerChanges  : 생략을 켜면 서버가 auto_confirm_by 도 이 관리자로 다시 쓴다 -- 새로 켜거나 남이 켠 자동 실행을 넘겨받으면 rm 은
//                   acknowledge_irreversible 도 필요하다(체크 하나로 둘 다 싣는다)
function skipState(b: Batch, f: Form, op: Op, me: string | null) {
  const skipOn = skipPreviewable(op) && f.auto && f.skip;
  const skipTurningOn = skipOn && !skipPreviewLive(b);
  const destructive = isDestructiveBatch(op, op === "sync" ? { delete: f.bools.delete === true } : {});
  const deleteTurningOn = op === "sync" && f.bools.delete === true && b.options?.delete !== true;
  const needSkipAck = skipOn && destructive && (skipTurningOn || deleteTurningOn);
  const ownerChanges = skipTurningOn && (b.auto_confirm !== true || me === null || b.auto_confirm_by !== me);
  return { skipOn, skipTurningOn, destructive, needSkipAck, ownerChanges };
}

function buildBody(b: Batch, f: Form, me: string | null): BatchExecutionBody {
  const op = opOf(b);
  const sk = skipState(b, f, op, me);
  const options: Record<string, unknown> = {};
  for (const k of BOOLS[op]) if (f.bools[k]) options[k] = true;
  // 빈 정수 = 키 생략 = 서버 기본. "0" 은 정상 입력(배칭 끔)이라 생략과 다르다(null≠0).
  for (const k of INTS[op]) if (f.ints[k].trim() !== "") options[k] = Number(f.ints[k].trim());
  for (const k of STRS[op]) if (f.strs[k].trim() !== "") options[k] = f.strs[k].trim();
  const intOrNull = (s: string) => (s.trim() === "" ? null : Number(s.trim()));
  return {
    max_concurrency: Number(f.mc.trim()), priority: f.priority === "" ? null : f.priority,
    node_count: intOrNull(f.nodeCount), procs_per_node: intOrNull(f.procsPerNode), options,
    // 자동 확인은 sync·rm 에서 **바꿨을 때만** 싣는다 — 켜면 저장한 관리자가 켠 사람으로 남으므로, 손대지 않은 저장이
    // 다른 설정과 함께 켠 사람을 바꾸지 않게(서버도 같은 값이면 쓰지 않는다).
    ...(autoConfirmable(op) && f.auto !== (b.auto_confirm === true) && { auto_confirm: f.auto }),
    // rm 을 켤 때만 동의를 싣는다(체크 전에는 아래 ackMissing 이 저장을 막는다 — 서버 422 batch_rm_auto_confirm_ack_required).
    // 생략을 켜며 자동 실행 소유가 이 관리자로 바뀌어도(넘겨받기) 같은 체크 하나에서 싣는다.
    ...(op === "rm" && f.ack && (turningOn(b, f) || sk.ownerChanges) && { acknowledge_irreversible: true as const }),
    // 미리보기 생략은 바꿨을 때만(자동 실행 관례 -- 손대지 않은 저장이 켠 사람을 바꾸지 않게). 부모를 끄면 결과도 꺼짐이다. 낡은 칸은
    // 꺼짐으로 비교한다 -- 체크하지 않은 채 저장하면 키 없이 나가고 서버가 그 칸을 지운다(감사 before·after).
    ...(skipPreviewable(op) && sk.skipOn !== skipPreviewLive(b) && { skip_preview: sk.skipOn }),
    ...(sk.needSkipAck && f.ack && { acknowledge_skip_preview: true as const }),
  };
}

// 키 순서와 무관한 비교(서버 JSON 왕복이 키 순서를 보장하지 않는다) — "바뀐 것 없음" 판정용. 저장된 명시 false
// (API 로 만든 배치의 open_noatime:false 등)는 키 없음과 같은 뜻이라 접는다 — 화면은 true 만 싣기 때문에, 접지 않으면
// 손대지 않은 폼이 "바뀜"으로 보여 아무 의미 없는 저장·감사 행이 생긴다.
const stable = (v: Record<string, unknown>) =>
  JSON.stringify(Object.keys(v).filter((k) => v[k] !== false).sort().map((k) => [k, v[k]]));

export function BatchExecutionSettingsDialog({ b }: { b: Batch }) {
  const [open, setOpen] = useState(false);
  const [f, setF] = useState<Form>(() => initialForm(b));
  const save = useUpdateBatchExecution(b.batch_id);
  const op = opOf(b);
  const meQ = useMe();
  const me = meQ.data?.actor ?? null;
  // 정책은 열릴 때만 읽는다(닫힌 창이 배치 상세마다 조회하지 않게 -- 같은 키라 상세의 실행 설정이 읽어 둔 값이 있으면 그것을 쓴다).
  // 숫자 경고(fanoutClampNote)는 읽었을 때만이고, 로딩·실패면 아래 늘 참인 문장만 남는다.
  const policiesQ = usePolicies(open);
  const byTool = policiesQ.data === undefined ? undefined : new Map(policiesQ.data.map((p) => [p.tool, p]));
  const sk = skipState(b, f, op, me);
  // 꺼진(사람 끄기·자동 일시정지) 스케줄은 돌지 않고 다시 켤 때 지금 배치로 새로 동의·지문을 받는다 -- 일시정지 문장은 켜진 스케줄에만.
  const scheduleOn = b.schedule != null && scheduleEnabled(b.schedule.enabled);
  // 열 때마다 지금 배치 값으로 다시 채운다 — 닫았다 다시 열면 지난 미저장 입력이 아니라 서버 상태가 보여야 한다.
  const onOpenChange = (o: boolean) => {
    if (o) { setF(initialForm(b)); save.reset(); }
    setOpen(o);
  };

  const mcError = f.mc.trim() === ""
    ? "동시 실행 상한은 1..64 범위의 정수여야 합니다"
    : intFieldError("동시 실행 상한", f.mc, 1, 64);
  // 범위는 생성 폼과 같은 화면 상한 = 서버 위생 상한 1..1024(2026-12-15 -- 예전 1..64 는 배치 지정 상한에 닿지 못했다). 저장된
  // 값을 그대로 두면 검사하지 않는다 — 옛 행의 이상한 값이 다른 설정(예: chown 고치기)까지 막지 않게.
  const keptOr = (raw: string, stored: number | null | undefined, label: string) =>
    raw.trim() === String(stored ?? "") ? null : intFieldError(label, raw, 1, BATCH_FANOUT_MAX);
  const nodeCountError = keptOr(f.nodeCount, b.node_count, "노드 수");
  const procsPerNodeError = keptOr(f.procsPerNode, b.procs_per_node, "노드당 프로세스 수");
  // 지정이 정책 상한을 넘으면 그 예고(생성 화면과 같은 함수·문장). 오류인 칸은 오류가 먼저 말한다.
  const nodeCountClamp = nodeCountError === null ? fanoutClampNote(byTool, op, "node_count", f.nodeCount) : null;
  const procsPerNodeClamp = procsPerNodeError === null ? fanoutClampNote(byTool, op, "procs_per_node", f.procsPerNode) : null;
  // sync bufsize 는 범위 다음에 direct 정렬 조건(서버 422 direct_bufsize_misaligned 미러) -- 저장된 값이라도 걸면 막는다:
  // 그대로 두면 재실행마다 서버가 거부한다(옛 배치의 direct + 8 MiB 같은 조합을 고치는 길이 이 창이다).
  const intErrors = INTS[op].map((k) => (op === "scan"
    ? scanIntFieldError(k as keyof typeof SCAN_INT_FIELDS, f.ints[k])
    : syncIntFieldError(k as keyof typeof SYNC_INT_FIELDS, f.ints[k])
      ?? (k === "bufsize" ? directBufsizeError(f.bools.direct === true, f.ints[k]) : null)));
  const chmodError = op === "sync" && f.strs.chmod.trim() !== "" && !CHMOD_RE.test(f.strs.chmod.trim())
    ? "chmod 형식이 올바르지 않습니다 (예: D770,F660)" : null;
  const chownError = op === "sync" ? chownFieldError(f.strs.chown) : null;
  const verboseQuiet = op === "scan" && f.bools.verbose && f.bools.quiet
    ? "verbose와 quiet은 함께 쓸 수 없습니다" : null;
  // rm: 생성 폼·단일 작업과 같은 즉답 — recursive 해제는 서버도 422(rm_recursive_required, validate_batch_options)지만
  // 저장 전에 화면이 먼저 말한다. stat+lite 는 invalid_option.
  const rmErrors = op === "rm"
    ? [f.bools.recursive ? null : "재귀 옵션이 필요합니다",
       f.bools.stat && f.bools.lite ? "stat과 lite는 함께 쓸 수 없습니다" : null]
    : [];
  // rm 자동 실행을 켜는 저장은 동의 체크가 있어야 한다(생성 화면과 같은 규칙 — 서버도 본다). 미리보기 생략을 함께 켜면 그
  // 상자 대신 「미리보기 없는 삭제 경고」 상자 하나다(체크도 하나).
  const rmAutoBox = op === "rm" && turningOn(b, f) && !sk.skipOn;
  const skipBox = sk.needSkipAck;
  const ackMissing = (rmAutoBox || skipBox) && !f.ack;
  const errors = [mcError, nodeCountError, procsPerNodeError, ...intErrors, chmodError, chownError, verboseQuiet,
                  ...rmErrors];
  const invalid = errors.some((e) => e !== null) || ackMissing;

  // 바뀐 것이 없으면 저장을 잠근다(서버도 같은 값이면 쓰지 않지만, 누를 이유가 없는 버튼은 헛클릭이다).
  const body = invalid ? null : buildBody(b, f, me);
  const unchanged = body !== null
    && body.max_concurrency === b.max_concurrency && body.priority === (b.priority ?? null)
    && body.node_count === (b.node_count ?? null) && body.procs_per_node === (b.procs_per_node ?? null)
    && stable(body.options) === stable(b.options ?? {})
    && body.auto_confirm === undefined && body.skip_preview === undefined;

  // delete 를 바꾸면 동의를 푼다(파괴적 여부가 바뀐다 -- 지난 동의가 다른 범위로 이어지지 않게).
  const setBool = (k: string) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setF({ ...f, bools: { ...f.bools, [k]: e.target.checked }, ...(k === "delete" && { ack: false }) });
  const setInt = (k: string) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setF({ ...f, ints: { ...f.ints, [k]: e.target.value } });
  const setStr = (k: string) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setF({ ...f, strs: { ...f.strs, [k]: e.target.value } });
  const err = (e: string | null) => e && <p className="text-bad text-sm">{e}</p>;
  const extras = droppedKeys(b);

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="실행 설정 변경" size="lg"
            trigger={<Button variant="ghost">실행 설정 변경</Button>}>
      <div className="space-y-3">
        <p className="text-muted text-sm">
          바꾼 값은 다음 재실행(전체·실패분·선택 재실행, 항목 추가)부터 적용됩니다. 이미 끝난 항목의 기록은 그대로
          남고, 실행 신원·연산·항목은 여기서 바꾸지 않습니다.
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-sm block">동시 실행 상한 (1..64)
            {/* 숫자 칸은 text + inputMode: type=number 는 "8e" 같은 잘못된 글자를 value "" 로 돌려줘, 노드 수가 빈칸
                (= 정책 기본)으로 조용히 저장됐다(리뷰 2026-10-02). 원문을 받아 intFieldError 가 거른다. */}
            <input aria-label="동시 실행 상한" inputMode="numeric" className={field}
                   value={f.mc} onChange={(e) => setF({ ...f, mc: e.target.value })} />
            {err(mcError)}
          </label>
          <label className="text-sm block">우선순위
            <select aria-label="우선순위" className={field} value={f.priority}
                    onChange={(e) => setF({ ...f, priority: e.target.value })}>
              <option value="">정책 기본값</option>
              <option value="low">low</option>
              <option value="mid">mid</option>
              <option value="high">high</option>
            </select>
          </label>
          {/* 경고는 label 안(이 창의 오류 자리 -- 그리드가 items-end 가 아니라 칸 아래에 둬도 정렬이 깨지지 않는다). */}
          <label className="text-sm block">노드 수 (선택)
            <input aria-label="노드 수" inputMode="numeric" className={field}
                   placeholder="비우면 정책 기본값"
                   value={f.nodeCount} onChange={(e) => setF({ ...f, nodeCount: e.target.value })} />
            {err(nodeCountError)}
            {nodeCountClamp && <span className="mt-1 block text-xs text-muted break-keep">{nodeCountClamp}</span>}
          </label>
          <label className="text-sm block">노드당 프로세스 (선택)
            <input aria-label="노드당 프로세스 수" inputMode="numeric" className={field}
                   placeholder="비우면 정책 기본값"
                   value={f.procsPerNode} onChange={(e) => setF({ ...f, procsPerNode: e.target.value })} />
            {err(procsPerNodeError)}
            {procsPerNodeClamp && <span className="mt-1 block text-xs text-muted break-keep">{procsPerNodeClamp}</span>}
          </label>
        </div>
        {/* 정책 조회와 무관하게 늘 참인 문장(2026-12-15 -- 예전 「정책보다 줄이기만 가능」은 배치 지정 상한 뒤로 거짓이다). */}
        <p className="text-muted text-xs break-keep">{EXEC_FANOUT_NOTE}</p>

        {autoConfirmable(op) && (
          <div className="space-y-1">
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" aria-label="미리보기 후 자동 실행" checked={f.auto}
                     onChange={(e) => setF({ ...f, auto: e.target.checked, ack: false,
                                             ...(!e.target.checked && { skip: false }) })} /> 미리보기 후 자동 실행
            </label>
            <p className="text-muted text-xs">
              {sk.skipOn
                ? "아래 「미리보기도 건너뛰기」가 켜져 있어 다음 재실행부터 미리보기 없이 실행됩니다. 끄면 미리보기를 보고 직접 확인합니다."
                : op === "rm"
                ? "켜면 다음 재실행부터 모든 항목의 미리보기(지울 항목 수)가 끝나는 즉시 「배치 확인」 없이 삭제(root)됩니다. "
                  + "끄면 지울 대상을 보고 직접 확인합니다."
                : "켜면 다음 재실행부터 모든 항목의 미리보기가 끝나는 즉시 「배치 확인」 없이 실행(root)됩니다. 끄면 미리보기를 "
                  + "보고 직접 확인합니다."}
            </p>
            {/* 미리보기 생략(생성 화면 ④ 자식 토글과 같은 자리·같은 뜻): 부모가 켜졌을 때만, 들여써 딸린 설정임을 보인다. 실행 신원은
                배치 요청자(LDAP) 그대로이고 root 는 그 요청자가 자격이 있을 때만이다 -- 자격을 잃으면 그 회차는 미리보기를 거친다. */}
            {f.auto && skipPreviewable(op) && (
              <div className="ml-6 space-y-1">
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" aria-label="미리보기도 건너뛰기" checked={f.skip}
                         onChange={(e) => setF({ ...f, skip: e.target.checked, ack: false })} /> 미리보기도 건너뛰기
                </label>
                <p className={`text-xs ${op === "rm" ? "text-bad" : "text-muted"}`}>
                  {op === "rm"
                    ? "켜면 다음 재실행부터 사전 점검만 거치고 미리보기·확인 없이 곧바로 삭제(root)됩니다 — 지울 대상을 실행 전에 볼 수 "
                      + "없고 되돌릴 수 없습니다."
                    : "켜면 다음 재실행부터 사전 점검(경로·권한)만 거치고 미리보기(dry-run)·확인 없이 곧바로 실행(root)됩니다 — 무엇이 "
                      + "바뀔지 실행 전에 볼 수 없고, 실패는 일부를 바꾼 뒤에 날 수 있습니다."}
                </p>
                {/* ssc: 생략은 켜는 순간의 스토리지 경로에 묶인다(batches.skip_preview_binding) -- 켜는 저장에서만 말한다. */}
                {sk.skipTurningOn && <p className="text-xs text-muted">{SKIP_BINDING_NOTE}</p>}
              </div>
            )}
            {/* rm 을 켜는 저장(2026-10-21): 생성 화면과 같은 경고 + 필수 동의 체크(이미 켜진 배치를 그대로 두는 저장은 묻지
                않는다 — 켤 때 동의했다). 생략을 함께 켜면 아래 생략 상자가 대신한다. */}
            {rmAutoBox && (
              <div role="note" aria-label="자동 삭제 경고"
                   className="rounded-lg border border-bad/30 bg-badbg px-3 py-2 text-sm text-bad">
                <p className="font-medium">미리보기가 끝나면 사람 확인 없이 root 권한으로 삭제됩니다 — 되돌릴 수 없습니다</p>
                <label className="mt-2 flex items-start gap-2 font-medium">
                  <input type="checkbox" className="mt-0.5" aria-required="true" checked={f.ack}
                         onChange={(e) => setF({ ...f, ack: e.target.checked })} />
                  <span>확인 없이 root 로 삭제되며 되돌릴 수 없다는 것을 이해했습니다(필수)</span>
                </label>
              </div>
            )}
            {/* 생략 + 파괴적(생략을 켜거나, 생략이 켜진 채 delete 를 켠다) -- 서버 422 batch_skip_preview_ack_required 의 짝. rm 은 같은
                체크가 넘겨받기의 acknowledge_irreversible 도 싣는다(문장이 두 사실을 다 말한다). 동의 문장은 생성 화면과 같은 출처. */}
            {skipBox && (
              <div role="note" aria-label="미리보기 없는 삭제 경고"
                   className="rounded-lg border border-bad/30 bg-badbg px-3 py-2 text-sm text-bad">
                <p className="font-medium">{op === "rm"
                  ? "사전 점검이 끝나면 미리보기도 사람 확인도 없이 root 권한으로 삭제됩니다 — 되돌릴 수 없습니다"
                  : "사전 점검이 끝나면 미리보기도 사람 확인도 없이 root 권한으로 미러 삭제가 실행됩니다 — 되돌릴 수 없습니다"}</p>
                {op === "rm" && <p className="mt-1">{SKIP_RM_KIND_NOTE}</p>}
                <label className="mt-2 flex items-start gap-2 font-medium">
                  <input type="checkbox" className="mt-0.5" aria-required="true" checked={f.ack}
                         onChange={(e) => setF({ ...f, ack: e.target.checked })} />
                  <span>{op === "rm" ? SKIP_ACK_TEXT_RM : SKIP_ACK_TEXT_SYNC}</span>
                </label>
              </div>
            )}
            {/* 스케줄이 있는 배치: 생략을 켜면 회차도 미리보기 없이 돈다. 파괴적 배치는 생략·자동 실행을 켜거나 끄면 동의한 배치 지문이
                바뀌어 다음 회차에 스케줄이 일시정지된다(끄는 쪽도 -- 「안전해진 변경」 예외는 없다). 꺼진 스케줄은 돌지 않고 다시 켤 때
                지금 배치로 새로 동의·지문을 받으므로(enable → _arm) 일시정지 문장은 켜진 스케줄에만. 끄는 쪽의 b.skip_preview 는 유효
                여부가 아니라 칸 그대로 본다 -- 지문(batch_fingerprint)이 칸을 보고, 낡은 칸도 저장하면 서버가 지운다. */}
            {b.schedule != null && sk.skipTurningOn && (
              <p className="text-xs text-attn" role="note" aria-label="스케줄 영향">
                {!scheduleOn
                  ? "스케줄을 다시 켜면 회차도 미리보기 없이 실행됩니다."
                  : sk.destructive
                  ? "스케줄 회차도 미리보기 없이 실행됩니다. 다음 회차에 일시정지됩니다 — 스케줄 화면에서 다시 동의해야 돕니다."
                  : "스케줄 회차도 미리보기 없이 실행됩니다."}
              </p>
            )}
            {scheduleOn && !sk.skipTurningOn && isDestructiveBatch(op, b.options)
              && ((b.skip_preview === true && !sk.skipOn) || (b.auto_confirm === true && !f.auto)) && (
              <p className="text-xs text-attn" role="note" aria-label="스케줄 영향">
                스케줄은 다음 회차에 일시정지됩니다(배치가 바뀌었습니다) — 스케줄 화면에서 다시 켜세요.
              </p>
            )}
          </div>
        )}

        <fieldset className="rounded-lg border border-line p-3 space-y-2">
          <legend className="px-1 text-sm font-medium">{`${op} 옵션`}</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {BOOLS[op].map((k) => (
              <label key={k} className="flex items-center gap-2 text-sm">
                <input type="checkbox" aria-label={k} checked={f.bools[k]} onChange={setBool(k)}
                       aria-describedby={BOOL_HELP[op][k] !== undefined ? `exec-opt-help-${k}` : undefined} /> {k}
              </label>
            ))}
          </div>
          {/* 칸 설명은 체크 줄 아래 한 목록으로(창 폭이 좁아 칸마다 문단을 달면 체크 줄이 흩어진다) -- 각 칸이
              aria-describedby 로 자기 줄을 가리킨다. */}
          {Object.keys(BOOL_HELP[op]).length > 0 && (
            <ul aria-label="옵션 설명" className="space-y-1 text-xs text-muted">
              {BOOLS[op].filter((k) => BOOL_HELP[op][k] !== undefined).map((k) => (
                <li key={k} id={`exec-opt-help-${k}`}>
                  <span className="font-mono text-ink">{k}</span>{` — ${BOOL_HELP[op][k]}`}
                </li>
              ))}
            </ul>
          )}
          {err(verboseQuiet)}
          {rmErrors.map((e, i) => e && <p key={i} className="text-bad text-sm">{e}</p>)}
          {INTS[op].map((k, i) => (
            <label key={k} className="text-sm block">
              {op === "scan"
                ? `${k} (${SCAN_INT_FIELDS[k as keyof typeof SCAN_INT_FIELDS].lo.toLocaleString("ko-KR")}..${
                    SCAN_INT_FIELDS[k as keyof typeof SCAN_INT_FIELDS].hi.toLocaleString("ko-KR")})`
                : `${k} (${SYNC_INT_FIELDS[k as keyof typeof SYNC_INT_FIELDS].lo.toLocaleString("ko-KR")}..${
                    SYNC_INT_FIELDS[k as keyof typeof SYNC_INT_FIELDS].hi.toLocaleString("ko-KR")})`}
              <input aria-label={k} className={field} placeholder="비우면 서버 기본"
                     value={f.ints[k]} onChange={setInt(k)} />
              {err(intErrors[i])}
              {op === "sync" && k === "bufsize" && (
                <span className="mt-1 block text-xs text-muted">
                  direct 를 켜면 4096·8192·…·4194304(4 KiB~4 MiB 의 2의 거듭제곱)만 쓸 수 있습니다.
                </span>
              )}
            </label>
          ))}
          {op === "sync" && (<>
            <label className="text-sm block">chmod (예: D770,F660)
              <input aria-label="chmod" className={field} placeholder="비우면 지정 안 함"
                     value={f.strs.chmod} onChange={setStr("chmod")} />
              {err(chmodError)}
            </label>
            <label className="text-sm block">chown (숫자 uid:gid)
              <input aria-label="chown" className={field} placeholder="비우면 소스 소유권 보존"
                     value={f.strs.chown} onChange={setStr("chown")} />
              {err(chownError)}
            </label>
          </>)}
          {extras.length > 0 && (
            <p role="note" aria-label="지원하지 않는 옵션" className="rounded-lg border border-line px-3 py-2 text-xs">
              {`지원하지 않는 옛 옵션 — 저장하면 빠집니다(남아 있으면 재실행이 거부됩니다): ${
                extras.map((k) => `${k}=${JSON.stringify((b.options ?? {})[k])}`).join(" · ")}`}
            </p>
          )}
        </fieldset>

        {save.isError && <p role="alert" className="text-bad text-sm">{(save.error as ApiError).message}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>닫기</Button>
          <Button disabled={invalid || unchanged || save.isPending}
                  onClick={() => body && save.mutate(body, { onSuccess: () => setOpen(false) })}>
            {unchanged ? "변경 없음" : "저장"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
