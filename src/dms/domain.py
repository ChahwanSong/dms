"""도메인 모델: 상태머신(스펙 §4), 검증 규칙, 옵션 allowlist. 이 모듈은 DB를 모른다."""
import hashlib
import json
import posixpath
import re

from enum import StrEnum


# 새 상태를 더하면 포탈 설명(frontend/src/lib/stateHelp.json)에도 -- test_state_help_contract 가 키를 대조한다.
class RequestState(StrEnum):
    PENDING = "Pending"
    PLANNED = "Planned"
    RUNNING = "Running"
    SUCCEEDED = "Succeeded"
    FAILED = "Failed"
    REJECTED = "Rejected"
    CONFLICT = "Conflict"
    CANCELLED = "Cancelled"


TERMINAL_REQUEST_STATES = frozenset({
    RequestState.SUCCEEDED, RequestState.FAILED, RequestState.REJECTED,
    RequestState.CONFLICT, RequestState.CANCELLED,
})


class DataJobState(StrEnum):
    PENDING = "Pending"
    PREFLIGHT = "Preflight"
    PREVIEW_RUNNING = "PreviewRunning"
    CONFIRM_PENDING = "ConfirmPending"
    EXECUTING = "Executing"
    RUNNING = "Running"           # scan 실행 단계
    SUCCEEDED = "Succeeded"
    FAILED = "Failed"
    TIMED_OUT = "TimedOut"
    CANCELLED = "Cancelled"
    REJECTED = "Rejected"
    PREVIEW_EXPIRED = "PreviewExpired"


TERMINAL_DATA_JOB_STATES = frozenset({
    DataJobState.SUCCEEDED, DataJobState.FAILED, DataJobState.TIMED_OUT,
    DataJobState.CANCELLED, DataJobState.REJECTED, DataJobState.PREVIEW_EXPIRED,
})


class Operation(StrEnum):
    SCAN = "scan"
    SYNC = "sync"
    RM = "rm"


# 배치로 받는 연산(2026-10-21 rm 추가 -- 사용자 요청 「배치작업에 rm도 할수있도록」).
BATCH_OPERATIONS = (Operation.SCAN.value, Operation.SYNC.value, Operation.RM.value)


def confirm_gated(operation) -> bool:
    """미리보기 → (사람의) 「배치 확인」을 거쳐야 실행되는 연산인가. scan 만 게이트가 없다 -- sync·rm, 그리고 DB 변조로
    들어온 미지 연산은 게이트 쪽으로 읽는다(fail-closed). 배치 생성 상태·Queued 재생성 뒤 복귀·:rescan·orchestrator 의
    Running 분기가 이 술어 하나를 쓴다 -- 두 벌이면 한쪽만 rm 을 모르는 순간 확인된 자식이 영영 멈추거나(Running 분기가
    rm 을 scan 으로 읽던 2026-10-21 이전 모양) 사람이 본 적 없는 미리보기가 실행된다.

    뜻(「이 연산은 확인 게이트를 거친다」)은 미리보기 생략(2026-12-08 dms-k8s, 2026-12-09 ssc 이식) 뒤에도 그대로다 -- 바뀐 것은
    게이트를 **통과하는 근거**가 둘이 된 것뿐이다: (a) 배치 확인 도장이 지금 미리보기 지문과 같다(confirmed_fingerprint), 또는
    (b) 생략 배치의 원자 승인(data_jobs.skip_preview_grant -- Preflight → Executing 순간 배치 행(Running·켠 사람 = 자동 확인자·계정
    자격·연산 집합)·요청 행(비종단·같은 배치)·Materialized 연결과 한 문장으로 묶인 기록, skip_preview 모듈)."""
    return operation != Operation.SCAN.value


# 자동 확인(배치 확인을 orchestrator 가 대신 누름)을 켤 수 있는 연산 -- **명시 집합**이다(confirm_gated 와 방향이 반대).
# sync(2026-10-11)와 rm(2026-10-21 사용자 요청 「Rm 배치작업에서 sync와 마찬가지로 … 자동 확인 하는 옵션」). scan 은 확인
# 단계가 없어 켜 둔 값이 아무 일도 안 하는 거짓 설정이라 받지 않고, DB 변조로 들어온 미지 연산은 자동 확인하지 않는다
# (fail-closed -- 게이트 쪽으로 읽는 confirm_gated 와 같은 결론: 모르는 연산은 사람이 누른다).
AUTO_CONFIRMABLE_OPERATIONS = frozenset({Operation.SYNC.value, Operation.RM.value})


