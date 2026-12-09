import type { ToolActionCounts, ToolFailureSample, ToolSummary } from "./types";

/** summary.json(러너 _build_summary) 판독기 — 2026-10-27 d192 summary v2.
 *
 *  왜 한 모듈인가: 같은 summary 를 요청 상세(결과·미리보기·배너 KPI)·컨펌 창·배치 확인·배치 항목이 읽는다. 화면마다
 *  키를 따로 읽으면 nsync 의 「변경 예정 합」을 한 곳은 「복사 대상」, 다른 곳은 「파일 수」라 부르던 괴리가 다시 생긴다
 *  (포탈 괴리 [1]·[2]·[4]·[5]). 그래서 뜻(도구·단계별)과 라벨을 여기서 한 번 정한다.
 *
 *  규약: 서버 값은 신뢰 입력이 아니다(result_summary 는 unknown) — 숫자는 0 이상 정수만, 그 밖의 모양은 「모름」(null)으로
 *  접고 지어내지 않는다. 0 은 정상값이다(null≠0). 옛 잡(3키만)은 상세가 전부 null 이라 화면은 핵심 수만 보인다.
 */

const KINDS = ["copy", "mkdir", "symlink_update", "meta_update", "remove"] as const;
export type ActionKind = (typeof KINDS)[number];

/** 종류별 한국어 라벨(nsync 의 액션 종류 — 계획·반영 모두). */
export const ACTION_LABELS: Record<ActionKind, string> = {
  copy: "복사",
  mkdir: "디렉토리 생성",
  symlink_update: "링크",
  meta_update: "속성 갱신",
  remove: "삭제",
};

function count(v: unknown): number | null {
  return typeof v === "number" && Number.isInteger(v) && v >= 0 ? v : null;
}

function counts(v: unknown): Partial<Record<ActionKind, number>> | null {
  if (v === null || typeof v !== "object" || Array.isArray(v)) return null;
  const src = v as ToolActionCounts;
  const out: Partial<Record<ActionKind, number>> = {};
  let any = false;
  for (const k of KINDS) {
    const n = count(src[k]);
    if (n !== null) { out[k] = n; any = true; }
  }
  return any ? out : null;
}

/** rm 대상 자신의 종류(러너가 drm 직전 lstat 으로 싣는 target_kind, 2026-10-28 d194). */
export type TargetKind = "link" | "dir" | "file" | "other";
const TARGET_KINDS: ReadonlySet<string> = new Set<TargetKind>(["link", "dir", "file", "other"]);

// rm 대상이 심볼릭 링크일 때의 말(2026-10-28 d194 사용자 결정 -- 대상 자신이 링크면 거부하지 않고 링크만 지운다, drm 은 대상을
// lstat 한다). 컨펌 창·미리보기·실행 결과·배너 KPI·배치 확인이 같은 말을 쓴다(화면마다 따로 쓰면 한 곳만 고쳐진다).
// 「가리키는 곳의 데이터는 남는다」를 말할 수 있는 근거는 미리보기-실행 종류 묶기다: 실행 직전 러너가 대상 종류를 다시 보고
// 미리보기와 다르면(링크가 디렉토리로 바뀌었거나 없어짐) 도구 전에 거부한다(target_changed_since_preview).
/** 짧은 표지(타일 보조 줄·배치 항목 줄). */
export const RM_LINK_ONLY = "심볼릭 링크 · 링크만 삭제";
/** 컨펌 창 요약 줄의 꼬리(「삭제 대상 1개 — 심볼릭 링크(…)」). */
export const RM_LINK_SUMMARY = "심볼릭 링크(링크만 지웁니다 · 링크가 가리키는 곳은 지우지 않습니다)";
/** 컨펌 전 주의(previewWarnings rm 갈래) -- 묶기 때문에 실행 직전에 링크가 아니게 바뀌면 실행하지 않는다는 사실까지. */
export const RM_LINK_WARNING = "대상은 심볼릭 링크입니다 — 링크 하나만 지우고 링크가 가리키는 곳은 지우지 않습니다. 데이터를 지우려면 "
  + "링크가 아닌 원래 경로로 요청하세요. 실행 직전에 대상이 여전히 링크인지 다시 확인해, 바뀌었거나 없어졌으면 실행하지 않습니다";

