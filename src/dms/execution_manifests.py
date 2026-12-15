"""Volcano 매니페스트 + 도구 명령 빌더. 전부 순수 함수 — 실제 제출은 어댑터(Task 6)."""

import json

from .artifact_base import ARTIFACT_MOUNT
from .identity import supplementary_gids_problem
from .node_cpu import LAUNCHER_CPU_REQUEST_MILLICORES

_SCAN_BOOL_FLAGS = {"verbose": "--verbose", "quiet": "--quiet"}
# dscan(1b93d54): --broken-limit은 롱네임뿐(-B는 optstring에 없다). top_k는
# 신버전에서 기능 삭제 — 렌더 맵에 남기면 미지 플래그로 dscan이 usage 종료한다.
_SCAN_VALUE_FLAGS = {"batch_files": "--batch-files", "broken_limit": "--broken-limit"}
_SYNC_BOOL_FLAGS = {"delete": "--delete", "contents": "--contents",
                    "direct": "--direct", "open_noatime": "--open-noatime",
                    "quiet": "--quiet"}
_SYNC_VALUE_FLAGS = {"batch_files": "--batch-files", "bufsize": "--bufsize",
                     "chmod": "--chmod", "chown": "--chown"}
_RM_BOOL_FLAGS = {"stat": "--stat", "lite": "--lite", "quiet": "--quiet"}


def _render(options, bool_flags, value_flags):
    flags: list[str] = []
    for key, flag in bool_flags.items():
        if options.get(key) is True:
            flags.append(flag)
    for key, flag in value_flags.items():
        if key in options:
            flags.extend([flag, str(options[key])])
    return flags


def render_tool_flags(tool: str, options: dict) -> list[str]:
    options = options or {}
    if tool == "dscan":
        return _render(options, _SCAN_BOOL_FLAGS, _SCAN_VALUE_FLAGS)
    if tool in ("dsync", "nsync"):
        return _render(options, _SYNC_BOOL_FLAGS, _SYNC_VALUE_FLAGS)
    if tool == "drm":
        return _render(options, _RM_BOOL_FLAGS, {})
    return []


def tool_argv(spec, *, abs_paths: dict) -> list[str]:
    if spec.tool == "dscan":
        opts = spec.options or {}
        flags = render_tool_flags("dscan", opts)
        # --output(JSON 리포트)는 항상 필요. --print(rank0 사람용 요약)는 기본이되
        # quiet면 생략한다 — --quiet와 상충하기 때문.
        tail = ["--output", "$DMS_SCAN_REPORT"]
        if opts.get("quiet") is not True:
            tail.append("--print")
        return ["--directory", abs_paths["target"], *flags, *tail]
    flags = render_tool_flags(spec.tool, spec.options)
    dry = ["--dryrun"] if spec.dryrun else []
    if spec.dryrun:
        # 미리보기에는 --quiet 를 싣지 않는다(2026-10-12): 세 도구 모두 -q 가 로그 수준을 NONE 으로 내려
        # 미리보기 개수의 유일한 출처를 지운다 -- drm·dsync 는 walk 요약("Walked N items in X seconds",
        # mfu_flist_walk.c 가 VERBOSE 일 때만), nsync 는 "Planned actions:"(MFU_LOG_INFO). 그러면 컨펌 창이 늘
        # 「삭제·복사 대상 모름」이고 지문(요약 해시)도 상수가 된다. quiet 는 로그 양만 바꾸고 무엇을 지우거나
        # 복사하는지는 바꾸지 않으므로, 사용자가 고른 quiet 는 실행 단계에 그대로 적용된다.
        flags = [f for f in flags if f != "--quiet"]
    if spec.tool in ("dsync", "nsync"):
        return [*flags, *_auto_chown(spec), *dry,
                abs_paths["source"], abs_paths["destination"]]
    if spec.tool == "drm":
        return [*flags, *dry, abs_paths["target"]]
    # 슬라이스 24 §2.1 층2: 여기가 fall-through 였다 -- dscan/dsync/nsync 가 아닌
    # 모든 문자열이 drm 꼴 argv(맨몸 절대경로)를 받았다. 미지 도구는 argv 를
    # 지어내지 않고 던진다. 어댑터의 blanket except 가 submit_failed(detail=도구명)
    # 로 접으므로 조용히 사라지지 않고, 층1(stepper unknown_tool)이 앞서므로
    # 정상 운영에선 여기 도달 자체가 회귀 신호다(설계 §4).
    raise ValueError(f"unknown tool for argv: {spec.tool!r}")


def _auto_chown(spec) -> list[str]:
    """비 root(비특권) 실행의 sync는 목적지를 **실행 신원**(owner_username 이 있으면 그 사용자, 없으면
    요청자)의 uid:LDAP 주 gid 소유로 강제한다(--chown). 포탈 안내 lib/syncOwnership.ts 가 이 규칙의 미러다.

    dsync/nsync는 기본적으로 소스의 소유권을 목적지에 재현(chown)하려 하는데, 도구는
    실행 신원(runuser)으로 실행되므로 소스가 남(예: root) 소유면 목적지를 그 소유자로
    chown할 권한이 없어 메타데이터 적용이 실패한다 -- dsync 는 데이터를 복사한 뒤 잡이 Failed,
    nsync 는 EPERM 을 무시 가능 오류로 보고 소유 변경만 건너뛴 채 Succeeded(포크 nsync.c).
    비 root 실행에는 `--chown <uid>:<gid>`를 주입해 "복사본은 실행 신원 소유"로 만들어
    (실행 신원은 자기 uid·주 gid 로 chown 가능) 이를 없앤다. 특권(root)이면 root가 어떤 소유자로도
    chown 가능하므로 소스 소유권을 그대로 보존한다(개입 안 함). 사용자가 chown 옵션을
    명시했으면 그 값이 우선(중복 주입 안 함). 어느 경우든 dsync/nsync 의 기본 비교(UID·GID·PERM·
    MTIME)가 목적지에 이미 있던 같은 경로 항목의 메타데이터도 이 값(root 면 소스 값)으로 다시 맞춘다.

    보조 그룹(2026-10-07 D7 v1): 자동 주입은 여전히 uid:**주 gid** 다 -- 잡이 LDAP 보조 그룹을 달고 돌아도 결과
    소유 그룹을 어느 보조 그룹으로 할지 정할 근거가 없다. 프로젝트 그룹 소유로 남기려면 사용자가 명시 chown
    uid:<프로젝트 gid> 를 준다 -- 그 gid 는 계획 시점에 실행 신원의 {주 gid} ∪ 적용된 보조 gid 에 드는지 검증된다
    (identity.check_chown_group, 아니면 chown_group_not_member). 비소속 gid 가 실행 단계에서야 EPERM 으로 터지지 않게."""
    ident = spec.identity or {}
    if ident.get("privileged") or "chown" in (spec.options or {}):
        return []
    return ["--chown", f"{ident.get('uid', 0)}:{ident.get('gid', 0)}"]


def _worker_count(spec) -> int:
    return max(1, len(spec.candidates.get("primary", [])))


def _abs_paths(spec):
    # paths는 상대. 절대경로는 stepper가 spec.paths에 이미 절대로 넣어준다(Task 7).
    # 여기선 spec.paths를 그대로 절대로 취급.
    return spec.paths


def _container(name, image, command, env, volumes, *, security_context=None, resources=None):
    c = {
        "name": name, "image": image, "command": command,
        "securityContext": security_context or {"runAsUser": 0},
        "env": [{"name": k, "value": v} for k, v in env.items()],
        "volumeMounts": [{"name": v["name"], "mountPath": v["mountPath"],
                          "mountPropagation": "HostToContainer"} for v in volumes],
    }
    # resources 는 워커·launcher 만 싣는다(아래 _worker_resources·_launcher_resources). preflight 맨 Pod 는 키 자체가 없다
    # (BestEffort) -- 워커가 코어를 다 예약한 노드에서도 다음 잡의 점검이 서야 한다(activeDeadline 은 바인딩 뒤부터라
    # 스케줄 못 된 점검은 영원히 기다린다).
    if resources is not None:
        c["resources"] = resources
    return c


_GROUPS_NOT_APPLIED = "echo DMS_EXEC_REASON=identity_groups_not_applied; "