def auto_confirmable(operation) -> bool:
    """자동 확인을 켜고(생성·실행 설정 변경 422) 실제로 대신 확인하는(orchestrator PreviewReady 분기·auto_confirm_hold)
    연산인가. 세 곳이 이 술어 하나를 쓴다 -- 두 벌이면 켜는 라우트와 확인하는 루프가 어긋나 「켰는데 영영 사람 대기」나
    「막았는데 DB 행으로는 자동 확인」이 된다. 단건 sync·rm 은 이 경로 밖이다(배치 자식만 orchestrator 가 확인한다)."""
    return operation in AUTO_CONFIRMABLE_OPERATIONS


# 미리보기 생략(2026-12-08 dms-k8s 사용자 요청 「미리보기 후 자동 실행 … 미리보기도 skip 하는 기능」, 2026-12-09 ssc 이식)을 켤 수
# 있는 연산 -- **명시 집합**이고 자동 확인 집합의 부분집합이다(생략은 자동 실행의 상위 단계 -- tests/test_domain_batch.py 가 ⊆ 를
# 고정한다). 따로 두는 이유: 나중에 「rm 은 생략 불가」 같은 결정이 생겨도 자동 확인 집합을 건드리지 않게. scan 은 원래 미리보기가
# 없고, 미지 연산은 생략하지 않는다(fail-closed).
SKIP_PREVIEW_OPERATIONS = frozenset({Operation.SYNC.value, Operation.RM.value})


def skip_previewable(operation) -> bool:
    """미리보기 생략을 켜고(생성·실행 설정 변경 422 skip_preview_sync_rm_only) 실제로 건너뛰는(skip_preview.skip_preview_hold
    → orchestrator 의 넘김·Running 분기, stepper 승인 SQL 의 연산 목록) 연산인가. 이 술어 하나를 모두가 쓴다 -- 두 벌이면
    켜는 라우트와 건너뛰는 루프가 어긋난다. 단건 sync·rm 은 이 경로 밖이다(배치 자식만 -- 단건은 사람이 미리보기를 보고
    컨펌한다)."""
    return operation in SKIP_PREVIEW_OPERATIONS


class Tool(StrEnum):
    DSCAN = "dscan"
    DSYNC = "dsync"
    NSYNC = "nsync"
    DRM = "drm"


PRIORITIES = ("low", "mid", "high")
PRIORITY_CLASS = {"low": "dms-low", "mid": "dms-mid", "high": "dms-high"}

ROLE_USER = "user"
ROLE_ADMIN = "admin"


class DomainValidationError(Exception):
    def __init__(self, reason_code: str, detail: str = ""):
        self.reason_code = reason_code
        self.detail = detail
        super().__init__(f"{reason_code}: {detail}" if detail else reason_code)


_USERNAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9._-]{0,63}$")


def validate_relative_path(path: str) -> str:
    # 제어 문자(C0 0x00-0x1F·DEL 0x7F) 거부(2026-10-28): 셸 검사의 명령 치환은 끝 개행을 지운다 -- 「x\n」 링크 성분이
    # 실제 디렉터리 「x」로 보여 경로 봉쇄를 통과했다(execution_manifests._PATH_CONTAINED_FN 주석). 셸도 고쳤지만 요청 경로에
    # 제어 문자가 없으면 그 부류가 처음부터 안 들어온다. 그런 이름의 파일은 대상으로 지정할 수 없다(상위 경로로 요청).
    if (not path or path.startswith("/") or "\x00" in path
            or any(ord(c) < 0x20 or ord(c) == 0x7f for c in path)):
        raise DomainValidationError("unsafe_path", repr(path))
    if any(part == ".." for part in path.split("/")):
        raise DomainValidationError("unsafe_path", repr(path))
    normalized = posixpath.normpath(path)
    if normalized == ".":
        raise DomainValidationError("unsafe_path", repr(path))
    return normalized