export interface ReadSummary {
  /** 원본이 객체였는가(아니면 나머지는 전부 null). */
  present: boolean;
  tool: string | null;
  dryrun: boolean | null;
  quiet: boolean;
  returncode: number | null;
  files: number | null;
  bytes: number | null;
  planned: Partial<Record<ActionKind, number>> | null;
  done: Partial<Record<ActionKind, number>> | null;
  copiedBytes: number | null;
  plannedBytes: number | null;
  sourceItems: number | null;
  copiedItems: number | null;
  copyFailed: number | null;
  /** dsync 가 만들지 못한 항목(mkdir()·symlink()·mknod() failed 줄 수). mknod 실패한 파일은 「Failed to copy」로도 한 번 더
   *  찍힌다 -- copyFailed 와 겹칠 수 있어 둘을 더한 수를 「실패 항목 N개」로 단정하지 않는다(failureCounts). */
  createFailed: number | null;
  removed: number | null;
  removeFailed: number | null;
  targetItems: number | null;
  typeToDir: number | null;
  typeFromDir: number | null;
  typeChangeNeedsDelete: boolean;
  typeChangeRefused: number | null;
  skippedSpecial: number | null;
  failuresTotal: number | null;
  failuresByOp: Record<string, number> | null;
  failureSamples: ToolFailureSample[];
  notAttempted: number | null;
  stoppedEarly: boolean;
  stopCause: string | null;
  /** nsync 의 스캔 오류 수(소스·목적지 합 -- 「Encountered N scan error(s)」). dsync 는 수를 찍지 않는다(scanIncomplete). */
  scanErrors: number | null;
  /** nsync 의 소스 쪽 스캔 오류 수(「Source scan had N error(s): --delete is off」 -- 삭제를 켰을 때만 찍힌다). */
  sourceScanErrors: number | null;
  /** dsync 가 소스 walk 오류를 알렸다(「Errors detected walking source path」 -- 수 없음, 삭제를 켰을 때만 찍힌다). */
  scanIncomplete: boolean;
  deleteDisabled: boolean;
  metadataFailed: number | null;
  metadataIgnored: number | null;
  /** dsync 실행의 속성 적용 실패 줄 수(metadata_errors -- 항목 수가 아니다). nsync 의 metadataFailed(항목 수)와 따로 둔다. */
  metadataErrors: number | null;
  /** dsync 실행의 지연 쓰기(fsync·close) 실패 줄 수와 그 뒤 포크가 목적지 파일을 0 바이트로 비운 줄 수(2026-12-09, dms-k8s e43cf72b
   *  이식 -- writeBackState 가 「비웠다」를 말할지 가른다). 옛 잡·다른 도구는 null(모름 -- 0 으로 접지 않는다). */
  writeBackFailed: number | null;
  writeBackTruncated: number | null;
  toolErrors: number | null;
  aborted: boolean;
  /** 중단 레코드의 원인(abort -- 러너 parse_dsync_abort). 중단이 아니거나 옛 잡이면 null. */
  abort: AbortCause | null;
  reason: string | null;
  summaryUnavailable: boolean;
  /** v2 상세가 계산된 summary 인가(detail_version >= 2). 옛 잡·조기 종료 경로는 false. */
  detailed: boolean;
  /** rm 대상 자신의 종류(drm 직전 lstat -- d194). 네 값 밖(변조·빈 문자열)·없음은 null(모름 -- 링크가 아니라고 단정하지 않는다). */
  targetKind: TargetKind | null;
}

const EMPTY: ReadSummary = {
  present: false, tool: null, dryrun: null, quiet: false, returncode: null, files: null, bytes: null,
  planned: null, done: null, copiedBytes: null, plannedBytes: null, sourceItems: null, copiedItems: null,
  copyFailed: null, createFailed: null, removed: null, removeFailed: null, targetItems: null, targetKind: null,
  typeToDir: null, typeFromDir: null,
  typeChangeNeedsDelete: false, typeChangeRefused: null, skippedSpecial: null, failuresTotal: null,
  failuresByOp: null, failureSamples: [], notAttempted: null, stoppedEarly: false, stopCause: null,
  scanErrors: null, sourceScanErrors: null, scanIncomplete: false, deleteDisabled: false,
  metadataFailed: null, metadataIgnored: null, metadataErrors: null, writeBackFailed: null, writeBackTruncated: null,
  toolErrors: null, aborted: false, abort: null, reason: null, summaryUnavailable: false, detailed: false,
};

export interface AbortCause {
  op: "write" | "read" | "other";
  errnos: number[];
  site: string | null;
}

/** summary.abort(신뢰 경계 밖) → 좁힌 값. 모양이 틀리면 null(지어내지 않는다). op 는 세 값으로 접고, errno 는 양의 정수만
 *  (앞 8개), site 는 「파일:줄」 모양만 -- 경로·임의 문자열이 화면에 그대로 실리지 않게. */
function readAbort(raw: unknown): AbortCause | null {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) return null;
  const a = raw as Record<string, unknown>;
  const op = a.op === "write" || a.op === "read" ? a.op : "other";
  const errnos = Array.isArray(a.errnos)
    ? a.errnos.filter((n): n is number => typeof n === "number" && Number.isInteger(n) && n > 0).slice(0, 8)
    : [];
  const site = typeof a.site === "string" && /^[A-Za-z0-9_.-]{1,64}:\d{1,6}$/.test(a.site) ? a.site : null;
  return { op, errnos, site };
}

/** 공간·쿼터 부족 쓰기로 멈춘 중단인가 -- 러너의 판정(summary.reason)을 그대로 따른다. 중단 summary 의 reason 은 러너 규칙 1 에서
 *  바로 정해지므로 aborted + destination_full 이면 dsync 실행이고 레코드 원인이 full 이다(stderr 가 잘렸으면 러너가 tool_aborted 로
 *  둔다). abort 상세(errnos·마지막 site)로 다시 판정하지 않는다 -- 꼬리 파일·이상한 errno 조건을 프런트가 볼 수 없어 사유와 안내가
 *  어긋났다(2026-12-09 리뷰). 결과 카드(StageResults.abortedNote)와 요청 결과 배너(requestOutcome)가 같이 쓴다. */
export function abortedForSpace(s: Pick<ReadSummary, "aborted" | "reason">): boolean {
  return s.aborted && s.reason === "destination_full";
}

