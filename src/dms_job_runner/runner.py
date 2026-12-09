"""잡 파드 launcher에서 도는 오케스트레이션. 모든 I/O는 주입 — main()이 실제 구현을 넣는다.

도구 출력(2026-11-26 sync 진행률 설계 §1): mpirun 은 run_tool 로 돌린다 -- main 은 stream.run_streaming(Popen + 리더 스레드,
실행 중 stdout.log·stderr.log 이어쓰기, sync 는 progress.json), 시험은 생략(stream.compat(run) -- 주입 run 그대로). 진행·로그
쓰기 장치(sink)도 open_sink 로 주입한다(main 은 stream.ArtifactWriter.open, 생략하면 stream.TextSink 가 write_text 로 끝에 한
번씩) -- run_job 본문은 sink·tracker 를 부를 뿐 파일시스템을 직접 만지지 않는다. 진행 줄은 표시 전용이고(게이트·지문·통계·
사유에 쓰지 않는다), 도구 출력과 진행·sink 진단은 파드 로그로 흘리지 않는다(실패 꼬리 발췌만 9 가 정한 모양으로 -- 스테퍼가
파드 로그에서 사유 마커를 읽는다). 출력이 상한(파서 64 MiB·로그 앞 64 MiB + 끝 16 MiB)을 넘으면 「넘침 모드」(stream 모듈
docstring) -- 위치에 기대는 값은 모름으로 두고 summary 에 output_truncated 를 싣는다(_overflow_core·_overflow_detail)."""
import ipaddress
import json
import os
import sys

from . import progress, stream
from .commands import (
    getent_hosts_command, mpirun_command, nsync_role_map, passwd_line,
    ssh_key_copy_command, ssh_probe_command)
# 마커 상수와 경로 봉쇄 판정(규칙 하나 -- sync 두 쪽·PV scan·rm 대상)은 contain 모듈 하나(nsync rank 도 같은 판정을 부른다) --
# 이 모듈 이름으로도 그대로 쓴다.
from .contain import (  # noqa: F401 -- path_redirected·entry_redirected 는 재내보내기(테스트·문서가 runner 경로로 부른다)
    DETAIL_PREFIX, EXECUTION_REASON_MARKER, REDIRECT_LINES, TARGET_PATH_REDIRECTED, entry_redirected, first_blocked,
    parse_entries, path_redirected, report_lines, rm_target_redirected)
from .parsers import (abort_detail, count_lines, failure_samples, parse_aborted, parse_dsync_counts, parse_nsync_counts,
                      parse_rm_counts, parse_rm_dryrun_counts, parse_scan_counts, parse_sync_dryrun_counts,
                      parse_tool_detail)

# 워커 준비 대기(2026-10-02 프로덕션 간헐 실패 수리): 모든 워커가 "IP 로 풀리고 + 그 IP 로 ssh 가 되는" 상태가
# 될 때까지 기다리는 **전체** 제한 시간. 예전엔 getent 를 한 번만 하고 실패하면 DNS 이름을 그대로 hostfile 에
# 썼고(ssh 대기는 워커당 90회 시도 뒤 조용히 통과), mpirun 시점의 이름 조회가 한 번 더 실패하면 rc 255 로 잡이
# 죽었다. launcher 는 워커보다 먼저 Ready 가 되고 Volcano svc 서비스는 Ready 파드만 DNS 에 올린다(실측: 성공
# 잡의 hostfile 에도 이름이 섞여 있었다). 이미지 pull 이 느린 노드를 감안해 넉넉히 -- 넘기면 mpirun 없이 사유
# 마커를 남기고 끝낸다(WORKERS_UNREACHABLE).
WORKER_READY_TIMEOUT_SECONDS = 300
# 제어면(stepper)이 실행 실패 사유로 승격하는 마커 EXECUTION_REASON_MARKER(execution_manifests.EXECUTION_REASON_MARKER 와 같은
# 값 -- dms_job_runner 는 dms 를 import 하지 않는 독립 패키지라 contain 모듈에 중복 정의, 계약 테스트가 둘을 잇는다).
WORKERS_UNREACHABLE = "workers_unreachable"
# 경로 봉쇄 재확인(rm_target_redirected·contain.first_blocked)의 사유(target·source·destination_path_redirected)도 contain 모듈
# 값 -- preflight 마커와 같은 코드(execution_manifests 의 PREFLIGHT_REASONS·EXECUTION_REASONS 양쪽, 계약 테스트가 잇는다).
# 도구 결과 사유(2026-10-27 d192 spec §2, dms-k8s 이식 2026-10-28): 도구가 0 이 아닌 코드로 끝나면 summary v2 상세에서 사유를
# 정해 마커로 찍는다(_derive_reason). execution_manifests.TOOL_FAILURE_REASONS 와 같은 집합이어야 한다 -- 갈라지면 스테퍼가
# 승격하지 못하고 execution_failed 로 뭉갠다(tests/test_job_runner_tool_detail.py 계약 테스트가 잇는다). 봉쇄 사유와 달리
# contain 모듈에 두지 않는다: nsync rank(contain 을 python3 -m 으로 부른다)가 쓰지 않는 런처 전용 값이다.
TOOL_ABORTED = "tool_aborted"
DESTINATION_FULL = "destination_full"
DESTINATION_READ_ONLY = "destination_read_only"
SYNC_STOPPED_MAX_ERRORS = "sync_stopped_max_errors"
SYNC_TYPE_CHANGE_REFUSED = "sync_type_change_refused"
SOURCE_SCAN_INCOMPLETE = "source_scan_incomplete"
SYNC_ITEMS_FAILED = "sync_items_failed"
RM_ITEMS_FAILED = "rm_items_failed"
# 미리보기 전용: nsync 스캔 오류(소스·목적지 어느 쪽이든 -- nsync 는 delete 없이 쪽을 말하지 않는다)로 미리보기가 실패했다
# (아무것도 바뀌지 않았다 -- 실행 사유의 「반영됐습니다」 문구를 쓰지 않는다). dsync 는 walk 오류로 실패하지 않아 해당 없다.
PREVIEW_SCAN_INCOMPLETE = "preview_scan_incomplete"
# 2026-12-09 배치 사유 분석(실 배치 Failed 237건): dsync 실행이 공간 부족으로 **속성만**(소유자·권한·시각) 맞추지 못했다(복사·생성 실패
# 없음 -- _derive_reason 규칙 2a), dsync 미리보기가 목록을 만든 뒤 소스 링크를 읽지 못했다(미리보기 규칙 -- 사라졌거나 바뀌었을 수 있다).
DESTINATION_FULL_ATTRIBUTES = "destination_full_attributes"
PREVIEW_SOURCE_LINK_UNREADABLE = "preview_source_link_unreadable"
TOOL_FAILURE_REASONS = frozenset({TOOL_ABORTED, DESTINATION_FULL, DESTINATION_READ_ONLY, SYNC_STOPPED_MAX_ERRORS,
                                  SYNC_TYPE_CHANGE_REFUSED, SOURCE_SCAN_INCOMPLETE, SYNC_ITEMS_FAILED, RM_ITEMS_FAILED,
                                  PREVIEW_SCAN_INCOMPLETE, DESTINATION_FULL_ATTRIBUTES, PREVIEW_SOURCE_LINK_UNREADABLE})