def _identity_materialize_stmt(passwd="/etc/passwd", group="/etc/group", home="/tmp/dms-home-"):
    """root가 요청자를 컨테이너 /etc/passwd(+보조 그룹이면 /etc/group)에 idempotent 물질화. legacy
    _identity_materialize_stmt() 이식 — 값은 case-guard로만 검증하고 전부 ${DMS_JR_*} 환경변수로 참조한다
    (f-string 보간 금지, 셸 인젝션 방지). 인자(passwd·group·home)는 경로 **상수**다 -- 실 sh 테스트가 임시 파일로
    바꿔 끼우는 자리일 뿐 신원 값은 절대 들어오지 않는다(스크립트는 신원과 무관한 고정 문자열).

    보조 그룹(2026-10-07 D13): sshd 는 로그인 때 initgroups(user, 주 gid)로 /etc/group 을 읽어 rank 의 그룹을
    정한다 -- 파드 securityContext.supplementalGroups 는 sshd·runuser 가 덮어써 무효라, 그룹은 여기서 /etc/group
    줄로만 들어간다. 순서가 계약이다:
      (1) DMS_JR_SUPP_GIDS 전체를 **아무것도 쓰기 전에** 검증(숫자·콤마만, 선행 0·11자리 이상·> 2147483647 거부 --
          identity.GID_MAX 와 같은 k8s 상한. 단 "0" 자체는 D3 로 허용).
      (2) 계정이 이미 있으면(사이트 커스텀 이미지·이미지 계정명 충돌) getent 의 uid·gid 가 둘 다 DMS_JR_UID/GID 와
          같아야 한다 -- 예전엔 조용히 건너뛰어 sshd 가 **이미지 계정의 신원**으로 rank 를 돌렸다(잠복 결함).
      (3) passwd 줄은 없을 때만.
      (4) dmsg<gid> 줄은 (2)·(3)과 무관하게 항상, 중복 없이. 이름을 합성하는 이유: LDAP 그룹명을 싣지 않아 콜론·
          개행 주입과 이미지 그룹명 충돌이 원천적으로 없다(dscan 출력의 그룹명이 dmsg<gid> 로 보이는 것은 사소).
      (5) `id -G user`(sshd 의 initgroups 와 같은 NSS 경로)가 {주 gid} ∪ 목록과 **같은 집합**인지 양방향으로 본다 --
          빠진 gid 는 권한 부족, 더 붙은 gid(이미지 /etc/group 의 기존 소속)는 preflight 가 보지 못한 권한이다.
    바깥 가드가 거짓(웹훅이 runAsUser 를 바꿈 등)인데 목록이 있으면 elif 가 실패시킨다 -- preflight 는 그룹을 가진 채
    통과했으니 조용히 진행하면 단계 사이 drift 다. 그룹 관련 실패는 DMS_EXEC_REASON=identity_groups_not_applied
    (실패 워커 파드 로그를 러너 마커와 같은 경로로 읽어 승격), 계정 충돌은 새 사유 없이 stderr 진단 + exit 1."""
    fail = _GROUPS_NOT_APPLIED
    return (
        'if [ "$(id -u)" = 0 ] && [ -n "${DMS_JR_USERNAME:-}" ] && [ -n "${DMS_JR_UID:-}" ]; then '
        'case "$DMS_JR_UID" in ""|*[!0-9]*) echo "dms: invalid DMS_JR_UID" >&2; exit 1;; esac; '
        'case "${DMS_JR_GID:-$DMS_JR_UID}" in ""|*[!0-9]*) echo "dms: invalid DMS_JR_GID" >&2; exit 1;; esac; '
        'case "$DMS_JR_USERNAME" in *[!A-Za-z0-9._-]*) echo "dms: invalid DMS_JR_USERNAME" >&2; exit 1;; esac; '
        # (1) 목록 전체 검증 -- 아무것도 쓰기 전에
        'case "${DMS_JR_SUPP_GIDS:-}" in *[!0-9,]*) ' + fail
        + 'echo "dms: invalid DMS_JR_SUPP_GIDS" >&2; exit 1;; esac; '
        'dms_gid="${DMS_JR_GID:-$DMS_JR_UID}"; '
        'dms_gids=$(printf %s "${DMS_JR_SUPP_GIDS:-}" | tr , " "); '
        'for dms_g in $dms_gids; do '
        'case "$dms_g" in 0?*|???????????*) ' + fail
        + 'echo "dms: invalid supplementary gid" >&2; exit 1;; esac; '
        '[ "$dms_g" -le 2147483647 ] || { ' + fail
        + 'echo "dms: supplementary gid out of range" >&2; exit 1; }; '
        'done; '
        # (2) 기존 계정은 uid·gid 둘 다 일치해야 / (3) passwd 는 없을 때만
        'if dms_pw=$(getent passwd "$DMS_JR_USERNAME"); then '
        '[ "$(printf %s "$dms_pw" | cut -d: -f3)" = "$DMS_JR_UID" ] && '
        '[ "$(printf %s "$dms_pw" | cut -d: -f4)" = "$dms_gid" ] || '
        '{ echo "dms: account $DMS_JR_USERNAME exists with a different uid/gid" >&2; exit 1; }; '
        'else '
        f"printf '%s:x:%s:%s::{home}%s:/bin/sh\\n' \"$DMS_JR_USERNAME\" \"$DMS_JR_UID\" "
        f'"$dms_gid" "$DMS_JR_UID" >> {passwd}; '
        f'mkdir -p "{home}$DMS_JR_UID" && '
        f'chown "$DMS_JR_UID:$dms_gid" "{home}$DMS_JR_UID" 2>/dev/null || true; '
        'fi; '
        # (4) dmsg<gid> 줄 -- 가드 밖에서 항상, 중복 없이
        'for dms_g in $dms_gids; do '
        f'grep -q "^dmsg$dms_g:" {group} || '
        f"printf 'dmsg%s:x:%s:%s\\n' \"$dms_g\" \"$dms_g\" \"$DMS_JR_USERNAME\" >> {group}; "
        'done; '
        # (5) 자기 검증 -- 같은 집합({주 gid} ∪ 목록, 양방향). `|| true` 는 set -e 아래 명령 치환 실패가 마커 없이
        # 셸을 끝내지 않게(그 경우 have 가 비어 아래 비교가 마커를 찍는다).
        'if [ -n "$dms_gids" ]; then '
        'dms_want=" $dms_gid $dms_gids "; '
        'dms_have=" $(id -G "$DMS_JR_USERNAME" 2>/dev/null || true) "; '
        'for dms_g in $dms_want; do case "$dms_have" in *" $dms_g "*) ;; '
        '*) ' + fail + 'echo "dms: groups=$dms_have expected=$dms_want" >&2; exit 1;; esac; done; '
        'for dms_g in $dms_have; do case "$dms_want" in *" $dms_g "*) ;; '
        '*) ' + fail + 'echo "dms: groups=$dms_have expected=$dms_want" >&2; exit 1;; esac; done; '
        'echo "dms: groups=$(id -G "$DMS_JR_USERNAME")" >&2; '
        'fi; '
        'elif [ -n "${DMS_JR_SUPP_GIDS:-}" ]; then '
        + fail + 'echo "dms: cannot materialize groups" >&2; exit 1; '
        'fi'
    )


def _worker_command_script():
    """worker(sshd) 컨테이너 command 본문. legacy _mpi_worker_command() 이식:
    물질화 -> ssh-keygen -A -> 요청자 home ~/.ssh에 authorized_keys 복사/chown ->
    exec sshd. StrictModes=no(온디맨드 물질화 계정), UsePAM=no(shadow 엔트리 없음).
    물질화는 계정 + 보조 그룹(/etc/group dmsg<gid> 줄, (1)–(5) 순서와 elif 실패는 _identity_materialize_stmt
    docstring) -- 신원은 env 로만 들어오므로 이 스크립트는 잡과 무관한 고정 문자열이다."""
    return "\n".join([
        "set -eu",
        # sync 경로 봉쇄 재확인(_PATH_CONTAINED_FN 주석) -- 도구가 경로를 열기 직전의 자리. env 는 _worker_path_env.
        _PATH_CONTAINED_FN,
        'if [ -n "${DMS_JR_SYNC_SOURCE+x}" ]; then '
        'dms_path_contained "$DMS_JR_SYNC_SOURCE" "${DMS_JR_SYNC_SOURCE_ROOT:-}" || '
        '{ echo DMS_EXEC_REASON=source_path_redirected; '
        'echo "dms: source path is not where it was planned (symlink below the managed root)" >&2; exit 1; }; fi',
        'if [ -n "${DMS_JR_SYNC_DEST+x}" ]; then '
        'dms_path_contained "$DMS_JR_SYNC_DEST" "${DMS_JR_SYNC_DEST_ROOT:-}" || '
        '{ echo DMS_EXEC_REASON=destination_path_redirected; '
        'echo "dms: destination path is not where it was planned (symlink below the managed root)" >&2; exit 1; }; fi',
        _identity_materialize_stmt(),
        "mkdir -p /run/sshd",
        "ssh-keygen -A >/dev/null 2>&1 || true",
        'if [ -n "${DMS_JR_USERNAME:-}" ] && id "$DMS_JR_USERNAME" >/dev/null 2>&1; then',
        "  user_home=$(getent passwd \"$DMS_JR_USERNAME\" | awk -F: '{print $6}')",
        # root는 스킵: Volcano ssh 플러그인이 이미 /root/.ssh에 읽기전용으로 키를 마운트.
        '  if [ -n "$user_home" ] && [ "$user_home" != /root ]; then',
        '    mkdir -p "$user_home/.ssh"',
        '    chown "$DMS_JR_USERNAME" "$user_home" 2>/dev/null || true',
        '    if [ -f /root/.ssh/authorized_keys ]; then '
        'cp /root/.ssh/authorized_keys "$user_home/.ssh/authorized_keys"; fi',
        '    chown -R "$DMS_JR_USERNAME" "$user_home/.ssh"',
        '    chmod 0700 "$user_home/.ssh"',
        '    chmod 0600 "$user_home/.ssh"/* 2>/dev/null || true',
        "  fi",
        "fi",
        # UsePAM=no: 물질화된 요청자는 /etc/shadow 엔트리가 없어 PAM account 단계가
        # 거부한다. StrictModes=no: 온디맨드로 생성된 home/.ssh의 권한을 sshd가
        # 지나치게 깐깐하게 검사하지 않도록.
        "exec /usr/sbin/sshd -D -e -o StrictModes=no -o UsePAM=no",
    ])


def _worker_security_context():
    return {"runAsUser": 0, "capabilities": {"add": ["SYS_CHROOT"]}}


# 워커 한 파드가 돌리는 rank 수의 위생 상한(2026-10-16). domain._validate_batch_overrides 의 1024 와 같은 값 -- 설정을
# 보지 않는 하드 상수다(identity.GID_MAX 관례). 실제 「노드에 들어가는가」는 이 상한이 아니라 노드 CPU 상한이 정한다
# (placement·stepper 가 node_cpu 로 줄인다).
MAX_PROCESSES_PER_WORKER = 1024


def _launcher_resources():
    """launcher 는 rank 를 돌리지 않아 작게 요청한다(node_cpu.LAUNCHER_CPU_REQUEST_MILLICORES -- 노드 CPU 상한 계산과 같은
    원천). limits 없음. 매번 새 dict(매니페스트끼리 공유하지 않는다)."""
    return {"requests": {"cpu": f"{LAUNCHER_CPU_REQUEST_MILLICORES}m"}}


def worker_pod_count(candidates) -> int:
    """워커 파드 수 -- primary 는 후보 수, nsync 는 출발 + 목적지(같은 노드가 양면이면 그 노드에 워커가 둘)."""
    if "primary" in candidates:
        return max(1, len(candidates.get("primary", [])))
    return max(1, len(candidates.get("source", [])) + len(candidates.get("destination", [])))