/** result_summary·preview_summary(unknown) → 좁힌 읽기. 객체가 아니면 EMPTY(전부 모름). */
export function readSummary(raw: unknown): ReadSummary {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) return EMPTY;
  const s = raw as ToolSummary & Record<string, unknown>;
  const rc = typeof s.returncode === "number" && Number.isInteger(s.returncode) ? s.returncode : null;
  const tc = s.type_changes && typeof s.type_changes === "object" ? s.type_changes : null;
  const failures = s.failures && typeof s.failures === "object" ? s.failures : null;
  let byOp: Record<string, number> | null = null;
  if (failures && failures.by_op && typeof failures.by_op === "object" && !Array.isArray(failures.by_op)) {
    byOp = {};
    for (const [k, v] of Object.entries(failures.by_op)) {
      const n = count(v);
      if (n !== null) byOp[k] = n;
    }
    if (Object.keys(byOp).length === 0) byOp = null;
  }
  const samples: ToolFailureSample[] = Array.isArray(s.failure_samples)
    ? s.failure_samples.flatMap((x): ToolFailureSample[] => {
        if (x === null || typeof x !== "object") return [];
        const op = typeof x.op === "string" ? x.op : null;
        const path = typeof x.path === "string" ? x.path : null;
        if (op === null || path === null) return [];
        const errno = typeof x.errno === "number" && Number.isInteger(x.errno) ? x.errno : null;
        return [{ op, path, errno }];
      }).slice(0, 10)
    : [];
  return {
    present: true,
    tool: typeof s.tool === "string" && s.tool !== "" ? s.tool : null,
    dryrun: typeof s.dryrun === "boolean" ? s.dryrun : null,
    quiet: s.quiet === true,
    returncode: rc,
    files: count(s.files),
    bytes: count(s.bytes),
    planned: counts(s.planned),
    done: counts(s.done),
    copiedBytes: count(s.copied_bytes),
    plannedBytes: count(s.planned_bytes),
    sourceItems: count(s.source_items),
    copiedItems: count(s.copied_items),
    copyFailed: count(s.copy_failed),
    createFailed: count(s.create_failed),
    removed: count(s.removed),
    removeFailed: count(s.remove_failed),
    targetItems: count(s.target_items),
    targetKind: typeof s.target_kind === "string" && TARGET_KINDS.has(s.target_kind) ? s.target_kind as TargetKind : null,
    typeToDir: tc ? count(tc.to_dir) : null,
    typeFromDir: tc ? count(tc.from_dir) : null,
    typeChangeNeedsDelete: s.type_change_needs_delete === true,
    typeChangeRefused: count(s.type_change_refused),
    skippedSpecial: count(s.skipped_special),
    failuresTotal: failures ? count(failures.total) : null,
    failuresByOp: byOp,
    failureSamples: samples,
    notAttempted: count(s.not_attempted),
    stoppedEarly: s.stopped_early === true,
    stopCause: typeof s.stop_cause === "string" ? s.stop_cause : null,
    scanErrors: count(s.scan_errors),
    sourceScanErrors: count(s.source_scan_errors),
    scanIncomplete: s.scan_incomplete === true,
    deleteDisabled: s.delete_disabled === true,
    metadataFailed: count(s.metadata_failed),
    metadataIgnored: count(s.metadata_ignored),
    metadataErrors: count(s.metadata_errors),
    writeBackFailed: count(s.write_back_failed),
    writeBackTruncated: count(s.write_back_truncated),
    toolErrors: count(s.tool_errors),
    aborted: s.aborted === true,
    abort: s.aborted === true ? readAbort(s.abort) : null,
    reason: typeof s.reason === "string" && s.reason !== "" ? s.reason : null,
    summaryUnavailable: s.summary_unavailable === true,
    detailed: typeof s.detail_version === "number" && s.detail_version >= 2,
  };
}

/** 종류별 수의 합(null 은 빼고 더한다 — 하나도 모르면 null). */
export function sumKinds(c: Partial<Record<ActionKind, number>> | null): number | null {
  if (c === null) return null;
  let total = 0;
  let any = false;
  for (const k of KINDS) {
    const n = c[k];
    if (typeof n === "number") { total += n; any = true; }
  }
  return any ? total : null;
}

/** 0 이 아닌 종류만 「복사 3 · 삭제 2」 한 줄로(순서 고정). 전부 0 이면 "변경 없음", 모르면 null. */
export function kindsText(c: Partial<Record<ActionKind, number>> | null): string | null {
  if (c === null) return null;
  const parts = KINDS.filter((k) => typeof c[k] === "number" && (c[k] as number) > 0)
    .map((k) => `${ACTION_LABELS[k]} ${(c[k] as number).toLocaleString("ko-KR")}`);
  return parts.length > 0 ? parts.join(" · ") : "변경 없음";
}