# summary v2 표식 -- 이 키가 있으면 상세 키가 계산됐다(없으면 옛 잡·조기 종료·상세 파싱 실패: 핵심 3키뿐).
SUMMARY_DETAIL_VERSION = 2
# 실패 시 launcher 로그(포탈 「실행 로그」·진단 박제)에 남기는 도구 출력 꼬리. 도구 출력은 stdout.log/stderr.log 파일에만
# 있어(MFU_LOG 는 stdout) 포탈의 실패 지점 로그(파드 로그)에 원인이 보이지 않았다(포탈 괴리 [19]). 줄마다 "  | " 를 붙여
# 어떤 줄도 마커로 시작하지 못하게 하고(_parse_marker 는 strip 뒤 startswith -- 7b 의 rank 마커 끌어올리기도 줄 **전체**
# 비교라 꼬리 줄에 걸리지 않는다), 한 줄은 512자로 자른다.
# 바이트 상한(d192 리뷰 runner-5): 줄 수만 묶으면 80줄 × 512자(한글이면 ×3 바이트)가 수십 KB 라, 파드가 사라진 뒤 포탈이 보여
# 주는 박제(stepper._diag_entry -- 파드 로그의 마지막 DIAG_TAIL_BYTES=16 KiB)가 발췌 한가운데서 시작해 사유 마커·
# DMS_JR_WORKER_READY 줄(느린 워커 진단)을 통째로 잃었다. 마커 포함 글 전체를 UTF-8 10 KiB 안에 두고(남는 6 KiB 가 앞의
# launcher 줄 몫), 최신 줄을 남긴다. stderr 는 작은 몫(2 KiB -- MPI 중단 배너·ABORT 줄은 짧다), 나머지는 stdout 이다.
TOOL_OUTPUT_STDOUT_LINES = 80
TOOL_OUTPUT_STDERR_LINES = 20
TOOL_OUTPUT_LINE_MAX = 512
TOOL_OUTPUT_PREFIX = "  | "
TOOL_OUTPUT_MAX_BYTES = 10 * 1024
TOOL_OUTPUT_STDERR_BYTES = 2 * 1024
# 머리 줄("DMS_JR_TOOL_OUTPUT (stdout.log 마지막 80줄)" ≈ 48 바이트) 하나의 예약 -- 줄 수 자릿수가 바뀌어도 넘지 않게 넉넉히.
_TOOL_OUTPUT_HEADER_RESERVE = 64
# 출력을 파싱하는 도구(-q 면 아무것도 찍지 않는다 -- 상세 모름). dscan 의 개수는 리포트 파일에서 온다.
_LOG_PARSED_TOOLS = ("dsync", "nsync", "drm")
_SYNC_TOOLS = ("dsync", "nsync")

# 슬라이스 24 §2.1 층3: 러너가 exec 할 수 있는 도구의 최종 allowlist.
# dms 패키지의 config.AGENT_TOOL_NAMES 와 같은 값이어야 하지만 dms_job_runner 는
# dms 를 import 하지 않는 독립 패키지(잡 이미지에 단독 설치)라 여기 중복 정의한다
# -- 동일성은 tests/test_job_runner_runner.py 의 계약 테스트가 강제한다.
# rank.sh 가 `exec {tool}` 이라 명령 이름 자체가 tool 값이다: 층1(스테퍼)·층2
# (tool_argv)가 뚫려도 -- 이미 제출된 매니페스트/env 의 사후 변조까지 포함해 --
# 이 층만은 실행을 막는다.
ALLOWED_TOOLS = ("dscan", "dsync", "nsync", "drm")