def processes_per_node(process_count, candidates) -> int:
    """워커 파드 하나의 rank 수 -- hostfile slots(DMS_JR_PROCESSES_PER_NODE)·워커 CPU 요청의 **단일 원천**(stepper 의 노드
    CPU 재클램프도 이 함수로 현재 값을 읽는다). worker_pool 은 DB 신뢰 경계 밖이라 다시 본다: process_count 가 int(bool
    제외)·≥ 1 이 아니거나 결과가 MAX_PROCESSES_PER_WORKER 를 넘으면 ValueError(어댑터가 submit_failed 로 접는다). 예전엔
    0·음수를 1 로 조용히 접고, True 를 1 로 통과시키고, 실수 8.0 은 "8.0" 으로 러너 int() 에서 터졌다 -- 10**9 는 rank
    폭주(지금은 CPU 요청이라 영구 Pending). 나누어떨어지지 않는 값(옛 행·변조)은 내림이다(기존 동작 -- -np 가 slot 합보다
    커서 mpirun 이 실패한다; 요청 코어와 slots 는 여전히 같다)."""
    pc = process_count
    if not isinstance(pc, int) or isinstance(pc, bool) or pc < 1:
        raise ValueError(f"process_count: {pc!r}")
    ppn = max(1, pc // worker_pod_count(candidates))
    if ppn > MAX_PROCESSES_PER_WORKER:
        raise ValueError(f"processes per worker {ppn} > {MAX_PROCESSES_PER_WORKER}")
    return ppn


def _processes_per_node(spec):
    return processes_per_node(spec.process_count, spec.candidates)


def _worker_resources(spec):
    """워커 CPU 요청 = 그 워커의 rank 수(2026-10-16 사용자 결정 「프로세스 개수만큼 코어」, 옵션 없음). 정수 코어 문자열
    ("2") -- CRD 는 int-or-string 이지만 문자열로 고정한다. limits 는 두지 않는다: CFS quota 는 sshd·orted·busy-poll 하는
    rank(Open MPI ob1/tcp)·libcircle 작업 훔치기를 합쳐 100ms 창마다 끊어 MPI 전체를 가장 느린 rank 에 묶는다(실행
    타임아웃까지 늘어진다). requests 만으로 경합 시 cpu.weight 몫이 보장되고 남는 코어는 쓴다. memory 는 요청하지 않는다
    (QoS Burstable -- 메모리 축출 순위는 BestEffort 와 같은 ①그룹, 05-volcano-queue-priorityclass.yaml dms-build 주석)."""
    return {"requests": {"cpu": str(_processes_per_node(spec))}}


def _supplementary_gids(spec) -> list[int]:
    """spec.identity 의 보조 gid(2026-10-07) -- preflight·워커가 **같은** 이 함수 하나에서 파생한다(단계 간 동일성:
    preflight 가 그룹으로 통과시킨 것을 워커 rank 도 같은 그룹으로 한다). 빌더는 순수 함수라 입력을 믿지 않는다:
    먼저 identity.supplementary_gids_problem 으로 다시 검사하고(목록이 실린 privileged spec 도
    'supplementary_gids_on_privileged' 로 -- 조용히 버리지 않는다, 변조 신호), 문제가 있으면 ValueError(어댑터가
    submit_failed 로 접는다). 그다음에 privileged 면 [](root 는 DAC override 라 그룹이 무의미). 키 부재·None 은 []
    (배포 전에 계획된 잡 = 주 gid 만 -- 실패가 아니다)."""
    ident = spec.identity or {}
    problem = supplementary_gids_problem(ident)
    if problem is not None:
        raise ValueError(f"supplementary gids: {problem}")
    if ident.get("privileged"):
        return []
    v = ident.get("supplementary_gids")
    return [] if v is None else list(v)


def _worker_env(spec):
    ident = spec.identity or {}
    env = {
        "DMS_JR_UID": str(ident.get("uid", 0)), "DMS_JR_GID": str(ident.get("gid", 0)),
        "DMS_JR_USERNAME": ident.get("username", "root"),
        "DMS_JR_PROCESSES_PER_NODE": str(_processes_per_node(spec)),
    }
    # 보조 그룹은 워커 셸이 /etc/group 줄로 물질화한다(_identity_materialize_stmt). 워커·launcher **파드**에
    # supplementalGroups 를 넣지 않는 이유: sshd/runuser 의 initgroups 가 덮어써 rank 엔 무효다. 목록이 비면 키
    # 자체가 없다 -- 그룹 없는 잡의 매니페스트는 이 기능 이전과 바이트 단위로 같다.
    gids = _supplementary_gids(spec)
    if gids:
        env["DMS_JR_SUPP_GIDS"] = ",".join(str(g) for g in gids)
    return env


def _worker_path_env(spec, role):
    """sync 워커가 sshd 앞에서 다시 볼 경로(_worker_command_script). 워커는 자기 쪽 스토리지만 마운트한다: nsync 의
    source-worker 는 소스, destination-worker 는 목적지, primary(dsync 코로케이션) 워커는 둘 다. sync 밖은 빈 dict --
    그 매니페스트는 이 기능 이전과 같다."""
    if spec.operation != "sync":
        return {}
    src_root, dst_root = _sync_roots(spec)
    ap = _abs_paths(spec)
    env = {}
    if role in (None, "source"):
        env["DMS_JR_SYNC_SOURCE"] = ap["source"]
        env["DMS_JR_SYNC_SOURCE_ROOT"] = src_root
    if role in (None, "destination"):
        env["DMS_JR_SYNC_DEST"] = ap["destination"]
        env["DMS_JR_SYNC_DEST_ROOT"] = dst_root
    return env


def _worker_container(name, image, spec, volumes, *, role=None):
    return _container(name, image, ["sh", "-c", _worker_command_script()],
                      {**_worker_env(spec), **_worker_path_env(spec, role)}, volumes,
                      security_context=_worker_security_context(),
                      resources=_worker_resources(spec))


def _pod_volumes(volumes):
    return [{"name": v["name"], "hostPath": {"path": v["hostPath"]["path"],
                                             "type": "Directory"}} for v in volumes]


def _artifact_dir(spec):
    # 파드 **안** 경로다(2026-09-09): base 는 execution_volcano._volumes 가 전용
    # hostPath 볼륨으로 ARTIFACT_MOUNT 에 마운트한다(artifact_base.ARTIFACT_MOUNT 주석
    # -- 공용 디렉터리를 그룹 쓰기·other 통과 금지(750, gid 0 LDAP 그룹이 있으면 700)로 잠가도 되는 근거). 호스트 경로(<base>/<job>/<phase>)는 제어면
    # 읽기(execution_volcano.read_summary, api)와 artifact_uri 가 쓰고, 러너는 이
    # 경로로만 쓴다 -- 두 경로는 같은 디렉터리다(같은 hostPath).
    return f"{ARTIFACT_MOUNT}/{spec.job_id}/{spec.phase}"


def _launcher_env(spec):
    ap = _abs_paths(spec)
    argv = tool_argv(spec, abs_paths=ap)
    ident = spec.identity or {}
    env = {
        "DMS_JR_TOOL": spec.tool, "DMS_JR_OPERATION": spec.operation,
        "DMS_JR_PHASE": spec.phase, "DMS_JR_DRYRUN": "1" if spec.dryrun else "0",
        "DMS_JR_PROCESS_COUNT": str(spec.process_count),
        "DMS_JR_PROCESSES_PER_NODE": str(_processes_per_node(spec)),
        "DMS_JR_ARGV": json.dumps(argv),
        "DMS_JR_UID": str(ident.get("uid", 0)), "DMS_JR_GID": str(ident.get("gid", 0)),
        "DMS_JR_USERNAME": ident.get("username", "root"),
        "DMS_JR_ARTIFACT_DIR": _artifact_dir(spec),  # 스킴 제거된 파일시스템 경로
    }
    if spec.tool == "drm":
        # 러너가 drm 직전에 대상 봉쇄를 다시 본다(EXECUTION_REASONS 주석) -- 대상은 argv 마지막(tool_argv), 기준은 이 값.
        # 연산이 아니라 도구로 거는 이유: 지우는 것은 drm 이다(변조 행의 연산·도구 불일치도 봉쇄 밖으로 새지 않는다).
        env["DMS_JR_RM_ROOT"] = _rm_managed_root(spec)
        # 미리보기 종류 묶기(EXECUTION_REASONS 주석): stepper 가 실행 단계 spec 에만 싣는다(미리보기에서 정해진 값). 범위 밖
        # 값(변조 행)은 싣지 않는다 -- 러너도 같은 네 값만 비교한다. 없으면(옛 미리보기·미리보기에서 대상 없음) 묶지 않는다.
        kind = (spec.paths or {}).get("expect_target_kind")
        if kind in RM_TARGET_KINDS:
            env["DMS_JR_RM_EXPECT_KIND"] = kind
    return env


def _job_name(spec):
    return f"dms-{spec.operation}-{spec.phase}-{spec.job_id[:12]}"


def _apply_task_deadlines(spec, tasks):
    """타임아웃은 각 task의 파드 템플릿(PodSpec)에 건다 — Volcano Job의 spec이 아니라.

    Volcano v1.15.0 CRD의 Job.spec 프로퍼티는 maxRetry/minAvailable/minSuccess/
    networkTopology/plugins/policies/priorityClassName/queue/runningEstimate/
    schedulerName/tasks/ttlSecondsAfterFinished/volumes 뿐이고
    x-kubernetes-preserve-unknown-fields도 없다. 즉 spec.activeDeadlineSeconds는
    API 서버가 조용히 prune한다 — create는 200으로 성공하고 데드라인만 사라져
    타임아웃이 영원히 발화하지 않는다. activeDeadlineSeconds는 실제 PodSpec 필드이므로
    tasks[i].template.spec에 두어야 prune를 견디고 kubelet이 집행한다."""
    if not spec.timeout_seconds:
        return
    for task in tasks:
        task["template"]["spec"]["activeDeadlineSeconds"] = spec.timeout_seconds


# 잡 파드의 종료 유예(2026-10-16 사용자 보고: 「배치작업 Cancel 했는데 몇분 후에 ... 아직 돌아가고 있는 launcher/worker
# pod」). 기본 30초면 취소(vcjob 삭제) 뒤 launcher 가 30초 Terminating 으로 남는다 -- PID 1 인 dms-job-runner(Python)는
# SIGTERM 처리기가 없어 신호를 무시하고 SIGKILL 을 기다린다(preflight 셸도 같다). 이 파드들은 정리할 상태가 없다(산출물은
# 단계마다 이미 base 에 쓴 파일이고, 지우는 쪽은 취소·요청 삭제·Volcano 완료 처리뿐이다) -- 짧게 둔다.
TASK_TERMINATION_GRACE_SECONDS = 5


def _apply_termination_grace(tasks):
    for task in tasks:
        task["template"]["spec"]["terminationGracePeriodSeconds"] = TASK_TERMINATION_GRACE_SECONDS


def _apply_ttl(spec, job_spec):
    """ttlSecondsAfterFinished는 activeDeadlineSeconds와 달리 Volcano v1.15.0 CRD의
    Job.spec 허용 필드 목록에 실제로 포함돼 있다(maxRetry/.../ttlSecondsAfterFinished/
    volumes) -- 그래서 task 템플릿(PodSpec)이 아니라 여기 Job.spec에 바로 얹는다.
    값이 없거나(None) 0이면 키 자체를 넣지 않아 기존 매니페스트와 동일하게 유지한다."""
    if spec.ttl_seconds:
        job_spec["ttlSecondsAfterFinished"] = spec.ttl_seconds


def _node_affinity(nodes):
    return {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {
        "nodeSelectorTerms": [{"matchExpressions": [
            {"key": "kubernetes.io/hostname", "operator": "In", "values": nodes}]}]}}}