/** 실패 연산 이름(nsync 실패 목록의 op, dsync·drm 오류 줄의 동사) → 한국어. 모르는 이름은 원문 그대로. */
const OP_LABELS: Record<string, string> = {
  copy: "복사",
  mkdir: "디렉토리 생성",
  symlink: "링크",
  // nsync 실패 목록의 op(nsync.c nsync_fail_op_names): scan·type-change·replace-dir·remove·mkdir·symlink·copy·metadata
  metadata: "속성",
  remove: "삭제",
  "replace-dir": "디렉토리 교체",
  "type-change": "타입 교체",
  scan: "스캔(읽기)",
  // dsync·drm 오류 줄의 동사(러너 parsers 가 짧게 정리한 이름)
  unlink: "삭제",
  rmdir: "디렉토리 삭제",
  open: "열기",
  opendir: "디렉토리 열기",
  read: "읽기",
  write: "쓰기",
  stat: "상태 조회",
  chown: "소유자 변경",
  chmod: "권한 변경",
  utime: "시각 변경",
  readlink: "링크 읽기",
  // 2026-12-09: 「Source file … shorter than expected」(1791 -- 읽기가 목록의 크기보다 일찍 끝남)·「… exceeded short read limit, maybe
  // shorter …」(1774, --direct) -- errno 없음. 도구도 「maybe」라 하고 속성 캐시(오래된 NFS 크기)로도 나므로 단정하지 않는다.
  "short-read": "소스 읽기가 예상보다 짧음",
  xattr: "확장 속성",
  truncate: "크기 맞춤",
  // 2026-12-09 지연 쓰기 오류(포크 c9fa2d9 -- 목적지 fd 의 fsync·close 실패를 그 파일의 복사 실패로 센다): NFS 계열이 공간 부족·쿼터
  // 초과를 쓰기가 아니라 마무리(fsync)·닫기(close) 때 알린다. 러너 parsers._MFU_FAILED_TO_OPS 의 이름(「Failed to fsync|close output file」).
  fsync: "쓰기 마무리(fsync)",
  close: "파일 닫기",
  mknod: "파일 생성",
  seek: "위치 이동",
  other: "기타",
};
export function opLabel(op: string): string {
  // op 는 도구 출력에서 온 문자열(신뢰 경계 밖) -- 「toString」·「constructor」 같은 이름이 프로토타입 함수를 읽지 않게 자기 키만.
  return Object.prototype.hasOwnProperty.call(OP_LABELS, op) ? OP_LABELS[op] : op;
}

/** errno → 사용자가 읽을 이유. 모르는 번호는 「오류 N」. null 은 「이유 모름」. */
const ERRNO_TEXT: Record<number, string> = {
  1: "허용되지 않음(소유자만 가능한 변경)",
  2: "경로 없음",
  5: "입출력 오류",
  13: "권한 없음",
  17: "이미 있음",
  20: "상위가 디렉토리가 아님",
  21: "디렉토리임",
  28: "공간 부족",
  30: "읽기 전용 파일시스템",
  36: "이름이 너무 김",
  39: "디렉토리가 비어 있지 않음",
  40: "심볼릭 링크를 거침",
  95: "지원하지 않는 종류",
  122: "쿼터 초과",
};
/** 지연 쓰기 실패 표본(fsync·close -- 포크 c9fa2d9 가 「Failed to fsync|close output file」을 찍는다). 포크는 실패한 목적지 파일을
 *  0 바이트로 비워(그래야 다음 sync 가 크기가 달라 다시 복사한다) 성공하면 WARN 「Truncated …」, 실패하면 「Failed to truncate
 *  destination file」 ERROR 를 파일당 한 번 찍는다. */
const WRITE_BACK_OPS: ReadonlySet<string> = new Set(["fsync", "close"]);

/** 지연 쓰기 실패 표본 하나의 비우기 상태 -- emptied(비웠다) · truncate_failed(비우기 실패가 보인다) · unknown(단정하지 않는다).
 *  2026-12-09 리뷰(dms-k8s e43cf72b·4874f230 이식): 같은 경로의 truncate 표본이 **안 보이면** 비웠다고 말하면 안 된다 -- 표본은 앞
 *  10개뿐이고 비우기 실패 줄은 실패 줄보다 늦게(포크의 배리어 뒤) 와 창 밖으로 밀리기 쉬워, 다 쓰이지 않은 채 원래 크기로 남은 파일을
 *  「비웠다·다시 복사한다」로 보이게 된다. 그래서 판정 순서는 셋이다:
 *  ① 이 표본 **뒤**에 같은 경로의 truncate 표본이 보이면 카운터와 상관없이 비우기 실패(포크는 비우기를 실패 줄 뒤에 한다 -- 앞의 같은
 *     모양은 마지막 청크의 크기 맞춤 ftruncate 실패라 비우기와 무관하다). 단 「앞」은 같은 rank 일 때만 보장된다: 크기 맞춤 실패와 비우기
 *     실패는 러너에서 같은 op truncate 이고, 마지막 청크를 맡은 다른 rank 의 크기 맞춤 실패 줄은 rank 사이 출력 순서가 정해져 있지 않아
 *     이 지연 쓰기 실패 줄보다 늦게 찍힐 수 있다 -- 그러면 실제로 비운 파일도 truncate_failed 로 보인다(다시 복사를 약속하지 않는 안전한
 *     쪽, dms-k8s 4874f230 과 같은 판정이다). 둘을 가르는 일은 러너 몫이라 공용 후속(BACKLOG 「비웠다」 판정의 보수성)이다.
 *  ② 아니면 비웠다는 말은 러너의 줄 카운터로만 한다(writeBackAllEmptied).
 *  ③ 나머지(중단으로 비우기 전에 끝나는 등 수가 모자람·카운터 없는 옛 러너)는 unknown -- 안전한 쪽. 배리어 전 MPI 중단이면 「Truncated」
 *     줄도 비우기 실패 줄도 stdout.log 에 없어 unknown 문구의 「stdout.log 에 있습니다」가 맞지 않는다 -- 그 실행은 중단 안내(abortedNote)가
 *     함께 뜨고, 문구는 dms-k8s 와 같게 둔다(두 라인이 함께 정할 공용 후속).
 *  카운터 위조(이름에 심은 WARN 줄)는 그 이름을 지은 사람 자신의 잡 안내 문구만 바꾼다(러너 parsers._DSYNC_WRITE_BACK_FAILED 주석). */