def run_job(env, *, run, write_text, read_text, sleep, wait_hostfile,
            make_executable=lambda path: None, clock=None, run_tool=None, open_sink=None) -> int:
    username = env["DMS_JR_USERNAME"]
    uid = int(env["DMS_JR_UID"])
    gid = int(env["DMS_JR_GID"])
    home = f"/tmp/dms-home-{uid}"
    artifact_dir = env["DMS_JR_ARTIFACT_DIR"]
    process_count = int(env["DMS_JR_PROCESS_COUNT"])
    procs_per_node = max(1, int(env.get("DMS_JR_PROCESSES_PER_NODE", process_count)))
    argv = json.loads(env["DMS_JR_ARGV"])
    tool = env["DMS_JR_TOOL"]

    if tool not in ALLOWED_TOOLS:
        # exec 은 물론 어떤 부작용(passwd 물질화·ssh 키 복사·chown)도 시작하기
        # 전에 끊는다. 마커는 grep 가능한 한 단어 -- 층3 발동 자체가 층1·2 가
        # 뚫렸다는 조사 신호다(설계 §4). summary 는 3키 계약 유지: 모름은 null.
        print(f"DMS_JR_UNKNOWN_TOOL tool={tool!r} allowed={ALLOWED_TOOLS}",
              file=sys.stderr)
        write_text(f"{artifact_dir}/summary.json",
                   json.dumps({"returncode": 1, "files": None, "bytes": None}))
        return 1

    # 0. 진행·로그 장치(설계 §1.5) -- 순수 계산만 앞당기고(단계·quiet 판정, 가상 시계), sink 를 연다(주입 -- run_job 본문은
    #    파일시스템을 만지지 않는다). sync 는 첫 스냅숏 workers 를 바로 쓴다: 실행 단계는 Volcano RUNNING 이 관측된 뒤에만
    #    화면에서 「진행 중」이 되므로 그때 launcher 는 이미 떠 있다 -- 워커 준비 대기(최대 300초) 동안 화면이 「진행 정보
    #    없음」을 보이지 않게. 이 경로 뒤의 조기 종료(워커 미준비·봉쇄)는 sink 를 닫지 않는다 -- 잡은 곧 종단이라 화면이 묻지
    #    않고, 로그 파일은 mpirun 시작 때만 만든다(빈 stdout.log 칩이 생기지 않는다).
    dryrun = "--dryrun" in argv
    quiet = "--quiet" in argv or "-q" in argv
    if clock is None:
        clock = _VirtualClock(sleep)
        sleep = clock.sleep
    sink = _open_sink(open_sink, write_text, artifact_dir)
    tracker = _new_tracker(tool, dryrun, quiet, clock)
    stream.publish(sink, tracker, phase="workers")

    # 1. identity 물질화 (launcher 자신의 /etc/passwd)
    write_text("/etc/passwd", passwd_line(username, uid, gid, home) + "\n", append=True)

    # 2. launcher의 /root/.ssh(Volcano ssh 플러그인이 물질화)를 요청자 home으로 복사.
    #    mpirun을 runuser로 실행해 SSH 나갈 때 요청자 home의 클라이언트 키가 필요.
    run(ssh_key_copy_command(home, uid, gid))

    # 3. hostfile 대기 — nsync는 source/destination 두 role을 각각 기다린다(순서
    #    보존: source 먼저 -> rank 0..N-1, destination 다음 -> role_map과 일치해야 함).
    if tool == "nsync":
        src_hosts, _ = wait_hostfile("source")
        dst_hosts, _ = wait_hostfile("destination")
        ordered_hosts = [*src_hosts, *dst_hosts]
    else:
        ordered_hosts, _ = wait_hostfile()

    # 4~5. 워커 준비 대기: 원시 호스트명(Volcano svc 의 <pod>.<svc>)을 getent 로 **IP 가 나올 때까지** 풀고, 그
    #    IP 로 ssh 가 될 때까지 기다린다(전체 제한 WORKER_READY_TIMEOUT_SECONDS). hostfile 에는 **IP 만** 쓴다 --
    #    mpirun(orted 기동 ssh) 시점에 DNS 를 전혀 쓰지 않는다. 제한 안에 준비되지 않으면 mpirun 을 돌리지 않고
    #    사유 마커(stepper 가 workers_unreachable 로 승격)와 summary 를 남기고 끝낸다 -- 예전처럼 이름을 남긴 채
    #    진행해 "Could not resolve hostname" rc 255 로 죽게 두지 않는다. (시계를 주입하지 않았을 때의 가상 시계는 0 단계에서
    #    앞당겨 만들었다.)
    ips, problem = _wait_workers_ready(ordered_hosts, run=run, sleep=sleep, clock=clock,
                                       timeout=_ready_timeout(env))
    if problem is not None:
        host, stage, waited = problem
        lines = (f"{EXECUTION_REASON_MARKER}{WORKERS_UNREACHABLE}\n"
                 f"DMS_JR_WORKER_UNREACHABLE host={host} stage={stage} waited={waited}s "
                 f"ready={len(ips)}/{len(ordered_hosts)}\n")
        sys.stdout.write(lines)
        sys.stdout.flush()
        write_text(f"{artifact_dir}/stderr.log", lines)
        # 도구는 실행되지 않았다 -- returncode 는 모름(null), 3키 계약은 유지(설계 §2.3).
        write_text(f"{artifact_dir}/summary.json",
                   json.dumps({"returncode": None, "files": None, "bytes": None}))
        return 1
    hostfile_path = f"{artifact_dir}/mpi-hostfile"
    write_text(hostfile_path,
              "".join(f"{ip} slots={procs_per_node}\n" for ip in ips))

    # 6. rank script — scan은 리포트 경로 치환, nsync는 role-map 인자를 삽입.
    #    role_map은 계획 시점의 소스/목적지 노드 수(DMS_JR_SOURCE_NODES/DEST_NODES,
    #    execution_manifests._build_nsync_job이 채움)로 결정론적으로 계산된다 —
    #    개수만 필요하므로 hostfile의 실제 SSH 호스트명과 무관하다(commands.nsync_role_map).
    report_path = _scan_report_path(artifact_dir)
    rendered = [report_path if a == "$DMS_SCAN_REPORT" else a for a in argv]
    rank_check = ""
    if tool == "nsync":
        src_nodes = json.loads(env.get("DMS_JR_SOURCE_NODES", "[]"))
        dst_nodes = json.loads(env.get("DMS_JR_DEST_NODES", "[]"))
        role_map = nsync_role_map(src_nodes, dst_nodes, slots_per_host=procs_per_node)
        rendered = ["--role-mode", "map", "--role-map", role_map, *rendered]
        # 6e. 경로 봉쇄 재확인(nsync -- 2026-10-28 부터 PV·직접 경로 공통) -- 각 rank 가 도구 exec 직전에 자기 역할 쪽만 본다
        #     (dms_job_runner.contain docstring). 소스 rank 수는 role_map 과 같은 식(소스 노드 수 × 노드당 slot). 값은 전부 따옴표로
        #     묶은 인자다. 키 부재 = 이 검사 전의 제어면(sync 는 이제 늘 싣는다) -- 종전대로.
        if "DMS_JR_CONTAIN" in env:
            rank_check = (f"python3 -m dms_job_runner.contain {len(src_nodes) * procs_per_node} "
                          f"{_shquote(env['DMS_JR_CONTAIN'])} || exit 1\n")
    rank_body = " ".join(_shquote(a) for a in [tool, *rendered])
    rank_path = f"{artifact_dir}/rank.sh"
    write_text(rank_path, f"#!/bin/sh\n{rank_check}exec {rank_body}\n")
    make_executable(rank_path)

    # 6b. mpirun은 runuser로 요청자 신원으로 도구를 돌린다. 도구(dscan/dsync/…)가
    #     결과 파일(dscan-report.json 등)을 execution 디렉터리에 직접 쓰므로, root가
    #     만든 이 디렉터리를 요청자 소유로 넘겨야 쓰기가 가능하다(안 그러면 도구가
    #     "Failed to write output file"로 실패). 이후 summary/로그는 root가 다시 써도
    #     되고(권한 무시), world-readable이라 컨트롤러 read_summary가 읽을 수 있다.
    run(["chown", "-R", f"{uid}:{gid}", artifact_dir])

    # 6c. rm 대상 봉쇄 재확인(rm_target_redirected docstring) -- mpirun 바로 앞(워커 준비 대기 뒤)이라 가장 늦은 자리다.
    #     env 키 부재 = 이 검사 전의 제어면이 만든 매니페스트(롤링 업그레이드) -- 그 제어면의 preflight 도 보지 않았으니
    #     종전대로 둔다. 키가 있으면(빈 값 포함) 판정한다.
    # 6d. 경로 봉쇄 재확인(dms_job_runner.contain docstring) -- dsync 는 런처가 여기서 두 쪽을(PV·직접 경로 공통, 2026-10-28 --
    #     런처는 primary 볼륨으로 데이터 경로를 마운트한다), dscan 은 PV 대상만(직접 경로 scan 은 키가 없다), nsync 는 6e 의 rank 가
    #     자기 쪽을. 사유는 쪽별(source·destination·target_path_redirected). env 키 부재 = 봉쇄 대상이 아닌 잡 또는 이 검사 전의
    #     제어면 -- 종전대로 둔다. 모양이 틀리면 막는다(fail-closed).
    if tool in ("dsync", "dscan") and "DMS_JR_CONTAIN" in env:
        try:
            bad = first_blocked(parse_entries(env["DMS_JR_CONTAIN"]))
        except (ValueError, TypeError):
            bad = ("?", "?", "?", "?")
        if bad is not None:
            lines = report_lines(bad)
            sys.stdout.write(lines)
            sys.stdout.flush()
            write_text(f"{artifact_dir}/stderr.log", lines)
            write_text(f"{artifact_dir}/summary.json",
                       json.dumps({"returncode": None, "files": None, "bytes": None}))
            return 1
    if tool == "drm" and "DMS_JR_RM_ROOT" in env:
        target = argv[-1] if argv else None
        if rm_target_redirected(target, env["DMS_JR_RM_ROOT"]):
            lines = (f"{EXECUTION_REASON_MARKER}{TARGET_PATH_REDIRECTED}\n"
                     f"DMS_JR_RM_TARGET_REDIRECTED target={target!r} root={env['DMS_JR_RM_ROOT']!r}\n")
            sys.stdout.write(lines)
            sys.stdout.flush()
            write_text(f"{artifact_dir}/stderr.log", lines)
            # 도구는 실행되지 않았다 -- returncode 는 모름(null), 3키 계약 유지(워커 준비 실패와 같은 모양).
            write_text(f"{artifact_dir}/summary.json",
                       json.dumps({"returncode": None, "files": None, "bytes": None}))
            return 1

    # 7. mpirun — runuser로 요청자 신원, OMPI env + -x 전파(commands.mpirun_command). run_tool 이 출력을 스트리밍으로 받아
    #    stdout.log·stderr.log 를 실행 중에 이어 쓰고(앞 64 MiB + 끝 16 MiB + GAP 표식), sync 는 progress.json 을 갱신한다
    #    (stream 모듈 docstring -- 리더 스레드는 daemon·fail-soft, 도구가 우리 I/O 때문에 멈추지 않는다). stdout·stderr 는
    #    파서 입력이다: 결합 메모리 64 MiB 이하면 지금과 같은 문자열, 넘치면 넘침 모드(capture.overflow).
    capture = (run_tool or stream.compat(run))(
        mpirun_command(process_count=process_count, hostfile=hostfile_path, username=username, rank_script=rank_path),
        sink=sink, tracker=tracker, clock=clock)
    stdout, stderr = capture.stdout, capture.stderr

    # 7b. nsync rank 의 봉쇄 마커(6e) 끌어올리기 -- rank 출력은 mpirun 이 런처로 모을 뿐 파드 로그에 찍히지 않는다. stepper 는
    #     런처 파드 로그에서 마커를 읽으므로(parse_execution_reason) 여기서 다시 찍는다. 도구는 데이터를 만지기 전에 끊겼다 --
    #     returncode 는 모름(null), 3키 계약 유지(6c·6d 와 같은 모양).
    #     줄 **전체**가 마커여야 하고 mpirun 이 실패해야 한다(rank 는 마커를 찍고 exit 1) -- 경로 이름에 마커 글자가 든 정상 nsync
    #     (도구가 「Requested target: …」 등으로 경로를 찍는다)를 봉쇄로 오인하지 않게(2차 리뷰). 두 쪽 rank 가 다 막혔으면 마커가
    #     둘이다 -- 나온 순서대로 다시 찍고 stepper 는 첫 줄을 쓴다.
    #     8(summary v2)·9(도구 결과 사유·꼬리)보다 **앞**이어야 한다(d192 이식 2026-10-28): 봉쇄로 끊긴 실행은 도구 결과가 아니라
    #     「도구 시작 전 거부」다 -- 뒤에 두면 rc≠0 이라 9 가 도구 사유(sync_items_failed 등)를 마커 앞에 찍어 첫 마커를 빼앗는다.
    #     줄은 목록이 아니라 같은 뜻의 생성기로 본다(_stripped_lines -- 64 MiB 머리에서 수십만 str 목록을 만들지 않는다).
    if tool == "nsync" and "DMS_JR_CONTAIN" in env and capture.returncode != 0:
        markers = list(dict.fromkeys(ln for ln in _stripped_lines(stdout, stderr) if ln in REDIRECT_LINES))
        if markers:
            details = list(dict.fromkeys(ln for ln in _stripped_lines(stdout, stderr)
                                         if ln.startswith(f"{DETAIL_PREFIX} ")))[:4]
            sys.stdout.write("".join(f"{ln}\n" for ln in [*markers, *details]))
            sys.stdout.flush()
            write_text(f"{artifact_dir}/summary.json",
                       json.dumps({"returncode": None, "files": None, "bytes": None}))
            return 1

    # 8. summary — 도구별 파싱(설계 §3, d192 summary v2). preview/execution 공통 계약(핵심 3키 + 상세 키)이되,
    #    dsync·drm --dryrun 은 복사·삭제 요약을 찍지 않아 walk 항목 수로 대신한다(parsers
    #    .parse_sync_dryrun_counts·parse_rm_dryrun_counts). 제어면은 이 사본을 preview_summary 로 저장하고
    #    지문도 이 객체의 해시다(2026-09-17) -- null 이면 지문이 상수가 된다.
    #    summary.json 3키 계약·returncode 의 뜻(proc.wait() -- 신호면 음수)은 스트리밍 전과 같다. 넘쳤을 때만 output_truncated.
    summary = _build_summary(tool, stdout, capture.returncode, artifact_dir, dryrun=dryrun, quiet=quiet, stderr=stderr,
                             overflow=capture.overflow)
    write_text(f"{artifact_dir}/summary.json", json.dumps(summary))

    # 9. 도구 실패(d192 spec §2): 사유 마커를 **먼저**(mpirun 뒤 첫 출력), 이어서 도구 출력 꼬리를 launcher 로그에 남긴다.
    #    summary.json 을 쓴 **뒤**라 여기서 무엇이 잘못돼도 결과는 이미 남았다. 꼬리의 원천은 capture 의 echo(넘치지 않으면
    #    출력의 마지막 4 MiB -- 마지막 80줄만 쓰므로 결과가 같다, 넘치면 마지막 256줄 링).
    if capture.returncode != 0:
        _emit(_tool_failure_report(summary.get("reason"), capture.stdout_echo, capture.stderr_echo))
    return capture.returncode