def _worker_task_metadata(spec, task_name):
    # 자기참조 labelSelector 를 쓰려면 라벨이 파드에 먼저 있어야 한다(설계 §2.4) --
    # volcano task 템플릿에는 지금까지 metadata 자체가 없었다.
    return {"labels": {"dms.io/job-id": spec.job_id, "dms.io/task": task_name}}


def _worker_affinity(spec, task_name, nodes):
    """nodeAffinity(후보 노드 고정)에 required podAntiAffinity(같은 잡·같은 task 산개)를
    병합한다.

    required 로 거는 근거(설계 §2.4): resolve_fanout 이 node_count =
    min(len(candidates), 한도)(placement.py -- 한도는 정책 기본값 또는, 배치 자식이
    지정했을 때 min(지정, 배치 지정 상한), 2026-12-15)라 레플리카가 후보 노드 수를 절대
    넘지 않는다 -- 산개 불가로 인한 영구 Pending 이 구조적으로 없다. 이것이 없으면
    max_nodes 가 노드가 아니라 레플리카만 제한해 MPI 팬아웃이 한 노드로 붕괴할 수
    있다(원본 설계 §181 위반). 셀렉터를 같은 job 의 같은 task 로 좁히는 이유:
    nsync 의 source/destination 은 별개 task 라 서로 밀어내면 안 되고, 다른 잡의
    워커와도 무관해야 한다."""
    return {**_node_affinity(nodes),
            "podAntiAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [{
                "labelSelector": {"matchLabels": {
                    "dms.io/job-id": spec.job_id, "dms.io/task": task_name}},
                "topologyKey": "kubernetes.io/hostname"}]}}


# 아티팩트 base 통과 검사(2026-09-30 아티팩트 쓰기 감사). 러너(launcher root)는 base 아래에
# <job>(0755)·<phase>(요청자로 chown)를 만들고, 도구는 요청자 uid·주 gid 로 mpi-hostfile·rank.sh 를
# 읽고 dscan 리포트를 쓴다. 전용 마운트(ARTIFACT_MOUNT)는 base 의 **부모** 권한을 건너뛰지만
# 마운트 루트인 base 자체의 x 는 커널이 그대로 본다 -- base 가 root 700/750/770 이면 비 root 잡은
# preview/execution 에서야 "unable to open the hostfile" 로 죽는다. preflight 파드는 같은 uid·gid 로
# 돌므로 여기서 먼저 명확한 사유로 거부한다. 경로는 상수라 인라인해도 안전하다(사용자 입력 아님).
# base 볼륨을 실제로 마운트한 파드에만 붙인다(build_preflight_pod) -- 마운트가 없으면 검사할 대상이 없다.
# 보조 그룹(2026-10-07): preflight·워커 rank 는 계획 시점 LDAP 보조 그룹을 갖지만 launcher 의 mpirun 은
# 그룹 없이(root → 사용자 전환 전) hostfile 을 읽는다 -- base 는 other-x 가 필수다. 제어면이 저장·3홉
# 표시로 강제하고(artifact_base.roundtrip_artifact_base, D12), 그룹이 실린 잡은 아래 두 조각
# (_ARTIFACT_BASE_OTHER_X_CHECK·_ARTIFACT_BASE_NOT_WRITABLE_CHECK)이 잡 단위로 직접 본다 -- 그룹을 가진
# preflight 의 `test -x` 는 그룹 x 로 거짓 통과할 수 있다.
_ARTIFACT_BASE_CHECK = (
    f'test -x {ARTIFACT_MOUNT} || '
    '{ echo DMS_PREFLIGHT_REASON=artifact_base_not_traversable; exit 1; }; ')

# D13·자기 자격 확인(2026-10-07): preflight 도 자기 그룹을 스스로 확인한다 -- '기대 gid ⊆ id -G'(부분집합)가
# 아니라 **같은 집합**(양방향) + 주 gid(id -g). 어드미션 웹훅이 supplementalGroups·fsGroup 을 더하거나, LDAP uid
# 가 이미지 계정과 겹쳐 CRI 의 Merge 정책이 이미지 /etc/group 그룹을 붙이면 preflight 만 추가 그룹으로 `test -w`
# 를 통과하고 워커 rank 엔 그 그룹이 없다 -- dsync '부모 쓰기 불가 → 복사 0건 rc0 Succeeded'(_preflight_script
# docstring) 함정이 다시 열린다. runAsGroup 이 바뀐 경우도 잡는다. 값은 env(DMS_JR_GID·DMS_JR_SUPP_GIDS)로만
# 들어오고 숫자·콤마 외는 마커로 끊는다(set -f + case 가드 -- 글롭·주입 없음). 그룹이 실린 파드에만 붙고,
# 뒤의 base 판정이 그룹에 좌우되므로 맨 앞이다.
_SUPP_GIDS_SELF_CHECK = (
    '( set -f; '
    'case "${DMS_JR_SUPP_GIDS:-}" in ""|*[!0-9,]*) exit 1;; esac; '
    'case "${DMS_JR_GID:-}" in ""|*[!0-9]*) exit 1;; esac; '
    '[ "$(id -g)" = "$DMS_JR_GID" ] || exit 1; '
    'have=" $(id -G) "; want=" $DMS_JR_GID $(printf %s "$DMS_JR_SUPP_GIDS" | tr , " ") "; '
    'for g in $want; do case "$have" in *" $g "*) ;; *) exit 1;; esac; done; '
    'for g in $have; do case "$want" in *" $g "*) ;; *) exit 1;; esac; done ) || '
    '{ echo DMS_PREFLIGHT_REASON=identity_groups_not_applied; exit 1; }; ')

# D12 대체(잡 단위, 필수): launcher 의 mpirun 은 보조 그룹 없이 hostfile 을 읽는다 -- 그룹을 가진 preflight 의
# `test -x` 가 그룹 x 로 거짓 통과하지 않도록 base 의 other-x 비트(퍼미션 문자열 10번째: x 또는 sticky t)를 직접
# 본다. 제어면 강제(artifact_base, D12)는 PUT/validate 422·3홉 표시뿐이고 stepper·planner 는 artifact_base_check_ok
# 를 읽지 않는다 -- env 로 준 base·저장 뒤 디스크에서 바뀐 mode 는 여기와 컨트롤러의 제출 직전 정적 관문(그룹 잡만,
# stepper.ArtifactBaseUnsafeAtStep -- 컨트롤러가 base 를 못 보면 여기에 맡긴다)에서 막힌다. stat 실패(빈 출력)도 마커다.
_ARTIFACT_BASE_OTHER_X_CHECK = (
    f'case "$(stat -L -c %A {ARTIFACT_MOUNT} 2>/dev/null)" in ?????????[xt]) ;; '
    '*) echo DMS_PREFLIGHT_REASON=artifact_base_not_traversable; exit 1;; esac; ')

# D6 잡 단위: '<base> 는 요청자 쓰기 불가'(ARCHITECTURE §7)를 보조 그룹 아래에서 직접 확인한다. test -w 는 access(2)
# 라 실제 그룹 목록과 base **자체**에 걸린 모든 ACL 종류(POSIX·NFSv4·GPFS)를 반영한다. 쓰기 가능하면 요청자가 다른
# 잡의 <job_id> 디렉터리를 만들거나 바꿔치기할 수 있다(러너는 root 로 그 아래에 쓴다). **상속은 보지 못한다**: base
# 엔 쓰기가 없고 default POSIX ACL·NFSv4/GPFS inheritable ACE 만 있으면 통과하는데, 러너가 root 로 만드는
# <job_id>/<phase> 가 그것을 물려받아 그 그룹의 다른 사용자가 rank.sh 를 바꿔치기할 수 있다 -- POSIX default ACL 은
# 컨트롤러의 제출 직전 정적 관문(stepper.ArtifactBaseUnsafeAtStep, artifact_base.static_base_problem)이 그룹 잡에서
# 막고, NFSv4/GPFS 상속 ACE 는 남는 위험이다(deploy/README §2b-1).
_ARTIFACT_BASE_NOT_WRITABLE_CHECK = (
    f'if [ -w {ARTIFACT_MOUNT} ]; then echo DMS_PREFLIGHT_REASON=artifact_base_group_writable; exit 1; fi; ')


# sync 목적지 검사 조각(_preflight_script docstring). $D = 목적지, $M = "user"|"root".
_DEST_TYPE_CHECK = (
    'test ! -e "$D" || test -d "$D" || '
    '{ echo DMS_PREFLIGHT_REASON=destination_not_directory; exit 1; }; ')
_DEST_CHECK = (
    'if [ -e "$D" ]; then '
    '{ test -w "$D" && test -x "$D"; } || '
    '{ echo DMS_PREFLIGHT_REASON=destination_not_writable; exit 1; }; '
    'if [ "$M" != root ] && [ "$(stat -c %u "$D")" != "$(id -u)" ]; then '
    'echo DMS_PREFLIGHT_REASON=destination_not_owned; exit 1; fi; '
    'fi; '
    'dest_parent=${D%/*}; '
    'test -w "$dest_parent" || '
    '{ echo DMS_PREFLIGHT_REASON=destination_parent_not_writable; exit 1; }; ')