export type WriteBackState = "emptied" | "truncate_failed" | "unknown";
export function writeBackState(
  s: Pick<ReadSummary, "failureSamples" | "writeBackFailed" | "writeBackTruncated">, index: number,
): WriteBackState {
  const x = s.failureSamples[index];
  if (x === undefined || !WRITE_BACK_OPS.has(x.op)) return "unknown";
  if (s.failureSamples.slice(index + 1).some((t) => t.op === "truncate" && t.path === x.path)) return "truncate_failed";
  return writeBackAllEmptied(s) ? "emptied" : "unknown";
}

/** 러너 표본 경로 상한(dms_job_runner/parsers._FAILURE_PATH_MAX 256) -- 이 길이의 경로는 잘렸을 수 있어 서로 다른 파일이 같은 글자로
 *  보일 수 있다. */
const SAMPLE_PATH_MAX = 256;

/** 지연 쓰기 실패가 난 파일을 **모두** 비웠다고 말할 수 있는가(실패 줄이 없거나 모르면 거짓). 포크는 파일당 한 번 비우고(소유 rank)
 *  실패 줄은 그 파일 청크를 쓴 rank 마다 낸다 -- 큰 파일 하나가 rank 둘에 걸치면 실패 줄 2·비운 줄 1 이다(k8s d58 실증). 그래서 둘 중
 *  하나면 참이다: ① 비운 줄 ≥ 실패 줄(파일당 실패 줄 하나), ② 표본이 실패 줄을 **전부** 담고(지연 쓰기 표본 수 == write_back_failed)
 *  그 서로 다른 경로 수 ≤ 비운 줄(잘렸을 수 있는 256자 경로가 있으면 ② 를 쓰지 않는다). readSummary 가 표본을 앞 10개로 자르므로
 *  ② 는 실패 줄이 10 이하일 때만 쓰인다. 수가 모자라면 거짓(안전한 쪽). */
export function writeBackAllEmptied(
  s: Pick<ReadSummary, "failureSamples" | "writeBackFailed" | "writeBackTruncated">,
): boolean {
  const failed = s.writeBackFailed;
  const truncated = s.writeBackTruncated;
  if (failed === null || truncated === null || failed <= 0 || truncated < 0) return false;
  if (truncated >= failed) return true;
  const wb = s.failureSamples.filter((t) => WRITE_BACK_OPS.has(t.op));
  if (wb.length !== failed || wb.some((t) => t.path.length >= SAMPLE_PATH_MAX)) return false;
  return truncated >= new Set(wb.map((t) => t.path)).size;
}

/** 실패 예시 한 줄의 이유 -- errno 가 있으면 errnoText, 없으면 연산이 말하는 이유(2026-12-09: short-read·대체 표본 copy 는 errno 를
 *  찍지 않는 줄이라 「이유 모름」이 거짓에 가깝다). outputExpired 면 지워진 stdout.log 를 가리키지 않는다 -- dms-ssc 는 결과 파일
 *  만료가 없어 호출부가 늘 false 로 넘긴다. 인자는 dms-k8s 와 같은 자리에 남긴다(네 번째 writeBack 의 위치가 두 라인에서 같은 뜻이게).
 *  지연 쓰기 실패(fsync·close)는 데이터가 스토리지에 다 쓰이지 않았다는 말과 비우기 상태(writeBack -- writeBackState)를 앞에 붙이고
 *  errno 이유를 끝에 둔다(호출측이 그 뒤에 「(errno N)」을 붙인다 -- 번호가 이유 바로 뒤에 오게). */
export function sampleReasonText(
  op: string, errno: number | null, outputExpired = false, writeBack: WriteBackState = "unknown",
): string {
  if (WRITE_BACK_OPS.has(op)) {
    const lost = "데이터가 스토리지에 다 쓰이지 않았습니다";
    const what = writeBack === "emptied"
      ? `${lost} — 이 파일을 0 바이트로 비웠으니 다시 실행하면 다시 복사합니다`
      : writeBack === "truncate_failed"
        ? "데이터가 스토리지에 다 쓰이지 않았고 파일 비우기도 실패했습니다(다시 실행해도 다시 복사하지 않을 수 있습니다)"
        : `${lost} — 이 파일을 0 바이트로 비웠는지(그래야 다시 실행할 때 다시 복사합니다)${
          outputExpired ? " 확인하지 못했습니다" : "는 stdout.log 에 있습니다"}`;
    return `${what} · ${errnoText(errno)}`;
  }
  if (errno !== null) return errnoText(errno);
  if (op === "short-read") return "읽은 크기가 목록의 크기보다 짧았습니다(복사 중 소스가 바뀌었을 수 있습니다)";
  if (op === "copy") return outputExpired ? "원인 줄을 예시로 잡지 못했습니다" : "원인 줄은 stdout.log 에 있습니다";
  return errnoText(null);
}

export function errnoText(errno: number | null): string {
  if (errno === null) return "이유 모름";
  return ERRNO_TEXT[errno] ?? `오류 ${errno}`;
}
/** errno → 리눅스 기호 이름(ENOSPC 등, 2026-12-09 배치 사유 요약의 errno 분포 라벨 -- 운영자가 로그·문서에서 찾는 이름, dms-k8s 이식).
 *  ERRNO_TEXT 와 같은 번호만 안다 -- 모르는 번호는 null(호출측이 번호를 그대로 보인다, 이름을 지어내지 않는다). */