def _open_sink(open_sink, write_text, artifact_dir):
    """진행·로그 sink(설계 D10). 생략 = compat TextSink(write_text 로 끝에 한 번씩). 팩토리 계약은 「예외 없음」이고 이것은 2차
    방어다 -- 실패하면 NullSink(잡은 계속, 기록만 없다)."""
    if open_sink is None:
        return stream.TextSink(write_text, artifact_dir)
    try:
        sink = open_sink(artifact_dir)
    except Exception:  # noqa: BLE001 -- 진행·로그 기록이 잡을 죽이지 않는다(T5)
        return stream.NullSink()
    return sink if sink is not None else stream.NullSink()


def _new_tracker(tool, dryrun, quiet, clock):
    """sync 도구만 진행률을 쓴다(dscan·drm 은 없음 -- BACKLOG). 만들지 못하면 None(진행 기록 없음)."""
    if tool not in _SYNC_TOOLS:
        return None
    try:
        return progress.Tracker(tool, dryrun=dryrun, quiet=quiet, clock=clock)
    except Exception:  # noqa: BLE001 -- T5
        return None


def _stripped_lines(*texts):
    """f"{a}\\n{b}".split("\\n") 의 각 줄 strip 과 같은 순서·같은 값을 목록 없이(7b). 줄 경계는 "\\n" 하나다."""
    for text in texts:
        start = 0
        while True:
            nl = text.find("\n", start)
            if nl < 0:
                yield text[start:].strip()
                break
            yield text[start:nl].strip()
            start = nl + 1


def _tool_failure_report(reason, stdout, stderr):
    """도구가 비 0 으로 끝났을 때 launcher stdout 에 쓸 글: 사유 마커(있을 때만, 첫 줄) + stdout·stderr 꼬리.

    마커는 이 러너가 정한 화이트리스트 값만이다 -- 도구 출력은 줄마다 "  | " 접두라 strip 뒤에도 마커로 시작할 수 없다
    (execution_manifests._parse_marker). splitlines 로 \\r·\\x0b 같은 다른 줄 끝도 나눠 각 조각에 접두를 붙인다.
    글 전체(마커·머리 줄 포함)는 UTF-8 TOOL_OUTPUT_MAX_BYTES 이하다(위 상수 주석) -- 줄 수 상한 안에서 최신 줄부터 담는다."""
    marker = [f"{EXECUTION_REASON_MARKER}{reason}"] if reason in TOOL_FAILURE_REASONS else []
    err_tail = _echo_tail(stderr, TOOL_OUTPUT_STDERR_LINES, TOOL_OUTPUT_STDERR_BYTES)
    used = sum(_utf8_len(line) + 1 for line in marker) + sum(_utf8_len(line) + 1 for line in err_tail)
    used += _TOOL_OUTPUT_HEADER_RESERVE * (2 if err_tail else 1)
    out_tail = _echo_tail(stdout, TOOL_OUTPUT_STDOUT_LINES, TOOL_OUTPUT_MAX_BYTES - used)
    lines = [*marker, f"DMS_JR_TOOL_OUTPUT (stdout.log 마지막 {len(out_tail)}줄)", *out_tail]
    if err_tail:
        lines.append(f"DMS_JR_TOOL_OUTPUT (stderr.log 마지막 {len(err_tail)}줄)")
        lines.extend(err_tail)
    return "\n".join(lines) + "\n"


def _utf8_len(text):
    # 도구 출력은 _subprocess_run 의 replace 디코드라 서로게이트가 없다 -- 그래도 길이 재기가 러너를 죽이지 않게.
    return len(text.encode("utf-8", "replace"))


def _echo_tail(text, max_lines, max_bytes):
    """text 의 마지막 max_lines 줄 중 뒤에서부터(최신부터) 접두·512자 자르기를 한 echo 줄을 max_bytes(줄바꿈 포함) 안에서
    담는다 -- 넘치는 줄에서 멈춘다(사이를 건너뛰지 않는다: 남는 것은 늘 연속한 꼬리다). 반환은 원래 순서."""
    kept = []
    budget = max_bytes
    for line in reversed((text or "").splitlines()[-max_lines:]):
        echoed = TOOL_OUTPUT_PREFIX + line[:TOOL_OUTPUT_LINE_MAX]
        cost = _utf8_len(echoed) + 1
        if cost > budget:
            break
        kept.append(echoed)
        budget -= cost
    kept.reverse()
    return kept


def _emit(text):
    """launcher stdout 에 쓴다(파드 로그). 컨테이너 로케일이 ASCII 여도 죽지 않는다 -- 도구 출력에는 replace 문자(U+FFFD)와
    한글 이름이 섞이고, 여기서 UnicodeEncodeError 가 나면 러너가 rc 대신 트레이스백으로 끝난다. 실패해도 잡 결과(summary·
    rc)는 이미 정해졌으니 삼킨다."""
    try:
        try:
            sys.stdout.write(text)
        except UnicodeEncodeError:
            sys.stdout.write(text.encode("ascii", "backslashreplace").decode("ascii"))
        sys.stdout.flush()
    except Exception:  # noqa: BLE001 -- 진단 출력이 잡 결과를 바꾸지 않는다
        pass


def _scan_report_path(artifact_dir):
    # 도구에 주는 경로($DMS_SCAN_REPORT)와 summary가 읽는 경로는 반드시 같은 식이어야
    # 한다 -- 리터럴이 두 곳에 갈라지면 한쪽만 바뀌어도 테스트는 초록인 채 프로덕션
    # scan 카운트가 조용히 null이 된다(리뷰 M7 뮤테이션).
    return f"{artifact_dir}/dscan-report.json"


class _VirtualClock:
    """시계를 주입하지 않은 호출(테스트)용 -- sleep 한 만큼만 시간이 흐른다. 실제 실행(main)은 time.monotonic
    을 넘긴다: getent·ssh 시도 자체가 수 초씩 걸릴 수 있어(DNS 타임아웃, ConnectTimeout) 실제 경과를 재야 한다."""

    def __init__(self, sleep):
        self._sleep = sleep
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self._sleep(seconds)
        self.now += seconds


def _ready_timeout(env):
    """DMS_JR_WORKER_READY_TIMEOUT_SECONDS 로 덮어쓸 수 있다(양의 정수만, 그 밖은 기본값)."""
    raw = env.get("DMS_JR_WORKER_READY_TIMEOUT_SECONDS")
    try:
        value = int(raw) if raw is not None else WORKER_READY_TIMEOUT_SECONDS
    except ValueError:
        return WORKER_READY_TIMEOUT_SECONDS
    return value if value > 0 else WORKER_READY_TIMEOUT_SECONDS