def validate_sync_paths(source: str, destination: str, *, same_storage: bool = True) -> tuple[str, str]:
    """두 상대경로의 형식 검증 + (같은 스토리지일 때만) 「목적지가 소스와 같거나 그 아래」 거부.

    다른 스토리지끼리는 상대경로를 비교하지 않는다(2026-10-12 사용자 보고: /home/gpu1 의 cocoa.song → /mirr24/gpu1 의
    cocoa.song 이 「목적지가 소스 하위 경로일 수 없습니다」로 막혔다 -- 실제 경로는 겹치지 않는다). 다른 스토리지의 겹침은
    실제 경로(managed_root + 상대경로)로만, 그것도 두 스토리지가 한 노드의 같은 이름 공간일 때만 판정할 수 있어 planner 가
    도구를 정한 뒤 dsync 에서 sync_overlap_problem 으로 본다(루트가 포개진 두 스토리지 /c/m 의 t/x 와 /c/m/t 의 x 를 막는다;
    nsync 는 소스·목적지가 서로 다른 노드의 다른 파일시스템이라 비교하지 않는다)."""
    src = validate_relative_path(source)
    dst = validate_relative_path(destination)
    if same_storage and (dst == src or dst.startswith(src + "/")):
        raise DomainValidationError("sync_destination_inside_source", f"{src} -> {dst}")
    return src, dst


def managed_abs_path(root: str, rel: str) -> str:
    """스토리지 managed_root 아래 실제 경로 -- stepper._abs 와 같은 조합 규칙(join + lstrip, 그 docstring 참고)."""
    return posixpath.join(root, rel.lstrip("/"))


def sync_overlap_problem(source_root, source, destination_root, destination) -> "str | None":
    """sync 의 실제 경로 겹침 판정(스토리지가 같든 다르든) -- None 이면 괜찮다, 아니면 사유 코드. 순수 함수(DB 모름).

    막는 것은 지금까지와 같은 방향 하나: 목적지가 소스와 같거나 소스 아래(같은 스토리지의 상대경로 규칙을 실제 경로로
    넓힌 것). 두 경로가 한 파일시스템 트리에 있을 때만 뜻이 있다 -- planner 는 dsync(두 스토리지를 함께 마운트한 노드)에서만
    부른다. 소스가 목적지 아래인 방향은 같은 스토리지에서도 허용해 왔으므로 그대로 둔다. 문자열 판정이라 bind mount·
    심링크로 같은 곳을 가리키는 두 경로는 잡지 못한다(경계가 아니라 입력 실수 방지다 -- managed_root 밖으로 못 나가게 하는
    보안 경계는 stepper._abs 몫). DB 값이 문자열이 아니면(변조 행) unsafe_path."""
    if not all(isinstance(v, str) for v in (source_root, source, destination_root, destination)):
        return "unsafe_path"
    s = posixpath.normpath(managed_abs_path(source_root, source))
    d = posixpath.normpath(managed_abs_path(destination_root, destination))
    if d == s or d.startswith(s.rstrip("/") + "/"):
        return "sync_destination_inside_source"
    return None


def validate_rm_target(target: str, options: dict) -> str:
    if target in ("", "."):
        raise DomainValidationError("rm_root_forbidden", "managed_root itself")
    normalized = validate_relative_path(target)
    if options.get("recursive") is not True:
        raise DomainValidationError("rm_recursive_required", "options.recursive must be true")
    return normalized


def valid_owner_username(username) -> bool:
    """owner_username 모양 판정(bool). API(validate_owner_username)와 planner 의 계획 시점 선검사가 같은 규칙을
    쓴다 -- planner 는 API 를 거치지 않은 DB 직접 쓰기(신뢰 경계)도 보므로 비문자열이 올 수 있어 isinstance 먼저."""
    return isinstance(username, str) and _USERNAME_RE.fullmatch(username) is not None


def validate_owner_username(username: str) -> str:
    if not valid_owner_username(username):
        raise DomainValidationError("invalid_owner_username", repr(username))
    return username