const ERRNO_NAME: Record<number, string> = {
  1: "EPERM", 2: "ENOENT", 5: "EIO", 13: "EACCES", 17: "EEXIST", 20: "ENOTDIR", 21: "EISDIR", 28: "ENOSPC", 30: "EROFS",
  36: "ENAMETOOLONG", 39: "ENOTEMPTY", 40: "ELOOP", 95: "EOPNOTSUPP", 122: "EDQUOT",
};
export function errnoName(errno: number): string | null {
  return Object.prototype.hasOwnProperty.call(ERRNO_NAME, errno) ? ERRNO_NAME[errno] : null;
}

/** 도구가 시작되기 전에 멈춘 사유 — 데이터는 바뀌지 않았다(포탈 괴리 [10]·[12]·[16]). 실행 단계 실패라도 이 코드면
 *  「일부 파일이 이미 복사·삭제됐을 수 있다」 고 말하지 않는다. 제출 실패 접두(…_submit_failed:…)·관문(…_at_step)은
 *  호출측이 접두로 따로 본다. */
export const PRE_TOOL_REASONS: ReadonlySet<string> = new Set([
  "workers_unreachable",
  "identity_groups_not_applied",
  "target_path_redirected",
  // d194: 러너가 mpirun 전에 rm 대상 종류를 미리보기와 대조해 거부(링크였던 경로가 디렉토리로 바뀜 등) -- drm 은 돌지 않았다.
  "target_changed_since_preview",
  "source_path_redirected",
  "destination_path_redirected",
  "unknown_tool",
  "storage_missing_at_step",
  "identity_missing_at_step",
  "identity_changed_at_step",
  "chown_name_not_supported",
  "node_excluded_at_step",
  "node_cpu_insufficient_at_step",
  "privilege_not_requested",
  "artifact_base_not_traversable",
  "artifact_base_group_writable",
  "ldap_unavailable",
  "ldap_not_configured",
]);

export function isPreToolReason(code: string | null | undefined): boolean {
  if (!code) return false;
  if (PRE_TOOL_REASONS.has(code)) return true;
  const prefix = code.split(":")[0];
  return prefix.endsWith("_submit_failed");
}

const KNOWN_TOOLS: ReadonlySet<string> = new Set(["dscan", "dsync", "nsync", "drm"]);

/** 이 summary 를 낸 도구 -- **잡 행의 tool 이 먼저**(data_jobs.tool / 배치 조인 job_tool), 그게 네 도구가 아니면 v2 의
 *  tool 키, 둘 다 아니면 null. 화면이 도구별 뜻(nsync = 변경 예정·반영, dsync = 소스 전체·복사, drm = 지울 대상·지운 수)을
 *  가르는 유일한 근거다.
 *  왜 행이 먼저인가(d192 리뷰 control-10): 행은 플래너의 결정이고 러너는 그 행으로 만든 매니페스트대로 돈다 -- summary.json
 *  은 도구 쪽 데이터라 둘이 어긋나면(변조) 행이 권위다. 서버(batch_orchestrator._preview_tool, 배치 확인 감사 행의
 *  files_by_tool)도 같은 순서라, 이 순서가 다르면 같은 컨펌의 창 합계와 감사 행이 서로 다른 도구에 항목을 붙인다.
 *  허용 목록 밖의 문자열(변조 행·빈 문자열)은 어느 쪽이든 「모름」 -- 그대로 넘기지 않는다. */
export function summaryTool(s: ReadSummary, jobTool: unknown): string | null {
  if (typeof jobTool === "string" && KNOWN_TOOLS.has(jobTool)) return jobTool;
  return s.tool !== null && KNOWN_TOOLS.has(s.tool) ? s.tool : null;
}

// dsync·drm 실패 예시(오류 줄의 동사 -- 러너 parsers._mfu_op)를 덮는 수. 복사 실패 한 건은 원인 줄(열기·읽기·쓰기 …)을
// 예시로 남기고 「Failed to copy」(errno 없음)로 셈에 든다. 여기 없는 연산(속성 chmod·chown·utime·xattr, walk 의 opendir,
// 모르는 줄 other 등)은 어느 수에도 들지 않는다. short-read(2026-12-09)도 그 파일의 「Failed to copy」로 끝나는 원인 줄이다.
// 지연 쓰기 실패(fsync·close -- 포크 c9fa2d9)도 포크가 그 파일의 「Failed to copy」로 찍는다(빠지면 덮지 못한 표본이라 총계가 사라진다).
const COPY_SAMPLE_OPS: ReadonlySet<string> = new Set([
  "copy", "open", "read", "write", "seek", "truncate", "stat", "short-read", "fsync", "close",
]);
const CREATE_SAMPLE_OPS: ReadonlySet<string> = new Set(["mkdir", "symlink", "mknod"]);
const REMOVE_SAMPLE_OPS: ReadonlySet<string> = new Set(["unlink", "rmdir", "remove"]);

/** 연산별 실패 수(결과의 「실패 항목」 칩과 총계). nsync 는 도구가 센 by_op 그대로(한국어 라벨), dsync·drm 은 summary 의 실패
 *  키로(복사·생성·삭제) -- 같은 사실을 두 번 세지 않는다(dsync 의 타입 교체 거부는 「삭제 실패」의 일부라 칩이 아니라 주의
 *  줄로 말한다). 결과 화면과 배너가 이 한 판정으로 「실패 항목」 유무를 가른다.
 *  총계는 아는 수가 실패를 **다 덮을 때만** 더한다(d192 리뷰 portal-jobs-13): dsync 는 속성 적용(chmod·utime …)·walk 오류를
 *  세는 키가 없어, 그런 예시만 있는 결과에 「실패 항목 0개」가 붙었다. 그래서 (1) 어느 수에도 들지 않는 연산의 예시가 있거나,
 *  (2) 예시가 아는 수보다 많거나, (3) 복사 실패와 생성 실패가 함께 있으면(mknod 를 못 한 파일은 「Failed to copy」로도 찍혀
 *  두 수에 다 든다 -- 겹친 수를 모른다) 총계는 null(제목은 수 없이 「실패 항목」). 하나도 모르면 null -- 0 을 지어내지 않는다. */