def _getent_ip(host, *, run):
    """getent hosts 의 첫 칸이 IP 면 그 IP, 아니면 None(못 풂). 이름을 IP 대신 돌려주지 않는다."""
    proc = run(getent_hosts_command(host))
    if getattr(proc, "returncode", 1) != 0:
        return None
    parts = (getattr(proc, "stdout", "") or "").split()
    if not parts:
        return None
    try:
        return str(ipaddress.ip_address(parts[0]))
    except ValueError:
        return None


def _wait_workers_ready(hosts, *, run, sleep, clock, timeout):
    """호스트마다 IP 로 풀릴 때까지(getent), 그 IP 로 ssh 가 될 때까지 재시도한다. 제한 시간은 전체 공유.

    반환 (ips, None) = 전원 준비(호스트 순서 보존 -- nsync 의 rank 순서가 이 순서다), 또는 (지금까지의 ips,
    (host, stage, waited초)) = 제한 초과. stage 는 "resolve"(IP 를 못 받음) | "ssh"(IP 는 있는데 접속 불가).
    한 번 받은 IP 는 다시 풀지 않는다(파드 IP 는 파드 수명 동안 고정)."""
    start = clock()
    deadline = start + timeout
    ips = []
    for host in hosts:
        ip = None
        while True:
            if ip is None:
                ip = _getent_ip(host, run=run)
            if ip is not None and getattr(run(ssh_probe_command(ip)), "returncode", 1) == 0:
                break
            if clock() >= deadline:
                return ips, (host, "resolve" if ip is None else "ssh", int(clock() - start))
            sleep(1)
        ips.append(ip)
        # launcher 로그에 남는다(실패 박제 시 진단) -- 어느 워커가 얼마나 늦었는지.
        print(f"DMS_JR_WORKER_READY host={host} ip={ip} waited={int(clock() - start)}s", flush=True)
    return ips, None


def _build_summary(tool, stdout, returncode, artifact_dir, dryrun=False, quiet=False, stderr="", overflow=None):
    """summary.json v2(2026-10-27 d192 spec §1) = 핵심 3키 {"returncode", "files", "bytes"}(모르면 null, 설계 §2.3) +
    머리 키 {"detail_version": 2, "tool", "dryrun", "quiet"(참일 때만)} + 상세 키(parsers.parse_tool_detail -- 찾은 것만)
    + "reason"(returncode 가 0 이 아닐 때 _derive_reason 이 정한 경우만). 전부 숫자·참거짓·짧은 ASCII 이고 도구 문자열은
    failure_samples[].path 하나(256자) -- json.dumps 기본 ensure_ascii 라 파일은 ASCII 다(제어면 read 는 strict UTF-8).

    files/bytes 의 뜻은 도구·단계별이다(parsers 모듈 docstring 표): 특히 nsync 실행은 이제 계획 합이 아니라 실제로 반영된
    합(Completed), dsync 실행은 최종 블록의 만든 항목 − 데이터 복사 실패(중단·최종 블록 없음이면 모름), drm 실행은 실제로 지운
    수 -- 통계(sync·rm 합계)의 출처다. 상세의 밑줄 머리 키(사유 판정 근거)는 싣지 않는다.

    파싱이 잡을 죽이는 경로는 없다(설계 §4): 개수 파싱의 어떤 예외든 files/bytes 를 null 로 강등하고, 상세 파싱이 실패하면
    핵심 3키만 쓴다(detail_version 없음 = 상세를 계산하지 못했다 -- reason 도 없다). 제어면 _as_count(bool·비int·음수
    거부)가 2차 방어로 이미 배포되어 있다(d24). 파싱 규칙이 없는 도구(allowlist 밖 -- run_job 은 거기까지 오지 않는다)는
    핵심 3키 그대로다.

    overflow(stream.ToolCapture.overflow -- None 이면 출력이 상한 안이라 입력이 지금과 같은 문자열이고 이 함수의 결과도 같다):
    parse_lost(리더의 파서 소비자가 죽었다)면 핵심 3키(files·bytes 모름)만 -- 상세 파싱 실패와 같은 모양. stderr 의 넘친 구간에서
    본 중단 흔적(aborted_seen)은 파서가 보는 stderr 에 한 줄로 덧붙인다(파서가 stderr 에서 쓰는 것은 parse_aborted 하나다).
    stdout 이 넘쳤으면 _overflow_core·_overflow_detail 이 위치·개수 규칙 값을 모름으로 두고 정확한 줄 카운터(_overflow_exact 가
    한 번 센다)·출력 전체의 첫 실패 표본으로 바꾼 뒤에 사유를 정한다(미리보기도 -- 미리보기 summary 는 지문 원천이라 축소된
    개수가 들어가면 안 된다). dsync 실행의 files·copied_items 는 「Failed to copy」 줄이 출력 전체에 0개면 최종 블록 값 그대로다."""
    if overflow is not None and overflow.get("parse_lost"):
        return {"returncode": returncode, "files": None, "bytes": None}
    if overflow is not None and overflow.get("aborted_seen") and not parse_aborted(stderr):
        stderr = f"{stderr}\n{_OVERFLOW_ABORT_LINE}\n"
    log_quiet = bool(quiet) and tool in _LOG_PARSED_TOOLS
    files = nbytes = None
    try:
        if log_quiet:
            # -q 면 도구가 아무것도 찍지 않는다(MFU_LOG_NONE -- ERROR 줄까지) -- 개수는 모름이다. 미리보기 쪽은 보안 가드이기도
            # 하다(2026-10-12 보안 검토 -- 불완전 수정 보강): -q 는 진짜 walk 요약을 지우지만 drm 목록(printf)은 그대로 찍혀,
            # 이름에 심은 가짜 walk 줄 하나가 「정확히 1개」를 만족했다. 제어면은 미리보기에 --quiet 를 싣지 않지만
            # (execution_manifests.tool_argv) 옛 제어면(롤링 업그레이드)·DB 변조 argv 에 대비해 여기서도 믿지 않는다.
            pass
        elif tool == "dsync" and dryrun:
            # 미리보기: 복사 요약이 없으므로 소스 walk 항목 수(바이트는 null).
            files, nbytes = parse_sync_dryrun_counts(stdout or "")
        elif tool == "dsync":
            # 중단(MPI_Abort)이면 모름 -- 복사 계획·끝나지 않은 블록을 「반영한 수」로 통계에 넣지 않는다(d192 D6).
            files, nbytes = parse_dsync_counts(stdout or "", aborted=parse_aborted(stderr))
        elif tool == "nsync":
            # nsync는 mpifileutils가 아니라 역할 기반 별도 도구라 출력 형식이
            # 완전히 다르다 -- dsync 파서로 보내면 항상 null이었다(설계 부록 A).
            files, nbytes = parse_nsync_counts(stdout or "", dryrun=bool(dryrun))
        elif tool == "drm" and dryrun:
            # 미리보기: 삭제 요약이 없으므로 walk 항목 수(= 지울 수, 2026-10-12 -- 늘 「삭제 대상 모름」이던 것).
            files, nbytes = parse_rm_dryrun_counts(stdout or "")
        elif tool == "drm":
            files, nbytes = parse_rm_counts(stdout or "")
        elif tool == "dscan":
            files, nbytes = parse_scan_counts(_scan_report_path(artifact_dir))
        # 그 외 도구: 파싱 규칙이 없다 -- (None, None) 그대로 둔다
    except Exception:  # noqa: BLE001 -- fail-soft가 계약이다(설계 §4)
        files = nbytes = None
    exact = None
    if overflow is not None:
        try:
            exact = _overflow_exact(tool, log_quiet, overflow)
        except Exception:  # noqa: BLE001 -- 정확한 수를 모르면 아래 두 함수가 모름 쪽으로 접는다
            exact = None
        files, nbytes = _overflow_core(tool, bool(dryrun), log_quiet, files, nbytes, overflow, exact)
    core = {"returncode": returncode, "files": files, "bytes": nbytes}
    if tool not in ALLOWED_TOOLS:
        return core
    try:
        if log_quiet:
            # 상세도 모름 -- quiet 에서도 남는 것은 MPI 중단 흔적(stderr)뿐이다(중단 레코드의 원인 포함 -- abort_detail).
            detail = abort_detail(tool, stderr)
        else:
            detail = parse_tool_detail(tool, stdout, stderr, bool(dryrun))
        if not isinstance(detail, dict):
            return core
        if overflow is not None:
            detail = _overflow_detail(tool, bool(dryrun), log_quiet, detail, overflow, exact)
            if overflow.get("stderr_truncated") or overflow.get("aborted_seen"):
                # stderr 파서 머리(8 MiB)가 잘렸다 -- 잘린 뒤의 중단 레코드를 못 봤으니 원인(errno 집합·꼬리)을 판정하지 않는다
                # (parsers.parse_dsync_abort -- 잘린 앞부분만으로 full 이 되면 뒤의 EIO 레코드를 놓친다). 중단 사실은 남는다.
                detail = {k: v for k, v in detail.items() if k not in ("abort", "_abort_class")}
        summary = dict(core)
        summary["detail_version"] = SUMMARY_DETAIL_VERSION
        summary["tool"] = tool
        summary["dryrun"] = bool(dryrun)
        if quiet:
            summary["quiet"] = True
        for key, value in detail.items():
            # 밑줄 머리 키는 사유 판정용 내부 근거(parsers 모듈 docstring) -- summary 계약 밖이라 싣지 않는다.
            if key not in summary and key != "reason" and not key.startswith("_"):
                summary[key] = value
        if returncode is not None and returncode != 0:
            reason = _derive_reason(tool, detail, dryrun=bool(dryrun))
            if reason is not None:
                summary["reason"] = reason
        return summary
    except Exception:  # noqa: BLE001 -- 상세는 덤이다: 실패하면 핵심 3키만(spec §1 fail-soft)
        return core