# 경로 봉쇄(sync 소스·목적지, rm 대상의 부모 -- 2026-10-21 rm, 2026-10-27 sync 끝 성분, 포크 보고 ④). 셸 함수 하나가 규칙이다:
# dms_path_contained PATH ROOT 는 「PATH 가 managed_root(ROOT) 아래 **어느 성분도**(마지막 포함) 심링크가 아니다」일 때만 참.
# 판정 = 「PATH 의 실제 위치 == realpath(ROOT) + 글자 그대로의 상대경로」. 아직 없는 끝부분(새 목적지)은 존재하는 가장 깊은
# 상위로 본다(lstat 기준 -- 끊긴 링크도 「있음」이라 막힌다). ROOT 자신·그 위의 심링크는 괜찮다(양쪽을 같은 realpath 로 본다
# -- 관리 루트 링크·마운트 경로 링크). 끝이 「/」「.」「..」거나 「//」「/./」「/../」가 낀 PATH(DB 변조 행 -- 요청 검증은
# 정규화된 상대경로만 저장한다), ROOT 밖 PATH 는 막는다(fail-closed). 값은 전부 positional·변수(case 의 "..." 는 글자 그대로
# 비교 -- 경로의 * [ 가 글롭이 되지 않는다).
# 왜: 도구는 경로 문자열을 커널로 풀어 심링크를 따라간다. 요청 경로가(또는 중간 성분이) 다른 곳을 가리키면 -- 사용자는 대상
# 권한 없이도 링크를 만들 수 있다 -- root sync 가 남의 디렉터리에 쓰고 소유를 바꾸며(포크 보고 ④ C12), 소스 경로가 링크면
# `delete` sync 가 목적지를 통째로 지우거나(nsync C13) 링크로 바꾸고(dsync), root rm 이 확인 창과 다른 트리를 지웠다.
# 같은 규칙을 세 번 본다: 미리보기 preflight, 실행 직전 exec_preflight(같은 _preflight_script), 그리고 도구가 경로를 열기 바로
# 앞 -- sync 는 워커 셸(_worker_command_script, 워커만 데이터 스토리지를 마운트한다 -- nsync 런처는 아니다), rm 은 러너
# (dms_job_runner.runner.rm_target_redirected, 같은 규칙의 Python 미러 -- tests/test_rm_containment_sh·test_sync_containment_sh
# 가 같은 트리로 두 판정을 대조한다). 마지막 검사와 도구가 경로를 여는 사이 몇 초의 교체는 남는다(BACKLOG ④ B -- 포크 루트 고정).
# 상위로 거슬러 올라가기는 `${q%/*}`(매개변수 확장)다 -- `$(dirname …)` 명령 치환은 끝 개행을 지워(2026-10-28 검토에서 재현) 이름이
# 개행으로 끝나는 링크 성분(`x\n` → 남의 디렉터리) 아래 아직 없는 경로를 개행 없는 실제 디렉터리 `x` 로 보고 통과시켰다(Python
# 미러는 막았지만 sync 의 세 검사는 전부 셸이다). realpath 결과도 같은 함정이다 -- `$(realpath …)` 는 이름 끝의 개행까지 지워,
# 링크 「b」가 이웃 실제 디렉터리 「b\n」을 가리키면 「…/b\n」 이 「…/b」 로 보여 통과했다(d194 리뷰 재현). 그래서 출력 뒤에 표식
# 「/」를 붙여 받고(`$(realpath … && echo /)`) realpath 자신의 줄바꿈 하나와 표식만 뗀다(`${v%?/}`) -- 이름의 개행은 남는다.
# 경로 검증(domain.validate_relative_path)도 제어 문자를 받지 않는다 -- 이 셸 수정은 변조 행·옛 행까지 막는 두 번째 겹이다.
_PATH_CONTAINED_FN = (
    'dms_path_contained() { '
    'dms_p=$1; dms_r=$2; dms_rb=${dms_r%/}; '
    'case "$dms_p" in */|*/.|*/..|*//*|*/./*|*/../*) return 1;; esac; '
    'case "$dms_p" in "$dms_rb"|"$dms_rb"/*) ;; *) return 1;; esac; '
    'dms_real_root=$(realpath -e -- "$dms_r" && echo /) || return 1; dms_real_root=${dms_real_root%?/}; '
    'dms_q=$dms_p; '
    'while [ "$dms_q" != "$dms_rb" ] && [ ! -e "$dms_q" ] && [ ! -L "$dms_q" ]; do dms_q=${dms_q%/*}; done; '
    'if [ "$dms_q" = "$dms_rb" ]; then dms_want=$dms_real_root; '
    'else dms_want=${dms_real_root%/}/${dms_q#"$dms_rb"/}; fi; '
    'dms_real_q=$(realpath -e -- "$dms_q" && echo /) || return 1; dms_real_q=${dms_real_q%?/}; '
    '[ "$dms_real_q" = "$dms_want" ]; }; ')

# rm 대상($1, $R = managed_root). 대상 **자신**이 심링크면 drm 이 링크만 지운다(2026-10-28 사용자 결정 -- 10-27 의 「거부」를
# 뒤집어 dms-k8s 와 같다; 포크 7a3189c drm 은 대상을 lstat 하고 따라가지 않는다 -- 링크→디렉터리·파일·끊긴 링크·「link/」,
# --lite·--stat, root·비 root 실측). 그래서 봉쇄는 **부모**에 건다. 순서가 계약이다:
#   ① 대상 전체 문자열 검사 -- 끝 「/」「/.」「/..」와 「//」「/./」「/../」. 부모만 보면 이 검사가 빠져, 변조 행(stepper 는 DB 의
#      target 을 다시 검증하지 않는다) `…/x/..` 를 drm 이 글자 단위로 접어(mfu_path_strdup_abs_reduce_str) managed_root·상위를 지운다.
#   ② managed_root 자신(두 표기) -- 대상이 아니다.
#   ③ 부모 `${1%/*}` 의 봉쇄(dms_path_contained). `$(dirname …)` 은 끝 개행을 지워 다른 부모를 본다(위 함수 주석).
# 중간 성분 링크·managed_root 밖은 ③ 이 거부한다. 러너의 drm 직전 재확인(runner.rm_target_redirected)이 같은 순서의 미러다.
_RM_TARGET_REDIRECTED = 'echo DMS_PREFLIGHT_REASON=target_path_redirected; exit 1'
_RM_CONTAINMENT_CHECK = (
    'case "$1" in */|*/.|*/..|*//*|*/./*|*/../*) ' + _RM_TARGET_REDIRECTED + ';; esac; '
    'case "$1" in "$R"|"${R%/}") ' + _RM_TARGET_REDIRECTED + ';; esac; '
    'dms_path_contained "${1%/*}" "$R" || { ' + _RM_TARGET_REDIRECTED + '; }; ')
_SOURCE_CONTAINMENT_CHECK = (
    'dms_path_contained "$S" "$SR" || { echo DMS_PREFLIGHT_REASON=source_path_redirected; exit 1; }; ')
_DEST_CONTAINMENT_CHECK = (
    'dms_path_contained "$D" "$DR" || { echo DMS_PREFLIGHT_REASON=destination_path_redirected; exit 1; }; ')


def _sync_roots(spec):
    """sync spec 의 (source_root, destination_root) -- stepper._build_spec 이 경로를 조합한 바로 그 managed_root 값. 없거나
    빈 값이면 ValueError -- 봉쇄 검사 없이 sync 를 내보내지 않는다(어댑터가 submit_failed 로 접는다, fail-closed)."""
    paths = spec.paths or {}
    roots = (paths.get("source_root"), paths.get("destination_root"))
    if not all(isinstance(r, str) and r != "" for r in roots):
        raise ValueError("sync spec without source_root/destination_root -- refusing to build an uncontained sync")
    return roots


# rm 대상 종류(러너 runner.target_kind 와 같은 값 -- 계약 테스트가 잇는다). "missing" = 미리보기 때 대상이 없었다(lstat ENOENT·
# ENOTDIR) -- 「지울 것이 없음」으로 확인한 요청이 실행 때 그 자리에 생긴 트리를 지우지 않게 이것도 묶는다(d194 리뷰).
RM_TARGET_KINDS = frozenset({"link", "dir", "file", "other", "missing"})


def _rm_managed_root(spec) -> str:
    """rm spec 의 managed_root(stepper._build_spec 이 paths 에 싣는다). 없거나 빈 값이면 ValueError -- 봉쇄 검사 없이 root
    drm 을 내보내지 않는다(어댑터가 submit_failed 로 접는다, fail-closed). 빌더는 입력을 믿지 않는다."""
    root = (spec.paths or {}).get("managed_root")
    if not isinstance(root, str) or root == "":
        raise ValueError("rm spec without managed_root -- refusing to build an uncontained drm")
    return root