export function failureCounts(s: ReadSummary, tool: string | null): { total: number | null; byOp: [string, number][] } {
  if (s.failuresByOp !== null) {
    const byOp = Object.entries(s.failuresByOp).filter(([, n]) => n > 0).map(([op, n]) => [opLabel(op), n] as [string, number]);
    return { total: s.failuresTotal ?? byOp.reduce((a, [, n]) => a + n, 0), byOp };
  }
  const byOp: [string, number][] = [];
  const copyFailed = tool !== "drm" ? s.copyFailed : null;
  const createFailed = tool !== "drm" ? s.createFailed : null;
  const covered = new Set<string>();
  if (copyFailed !== null && copyFailed > 0) {
    byOp.push(["복사", copyFailed]);
    COPY_SAMPLE_OPS.forEach((op) => covered.add(op));
  }
  if (createFailed !== null && createFailed > 0) {
    byOp.push(["생성", createFailed]);
    CREATE_SAMPLE_OPS.forEach((op) => covered.add(op));
  }
  if (s.removeFailed !== null && s.removeFailed > 0) {
    byOp.push(["삭제", s.removeFailed]);
    REMOVE_SAMPLE_OPS.forEach((op) => covered.add(op));
  }
  if (s.failuresTotal !== null) return { total: s.failuresTotal, byOp };
  const known = [copyFailed, createFailed, s.removeFailed].filter((n): n is number => n !== null);
  const sum = known.length ? known.reduce((a, b) => a + b, 0) : null;
  const overlap = copyFailed !== null && copyFailed > 0 && createFailed !== null && createFailed > 0;
  const uncovered = s.failureSamples.some((x) => !covered.has(x.op));
  const total = sum === null || overlap || uncovered || s.failureSamples.length > sum ? null : sum;
  return { total, byOp };
}

/** 결과에 「실패 항목」이 있나(예시·총계·연산별 수 중 하나라도) -- 상세 없는 옛 요약은 늘 false. */
export function hasFailureItems(s: ReadSummary, tool: string | null): boolean {
  if (!s.detailed) return false;
  const { total, byOp } = failureCounts(s, tool);
  return s.failureSamples.length > 0 || (total !== null && total > 0) || byOp.length > 0;
}

/** 0 이 아닌 종류만 ["복사 3개", "삭제 2개"](순서 고정) -- 배너 문장(「실패 전까지 복사 3개·삭제 2개 반영」)용.
 *  모르면(null) 빈 배열이다(「반영 없음」과 다르다 -- 호출측이 c === null 을 먼저 가른다). */
export function kindsCountParts(c: Partial<Record<ActionKind, number>> | null): string[] {
  if (c === null) return [];
  return KINDS.filter((k) => typeof c[k] === "number" && (c[k] as number) > 0)
    .map((k) => `${ACTION_LABELS[k]} ${(c[k] as number).toLocaleString("ko-KR")}개`);
}

/** 읽지 못한 곳의 이름(스캔 오류 문장의 주어) -- 수를 지어내지 않는다(d192 리뷰 portal-jobs-18·runner-2).
 *  - nsync: 「Encountered N scan error(s)」는 소스·목적지 합이다 -- 소스 쪽 수(Source scan had N …, 삭제를 켰을 때만 찍힌다)가
 *    합과 같을 때만 「소스 N곳」, 아니면 「소스 또는 목적지 N곳」.
 *  - dsync: 수를 찍지 않는다(「Errors detected walking source path」 -- scan_incomplete) -- 「소스 일부」. 옛 v2 초안의 자리표시
 *    scan_errors=1 도 수로 읽지 않는다.
 *  아무 오류도 없으면 null. */
export function scanSubject(s: ReadSummary, tool: string | null): string | null {
  const n = s.scanErrors;
  if (tool === "nsync" && n !== null && n > 0) {
    const src = s.sourceScanErrors;
    return src !== null && src === n ? `소스 ${n.toLocaleString("ko-KR")}곳` : `소스 또는 목적지 ${n.toLocaleString("ko-KR")}곳`;
  }
  if (s.scanIncomplete || (n !== null && n > 0)) return "소스 일부";
  return null;
}

/** 목적격 조사(「소스 2곳을」·「소스 일부를」) -- scanSubject 의 두 꼴(…곳 / …일부)만 온다. */
export function withObj(subject: string): string {
  return `${subject}${subject.endsWith("곳") ? "을" : "를"}`;
}