_CHMOD_ITEM_RE = re.compile(r"[DF]?[0-7]{1,4}$")
# chown 은 **숫자 uid/gid 만**(2026-10-01 사용자 결정). 이름은 잡 컨테이너에서 LDAP 으로 풀리지 않는다 -- 잡
# 이미지에 LDAP NSS 가 없어 dsync/nsync 의 getpwnam/getgrnam 이 컨테이너 자체 파일만 본다:
#   - LDAP 사용자 이름은 못 찾아 도구가 종료(미리보기가 사유 없는 preview_failed),
#   - users·staff 같은 이름은 데비안 기본 gid(100·50)로 풀려 미리보기는 통과하고 실행에서 실패/무시,
#   - root 실행은 실행 신원 이름을 uid 0 으로 /etc/passwd 에 덧붙이므로(execution_manifests 의 passwd 줄)
#     그 이름을 chown 에 쓰면 목적지가 **조용히 root 소유**가 된다.
# 숫자 상한 10자리는 uid_t 32비트 커버, 빈 파트 규칙(":gid" 허용, "user:" 거부)은 그대로. 이름 모양
# (_CHOWN_NAMED_RE 에만 맞음)은 형식 오류(invalid_option)와 구분해 chown_name_not_supported 로 알린다 --
# 무엇을 고치면 되는지(숫자로) 사유가 말하게. 판정은 chown_problem 하나: 제출 검증(validate_options)·
# 배치 자식 생성(build_data_payload 경유)·stepper 제출 관문(_build_spec)이 모두 이걸 쓴다.
# frontend/src/features/jobs/optionRules.ts 의 CHOWN_RE 가 _CHOWN_RE 의 미러다(발산 금지).
_CHOWN_NUM = r"[0-9]{1,10}"
_CHOWN_RE = re.compile(rf"({_CHOWN_NUM})?(:{_CHOWN_NUM})?$")
_CHOWN_NAME_OR_NUM = r"(?:[A-Za-z_][A-Za-z0-9._-]{0,63}|[0-9]{1,10})"
_CHOWN_NAMED_RE = re.compile(rf"({_CHOWN_NAME_OR_NUM})?(:{_CHOWN_NAME_OR_NUM})?$")


def chown_problem(value) -> "str | None":
    """chown 옵션 값 -> None(숫자 uid:gid 정상) 또는 사유 코드. 이름이 섞이면 chown_name_not_supported,
    그 밖의 모양(빈 값·비문자열·잘못된 구분)은 invalid_option."""
    if not isinstance(value, str) or not value:
        return "invalid_option"
    if _CHOWN_RE.fullmatch(value):
        return None
    if _CHOWN_NAMED_RE.fullmatch(value):
        return "chown_name_not_supported"
    return "invalid_option"


def chown_gid_part(value) -> "int | None":
    """정상 chown 값(chown_problem 이 None)의 gid 파트(":NNN") -> int. uid 만·이름·형식 오류는 None -- 그 거부는
    chown_problem 경로의 몫이고, 여기는 계획 시점 그룹 멤버십 검사(identity.check_chown_group, D7)의 입력만 만든다."""
    if chown_problem(value) is not None:
        return None
    m = _CHOWN_RE.fullmatch(value)
    if m is None or m.group(2) is None:
        return None
    return int(m.group(2)[1:])