# stderr 의 넘친 구간에서 본 MPI 중단 흔적(_build_summary docstring) -- parsers._ABORT_STDERR 가 맞추는 모양.
_OVERFLOW_ABORT_LINE = "ABORT: (stderr overflow -- abort seen past the parser head)"
# nsync 넘침에서 남기는 상세(핵심 수 -- Planned·Completed 줄은 끝에 찍혀 끝 링에 남는다). 실패 상세(표본·멈춘 원인·사유 근거)는
# 뺀다: 포크가 실패 목록을 32 MiB 레코드로 묶어 실질적으로 넘치지 않지만, 넘쳤다면 그 상세는 믿을 수 없다.
_NSYNC_OVERFLOW_KEYS = ("planned", "done", "copied_bytes", "planned_bytes", "aborted")


def _overflow_exact(tool, log_quiet, overflow):
    """넘침 모드의 정확한 줄 카운터(parsers.LINE_COUNTERS -- tool_errors·copy_failed·create_failed·metadata_errors) = 머리 텍스트 findall + 넘친
    구간 줄 단위 수(출력 전체의 MULTILINE findall 과 같은 수). 쓰는 곳(_overflow_core·_overflow_detail)이 둘이라 _build_summary 가
    한 번만 센다(64 MiB 머리를 두 번 훑지 않는다). 쓸 일이 없으면 None."""
    if not overflow.get("truncated") or log_quiet or tool not in _LOG_PARSED_TOOLS:
        return None
    streamed = overflow.get("counters") or {}
    return {name: n + int(streamed.get(name) or 0) for name, n in count_lines(overflow.get("head_text") or "").items()}


def _no_copy_failures(exact):
    """출력 전체에 「Failed to copy」 줄이 하나도 없었는가(정확한 카운터로 -- None(못 셌다)은 아니다)."""
    return exact is not None and exact.get("copy_failed") == 0


def _overflow_core(tool, dryrun, log_quiet, files, nbytes, overflow, exact=None):
    """넘침 모드의 핵심 2키(설계 §1.4 표). dsync 실행 files 는 최종 Items − 그 앞 「Failed to copy」 줄 수인데 그 줄(오류 줄)을
    다 남기지 못했다 -- 모름. 단 정확한 카운터(exact -- _overflow_exact)로 그 줄이 출력 **전체에** 0개면 빼는 수가 0 이라 최종
    Items 그대로가 전체 텍스트의 결과와 같다(parsers._dsync_copied_items 의 실패 줄 정규식은 copy_failed 카운터 정규식에 꼬리만
    더한 것이라 카운터 0 ⇒ 뺄 줄 0) -- 그대로 둔다(성공한 큰 sync 의 항목별 WARN 줄 폭주로 「반영한 항목」·통계가 모름이 되지
    않게, 2026-11-26 리뷰). 링이 요약 후보를 밀어냈으면(keep_gap > 0, overflow2) dsync 는 위치·개수 규칙 값(최종 블록·walk
    수)을 믿지 않는다. drm·nsync 의 개수는 끝에 찍히는 요약 줄 하나라 끝 링에 늘 남는다(그대로)."""
    if not overflow.get("truncated") or log_quiet or tool != "dsync":
        return files, nbytes
    if (overflow.get("keep_gap") or 0) > 0:
        return None, None
    return (files, nbytes) if dryrun or _no_copy_failures(exact) else (None, nbytes)


def _overflow_detail(tool, dryrun, log_quiet, detail, overflow, exact=None):
    """넘침 모드의 상세 키(설계 §1.4 표) -- 사유를 정하기 **전에** 적용한다. 정확한 카운터(tool_errors·copy_failed·
    create_failed·metadata_errors -- exact, _overflow_exact)로 덮어쓴다(keep 에 든 화이트리스트 오류 줄을 두 번 세지 않는다). 못
    셌으면(None) 상세 실패와 같다(핵심 3키 -- _build_summary 의 except). 실패 표본은 머리 + 넘친 구간 표본 줄을 한 창
    (parsers.SampleWindow)에 차례로 넣어 고른다 -- 사유 몫(errno 줄 앞 10개)은 출력 전체와 같다(LineFeed 가 errno 줄 10개를 따로
    모은다 -- 머리가 WARN 줄로 차 있어도 넘친 구간의 ENOSPC 가 표본에 들어가 destination_full 이 sync_items_failed 로 떨어지지
    않는다). 표시 몫(errno null)은 LineFeed 가 errno 없는 줄 30개까지 모아 원인 줄 하나 + 「Failed to copy」 하나인 실제 출력에서
    전체와 같다(같은 경로 copy 줄을 되풀이한 위조 출력은 표시 표본만 줄어든다 -- 사유는 그대로). 이름의 줄바꿈으로 쪼개진 오류 레코드도
    같다(parsers 「레코드 잇기」 -- LineFeed 가 줄 단위로 잇고, 머리 끝에서 넘친 구간으로 이어진 레코드는 head_sample_end 로 넘긴다). dsync 실행 copied_items 는 _overflow_core 의 files 와 같은 규칙(「Failed to copy」 0개면
    최종 블록 값 그대로, 아니면 뺀다). dsync 타입 교체 사유(규칙 5)의 근거(_type_change_dir_refused·_remove_errnos)는 빼서 그
    규칙을 끈다(일반 항목 실패로 안전하게 떨어진다)."""
    if not overflow.get("truncated"):
        return detail
    if log_quiet or tool not in _LOG_PARSED_TOOLS:
        return {**detail, "output_truncated": True} if tool in _LOG_PARSED_TOOLS else detail
    if exact is None:
        raise ValueError("overflow line counters unavailable")
    head = overflow.get("head_text") or ""
    # 머리 끝의 열린 레코드(이름의 줄바꿈으로 쪼개져 넘친 구간까지 이어진 오류 레코드)는 LineFeed 가 넘친 구간 쪽으로 넘겼다 -- 그
    # 결과가 errno_lines 의 첫 줄이다(stream.LineFeed._seed_pending). 머리를 그 앞에서 잘라 한 레코드를 두 번 보지 않는다(이상한 값은 무시).
    cut = overflow.get("head_sample_end")
    if not isinstance(cut, int) or isinstance(cut, bool) or not 0 <= cut <= len(head):
        cut = len(head)
    samples = failure_samples(head[:cut], "\n".join(overflow.get("errno_lines") or ()))
    gap = (overflow.get("keep_gap") or 0) > 0
    if tool == "nsync":
        out = {k: detail[k] for k in _NSYNC_OVERFLOW_KEYS if k in detail}
    elif tool == "dsync" and gap:
        # 중단 원인(abort·_abort_class)은 stderr 에서 왔다 -- stdout 넘침과 무관해 그대로 둔다(stderr 가 잘렸으면 _build_summary 가 뺀다).
        out = {k: detail[k] for k in ("aborted", "abort", "_abort_class") if k in detail}
        out["tool_errors"] = exact["tool_errors"]
        if not dryrun:
            out["copy_failed"] = exact["copy_failed"]
            out["create_failed"] = exact["create_failed"]
            out["metadata_errors"] = exact["metadata_errors"]
    elif tool == "dsync":
        out = dict(detail)
        out["tool_errors"] = exact["tool_errors"]
        # 미리보기 링크 근거는 머리 텍스트의 줄 수 등식이다 -- 넘친 구간을 못 셌으니 끈다(미리보기 실패로 안전하게 떨어진다).
        out.pop("_source_links_gone", None)
        if not dryrun:
            if not _no_copy_failures(exact):
                out.pop("copied_items", None)
            out.pop("_type_change_dir_refused", None)
            out.pop("_remove_errnos", None)
            out["copy_failed"] = exact["copy_failed"]
            out["create_failed"] = exact["create_failed"]
            out["metadata_errors"] = exact["metadata_errors"]
    else:
        out = dict(detail)
        out["tool_errors"] = exact["tool_errors"]
    if tool in ("dsync", "drm"):
        out.pop("failure_samples", None)
        if samples:
            out["failure_samples"] = samples
    out["output_truncated"] = True
    return out