def _preflight_script(spec, *, role=None):
    """(script, path_args) — 경로는 positional 파라미터로 넘겨 셸 인젝션을 원천 차단.

    role: nsync(소스/목적지가 disjoint 노드)는 한 노드에서 양쪽을 검사할 수 없다 —
    소스 노드엔 목적지가, 목적지 노드엔 소스가 마운트되지 않기 때문. role="source"는
    소스 읽기만, role="destination"은 목적지(타입 + 부모 쓰기)만 검사한다(각각 해당
    노드에서). role=None(dsync 코로케이션/scan/rm)은 한 파드에서 전부 검사.

    목적지 타입 검사(destination_not_directory)가 부모 쓰기 검사보다 **앞**인 이유
    (실증 d65): 목적지가 기존 일반 파일이면 부모 쓰기 검사는 통과해버려 sync 가
    실행까지 갔고, dsync 가 목적지 파일을 먼저 지운 뒤(`Removing 1 items`) 그
    자리에 디렉토리를 만들지 못해(mkdir errno=2) 실패했다 — 원본은 그대로인데
    목적지 파일만 사라진 순수 데이터 손실이다. 또 목적지가 파일이면 부모는 반드시
    존재하므로, 부모 검사를 먼저 두면 부모가 쓰기 불가일 때 진짜 원인(목적지가
    파일)이 사유에서 사라진다 — 타입을 먼저 봐야 더 정확한 사유가 나온다.
    `test ! -e "$2" || test -d "$2" || { ...; exit 1; }` 는 set -e 아래서도 안전하다:
    AND-OR 목록의 좌변 실패는 errexit 대상이 아니고, 전부 실패했을 때만 마지막
    블록이 명시적으로 exit 1 한다(기존 마커 관용구와 동일한 형태).

    목적지 권한 검사(2026-09-30 프로덕션 사고, _DEST_CHECK): 예전엔 목적지가 이미 있어도
    **부모**의 쓰기만 봐서, 부모가 쓰기 가능하면 남의 목적지도 통과시켜 실행 단계에서야
    실패했다. 이제 목적지가 있으면 **목적지 자체**를 먼저 본다: 쓰기·진입(-w -x) 불가면
    destination_not_writable, 비특권 실행이면 소유자가 실행 uid 인지까지(아니면
    destination_not_owned). 소유를 요구하는 이유(실측): dsync 는 소스 최상위의 권한·시각
    (특권이면 소유까지)을 **기존 목적지 디렉터리에 적용**한다 -- 남 소유면 비특권은
    chmod()/utime() EPERM 으로 데이터를 다 복사한 뒤 Failed(부분 복사)가 되고, root 는
    남의 디렉터리를 소스 소유로 덮어쓴다.
    부모 쓰기는 목적지가 **있어도** 본다(순서상 목적지 자체 다음): dsync(mpifileutils
    포크 dsync.c "Destination parent directory is not writable")가 목적지 존재와 무관하게
    부모 W_OK 를 요구하고, 실패하면 아무것도 복사하지 않은 채 **종료 코드 0** 으로 끝난다
    (rc 초기값 0 인 채 goto ERROR; dry-run 에선 경고만이라 미리보기는 멀쩡해 보인다).
    목적지가 있다고 부모 검사를 건너뛰면 "root 755 부모 아래 본인 디렉터리" sync 가 복사
    0건 Succeeded 로 끝난다(2026-09-30 d139 실증에서 잡음 -- 그 판에서 한때 건너뛰었다).
    실행 모드("user"/"root")는 경로와 같이 positional 로 넘긴다(셸 인젝션 차단 관례).

    rm(2026-10-21 리뷰, 2026-10-28 끝 성분 링크는 링크만 삭제): 부모 쓰기 다음에 대상 봉쇄(_RM_CONTAINMENT_CHECK -- 대상 문자열
    검사, managed_root 자신 거부, 부모의 managed_root 아래 경로 성분 어디에도 심링크 없음 -- _PATH_CONTAINED_FN)를 본다. 대상 자신이
    링크면 통과하고 drm 이 링크만 지운다. sync 는 각 쪽 첫 검사로 같은 봉쇄를 본다
    (source_path_redirected·destination_path_redirected).
    root 든 아니든, 단건이든 배치 자식이든, preflight·exec_preflight 모두 이 한 스크립트다(phase 무관) -- root 는 `test -w`
    가 늘 참이라 봉쇄가 유일한 검사다. 부모 쓰기가 먼저인 이유: 부모가 없으면 realpath -e 도 실패하는데, 그 경우의 사유는
    종전대로 parent_not_writable 이어야 한다(대상 오타를 「다른 곳을 가리킨다」로 말하지 않는다). managed_root 는 경로처럼
    positional 로 넘긴다($2)."""
    ap = _abs_paths(spec)
    mode = "root" if (spec.identity or {}).get("privileged") else "user"
    if spec.operation == "sync":
        # 경로 봉쇄(_PATH_CONTAINED_FN)가 각 쪽의 **첫** 검사다: 링크를 따라간 읽기·쓰기 검사가 먼저면 「읽을 수 없음」·「쓸 수
        # 없음」으로 진짜 원인(다른 곳을 가리킨다)이 가려진다. 없는 경로는 봉쇄를 통과하고(가장 깊은 상위를 본다) 뒤의
        # 종전 검사가 사유를 낸다(오타를 「다른 곳」으로 말하지 않는다).
        src_root, dst_root = _sync_roots(spec)
        if role == "source":
            script = ('set -e; S="$1"; SR="$2"; ' + _PATH_CONTAINED_FN + _SOURCE_CONTAINMENT_CHECK
                      + 'test -r "$S" || { echo DMS_PREFLIGHT_REASON=source_not_readable; exit 1; }; '
                      'echo DMS_PREFLIGHT_OK')
            return script, [ap["source"], src_root]
        if role == "destination":
            script = ('set -e; D="$1"; M="$2"; DR="$3"; ' + _PATH_CONTAINED_FN + _DEST_CONTAINMENT_CHECK
                      + _DEST_TYPE_CHECK + _DEST_CHECK + 'echo DMS_PREFLIGHT_OK')
            return script, [ap["destination"], mode, dst_root]
        script = ('set -e; S="$1"; D="$2"; M="$3"; SR="$4"; DR="$5"; ' + _PATH_CONTAINED_FN
                  + _SOURCE_CONTAINMENT_CHECK
                  + 'test -r "$S" || { echo DMS_PREFLIGHT_REASON=source_not_readable; exit 1; }; '
                  + _DEST_CONTAINMENT_CHECK + _DEST_TYPE_CHECK + _DEST_CHECK + 'echo DMS_PREFLIGHT_OK')
        return script, [ap["source"], ap["destination"], mode, src_root, dst_root]
    if spec.operation == "rm":
        script = ('set -e; R="$2"; '
                  'parent=${1%/*}; '
                  'test -w "$parent" || { echo DMS_PREFLIGHT_REASON=parent_not_writable; exit 1; }; '
                  + _PATH_CONTAINED_FN + _RM_CONTAINMENT_CHECK + 'echo DMS_PREFLIGHT_OK')
        return script, [ap["target"], _rm_managed_root(spec)]
    script = ('set -e; '
              'test -r "$1" || { echo DMS_PREFLIGHT_REASON=target_not_readable; exit 1; }; '
              'echo DMS_PREFLIGHT_OK')
    return script, [ap["target"]]


PREFLIGHT_REASON_MARKER = "DMS_PREFLIGHT_REASON="
# _preflight_script 가 낼 수 있는 사유의 **전수**. 스테퍼는 이 집합 밖 문자열을
# 잡 reason_code 로 쓰지 않는다 — 파드 로그는 신뢰 입력이 아니고(설계 §4), 매핑
# 없는 코드를 박으면 포탈이 원문 코드를 그대로 노출한다. 화이트리스트를 스크립트와
# 같은 파일에 두는 이유: 새 검사를 추가하면서 등록을 빠뜨리는 드리프트를 한 화면에서
# 막는다(계약 테스트가 스크립트 실물에서 마커를 추출해 이 집합과 대조한다). 여기에
# 코드를 추가하면 frontend/src/lib/reasonCodes.json 과 api.ts REASON_MESSAGES 도
# 같이 갱신해야 한다(양방향 계약 테스트). 2026-10-07 보조 그룹: identity_groups_not_applied
# (_SUPP_GIDS_SELF_CHECK)·artifact_base_group_writable(_ARTIFACT_BASE_NOT_WRITABLE_CHECK -- 같은 코드를
# 제어면 3홉·저장 검증도 낸다). 2026-10-21 rm 대상 봉쇄: target_path_redirected(_RM_CONTAINMENT_CHECK -- 같은 코드를
# 러너의 drm 직전 재확인도 낸다, EXECUTION_REASONS).
PREFLIGHT_REASONS = frozenset({
    "source_not_readable", "destination_not_directory",
    "destination_parent_not_writable", "destination_not_writable",
    "destination_not_owned", "parent_not_writable",
    "target_not_readable", "artifact_base_not_traversable",
    "identity_groups_not_applied", "artifact_base_group_writable",
    "target_path_redirected", "source_path_redirected", "destination_path_redirected"})


# 실행·미리보기(mpirun 을 돌리는 launcher) 실패의 사유 마커(2026-10-02). 러너(dms_job_runner.runner)가 워커
# 준비(IP 해석 + ssh)를 제한 시간 안에 못 끝내면 mpirun 없이 이 마커를 찍고 끝낸다 -- 예전엔 이름이 남은
# hostfile 로 mpirun 이 돌아 "Could not resolve hostname" rc 255 = 사유 없는 execution_failed 였다. 문법은
# preflight 마커와 같고(한 줄 접두), 승격은 화이트리스트로만(파드 로그는 신뢰 입력이 아니다). 러너는 dms 를
# import 하지 않아 같은 값을 따로 정의한다 -- tests/test_job_runner_runner.py 의 계약 테스트가 둘을 잇는다.
# 여기에 코드를 추가하면 frontend/src/lib/reasonCodes.json 과 api.ts REASON_MESSAGES 도 함께.
# 2026-10-07 보조 그룹: identity_groups_not_applied 는 러너가 아니라 **워커 셸**(_identity_materialize_stmt)이
# 찍는다 -- 실패 워커 파드 → PodFailed AbortJob → 어댑터가 launcher 와 Failed 파드 로그를 함께 읽어 승격한다.
# 러너 계약(WORKERS_UNREACHABLE ∈ 이 집합)은 부분집합이라 러너·잡 이미지는 바뀌지 않는다.
# 2026-10-21 rm 대상 봉쇄: target_path_redirected 는 러너가 drm(미리보기·실행) 직전에 preflight 와 같은 규칙으로 다시
# 봐서 찍는다(runner.rm_target_redirected, env DMS_JR_RM_ROOT -- _launcher_env). exec_preflight 파드와 vcjob 은 다른
# 파드라 그 사이(Volcano 대기 포함) 바뀐 심링크를 여기서 잡는다 -- 잡 이미지가 바뀐다.
EXECUTION_REASON_MARKER = "DMS_EXEC_REASON="
# 2026-10-27 sync 경로 봉쇄: source_path_redirected·destination_path_redirected 는 **워커 셸**이 sshd 앞에서 preflight 와
# 같은 셸 함수로 다시 봐서 찍는다(_worker_command_script -- identity_groups_not_applied 와 같은 승격 경로).
# 2026-10-27 d192 도구 결과 사유: 도구가 0 이 아닌 코드로 끝나면 **러너**가 도구 출력(summary v2 -- parsers.parse_tool_detail)
# 에서 사유를 정해 launcher 로그에 찍는다(runner.TOOL_FAILURE_REASONS 와 같은 집합 -- 계약 테스트가 잇는다). 미리보기·실행
# 실패 모두 _run_failure_reason 이 이 마커를 승격한다 -- 마커가 없으면 summary.json 의 reason(summary_failure_reason --
# 2026-12-09 F2), 그것도 없으면 execution_failed / preview_failed. 미리보기(dry-run) 실패는 tool_aborted 또는
# PREVIEW_ONLY_TOOL_REASONS(nsync 스캔 오류 preview_scan_incomplete -- dsync 는 walk 오류가 종료 코드를 바꾸지 않는다 · dsync
# 소스 링크 preview_source_link_unreadable)뿐이다: 나머지는 「반영·삭제했다」는 실행 문구라 아무것도 바뀌지 않은 미리보기엔
# 거짓이다. 규칙의 순서·조건은 runner._derive_reason 이 정의한다(docs/ARCHITECTURE.md 「도구 결과」 불릿).
# 2026-12-09 배치 사유 분석(dms-k8s 6149d550 이식): destination_full_attributes(dsync 실행 -- 공간 부족으로 속성만 못 맞춤)·
# preview_source_link_unreadable(dsync 미리보기 -- 목록을 만든 뒤 소스 링크를 읽지 못함)을 더했다. 제어면이 잡 이미지보다 먼저
# 알아야 한다(모르는 마커는 승격하지 못하고 execution_failed 로 접힌다) -- 러너 집합(runner.TOOL_FAILURE_REASONS)과 같은 커밋에서
# 바꾼다(tests/test_job_runner_tool_detail.py 의 등식 계약).
TOOL_FAILURE_REASONS = frozenset({"tool_aborted", "destination_full", "destination_read_only", "sync_stopped_max_errors",
                                  "sync_type_change_refused", "source_scan_incomplete", "sync_items_failed",
                                  "rm_items_failed", "preview_scan_incomplete", "destination_full_attributes",
                                  "preview_source_link_unreadable"})