_BOOL = ("bool",)
_OPTION_SPECS: dict[Operation, dict[str, tuple]] = {
    # dscan(포크 1b93d54)이 실제 지원하는 플래그만 노출한다: --batch-files <N>,
    # --broken-limit <N>, --verbose, --quiet.
    # (이전의 summary_only/follow_symlinks/one_file_system/max_depth는 dscan에
    #  대응 플래그가 없어 수락돼도 무효였으므로 제거 — unknown_option으로 거부된다.
    #  top_k도 같은 길: 신버전 dscan이 top-K 수집 기능 자체를 삭제했다(스트리밍
    #  재작성, mpifileutils 커밋 a0ef9a7→1b93d54) — unknown_option으로 거부된다.)
    # 실측(dscan.c:1283-1293): 두 값 옵션 다 0 허용 — batch_files 0 = 배칭 비활성,
    # broken_limit 0 = 파손 경로 표본 미보관(broken_paths_total 총계는 항상 정확).
    # 도구 파싱(parse_uint64)은 uint64 전체를 받으므로 상한은 DMS 위생 상한이다:
    # batch_files 10억(진행 회계 단위 — 리포트를 키우지 않는다), broken_limit
    # 10,000(경로 문자열이 리포트에 그대로 실린다 — stats 읽기 상한 256 KiB 위생).
    Operation.SCAN: {
        "batch_files": ("int", 0, 1_000_000_000),
        "broken_limit": ("int", 0, 10_000),
        "verbose": _BOOL, "quiet": _BOOL,
    },
    Operation.SYNC: {
        "delete": _BOOL, "contents": _BOOL, "direct": _BOOL,
        "open_noatime": _BOOL, "quiet": _BOOL,
        # batch_files 상한 1,000만(사용자 조정 2026-08-16): 대규모 sync 에서 100만
        # 단위 배치가 좁았다. 도구 파싱(parse_uint64)은 uint64 전체를 받으므로 이
        # 상한은 도구 제약이 아니라 DMS 위생 상한이다.
        #
        # 하한 0(2026-09-17): 서버가 기본값(_OPTION_DEFAULTS, 생략 = 100만)을 박기
        # 시작하면서 "키 생략 = 배칭 안 함" 표현이 사라졌다 -- 배칭을 끄는 유일한
        # 표현은 이제 dsync 의미 그대로 **0 명시**(mfu_flist_copy.c:3361 기본값)다.
        # 예전엔 하한 1 + 키 생략으로 표현했다(표현이 둘이면 요약·화면이 갈린다는
        # 이유였고, 이제는 명시 0 하나뿐이라 같은 원칙이 유지된다).
        "batch_files": ("int", 0, 10_000_000),
        "bufsize": ("int", 4096, 1_073_741_824),
        "chmod": ("chmod",), "chown": ("chown",),
    },
    Operation.RM: {"recursive": _BOOL, "stat": _BOOL, "lite": _BOOL, "quiet": _BOOL},
}

# 서버 기본값(사용자 결정 2026-09-17): 키가 **생략**되면 여기 값이 옵션에 박혀 잡에
# 실린다 -- 포탈 프리필(optionRules.SYNC_INT_FIELDS/SCAN_INT_FIELDS)과 같은 값이라
# 폼을 거치든 API 를 직접 치든 같은 동작이다. 값의 「왜」:
#   sync  batch_files 1,000,000 -- 도구 기본(0 = 배칭 안 함)과 **다른** 정책 결정
#         (대규모 sync 메모리 안정성). 끄려면 0 을 명시한다(하한 0).
#         bufsize 4,194,304 -- 도구 기본(MFU_BUFFER_SIZE 4 MiB)과 같은 값의 명시.
#   scan  batch_files 1,000,000 · broken_limit 100 -- 둘 다 dscan 기본과 같은 값의
#         명시(dscan.c:1283-1293). 요청 상세·리포트에 어떤 값으로 돌았는지 남는다.
# 검증(_OPTION_SPECS) **뒤에** 채운다 -- 기본값 자체가 스펙 범위 안임을 아래
# 테스트(test_domain_option_defaults)가 고정한다. rm 은 기본값이 없다(recursive 는
# 동의 게이트라 기본으로 박으면 안 된다 -- validate_rm_target).
_OPTION_DEFAULTS: dict[Operation, dict] = {
    Operation.SCAN: {"batch_files": 1_000_000, "broken_limit": 100},
    Operation.SYNC: {"batch_files": 1_000_000, "bufsize": 4_194_304},
    Operation.RM: {},
}


def option_defaults(operation) -> dict:
    return dict(_OPTION_DEFAULTS[Operation(operation)])


# direct(O_DIRECT) 와 함께 쓸 수 있는 bufsize 범위(2026-10-27 d192). dsync 는 파일을 4 MiB 조각(MFU_CHUNK_SIZE -- DMS 는
# --chunksize 를 넘기지 않는다)으로 나눠 랭크에 주고, O_DIRECT 읽기는 파일 끝이 아닌 조각의 길이가 버퍼의 배수가 아니면
# MFU_ABORT 한다(mfu_flist_copy.c 의 "O_DIRECT requires chunk size to be integer multiple of block size", --contents 비교도
# 같은 검사). 버퍼가 4 MiB 의 약수 = 4096·2^k(≤ 4 MiB)여야 어떤 조각 경계에서도 나눠떨어진다 -- 8 MiB·1,000,000 같은 값은
# 미리보기(dry-run 은 복사를 안 한다)를 통과하고 실행 중 큰 파일에서 MPI 중단으로 끝났다. nsync 는 --direct 를 무시하지만
# 제출 시점엔 도구가 정해지지 않아 sync 전체에 건다. 하한 4096 은 O_DIRECT 정렬(블록) 하한이다.
_DIRECT_BUFSIZE_MIN = 4096
_DIRECT_BUFSIZE_MAX = 4_194_304