def _positive(value) -> bool:
    """정수이고 0 보다 큰가 -- null(모름)·0(정상값)·bool·이상한 모양은 전부 아니다."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _derive_reason(tool, detail, *, dryrun=False):
    """도구가 0 이 아닌 코드로 끝났을 때의 사유(d192 spec §2 표 -- 처음 맞는 규칙, 리뷰 결정 D1-D4 반영). 없으면 None(스테퍼가
    execution_failed / preview_failed 로 접는다).

    미리보기(dryrun)는 tool_aborted 와 미리보기 전용 사유(nsync preview_scan_incomplete · dsync preview_source_link_unreadable -- 아래
    F4)만 정한다: 나머지 사유의 문구는 실행
    결과라 아무것도 바꾸지 않은 미리보기 실패에 붙이면 거짓이다. nsync 미리보기에서 실제로 생기는 도구 실패는 스캔 오류(비 root
    의 읽을 수 없는 하위 디렉토리, --contents 의 읽을 수 없는 파일)다 -- 소스·목적지 어느 쪽이든(문구가 쪽을 말하지 않는다).
    dsync 의 walk 오류는 종료 코드를 바꾸지 않아(dsync.c walk_rc 는 delete 만 끈다) 실패의 원인이 될 수 없다 -- dsync 에는 스캔
    사유(미리보기·규칙 6)를 붙이지 않는다.

    errno 규칙(2·3)은 sync 도구만이다: rm 에는 「목적지」가 없고 drm 은 멈추지 않고 전부 시도한 뒤 Remove failed 를 낸다(규칙 8
    의 문구가 맞다). 남는 위험(d192 리뷰 contract-35): dsync 는 경로를 날것으로 찍어 이름에 심은 가짜 실패 줄(errno=28·30)이
    샘플에 **더해질** 수 있다 -- 그러면 진짜 원인 대신 destination_full/read_only 가 될 수 있다. 바뀌는 것은 사유 문구뿐이고
    (데이터·권한은 그대로, 진짜 실패 줄도 stdout.log 에 남는다) 이름을 지을 수 있는 사람 자신의 잡이라 받아들인다. 이름의 줄바꿈이
    쪼갠 레코드를 표본 고르기가 다시 잇는 것(parsers 「레코드 잇기」, 2026-12-09)도 이 위험 안이다 -- 같은 표본을 통째로 심은 줄로 이미
    만들 수 있었고 줄 카운터(규칙 2a 의 등식)는 움직이지 않는다. nsync 는 경로를 이스케이프해 이 위조가 없다.

    1. 중단(2026-12-09 배치 사유 분석 F1·F3): dsync 실행의 중단은 stderr 의 mfu_abort 레코드가 원인을 말한다 -- 쓰기 ENOSPC·EDQUOT
       (mfu_io.c)면 destination_full, EROFS 면 destination_read_only, 그 밖은 tool_aborted(판정 근거와 위조 분석은
       parsers.parse_dsync_abort). 표본 errno 로 대신 판정하지 않는다(앞 단계 줄이라 원인이 아니다). 미리보기·다른 도구는 tool_aborted.
    미리보기 dsync(F4): 실패가 「목록을 만든 뒤 소스 링크를 읽지 못함」뿐이면 preview_source_link_unreadable(parsers._source_links_gone).
    2a. 속성만(F6): dsync 실행에서 ENOSPC·EDQUOT 가 표본에 있고, 복사·생성 실패 0, 제거 실패 없음(None·0), 타입 교체 거부 없음, 그리고
       ERROR 줄 전부가 속성 적용 실패 줄(tool_errors == metadata_errors > 0)이면 destination_full_attributes. 비 0 종료는 이미 있던
       항목의 속성 갱신 단계(dsync.c 2386-2401)에서만 난다(새로 복사한 항목의 속성 실패는 반환값을 버린다 -- mfu_flist_copy.c 2610·
       2697). 위조로는 두 수가 같이 늘 뿐이고 진짜 Failed to copy·Create 줄 머리는 지울 수 없어 조건이 깨진다(일반 destination_full 쪽).
       넘침 모드는 정확한 줄 카운터(parsers.LINE_COUNTERS)라 그대로 선다."""
    if detail.get("aborted") is True:
        if tool == "dsync" and not dryrun:
            cause = detail.get("_abort_class")
            if cause == "full":
                return DESTINATION_FULL
            if cause == "read_only":
                return DESTINATION_READ_ONLY
        return TOOL_ABORTED
    failures = detail.get("failures") if isinstance(detail.get("failures"), dict) else {}
    by_op = failures.get("by_op") if isinstance(failures.get("by_op"), dict) else {}
    if dryrun:
        if tool == "nsync" and (_positive(detail.get("scan_errors")) or _positive(by_op.get("scan"))):
            return PREVIEW_SCAN_INCOMPLETE
        if tool == "dsync" and detail.get("_source_links_gone") is True:
            return PREVIEW_SOURCE_LINK_UNREADABLE
        return None
    if tool in _SYNC_TOOLS:
        samples = detail.get("failure_samples")
        errnos = {s.get("errno") for s in samples if isinstance(s, dict)} if isinstance(samples, list) else set()
        stop_cause = detail.get("stop_cause")
        if tool == "dsync" and errnos & {28, 122} and _attributes_only(detail):
            return DESTINATION_FULL_ATTRIBUTES
        if stop_cause == "destination_full" or errnos & {28, 122}:          # ENOSPC, EDQUOT
            return DESTINATION_FULL
        if stop_cause == "destination_read_only" or 30 in errnos:            # EROFS
            return DESTINATION_READ_ONLY
        if stop_cause == "max_errors":
            return SYNC_STOPPED_MAX_ERRORS
        kinds = {op for op, n in by_op.items() if _positive(n)}
        refused = detail.get("type_change_refused")
        copy_failed = detail.get("copy_failed")
        create_failed = detail.get("create_failed")
        remove_failed = detail.get("remove_failed")
        scan_errors = detail.get("scan_errors")
        if _positive(refused) and _type_change_only(tool, detail, kinds, refused):
            return SYNC_TYPE_CHANGE_REFUSED
        # 6. 소스 스캔 오류만(nsync): 소스 쪽 오류가 --delete 를 실제로 껐고(그 줄이 있다) 스캔 오류가 전부 소스 쪽일 때만 --
        #    목적지 쪽 읽기 오류는 delete 를 끄지 않는다(그 실행의 삭제는 돌았다). delete 없이 돈 실행은 nsync 가 어느 쪽인지
        #    말하지 않아 「소스」를 확인할 수 없다 -- 일반 항목 실패다(d192 D2).
        if (tool == "nsync" and _positive(scan_errors) and kinds <= {"scan"}
                and detail.get("delete_disabled") is True
                and _positive(detail.get("source_scan_errors")) and detail.get("source_scan_errors") == scan_errors):
            return SOURCE_SCAN_INCOMPLETE
        # 7. 그 밖의 항목 실패. dsync 의 scan_incomplete 는 넣지 않는다(종료 코드를 바꾸지 않는다 -- 위 docstring): 그것만으로는
        #    비 0 의 원인을 모른다(일반 execution_failed 가 정직하다).
        if (_positive(failures.get("total")) or _positive(copy_failed) or _positive(create_failed) or _positive(refused)
                or _positive(remove_failed) or _positive(scan_errors)):
            return SYNC_ITEMS_FAILED
    if tool == "drm" and _positive(detail.get("remove_failed")):
        return RM_ITEMS_FAILED
    return None


def _attributes_only(detail):
    """dsync 실행의 ERROR 줄이 전부 속성 적용 실패 줄이고 복사·생성·제거·타입 교체 실패가 없는가(_derive_reason 규칙 2a). 0 은
    정상값이고 None(모름)은 거짓이다 -- copy_failed·create_failed·metadata_errors·tool_errors 는 dsync 실행이 늘 싣는 정수다."""
    meta = detail.get("metadata_errors")
    return (detail.get("copy_failed") == 0 and detail.get("create_failed") == 0
            and detail.get("remove_failed") in (None, 0) and detail.get("type_change_refused") is None
            and _positive(meta) and detail.get("tool_errors") == meta)


# 「비어 있지 않은 디렉토리라 지우지 못했다」로 볼 수 있는 제거 errno: ENOTEMPTY(39), 일부 파일시스템의 EEXIST(17).
_ERRNO_DIR_NOT_EMPTY = frozenset({39, 17})


def _type_change_only(tool, detail, kinds, refused):
    """규칙 5(sync_type_change_refused -- 문구: 「비어 있지 않은 디렉토리를 바꾸지 않았습니다(삭제 옵션 꺼짐) -- 삭제를 켜면 바뀝
    니다」)의 조건. 그 문구가 참일 때만이다(d192 D1 -- 권한 오류·삭제가 이미 켜진 실행에 「삭제를 켜라」를 권하면 파괴적 옵션을
    헛되이 권하는 셈이다).

    nsync: 실패가 replace-dir 뿐이고, nsync 가 「--delete 를 주지 않으면 비어 있지 않은 디렉토리는 바뀌지 않는다」 줄을 찍었을 때
    (!opts.delete 일 때만 찍는다 -- --delete 인데 재귀 제거가 ENOTEMPTY 로 끝난 경우는 아니다).
    dsync: 막힌 수(N destination item(s) changed type …) == 「(still a directory), a non-empty directory is replaced only with
    --delete」 줄 수(남은 것이 디렉토리 + delete 꺼짐일 때만 붙는다)이고, 제거 단계 errno 가 전부 39·17(EACCES·EPERM 이면 삭제를
    켜도 안 바뀐다)이며, 다른 실패(복사·만들기 실패, 소스 walk 오류, 막힌 수보다 많은 제거 실패)가 없을 때."""
    if tool == "nsync":
        return kinds <= {"replace-dir"} and detail.get("type_change_needs_delete") is True
    remove_errnos = detail.get("_remove_errnos")
    remove_failed = detail.get("remove_failed")
    # 막힌 타입 교체는 그 제거 실패(Remove failed)로도 세진다 -- 그보다 많은 제거 실패는 다른 항목의 실패다.
    removes_ok = remove_failed is None or remove_failed == 0 or (_positive(remove_failed) and remove_failed <= refused)
    return (_positive(detail.get("_type_change_dir_refused")) and detail.get("_type_change_dir_refused") == refused
            and isinstance(remove_errnos, list) and set(remove_errnos) <= _ERRNO_DIR_NOT_EMPTY
            and not _positive(detail.get("copy_failed")) and not _positive(detail.get("create_failed"))
            and detail.get("scan_incomplete") is not True and removes_ok)


def _shquote(s):
    import shlex
    return shlex.quote(str(s))


def _subprocess_run(command):
    """자식 프로세스 출력의 디코드 지점 둘 중 하나(main 의 run -- 보조 명령·compat). 다른 하나는 mpirun 의
    stream.run_streaming(원시 fd + io.IncrementalNewlineDecoder(utf-8 replace, translate=True))이다 -- 둘 다 UTF-8
    errors="replace"·줄바꿈 정규화로 같은 규칙이고, tests/test_job_runner_stream.py 의 실제 자식 프로세스 시험이 둘의 동치를
    지킨다(2026-11-26). 도구는 파일 이름 바이트를 그대로 찍는다 -- dscan --print 의
    broken 목록, drm --dryrun 의 항목 목록, 오류·경고 줄. 2026-10-20 프로덕션: CP949 이름(「다운로드」 b4 d9 …) 하나가
    strict 디코드에서 UnicodeDecodeError 를 던져, 도구는 전부 처리하고 rc 0 으로 끝났는데 러너가 죽어 잡이 Failed 였다
    (rm 은 미리보기에서 죽어 컨펌조차 못 했다). errors="replace" 인 이유: 결과 str 은 로그 파일(_write_text)·summary·
    제어면 DB/JSON 으로 흐르는데 surrogateescape 의 서로게이트는 그 셋 모두에서 UnicodeEncodeError 다. replace 는
    ASCII(줄바꿈·따옴표)를 삼키지 않아 파서의 줄 머리 앵커·walk 줄 개수 방어가 그대로다. text 모드(줄바꿈 정규화)도
    그대로. 정확한 원래 이름 바이트는 리포트 다운로드에 남는다."""
    import subprocess
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")


def _write_text(path, content, *, append=False):
    """main 의 write_text. encoding 명시(로케일과 무관하게 UTF-8). 내용은 _subprocess_run(replace)·json.dumps(ASCII)
    산출이라 strict 로 인코드된다 -- 여기서 errors 를 느슨하게 하지 않는다(서로게이트가 섞였다면 위 디코드의 회귀다).
    2026-11-26 부터 mpirun 의 stdout.log·stderr.log·progress.json 은 이 함수가 아니라 stream.ArtifactWriter(dirfd + O_EXCL|
    O_NOFOLLOW 새 inode)가 쓴다 -- 남은 호출은 summary.json·rank.sh·mpi-hostfile·조기 종료 stderr.log·/etc/passwd 다."""
    os.makedirs(os.path.dirname(path), exist_ok=True) if "/" in path[1:] else None
    with open(path, "a" if append else "w", encoding="utf-8") as f:
        f.write(content)


def main():  # pragma: no cover - 실증에서 실행
    import time

    run = _subprocess_run
    write_text = _write_text

    def read_text(path):
        try:
            with open(path) as f:
                return f.read()
        except OSError:
            return ""

    def wait_hostfile(role=None):
        # Volcano ssh plugin이 /etc/volcano/<task>.host 또는 VC_*_HOSTS 제공.
        # nsync는 source-worker/destination-worker 두 task의 hostfile을 각각 기다린다.
        # Volcano's svc plugin names the per-task hostfile after the task with
        # hyphens converted to UNDERSCORES: task "source-worker" ->
        # /etc/volcano/source_worker.host (verified on the testbed). Reading the
        # hyphenated path yields an empty hostfile -> mpirun "no nodes available".
        env_var = {"source": "DMS_JR_SOURCE_HOSTFILE",
                   "destination": "DMS_JR_DEST_HOSTFILE"}.get(role, "DMS_JR_HOSTFILE")
        default_path = {"source": "/etc/volcano/source_worker.host",
                        "destination": "/etc/volcano/destination_worker.host"}.get(
                            role, "/etc/volcano/worker.host")
        hostfile = os.environ.get(env_var, default_path)
        for _ in range(60):
            if os.path.exists(hostfile):
                with open(hostfile) as f:
                    hosts = [ln.split()[0] for ln in f if ln.strip()]
                if hosts:
                    return hosts, hostfile
            time.sleep(1)
        return [], hostfile

    def make_executable(path):
        os.chmod(path, 0o755)

    # mpirun 은 스트리밍(run_tool), 진행·로그는 쓰기 스레드 sink(open_sink). 끝은 stream.exit_process -- 리더·쓰기 스레드가
    # 남았으면(손자가 파이프를 쥠·멈춘 마운트·조기 종료로 닫지 않은 sink) os._exit(rc), 아니면 지금처럼 sys.exit(rc).
    stream.exit_process(run_job(dict(os.environ), run=run, write_text=write_text,
                                read_text=read_text, sleep=time.sleep, wait_hostfile=wait_hostfile,
                                make_executable=make_executable, clock=time.monotonic,
                                run_tool=stream.run_streaming, open_sink=stream.ArtifactWriter.open))