# 미리보기에서만 정해지는 도구 사유(runner._derive_reason 의 dryrun 분기) -- 미리보기 실패가 받는 것은 tool_aborted + 이 둘뿐이다.
PREVIEW_ONLY_TOOL_REASONS = frozenset({"preview_scan_incomplete", "preview_source_link_unreadable"})
# 2026-10-28 rm 미리보기 종류 묶기: target_changed_since_preview 는 러너가 drm(실행) 직전 lstat 한 대상 종류(link·dir·file·other)가
# 미리보기 summary 의 target_kind(stepper → env DMS_JR_RM_EXPECT_KIND, _launcher_env)와 다르거나 대상이 없어졌을 때 mpirun 없이
# 찍는다 -- 「링크만 지운다」로 확인한 요청이 실행 때 디렉터리 트리를 지우지 않게(반대 방향도).
EXECUTION_REASONS = frozenset({"workers_unreachable", "identity_groups_not_applied", "target_path_redirected",
                               "source_path_redirected", "destination_path_redirected",
                               "target_changed_since_preview"}) | TOOL_FAILURE_REASONS


def _parse_marker(entries, marker, allowed):
    for entry in entries or ():
        log = entry[1]
        if log is None:
            continue
        for line in log.split("\n"):
            line = line.strip()
            if not line.startswith(marker):
                continue
            value = line[len(marker):].strip()
            if value in allowed:
                return value
    return None


# 도구(dsync·drm·nsync·dscan 포크 7a3189c -- c9fa2d9 의 지연 쓰기 실패도 rc 1)가 스스로 끝낼 때의 비0 종료 코드
# (summary_failure_reason -- main 의 rc = 1, MFU_ABORT(1)·MPI_Abort(MPI_COMM_WORLD, 1) → 1, MFU_ABORT(-1) → 255).
TOOL_EXIT_CODES = frozenset({1, 255})


def summary_failure_reason(summary, *, phase):
    """summary.json 의 도구 사유(러너가 마커와 **같은 값**으로 쓴다 -- runner._build_summary 의 reason) -> 코드 | None. 마커가 없을
    때만 쓰는 폴백이다(stepper._run_failure_reason -- 2026-12-09 배치 사유 분석 F2, dms-k8s 6149d550 이식: dms-ssc 프로덕션 배치의
    Failed 6건이 summary 에 도구 사유가 있는데도 execution_failed 였다. launcher 로그는 파드와 함께 사라질 수 있지만(PodGC·노드
    문제·읽기 예외) summary.json 은 공유 스토리지에 남는다 -- 내구성이 다르다).

    모두 참일 때만 코드: summary 가 dict 이고 detail_version == 2, returncode 가 도구 스스로 끝낸 코드(TOOL_EXIT_CODES -- 1 = dsync·
    drm·nsync 의 오류 종료·MFU_ABORT(1)·MPI_Abort(…, 1), 255 = MFU_ABORT(-1); mpirun 205(orted 연락 끊김 -- 인프라 중단, 2026-12-09
    반박 실험)·음수(신호)는 부분 출력에서 정한 사유라 믿지 않는다 -- 리뷰), reason 이 TOOL_FAILURE_REASONS,
    단계가 맞다(preview = dryrun is True 이고 tool_aborted 또는 미리보기 전용 사유 / execution = dryrun is False 이고 미리보기 전용
    사유가 아님). 봉쇄·워커 준비·ssc 고유 거부 사유(EXECUTION_REASONS 의 나머지)는 받지 않는다 -- 마커로만 온다: 러너의 도구 전
    거부(workers_unreachable·target_path_redirected·target_changed_since_preview -- runner.run_job 의 워커 준비 실패·6c rm 대상
    봉쇄·6d 종류 묶기)는 mpirun 없이 returncode null 인 3키 summary 만 쓰고, 워커 셸 마커(identity_groups_not_applied·source/
    destination_path_redirected -- _worker_command_script)는 셸이 summary 를 쓰지 않는다(그 실행의 summary 는 러너가 mpirun 결과로
    쓰므로 이 코드가 담기지 않는다). 층3 unknown tool 의 3키 rc 1(detail_version 없음)·runuser 실패(도구 출력이 없어 러너
    _derive_reason 이 None -- reason 키 없음)도 여기서 None 이다.

    신뢰(ssc 사실 -- dms-k8s 의 「launcher(root)가 root 전용 artifact base 에 덮어쓴다」는 ssc 에서 거짓이다): 러너는 도구를 잡 실행
    신원으로 돌리려고 phase 디렉터리를 그 신원에게 넘기고(runner.run_job 6b `chown -R uid:gid`), 컨트롤러의 summary 리더도 소유자
    uid ∈ {0, 잡 실행 uid}를 받는다(wiring.build_summary_reader → artifact_files.job_owner_uid = worker_pool.identity.uid → 봉쇄
    사슬). 실행 신원은 요청자와 다를 수 있다 -- 관리자가 owner_username 으로 다른 사용자 신원을 지정해 낸 요청은 그 사용자의 LDAP
    uid/gid 로 돈다(routes_requests.submit). 그래서 공유 FS 셸 접근이 있는 실행 신원 사용자는 그 잡의 summary.json 을 바꿔칠 수
    있다. 그래도 새 공격면은 없다: 받는 값은 화이트리스트(TOOL_FAILURE_REASONS) 안의 코드 하나라 최악이 그 summary 를 쓸 수 있는
    uid(잡 실행 신원 -- 관리자가 owner_username 으로 대신 낸 요청 포함)의 잡에 화이트리스트 안의 사유 문구가 붙는 것이고(권한·
    데이터·다른 uid 의 잡은 그대로 -- 다른 uid 소유 파일은 리더가 거부한다), 미리보기 지문·컨펌 게이트가 이미 같은 파일을 믿는다
    (그 uid 는 이미 같은 파일로 그 잡의 result_summary·미리보기 지문을 바꿀 수 있다).

    같은 이유로 모양이 틀린 값에 던지지 않는다: returncode 는 int 일 때만 집합과 대조한다(list·dict 는 해시가 안 돼 `in` 이
    TypeError -- 던지면 실패 종단이 run_once 의 step_error 루프에 매 틱 낀다; 1.0 같은 float 은 러너가 쓰지 않는 모양이다)."""
    if not isinstance(summary, dict) or summary.get("detail_version") != 2:
        return None
    rc = summary.get("returncode")
    if isinstance(rc, bool) or not isinstance(rc, int) or rc not in TOOL_EXIT_CODES:
        return None
    reason = summary.get("reason")
    if not isinstance(reason, str) or reason not in TOOL_FAILURE_REASONS:
        return None
    if phase == "preview":
        ok = summary.get("dryrun") is True and (reason == "tool_aborted" or reason in PREVIEW_ONLY_TOOL_REASONS)
    elif phase == "execution":
        ok = summary.get("dryrun") is False and reason not in PREVIEW_ONLY_TOOL_REASONS
    else:
        ok = False
    return reason if ok else None


def parse_execution_reason(entries):
    """launcher(와 실패 워커) 로그에서 실행 실패 사유를 뽑는다 -- 화이트리스트 밖이면 None
    (parse_preflight_reason 과 같은 계약: entries = read_log 의 [(pod, log|None, waiting_reason)])."""
    return _parse_marker(entries, EXECUTION_REASON_MARKER, EXECUTION_REASONS)


def parse_preflight_reason(entries):
    """preflight 파드 로그에서 사유 코드를 뽑는다 — 화이트리스트 밖이면 None.

    entries 는 어댑터 read_log 계약 그대로 [(pod, log|None, waiting_reason)] 다.
    로그 형식이 아니라 마커 관례 한 줄만 본다(build_watcher._marker_value 와 같은
    문법이라 운영자가 하나만 알면 된다). nsync 는 소스·목적지 파드가 따로라 항목이
    여럿이고 한쪽만 실패하는 것이 정상 경로다 — 전부 훑어 첫 유효 마커를 채택한다.
    log=None("얻을 수 없었다")과 ""(정상 빈 로그)는 여기선 똑같이 "마커 없음"이라
    None 을 돌려준다 — 사유를 지어내지 않고 호출자의 폴백으로 접힌다."""
    return _parse_marker(entries, PREFLIGHT_REASON_MARKER, PREFLIGHT_REASONS)