def direct_bufsize_ok(bufsize) -> bool:
    return (isinstance(bufsize, int) and not isinstance(bufsize, bool)
            and _DIRECT_BUFSIZE_MIN <= bufsize <= _DIRECT_BUFSIZE_MAX and bufsize & (bufsize - 1) == 0)


def validate_options(operation: Operation, options: dict) -> dict:
    spec = _OPTION_SPECS[Operation(operation)]
    out: dict = {}
    for key, value in (options or {}).items():
        rule = spec.get(key)
        if rule is None:
            raise DomainValidationError("unknown_option", key)
        kind = rule[0]
        if kind == "bool":
            if not isinstance(value, bool):
                raise DomainValidationError("invalid_option", f"{key} must be bool")
        elif kind == "int":
            lo, hi = rule[1], rule[2]
            if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
                raise DomainValidationError("invalid_option", f"{key} must be int {lo}..{hi}")
        elif kind == "chmod":
            if not isinstance(value, str) or not all(
                    _CHMOD_ITEM_RE.fullmatch(p) for p in value.split(",")):
                raise DomainValidationError("invalid_option", f"bad chmod {value!r}")
        elif kind == "chown":
            problem = chown_problem(value)
            if problem == "chown_name_not_supported":
                raise DomainValidationError("chown_name_not_supported",
                                            f"chown must be numeric uid:gid, got {value!r}")
            if problem is not None:
                raise DomainValidationError("invalid_option", f"bad chown {value!r}")
        out[key] = value
    if Operation(operation) is Operation.RM and out.get("stat") and out.get("lite"):
        raise DomainValidationError("invalid_option", "stat and lite are mutually exclusive")
    if Operation(operation) is Operation.SCAN and out.get("verbose") and out.get("quiet"):
        raise DomainValidationError("invalid_option", "verbose and quiet are mutually exclusive")
    if Operation(operation) is Operation.SYNC and out.get("direct") is True and "bufsize" in out \
            and not direct_bufsize_ok(out["bufsize"]):
        raise DomainValidationError("direct_bufsize_misaligned",
                                    f"with direct, bufsize must be 4096*2^k up to 4194304, got {out['bufsize']}")
    for key, value in _OPTION_DEFAULTS[Operation(operation)].items():
        out.setdefault(key, value)
    return out


def validate_batch_options(operation, options) -> dict:
    """배치 행 옵션 검증 = validate_options + rm 동의 게이트(recursive is True -- validate_rm_target 과 같은 규칙·사유).
    배치 옵션은 항목 전체가 공유하는데 rm 의 recursive 는 build_data_payload(항목별)에서만 본다 -- 옵션만 바꾸는 경로
    (종단 배치 실행 설정 변경, 확인·재실행 전 재검증)가 이 함수로 같은 422 를 미리 낸다. 아니면 recursive 를 뺀 옵션이
    저장되고, 재실행에서야 항목마다 Rejected(rm_recursive_required)로 늦게 드러난다(fail-closed 지만 늦은 알림)."""
    out = validate_options(operation, options)
    if Operation(operation) is Operation.RM and out.get("recursive") is not True:
        raise DomainValidationError("rm_recursive_required", "options.recursive must be true")
    return out