/** 미리보기(dry-run)가 이미 아는, 컨펌 전에 사람이 알아야 할 것(포탈 괴리 [1]·[5]·[6]·[17]). 컨펌 창·미리보기 결과·배너가
 *  같은 문장을 쓴다(화면마다 따로 쓰면 한 곳만 고쳐진다).
 *  - rm: 대상 자신이 심볼릭 링크면(target_kind, d194) 링크만 지운다는 것 -- 데이터를 지우려던 사람이 「삭제 대상 1개」만 보고
 *    컨펌하면 링크만 사라지고 데이터는 남는다. 그 밖의 rm 미리보기(drm walk)는 경고할 상세가 없다.
 *  **성공한 미리보기 전용**이다: 문장이 「…합니다」(앞으로 일어날 일)라, 실패해 실행되지 않을 미리보기에는 붙이지 않는다
 *  (호출측이 가른다 -- StageResults.PreviewResult 의 failedAt, d192 리뷰 portal-jobs-21).
 *  - 삭제 예정(nsync remove): 삭제 옵션이 꺼져 있으면 그 수는 전부 형식이 바뀐 항목의 교체다(nsync 는 타입이 다르면 늘
 *    REMOVE 를 낸다 -- 파일↔링크처럼 「Type changes」 줄에 안 잡히는 것도). 꺼진 채 「목적지에서 N개를 삭제합니다」만 말하면
 *    왜 지우는지 모른다(리뷰 portal-jobs-23) -- 그 이유를 문장에 넣는다. 켜져 있으면 목적지 전용 항목 + 교체.
 *  - 비어 있지 않은 디렉토리 → 파일·링크(삭제 꺼짐): 실행이 그 항목에서 실패한다(d189-C8). 미리보기 WARN 은 「비어 있지 않은
 *    것은」 이라는 조건문이라 확정이 아니다 -- 문장도 조건으로 말한다.
 *  - FIFO·소켓·장치는 복사하지 않는다(rc 0, 조용히 빠졌다). nsync 는 목적지의 같은 이름 항목을 삭제 옵션과 무관하게 남긴다.
 *  - 읽기 오류: 읽지 못한 부분은 반영되지 않고, 소스 쪽이면 삭제 옵션은 그 실행 동안 꺼진다(delete_disabled). 주어는
 *    scanSubject(수를 지어내지 않는다). dsync 는 읽지 못한 경로를 「실패 항목」 예시로 남기지 않는다(walk 오류 줄은
 *    작은따옴표 형식) -- 출력의 그 줄을 가리킨다.
 *  - dsync 미리보기는 지울 수를 세지 않는다 -- 삭제를 켰다면 그 사실만 말한다(수를 지어내지 않는다). */
export function previewWarnings(s: ReadSummary, opts: { op: string; tool: string | null; deleteOn: boolean }): string[] {
  if (opts.op === "rm") return s.targetKind === "link" ? [RM_LINK_WARNING] : [];
  if (opts.op !== "sync") return [];
  const out: string[] = [];
  const nsync = opts.tool === "nsync";
  const remove = s.planned?.remove;
  const fromDir = s.typeFromDir;
  const typeChanges = (fromDir !== null && fromDir > 0) || (s.typeToDir !== null && s.typeToDir > 0);
  if (typeof remove === "number" && remove > 0) {
    const n = remove.toLocaleString("ko-KR");
    // 삭제 꺼짐 + 비어 있지 않은 디렉토리 경고(아래)가 함께 뜨면 「교체합니다」 단정이 그 경고와 부딪힌다(d192 실화면 N2) --
    // 그때는 「교체를 시도합니다」로 말하고 예외를 다음 줄에 맡긴다.
    out.push(opts.deleteOn
      ? `목적지에서 ${n}개를 삭제합니다${typeChanges ? "(형식이 바뀐 항목의 교체 포함)" : ""} — 되돌릴 수 없습니다`
      : s.typeChangeNeedsDelete
        ? `형식이 바뀐 목적지 항목 ${n}개를 지우고 소스 형식으로 교체를 시도합니다(삭제 옵션과 무관) — 지워진 항목은 되돌릴 수 없습니다`
        : `형식이 바뀐 목적지 항목 ${n}개를 지우고 소스 형식으로 교체합니다(삭제 옵션과 무관) — 되돌릴 수 없습니다`);
  }
  if (s.typeChangeNeedsDelete) {
    const n = fromDir !== null && fromDir > 0 ? `디렉토리 ${fromDir.toLocaleString("ko-KR")}개가` : "일부 디렉토리가";
    out.push(`${n} 파일·링크로 바뀝니다 — 삭제를 켜지 않으면 비어 있지 않은 디렉토리는 바뀌지 않고 실패로 남습니다`);
  } else if (fromDir !== null && fromDir > 0) {
    out.push(`디렉토리 ${fromDir.toLocaleString("ko-KR")}개가 파일·링크로 바뀌어 교체됩니다 — 그 안의 목적지 항목도 함께 지워집니다`);
  }
  if (s.skippedSpecial !== null && s.skippedSpecial > 0) {
    out.push(`FIFO·소켓·장치 파일 ${s.skippedSpecial.toLocaleString("ko-KR")}개는 복사하지 않습니다`
      + (nsync ? " — 목적지의 같은 이름 항목은 삭제를 켜도 그대로 둡니다" : ""));
  }
  const unread = scanSubject(s, opts.tool);
  if (unread !== null) {
    out.push(`${withObj(unread)} 읽지 못했습니다(권한 등) — 읽지 못한 부분은 반영되지 않습니다`
      + (s.deleteDisabled ? ". 이 때문에 이번 실행에서는 삭제를 하지 않습니다" : "")
      + (opts.tool === "dsync" ? ". 읽지 못한 경로는 미리보기 출력(stdout.log)의 'Failed to open directory'·'Failed to stat' 줄에 있습니다" : ""));
  }
  if (opts.tool === "dsync" && opts.deleteOn) {
    out.push("dsync 미리보기는 지울 항목 수를 세지 않습니다 — 삭제가 켜져 있어 목적지에만 있는 항목은 실행 때 지워집니다");
  }
  return out;
}