_PREFLIGHT_ROLE_SEG = {"source": "-src", "destination": "-dst"}


def build_preflight_pod(spec, *, job_image, namespace, volumes, node, role=None):
    ident = spec.identity or {}
    gids = _supplementary_gids(spec)
    script, path_args = _preflight_script(spec, role=role)
    # 접두 순서: 자격 자기검증(그룹이 있을 때) → 아티팩트 base 통과(_ARTIFACT_BASE_CHECK 주석) → (그룹이 있으면)
    # base other-x·쓰기 불가 → 경로 검사. base 검사가 경로 검사보다 **먼저**인 이유: base 가 막혀 있으면 경로를
    # 고쳐도 모든 비 root 잡이 죽는다(운영 설정 문제를 먼저 드러낸다). 그룹이 없으면 접두는 이 기능 이전과 같다.
    prefix = _SUPP_GIDS_SELF_CHECK if gids else ""
    if any(v.get("mountPath") == ARTIFACT_MOUNT for v in volumes):
        prefix += _ARTIFACT_BASE_CHECK
        if gids:
            prefix += _ARTIFACT_BASE_OTHER_X_CHECK + _ARTIFACT_BASE_NOT_WRITABLE_CHECK
    script = prefix + script
    role_seg = _PREFLIGHT_ROLE_SEG.get(role, "")
    container = {"name": "preflight", "image": job_image,
                 "command": ["sh", "-c", script, "sh", *path_args],
                 "securityContext": {"runAsUser": ident.get("uid", 0),
                                     "runAsGroup": ident.get("gid", 0)},
                 "volumeMounts": [{"name": v["name"], "mountPath": v["mountPath"],
                                   "mountPropagation": "HostToContainer"}
                                  for v in volumes]}
    if gids:
        # 자기검증용 기대값(셸은 env 로만 참조 -- 신원 값이 스크립트 문자열에 보간되지 않는다).
        container["env"] = [{"name": "DMS_JR_GID", "value": str(ident["gid"])},
                            {"name": "DMS_JR_SUPP_GIDS", "value": ",".join(str(g) for g in gids)}]
    pod_spec = {"restartPolicy": "Never",
                "terminationGracePeriodSeconds": TASK_TERMINATION_GRACE_SECONDS,
                "nodeSelector": {"kubernetes.io/hostname": node},
                "containers": [container],
                "volumes": _pod_volumes(volumes)}
    if gids:
        # **pod 수준만**: supplementalGroups 는 PodSecurityContext 필드라 컨테이너 securityContext 에 두면 apiserver
        # 가 조용히 버린다(그룹 없이 돌아 거짓 '읽을 수 없음'). supplementalGroupsPolicy 는 넣지 않는다(D8 -- Merge
        # 기본; 이미지 /etc/group 이 더하는 그룹은 위 자기검증이 같은 집합 비교로 잡는다).
        pod_spec["securityContext"] = {"supplementalGroups": list(gids)}
    if spec.timeout_seconds:
        pod_spec["activeDeadlineSeconds"] = spec.timeout_seconds
    return {
        "apiVersion": "v1", "kind": "Pod",
        # phase(+role) in the name: one job can run multiple preflight Pods -- the
        # initial (phase "preflight") and the post-confirm re-validation (phase
        # "exec_preflight"), and for nsync EACH of those splits into a source-node
        # and a destination-node Pod (role src/dst). Same job_id[:12]+node would
        # collide (create -> AlreadyExists), so scope the name by phase and role.
        # Underscores are illegal in a Pod name (DNS-1123) -> "exec_preflight"
        # must become "exec-preflight" or the create is rejected (submit_failed).
        "metadata": {"name": (f"dms-preflight-{spec.job_id[:12]}-"
                              f"{spec.phase.replace('_', '-')}{role_seg}-{node}")[:63],
                     "namespace": namespace,
                     "labels": {"dms.io/job-id": spec.job_id,
                                "dms.io/phase": spec.phase}},
        "spec": pod_spec}


def _build_nsync_job(spec, *, job_image, namespace, volumes, role_volumes):
    # 볼륨은 task 별이다(2026-10-22): 소스·목적지 노드가 disjoint 라 반대편 hostPath(type Directory)는 그 노드에
    # 없다 -- 모든 task 에 양쪽을 붙이면 FailedMount 로 gang 이 영원히 안 선다. volumes = 런처(아티팩트 base 만),
    # role_volumes["source"/"destination"] = 각 워커(자기 스토리지 + 아티팩트 base). 없으면 fail-closed.
    if not role_volumes or "source" not in role_volumes or "destination" not in role_volumes:
        raise ValueError("nsync job needs per-role volumes (source/destination)")
    src_volumes, dst_volumes = role_volumes["source"], role_volumes["destination"]
    src_nodes = spec.candidates["source"]
    dst_nodes = spec.candidates["destination"]
    env = _launcher_env(spec)
    env["DMS_JR_SOURCE_NODES"] = json.dumps(src_nodes)
    env["DMS_JR_DEST_NODES"] = json.dumps(dst_nodes)
    # 런처도 후보 노드(출발 ∪ 목적지) 안에 둔다(2026-10-02 노드 배치 제외): 예전엔 affinity 가 없어 아무 노드에나
    # 놓였다 -- 관리자가 배치에서 뺀(그러나 cordon 은 안 한) 노드에 런처가 앉을 수 있었다. primary 런처와 같은 규칙
    # (워커와 같은 노드에 함께 있어도 된다 -- 산개는 워커 task 끼리만).
    launcher_nodes = sorted(set(src_nodes) | set(dst_nodes))
    launcher = {"name": "launcher", "replicas": 1, "template": {"spec": {
        "restartPolicy": "Never",
        "affinity": _node_affinity(launcher_nodes) if launcher_nodes else {},
        "containers": [_container("launcher", job_image,
            ["/usr/local/bin/dms-job-runner"], env, volumes, resources=_launcher_resources())],
        "volumes": _pod_volumes(volumes)}}}
    src_worker = {"name": "source-worker", "replicas": len(src_nodes),
        "template": {
            "metadata": _worker_task_metadata(spec, "source-worker"),
            "spec": {"restartPolicy": "Never",
                "affinity": _worker_affinity(spec, "source-worker", src_nodes),
                "containers": [_worker_container("source-worker", job_image, spec, src_volumes, role="source")],
                "volumes": _pod_volumes(src_volumes)}}}
    dst_worker = {"name": "destination-worker", "replicas": len(dst_nodes),
        "template": {
            "metadata": _worker_task_metadata(spec, "destination-worker"),
            "spec": {"restartPolicy": "Never",
                "affinity": _worker_affinity(spec, "destination-worker", dst_nodes),
                "containers": [_worker_container("destination-worker", job_image, spec, dst_volumes,
                                                 role="destination")],
                "volumes": _pod_volumes(dst_volumes)}}}
    job_spec = {"schedulerName": "volcano", "queue": spec.queue,
                "minAvailable": len(src_nodes) + len(dst_nodes) + 1,
                "priorityClassName": spec.priority_class,
                "plugins": {"ssh": [], "svc": []},
                "policies": [{"event": "TaskCompleted", "action": "CompleteJob"},
                             {"event": "PodFailed", "action": "AbortJob"}],
                "tasks": [launcher, src_worker, dst_worker]}
    _apply_task_deadlines(spec, job_spec["tasks"])
    _apply_termination_grace(job_spec["tasks"])
    _apply_ttl(spec, job_spec)
    return {
        "apiVersion": "batch.volcano.sh/v1alpha1", "kind": "Job",
        "metadata": {"name": _job_name(spec), "namespace": namespace,
                     "labels": {"dms.io/job-id": spec.job_id,
                                "dms.io/phase": spec.phase, "dms.io/tool": spec.tool}},
        "spec": job_spec}


def build_volcano_job(spec, *, job_image, namespace, volumes, role_volumes=None):
    # nsync 는 role_volumes 가 필수다(_build_nsync_job) -- volumes 는 그 런처 몫. primary 잡은 volumes 하나를 모든 task 에.
    if "primary" not in spec.candidates:
        return _build_nsync_job(spec, job_image=job_image, namespace=namespace,
                                volumes=volumes, role_volumes=role_volumes)
    workers = _worker_count(spec)
    nodes = spec.candidates.get("primary", [])
    launcher = {
        "name": "launcher", "replicas": 1,
        "template": {"spec": {
            "restartPolicy": "Never",
            "affinity": _node_affinity(nodes) if nodes else {},
            "containers": [_container("launcher", job_image,
                ["/usr/local/bin/dms-job-runner"], _launcher_env(spec), volumes,
                resources=_launcher_resources())],
            "volumes": _pod_volumes(volumes)}}}
    worker = {
        "name": "worker", "replicas": workers,
        "template": {
            "metadata": _worker_task_metadata(spec, "worker"),
            "spec": {
                "restartPolicy": "Never",
                # nodes 가 비면(개발 스텁 경로) 산개할 대상이 없다 -- 기존과 같이 빈 dict
                "affinity": _worker_affinity(spec, "worker", nodes) if nodes else {},
                "containers": [_worker_container("worker", job_image, spec, volumes)],
                "volumes": _pod_volumes(volumes)}}}
    job_spec = {"schedulerName": "volcano", "queue": spec.queue,
                "minAvailable": workers + 1, "priorityClassName": spec.priority_class,
                "plugins": {"ssh": [], "svc": []},
                "policies": [{"event": "TaskCompleted", "action": "CompleteJob"},
                             {"event": "PodFailed", "action": "AbortJob"}],
                "tasks": [launcher, worker]}
    _apply_task_deadlines(spec, job_spec["tasks"])
    _apply_termination_grace(job_spec["tasks"])
    _apply_ttl(spec, job_spec)
    return {
        "apiVersion": "batch.volcano.sh/v1alpha1", "kind": "Job",
        "metadata": {"name": _job_name(spec), "namespace": namespace,
                     "labels": {"dms.io/job-id": spec.job_id,
                                "dms.io/phase": spec.phase, "dms.io/tool": spec.tool}},
        "spec": job_spec}