def option_fingerprint(options: dict) -> str:
    payload = json.dumps(options or {}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def build_resource_key(operation, *, storage=None, source_storage=None,
                       destination_storage=None, source=None, destination=None,
                       target=None, fingerprint: str) -> str:
    """충돌 판정 키. 파괴적 op(sync·rm)는 **옵션 지문을 넣지 않는다**(슬라이스 36):
    같은 대상 데이터를 쓰는 두 sync 는 옵션(chown·bufsize 등)이 달라도 같은 자원을
    놓고 경쟁한다 -- 지문이 키를 갈라놓으면 동시 실행돼 서로의 쓰기를 간섭한다.
    scan 은 비파괴(읽기 전용)라 옵션이 다른 동시 실행이 무해하고, 결과 리포트도
    옵션에 따라 다르므로 지문을 유지한다(동일 스캔의 중복만 막는다)."""
    op = Operation(operation)
    if op is Operation.SYNC:
        return f"data.sync:{source_storage}:{source}:{destination_storage}:{destination}"
    if op is Operation.RM:
        return f"data.rm:{storage}:{target}"
    return f"data.{op.value}:{storage}:{target}:{fingerprint}"


def build_data_payload(operation, *, storage=None, target=None, source_storage=None,
                       source=None, destination_storage=None, destination=None,
                       options: dict) -> tuple[dict, str]:
    op = Operation(operation)
    opts = validate_options(op, options)
    fp = option_fingerprint(opts)
    if op is Operation.SYNC:
        # 상대경로 포함 검사는 같은 스토리지일 때만 -- 다른 스토리지는 실제 경로로 sync_overlap_problem 이 본다.
        src, dst = validate_sync_paths(source or "", destination or "",
                                       same_storage=source_storage == destination_storage)
        if not source_storage or not destination_storage:
            raise DomainValidationError("missing_storage")
        payload = {"source_storage": source_storage, "source": src,
                   "destination_storage": destination_storage, "destination": dst,
                   "options": opts}
        key = build_resource_key(op, source_storage=source_storage, source=src,
                                 destination_storage=destination_storage,
                                 destination=dst, fingerprint=fp)
        return payload, key
    if op is Operation.RM:
        if not storage:
            raise DomainValidationError("missing_storage")
        tgt = validate_rm_target(target or "", opts)
        return ({"storage": storage, "target": tgt, "options": opts},
                build_resource_key(op, storage=storage, target=tgt, fingerprint=fp))
    # scan
    if not storage:
        raise DomainValidationError("missing_storage")
    tgt = validate_relative_path(target or "")
    return ({"storage": storage, "target": tgt, "options": opts},
            build_resource_key(op, storage=storage, target=tgt, fingerprint=fp))


_OP_POLICY = {"scan": "scan", "rm": "rm", "sync": "dsync"}


def resolve_priority(repos, operation: str, requested: str | None) -> str:
    # 클라이언트가 명시하면 그 값이 이긴다. 생략하면 정책의 기본값, 그것도 없으면 mid.
    # sync는 제출 시점에 도구(dsync/nsync)가 정해지지 않으므로 dsync 정책을 대표로 읽는다.
    if requested is not None:
        return requested
    policy = repos.control.get_policy(_OP_POLICY.get(operation, ""))
    return (policy or {}).get("default_priority") or "mid"


def _validate_max_concurrency(max_concurrency) -> None:
    # 상한 64: 임의 위생값(거대값이면 orchestrator 가 전 item 을 한 틱에 materialize).
    if not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool) \
            or not 1 <= max_concurrency <= 64:
        raise DomainValidationError("invalid_max_concurrency")


def _validate_batch_overrides(priority, node_count, procs_per_node) -> None:
    if priority is not None and priority not in PRIORITIES:
        raise DomainValidationError("invalid_priority", priority)
    # node_count 상한 1024 는 API 위생 상한일 뿐 — 실제 상한은 planner 가
    # min(지정값, 정책 배치 지정 상한) 으로 캡한다(배치 지정 상한 = max(정책 기본값,
    # override_max_nodes) — placement.batch_limit, 2026-12-15).
    if node_count is not None and (
            not isinstance(node_count, int) or isinstance(node_count, bool)
            or not 1 <= node_count <= 1024):
        raise DomainValidationError("invalid_node_count", repr(node_count))
    # procs_per_node 도 node_count 와 같은 규칙 — 상한 1024 는 위생값일 뿐이고
    # 실제 상한은 planner 가 min(지정값, 정책 배치 지정 상한) 으로 캡한다(고른 노드의
    # CPU 상한을 모르면 정책 기본값까지 — placement.resolve_fanout, 2026-12-15).
    if procs_per_node is not None and (
            not isinstance(procs_per_node, int) or isinstance(procs_per_node, bool)
            or not 1 <= procs_per_node <= 1024):
        raise DomainValidationError("invalid_procs_per_node", repr(procs_per_node))


def validate_batch_controls(max_concurrency, *, priority: str | None = None,
                            node_count: int | None = None,
                            procs_per_node: int | None = None) -> None:
    """배치 실행 제어만 검증 -- 종단 배치의 실행 설정 변경(routes_batches.patch_batch_execution)용. 항목은 바뀌지
    않으므로 validate_batch 의 항목 규칙(empty_batch·단일 스토리지)은 보지 않는다: 항목을 전부 지운 종단 배치도
    설정은 바꿀 수 있어야 한다. 규칙 자체는 validate_batch 와 같은 함수를 쓴다(두 벌이면 상한이 갈라진다)."""
    _validate_max_concurrency(max_concurrency)
    _validate_batch_overrides(priority, node_count, procs_per_node)


def validate_batch(operation, max_concurrency, items, *,
                   priority: str | None = None,
                   node_count: int | None = None,
                   procs_per_node: int | None = None) -> None:
    if operation not in BATCH_OPERATIONS:
        raise DomainValidationError("invalid_batch_operation", operation)
    _validate_max_concurrency(max_concurrency)
    if not items:
        raise DomainValidationError("empty_batch")
    # 단일 스토리지 강제: legacy 운영 관례 — 한 배치는 한 스토리지 대상이 정상이고,
    # 행별 혼합은 오입력(CSV 열 밀림 등) 신호다. 누락 storage(None)는 이후 item 별
    # build_data_payload 의 missing_storage 가 잡는다 — 여기서는 종류 수만 본다.
    if operation == Operation.SYNC.value:
        pairs = {((i or {}).get("source_storage"), (i or {}).get("destination_storage"))
                 for i in items}
        if len(pairs) > 1:
            raise DomainValidationError("batch_storage_mixed", f"{sorted(map(str, pairs))}")
    else:
        storages = {(i or {}).get("storage") for i in items}
        if len(storages) > 1:
            raise DomainValidationError("batch_storage_mixed", f"{sorted(map(str, storages))}")
        if operation == Operation.RM.value:
            _reject_overlapping_rm_targets(items)
    _validate_batch_overrides(priority, node_count, procs_per_node)


def _reject_overlapping_rm_targets(items) -> None:
    """한 rm 배치 안의 대상 겹침(같은 경로 두 번·조상과 자손) 거부(2026-10-21, 사유 batch_rm_targets_overlap). 자식 충돌
    판정은 resource_key(data.rm:<스토리지>:<대상>)가 **정확히 같을 때만**이라 a 와 a/b 는 둘 다 계획·미리보기된다 -- 확인
    창의 「삭제 대상」 합계가 겹쳐 부풀고, 실행에서 a 가 a/b 를 먼저 지우면 a/b 는 재검증(parent_not_writable)·ENOENT
    실패 항목이 된다(운영자가 본 확인 화면과 결과가 어긋난다). 같은 경로 두 번이면 둘째가 resource_conflict 다.

    비교는 validate_relative_path 정규화 뒤 경로 **성분** 단위다(a 와 ab·「a b」는 겹치지 않는다). 형식이 틀린 대상은
    건너뛴다 -- 정확한 사유(unsafe_path·rm_root_forbidden)는 뒤이은 build_data_payload 가 낸다. 판정 집합은 항목 전체
    (종단 항목 포함 -- 단일 스토리지 판정과 같은 집합이고, 생성·추가·수정·교체가 모두 이 함수를 지난다). 포탈
    (lib/rmTargets.ts)이 같은 규칙으로 제출 전에 즉답한다. 다른 요청·배치와의 겹침은 여기서 보지 않는다(BACKLOG)."""
    seen: set[str] = set()
    for i in items:
        t = i.get("target") if isinstance(i, dict) else None
        if not isinstance(t, str):
            continue
        try:
            n = validate_relative_path(t)
        except DomainValidationError:
            continue
        if n in seen:
            raise DomainValidationError("batch_rm_targets_overlap", f"duplicate {n!r}")
        seen.add(n)
    for n in sorted(seen):
        parts = n.split("/")
        for k in range(1, len(parts)):
            anc = "/".join(parts[:k])
            if anc in seen:
                raise DomainValidationError("batch_rm_targets_overlap", f"{anc!r} contains {n!r}")
