import json

import pytest

from dms_job_runner.runner import _build_summary, run_job


class _Recorder:
    def __init__(self, rc=0, stdout="", run_fn=None):
        self.writes = {}       # path -> content (마지막)
        self.appends = []      # (path, content)
        self.ran = []          # command list
        self.made_exec = []    # paths made executable
        self._rc = rc
        self._stdout = stdout
        self._run_fn = run_fn  # optional command -> R override

    def write_text(self, path, content, *, append=False):
        if append:
            self.appends.append((path, content))
        else:
            self.writes[path] = content

    def read_text(self, path):
        return ""

    def run(self, command):
        self.ran.append(command)
        if self._run_fn is not None:
            return self._run_fn(command)
        # 기본: 워커는 곧바로 준비된다 -- getent 는 IP 를, ssh 탐침은 성공을 돌려준다(2026-10-02 부터 러너는
        # IP 가 나오고 ssh 가 될 때까지 기다리므로, 도구 rc 를 흉내 내는 self._rc 를 여기에 섞지 않는다).
        if command[0] == "getent":
            return _R(returncode=0, stdout=f"10.0.0.{len(self.ran)}   {command[-1]}\n")
        if command[0] == "ssh":
            return _R(returncode=0)
        class R:
            returncode = self._rc
            stdout = self._stdout
            stderr = ""
        return R()

    def make_executable(self, path):
        self.made_exec.append(path)


def _env(**kw):
    base = {"DMS_JR_TOOL": "dscan", "DMS_JR_OPERATION": "scan", "DMS_JR_PHASE": "execution",
            "DMS_JR_DRYRUN": "0", "DMS_JR_PROCESS_COUNT": "8", "DMS_JR_UID": "10001",
            "DMS_JR_GID": "10000", "DMS_JR_USERNAME": "alice",
            "DMS_JR_PROCESSES_PER_NODE": "8",
            "DMS_JR_ARTIFACT_DIR": "/cephfs/dms/artifacts/j1/execution",
            "DMS_JR_ARGV": json.dumps(["--directory", "/cephfs/dms/a",
                                       "--output", "$DMS_SCAN_REPORT", "--print"])}
    base.update(kw)
    return base


class _R:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


# 실측 캡처 픽스처 -- tests/test_job_runner_parsers.py와 의도적으로 중복(테스트
# 파일끼리 import로 결합하지 않는다). 내용은 잡 60d24700 dsync stdout,
# drm stdout, dscan-report.json 실 스키마 그대로. d192: 최종 블록의 머리 "Seconds: X"(실제 출력에 있는 줄 -- 최종 블록을
# 복사 계획 "Items:" 와 가르는 근거)도 싣는다.
DSYNC_STDOUT = """\
[2026-08-04T02:14:12] Walked 10 items in 0.001 seconds (15463.025 items/sec)
[2026-08-04T02:14:12] Started   : Aug-04-2026, 02:14:12
[2026-08-04T02:14:12] Seconds   : 0.000
[2026-08-04T02:14:12] Items     : 0
[2026-08-04T02:14:12] Copying items to destination
[2026-08-04T02:14:12] Items: 10
[2026-08-04T02:14:12]   Directories: 3
[2026-08-04T02:14:12]   Files: 7
[2026-08-04T02:14:12] Data: 50.000 B (7.000 B per file)
[2026-08-04T02:14:12] Copy data: 50.000 B (50 bytes)
[2026-08-04T02:14:12] Copy rate: 3.284 KiB/s (50 bytes in 0.015 seconds)
[2026-08-04T02:14:12] Seconds: 0.049
[2026-08-04T02:14:12] Items: 10
[2026-08-04T02:14:12]   Directories: 3
[2026-08-04T02:14:12]   Files: 7
[2026-08-04T02:14:12]   Links: 0
[2026-08-04T02:14:12] Data: 50.000 B (50 bytes)
[2026-08-04T02:14:12] Rate: 0.991 KiB/s (050 bytes in 0.049 seconds)
[2026-08-04T02:14:12] Completed sync
"""

# 실측 nsync stdout(포크 7a3189c 실행 단계, 2026-10-27 samples nsync_exec_ok) -- 파싱에 쓰이는 줄만. Completed 줄이 실제로
# 반영된 수다(d192 -- 실행 files 의 출처).
NSYNC_STDOUT = """\
[2026-10-27T13:52:40] Progress 100.0% batch 1/1 actions=7 copied-files=3 copied-volume=9.000 B recent(actions=7 files=3 volume=9.000 B, 2080.78 files/s, 6.096 KiB/s over 0.001 s) avg(2080.78 files/s, 6.096 KiB/s)
[2026-10-27T13:52:40] Metadata diff summary: only-src=5 only-dst=2 common=1 changed=0
[2026-10-27T13:52:40] Planned actions: copy=3 mkdir=1 symlink-update=1 meta-update=0 remove=2 skipped-dst-only=0
[2026-10-27T13:52:40] Completed actions: copy=3 mkdir=1 symlink-update=1 meta-update=0 remove=2 copied-bytes=9
[2026-10-27T13:52:40] Execution completed successfully
"""

# 실측 drm stdout(포크 7a3189c, 2026-10-27 samples drm_exec_ok) -- "Removed N items in" 이 실제로 지운 수다.
DRM_STDOUT = """\
[2026-10-27T13:52:58] Walked 3 items in 0.001 seconds (3221.099 items/sec)
[2026-10-27T13:52:58] Removing 3 items
[2026-10-27T13:52:58] Removed 3 items in 0.001 seconds (4094.183 items/sec)
"""


def _v2(tool, dryrun=False, **detail):
    """summary v2 머리 키(러너 _build_summary) + 상세 키 -- 정상 경로 summary 의 핵심 3키 밖 전부."""
    return {"detail_version": 2, "tool": tool, "dryrun": dryrun, **detail}

# 신 스키마(dscan 1b93d54): top_k·oldest 없음, broken_paths_total/limit 신설.
DSCAN_REPORT = {
    "directory": "/cephfs/dms/smoke-src",
    "generated_at_epoch": 1754273652,
    "thresholds": {},
    "summary": {"total_entries": 10, "total_files": 7, "total_directories": 3,
                "total_symlinks": 0, "total_other": 0, "scan_errors": 0},
    "file_size_histogram": [],
    "broken_paths_total": 0,
    "broken_paths_limit": 100,
    "broken_paths": [],
}


def _summary(rec):
    path = [p for p in rec.writes if p.endswith("summary.json")][0]
    return json.loads(rec.writes[path])


def _run(rec, env, wait_hostfile=None):
    return run_job(env, run=rec.run, write_text=rec.write_text,
                   read_text=rec.read_text, sleep=lambda s: None,
                   wait_hostfile=wait_hostfile
                   or (lambda: (["dms-w1"], "/tmp/hostfile")),
                   make_executable=rec.make_executable)


def test_run_job_materializes_identity_and_runs_mpirun(tmp_path):
    # artifact_dir은 tmp_path로 격리한다 -- summary 단계가 dscan 리포트를 실제로
    # open()하므로, 절대경로 /cephfs를 쓰면 CephFS가 마운트된 테스트베드에서
    # 남은 j1 아티팩트를 읽어 all-null 단언이 깨질 수 있다.
    rec = _Recorder(rc=0, stdout="tool output")
    rc = run_job(_env(DMS_JR_ARTIFACT_DIR=str(tmp_path)),
                 run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: None,
                 wait_hostfile=lambda: (["dms-w1"], "/tmp/hostfile"),
                 make_executable=rec.make_executable)
    assert rc == 0
    # identity 물질화(append)
    assert any("alice:x:10001:10000" in c for _, c in rec.appends)
    # mpirun 실행됨
    assert any("mpirun" in cmd for cmd in rec.ran)
    # mpirun 전에 execution 디렉터리를 요청자 소유로 chown(도구가 report를 쓸 수 있게)
    assert ["chown", "-R", "10001:10000", str(tmp_path)] in rec.ran
    chown_idx = rec.ran.index(["chown", "-R", "10001:10000", str(tmp_path)])
    mpirun_idx = next(i for i, c in enumerate(rec.ran) if "mpirun" in c)
    assert chown_idx < mpirun_idx
    # rank.sh가 executable로 표시됨
    assert any(p.endswith("rank.sh") for p in rec.made_exec)
    # rank.sh 본문에서 $DMS_SCAN_REPORT가 치환됨
    rank_path = f"{tmp_path}/rank.sh"
    body = rec.writes[rank_path]
    assert "$DMS_SCAN_REPORT" not in body
    assert "dscan-report.json" in body
    assert body.startswith("#!/bin/sh")
    # summary.json 의 핵심 3키(설계 §2.3)는 늘 있다 -- dscan인데 리포트가 없으니 files/bytes는 fail-soft로 null,
    # returncode만 실린다. 정상 경로라 v2 머리 키(d192)가 붙는다(dscan 은 상세 키가 없다).
    assert _summary(rec) == {"returncode": 0, "files": None, "bytes": None, **_v2("dscan")}


def test_run_job_dsync_summary_parses_final_items_and_bytes():
    rec = _Recorder(rc=0, stdout=DSYNC_STDOUT)
    rc = _run(rec, _env(DMS_JR_TOOL="dsync", DMS_JR_OPERATION="sync"))
    assert rc == 0
    # 실 캡처에는 중간·최종 요약이 공존한다 -- 최종 블록의 10/50이 잡혀야 한다
    # (순서 규칙 자체는 파서 단위 테스트가 값을 달리해 고정한다). 복사 실패 줄이 없으니 만든 항목 = Items.
    assert _summary(rec) == {"returncode": 0, "files": 10, "bytes": 50,
                             **_v2("dsync", copy_failed=0, create_failed=0, metadata_errors=0,
                                   write_back_failed=0, write_back_truncated=0, copied_items=10, copied_bytes=50,
                                   tool_errors=0)}


def test_run_job_drm_summary_parses_removed_items():
    rec = _Recorder(rc=0, stdout=DRM_STDOUT)
    rc = _run(rec, _env(DMS_JR_TOOL="drm", DMS_JR_OPERATION="rm"))
    assert rc == 0
    # drm은 바이트를 보고하지 않는다(설계 §1) -- bytes는 null이 정답이다
    assert _summary(rec) == {"returncode": 0, "files": 3, "bytes": None, **_v2("drm", removed=3, tool_errors=0)}


def test_run_job_dscan_summary_reads_report(tmp_path):
    # dscan의 구조화 수치는 stdout이 아니라 {artifact_dir}/dscan-report.json에 있다
    (tmp_path / "dscan-report.json").write_text(json.dumps(DSCAN_REPORT))
    rec = _Recorder(rc=0, stdout="human readable listing\n")
    rc = _run(rec, _env(DMS_JR_ARTIFACT_DIR=str(tmp_path)))
    assert rc == 0
    assert _summary(rec) == {"returncode": 0, "files": 10, "bytes": None, **_v2("dscan")}


def test_run_job_dscan_summary_fail_soft_when_report_missing(tmp_path):
    # 도구가 실패해 리포트가 없어도 파싱은 잡을 죽이지 않는다(설계 §4) --
    # returncode는 보존되고 files/bytes만 null로 강등된다. dscan 실패에는 도구 사유가 없다(중단이 아니면).
    rec = _Recorder(rc=3, stdout="some non-json output")
    rc = _run(rec, _env(DMS_JR_ARTIFACT_DIR=str(tmp_path)))
    assert rc == 3
    assert _summary(rec) == {"returncode": 3, "files": None, "bytes": None, **_v2("dscan")}


def test_build_summary_unknown_tool_folds_to_nulls():
    # 미지 도구는 파싱 규칙이 없다 -- 출력이 있어도 (None, None)으로 강등(설계 §3).
    # 슬라이스 24 층3 전에는 이걸 run_job 으로 확인했지만(tool="dcp" 가 끝까지
    # 돌아 rc 0), 이제 allowlist 가 그 경로를 exec 전에 끊는다. 그래도
    # _build_summary 의 fold 분기는 남아 있으므로(도구별 elif 사슬의 기본값)
    # 순수 함수 층에서 계속 못박는다 -- 지우면 "미지 도구를 dsync 파서로
    # 보내는" 회귀를 아무도 못 잡는다.
    # 상세(v2)도 없다 -- 파싱 규칙이 없는 도구는 핵심 3키 그대로다.
    assert _build_summary("dcp", DSYNC_STDOUT, 0, "/tmp/nonexistent-artifacts") == {
        "returncode": 0, "files": None, "bytes": None}


def test_run_job_preview_phase_uses_same_summary_contract():
    # preview도 동일 계약(설계 §3): 단계를 가르는 것은 env 의 phase 가 아니라 argv 의 --dryrun 이다(러너가 실제로
    # 도구에 넘긴 것). 이 argv 에는 --dryrun 이 없으니 실행 파서 그대로다.
    rec = _Recorder(rc=0, stdout=DSYNC_STDOUT)
    rc = _run(rec, _env(DMS_JR_TOOL="dsync", DMS_JR_PHASE="preview"))
    assert rc == 0
    assert _summary(rec) == {"returncode": 0, "files": 10, "bytes": 50,
                             **_v2("dsync", copy_failed=0, create_failed=0, metadata_errors=0,
                                   write_back_failed=0, write_back_truncated=0, copied_items=10, copied_bytes=50,
                                   tool_errors=0)}


def test_rank_script_quotes_argv():
    """Verify that rank.sh properly quotes arguments with special characters."""
    env = _env(**{"DMS_JR_ARGV": json.dumps(
        ["--directory", "/cephfs/a b$(x)", "--output", "$DMS_SCAN_REPORT", "--print"]
    )})
    rec = _Recorder(rc=0, stdout="ok")
    rc = run_job(env, run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: None,
                 wait_hostfile=lambda: (["dms-w1"], "/tmp/hostfile"),
                 make_executable=rec.make_executable)
    assert rc == 0
    rank_path = "/cephfs/dms/artifacts/j1/execution/rank.sh"
    body = rec.writes[rank_path]
    # The special chars should be quoted, not executed
    assert "$(x)" not in body or "'" in body  # either not there, or quoted
    # The space in the path should be quoted
    assert "/cephfs/a b" not in body or "'" in body or '"' in body


def test_run_job_copies_ssh_keys_to_requester_home_before_mpirun():
    rec = _Recorder(rc=0, stdout="ok")
    rc = run_job(_env(), run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: None,
                 wait_hostfile=lambda: (["dms-w1"], "/tmp/hostfile"),
                 make_executable=rec.make_executable)
    assert rc == 0
    key_copy_calls = [cmd for cmd in rec.ran
                      if cmd[:2] == ["sh", "-c"] and "/tmp/dms-home-10001" in cmd]
    assert key_copy_calls, "ssh key copy command not issued"
    key_copy_idx = rec.ran.index(key_copy_calls[0])
    mpirun_idx = next(i for i, cmd in enumerate(rec.ran) if "runuser" in cmd)
    assert key_copy_idx < mpirun_idx  # 키 복사가 mpirun보다 먼저


def test_run_job_resolves_hosts_and_writes_slotted_hostfile():
    def run_fn(cmd):
        if cmd[0] == "getent":
            return _R(returncode=0, stdout="10.0.0.5   dms-w1\n")
        return _R(returncode=0, stdout="ok")
    rec = _Recorder(run_fn=run_fn)
    rc = run_job(_env(), run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: None,
                 wait_hostfile=lambda: (["dms-w1"], "/tmp/hostfile"),
                 make_executable=rec.make_executable)
    assert rc == 0
    hostfile_writes = [c for p, c in rec.writes.items()
                       if p != "/cephfs/dms/artifacts/j1/execution/rank.sh"
                       and "slots=" in c]
    assert hostfile_writes
    assert "10.0.0.5 slots=8" in hostfile_writes[0]
    # mpirun이 참조하는 --hostfile은 원본이 아니라 새로 만든 슬롯 첨부 hostfile
    mpirun_cmd = next(cmd for cmd in rec.ran if "runuser" in cmd)
    hostfile_arg = mpirun_cmd[mpirun_cmd.index("--hostfile") + 1]
    assert hostfile_arg != "/tmp/hostfile"


def test_run_job_ssh_readiness_barrier_probes_before_mpirun():
    rec = _Recorder(rc=0, stdout="ok")
    rc = run_job(_env(), run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: None,
                 wait_hostfile=lambda: (["dms-w1"], "/tmp/hostfile"),
                 make_executable=rec.make_executable)
    assert rc == 0
    ssh_probe_calls = [i for i, cmd in enumerate(rec.ran) if cmd[0] == "ssh"]
    assert ssh_probe_calls, "no ssh readiness probe issued"
    mpirun_idx = next(i for i, cmd in enumerate(rec.ran) if "runuser" in cmd)
    assert all(i < mpirun_idx for i in ssh_probe_calls)


# ---- 2026-10-02 프로덕션 간헐 실패 수리: hostfile 은 IP 만, 워커 준비 실패는 mpirun 없이 사유 마커 ----
# 예전 러너는 getent 를 한 번만 하고 실패하면 DNS 이름(<pod>.<svc>)을 그대로 hostfile 에 썼고, ssh 대기는
# 끝까지 안 돼도 조용히 mpirun 으로 넘어갔다. launcher 가 워커보다 먼저 Ready 가 되면(실측) 앞 번호 워커가
# 이름으로 남고, mpirun 시점의 이름 조회가 한 번 더 실패하면 "Could not resolve hostname" rc 255 로 죽었다.

def _hostfile(rec, artifact_dir="/cephfs/dms/artifacts/j1/execution"):
    return rec.writes.get(f"{artifact_dir}/mpi-hostfile")


def test_hostfile_waits_until_every_worker_resolves_to_an_ip():
    # 첫 워커는 처음 두 번 못 풀린다(DNS 레코드가 아직 없음) -- 이름으로 쓰지 않고 IP 가 나올 때까지 기다린다.
    tries = {"w0.job": 0}

    def run_fn(cmd):
        if cmd[0] == "getent":
            host = cmd[-1]
            if host == "w0.job":
                tries[host] += 1
                if tries[host] <= 2:
                    return _R(returncode=2, stdout="")
                return _R(returncode=0, stdout="10.42.6.10   w0.job\n")
            return _R(returncode=0, stdout="10.42.6.11   w1.job\n")
        if cmd[0] == "ssh":
            return _R(returncode=0)
        return _R(returncode=0, stdout="ok")
    rec = _Recorder(run_fn=run_fn)
    rc = _run(rec, _env(), wait_hostfile=lambda: (["w0.job", "w1.job"], "/tmp/hostfile"))
    assert rc == 0
    assert _hostfile(rec) == "10.42.6.10 slots=8\n10.42.6.11 slots=8\n"
    assert tries["w0.job"] == 3
    # ssh 탐침은 이름이 아니라 IP 로 한다(mpirun 과 같은 경로)
    probed = [cmd[-2] for cmd in rec.ran if cmd[0] == "ssh"]
    assert set(probed) == {"10.42.6.10", "10.42.6.11"}
    assert any("runuser" in cmd for cmd in rec.ran)


def test_getent_output_that_is_not_an_ip_is_not_used():
    # getent 첫 칸이 IP 가 아니면(이상 출력) 못 푼 것으로 본다 -- 이름·쓰레기를 hostfile 에 싣지 않는다.
    calls = {"n": 0}

    def run_fn(cmd):
        if cmd[0] == "getent":
            calls["n"] += 1
            return _R(returncode=0, stdout="not-an-ip w0\n" if calls["n"] == 1 else "10.0.9.9 w0\n")
        if cmd[0] == "ssh":
            return _R(returncode=0)
        return _R(returncode=0, stdout="ok")
    rec = _Recorder(run_fn=run_fn)
    assert _run(rec, _env(), wait_hostfile=lambda: (["w0"], "/tmp/hostfile")) == 0
    assert _hostfile(rec) == "10.0.9.9 slots=8\n"


def _never(stage):
    def run_fn(cmd):
        if cmd[0] == "getent":
            return _R(returncode=2, stdout="") if stage == "resolve" else _R(returncode=0, stdout="10.1.1.1 w\n")
        if cmd[0] == "ssh":
            return _R(returncode=255)
        return _R(returncode=0, stdout="ok")
    return run_fn


def test_unresolvable_worker_fails_with_marker_and_no_mpirun(capsys, tmp_path):
    rec = _Recorder(run_fn=_never("resolve"))
    slept = []
    rc = run_job(_env(DMS_JR_ARTIFACT_DIR=str(tmp_path)), run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: slept.append(s),
                 wait_hostfile=lambda: (["w0.job", "w1.job"], "/tmp/hostfile"),
                 make_executable=rec.make_executable)
    assert rc == 1
    assert not any("runuser" in cmd for cmd in rec.ran)                 # mpirun 을 돌리지 않았다
    assert f"{tmp_path}/mpi-hostfile" not in rec.writes                 # 이름이 든 hostfile 을 만들지 않았다
    out = capsys.readouterr().out
    assert "DMS_EXEC_REASON=workers_unreachable" in out                 # 스테퍼가 사유로 승격하는 마커
    assert "DMS_JR_WORKER_UNREACHABLE host=w0.job stage=resolve" in out
    assert "ready=0/2" in out
    assert "DMS_JR_WORKER_UNREACHABLE host=w0.job stage=resolve" in rec.writes[f"{tmp_path}/stderr.log"]
    # 도구가 돌지 않았다 -- returncode 는 모름(null), 3키 계약 유지
    assert json.loads(rec.writes[f"{tmp_path}/summary.json"]) == {"returncode": None, "files": None, "bytes": None}
    # 기다린 시간은 기본 제한(300초) 근처 -- 1초 간격 재시도
    assert 290 <= sum(slept) <= 301


def test_worker_resolved_but_ssh_never_ready_reports_ssh_stage(capsys):
    rec = _Recorder(run_fn=_never("ssh"))
    rc = _run(rec, _env(DMS_JR_WORKER_READY_TIMEOUT_SECONDS="5"),
              wait_hostfile=lambda: (["w0.job"], "/tmp/hostfile"))
    assert rc == 1
    out = capsys.readouterr().out
    assert "DMS_JR_WORKER_UNREACHABLE host=w0.job stage=ssh" in out
    assert not any("runuser" in cmd for cmd in rec.ran)


def test_timeout_is_shared_across_workers_not_per_worker(capsys):
    # 제한은 전체 공유다 -- 워커당 제한이면 N 개가 모두 늦을 때 N 배를 기다린다(예전 90회 x 워커 수).
    # w0 은 8초 뒤에야 풀리고 w1 은 끝내 안 풀린다: 공유 제한(10초)이면 w1 에 2초만 남아 합계 ~10초,
    # 워커당 제한이면 w1 이 다시 10초를 받아 합계 ~18초가 된다(리뷰 뮤테이션으로 확인한 구분선).
    tries = {"w0": 0}

    def run_fn(cmd):
        if cmd[0] == "getent":
            if cmd[-1] == "w0":
                tries["w0"] += 1
                return _R(returncode=0, stdout="10.0.0.1 w0\n") if tries["w0"] > 8 else _R(returncode=2)
            return _R(returncode=2)
        if cmd[0] == "ssh":
            return _R(returncode=0)
        return _R(returncode=0, stdout="ok")
    slept = []
    rec = _Recorder(run_fn=run_fn)
    rc = run_job(_env(DMS_JR_WORKER_READY_TIMEOUT_SECONDS="10"), run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: slept.append(s),
                 wait_hostfile=lambda: (["w0", "w1", "w2", "w3"], "/tmp/hostfile"),
                 make_executable=rec.make_executable)
    out = capsys.readouterr().out
    assert rc == 1
    assert "DMS_JR_WORKER_READY host=w0 ip=10.0.0.1" in out
    assert "host=w1 stage=resolve" in out and "ready=1/4" in out
    assert sum(slept) <= 11


def test_main_passes_the_real_monotonic_clock(monkeypatch):
    # main 이 실제 시계를 넘기지 않으면 제한이 sleep 만 세는 가상 시계로 접혀, getent·ssh 안에서 보낸 시간
    # (airgap DNS 타임아웃 등)이 빠진다 -- 300초가 실제로는 수십 분이 된다(리뷰 뮤테이션으로 확인).
    import time
    from dms_job_runner import runner
    seen = {}

    def fake_run_job(env, **kw):
        seen.update(kw)
        return 0
    monkeypatch.setattr(runner, "run_job", fake_run_job)
    # 앞선 시험이 남긴 daemon 스레드가 있으면 exit_process 가 os._exit 로 pytest 를 끝낸다 -- 이 시험만 떼어 놓는다.
    from dms_job_runner import stream as _stream
    monkeypatch.setattr(_stream, "_THREADS", [])
    with pytest.raises(SystemExit) as e:
        runner.main()
    assert e.value.code == 0
    assert seen["clock"] is time.monotonic and seen["sleep"] is time.sleep
    # 디코드·쓰기는 테스트되는 모듈 함수다 -- main 이 다시 strict 헬퍼를 품으면 아래 비 UTF-8 테스트가 못 잡는다
    assert seen["run"] is runner._subprocess_run and seen["write_text"] is runner._write_text
    # 2026-11-26: mpirun 은 스트리밍 러너, 진행·로그는 쓰기 스레드 sink(주입 -- run_job 본문은 파일시스템을 만지지 않는다).
    # 가짜 run_job 이라 스레드가 없다 -- exit_process 가 sys.exit 를 불러 SystemExit(0) 그대로다.
    from dms_job_runner import stream
    assert seen["run_tool"] is stream.run_streaming and seen["open_sink"] is stream.ArtifactWriter.open


def test_real_clock_counts_time_spent_inside_probes():
    # main 은 time.monotonic 을 넘긴다: getent·ssh 자체가 오래 걸리면(DNS 타임아웃) 그 시간도 제한에 든다.
    now = {"t": 0.0}

    def run_fn(cmd):
        if cmd[0] == "getent":
            now["t"] += 4.0                       # 한 번의 조회가 4초 걸린다
            return _R(returncode=2, stdout="")
        return _R(returncode=0, stdout="ok")
    rec = _Recorder(run_fn=run_fn)
    rc = run_job(_env(DMS_JR_WORKER_READY_TIMEOUT_SECONDS="20"), run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: now.__setitem__("t", now["t"] + s),
                 wait_hostfile=lambda: (["w0"], "/tmp/hostfile"),
                 make_executable=rec.make_executable, clock=lambda: now["t"])
    assert rc == 1
    assert len([c for c in rec.ran if c[0] == "getent"]) <= 5      # 20초 / (4+1)초


@pytest.mark.parametrize("raw", ["abc", "0", "-5", ""])
def test_bad_timeout_override_falls_back_to_default(raw):
    from dms_job_runner.runner import WORKER_READY_TIMEOUT_SECONDS, _ready_timeout
    assert _ready_timeout({"DMS_JR_WORKER_READY_TIMEOUT_SECONDS": raw}) == WORKER_READY_TIMEOUT_SECONDS
    assert _ready_timeout({}) == WORKER_READY_TIMEOUT_SECONDS == 300


def test_ready_lines_name_each_worker_ip(capsys):
    rec = _Recorder()
    assert _run(rec, _env(), wait_hostfile=lambda: (["w0.job", "w1.job"], "/tmp/hostfile")) == 0
    out = capsys.readouterr().out
    assert "DMS_JR_WORKER_READY host=w0.job ip=10.0.0." in out and "DMS_JR_WORKER_READY host=w1.job" in out


def test_runner_execution_marker_matches_the_control_plane():
    # 러너는 dms 를 import 하지 않는다 -- 마커 문자열과 사유가 제어면의 화이트리스트와 갈라지면 스테퍼가 사유를
    # 승격하지 못하고 다시 execution_failed 로 뭉갠다.
    from dms.execution_manifests import EXECUTION_REASON_MARKER, EXECUTION_REASONS
    from dms_job_runner import runner
    assert runner.EXECUTION_REASON_MARKER == EXECUTION_REASON_MARKER
    assert runner.WORKERS_UNREACHABLE in EXECUTION_REASONS


def _nsync_env(**kw):
    base = _env(
        DMS_JR_TOOL="nsync", DMS_JR_OPERATION="sync",
        DMS_JR_PROCESSES_PER_NODE="2",
        DMS_JR_SOURCE_NODES=json.dumps(["dms-w1", "dms-w2"]),
        DMS_JR_DEST_NODES=json.dumps(["dms-w4"]),
        DMS_JR_ARGV=json.dumps(["/cephfs-third/a", "/cephfs-secondary/b"]))
    base.update(kw)
    return base


def _nsync_wait_hostfile(calls):
    def wait_hostfile(role=None):
        calls.append(role)
        if role == "source":
            return ["dms-w1", "dms-w2"], "/tmp/source.host"
        if role == "destination":
            return ["dms-w4"], "/tmp/dest.host"
        raise AssertionError(f"unexpected role: {role!r}")
    return wait_hostfile


def test_run_job_nsync_waits_for_source_and_destination_hostfiles():
    calls = []
    rec = _Recorder(rc=0, stdout="ok")
    rc = run_job(_nsync_env(), run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: None,
                 wait_hostfile=_nsync_wait_hostfile(calls),
                 make_executable=rec.make_executable)
    assert rc == 0
    assert "source" in calls and "destination" in calls
    # source가 destination보다 먼저 (rank 순서 = source 먼저 -> role_map과 일치해야 함)
    assert calls.index("source") < calls.index("destination")


def test_run_job_nsync_computes_role_map_and_inserts_role_map_args():
    rec = _Recorder(rc=0, stdout="ok")
    rc = run_job(_nsync_env(), run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: None,
                 wait_hostfile=_nsync_wait_hostfile([]),
                 make_executable=rec.make_executable)
    assert rc == 0
    rank_path = "/cephfs/dms/artifacts/j1/execution/rank.sh"
    body = rec.writes[rank_path]
    assert body.startswith("#!/bin/sh\nexec nsync ")
    assert "--role-mode map" in body or "--role-mode' 'map'" in body
    # 2호스트*2슬롯=src rank 0..3, 1호스트*2슬롯=dst rank 4..5 (commands.nsync_role_map과 동일 계산)
    assert "0:src" in body and "4:dst" in body
    assert "/cephfs-third/a" in body and "/cephfs-secondary/b" in body


def test_run_job_mpirun_has_ompi_env_and_runuser_preserve_environment():
    rec = _Recorder(rc=0, stdout="ok")
    rc = run_job(_env(), run=rec.run, write_text=rec.write_text,
                 read_text=rec.read_text, sleep=lambda s: None,
                 wait_hostfile=lambda: (["dms-w1"], "/tmp/hostfile"),
                 make_executable=rec.make_executable)
    assert rc == 0
    mpirun_cmd = next(cmd for cmd in rec.ran if "runuser" in cmd)
    assert "OMPI_ALLOW_RUN_AS_ROOT=1" in mpirun_cmd
    assert any(c.startswith("OMPI_MCA_plm_rsh_agent=") for c in mpirun_cmd)
    assert "--preserve-environment" in mpirun_cmd
    i = mpirun_cmd.index("runuser")
    assert mpirun_cmd[i:i + 3] == ["runuser", "-u", "alice"]
    assert mpirun_cmd.count("-x") >= 2


def test_run_job_nsync_summary_uses_nsync_parser():
    # nsync 실 출력이 확보되어(설계 부록 A) 가정이 해소됐다 -- nsync는 "Items:"/
    # "(N bytes)"를 안 찍으므로 dsync 파서로 가면 null이 된다. 디스패치가 parse_nsync_counts로 가야
    # 실행의 "Completed actions:" 합계 7(d192 -- 계획이 아니라 실제로 반영된 수)과 copied-bytes 9 가 실린다.
    rec = _Recorder(rc=0, stdout=NSYNC_STDOUT)
    rc = _run(rec, _nsync_env(), wait_hostfile=_nsync_wait_hostfile([]))
    assert rc == 0
    assert _summary(rec) == {
        "returncode": 0, "files": 7, "bytes": 9,
        **_v2("nsync",
              planned={"copy": 3, "mkdir": 1, "symlink_update": 1, "meta_update": 0, "remove": 2, "skipped_dst_only": 0},
              done={"copy": 3, "mkdir": 1, "symlink_update": 1, "meta_update": 0, "remove": 2}, copied_bytes=9)}


# ---- 슬라이스 24 §2.1 층3: allowlist 밖 tool 은 exec 없이 거부 ----

def test_unknown_tool_is_refused_before_any_side_effect(capsys):
    # rank.sh 는 `exec {tool} {argv}` 다 -- 명령 이름 자체가 tool 값이라(§1-3)
    # DB 에 "sh" 를 쓸 수 있는 자는 사용자 통제 파일을 워커 노드에서 요청자
    # 신원의 스크립트로 실행시킬 수 있다. 층1·2 는 제어면의 방어고, 이 층만이
    # "이미 제출된 매니페스트/env 의 사후 변조"까지 막는다 -- 그래서 부작용
    # (passwd append, ssh 복사, chown, mpirun)이 하나도 시작되기 전에 끊어야 한다.
    rec = _Recorder()
    rc = _run(rec, _env(DMS_JR_TOOL="sh", DMS_JR_ARGV=json.dumps(["/etc"])))
    assert rc != 0
    assert rec.ran == []        # mpirun 은 물론 어떤 명령도 안 돌았다
    assert rec.appends == []    # /etc/passwd 물질화도 없다
    # summary 는 3키 계약 유지(설계 §4) -- 모름(files/bytes)은 null 이지 0 이 아니다.
    assert _summary(rec) == {"returncode": 1, "files": None, "bytes": None}
    # 층3 발동은 층1·2 가 뚫렸다는 조사 신호 -- grep 가능한 마커로 남긴다.
    assert "DMS_JR_UNKNOWN_TOOL" in capsys.readouterr().err


def test_runner_allowlist_matches_the_control_plane_tool_names():
    # dms_job_runner 는 dms 를 import 하지 않는 독립 패키지라 튜플을 중복 정의한다
    # (설계 §2.1 층3). 두 값이 갈라지면 다섯째 도구를 추가했을 때 "제어면은
    # 아는데 러너가 거부"하는 조용한 실패가 된다 -- 이 저장소 테스트만이 둘을
    # 잇는다(테스트 층은 독립 패키지 규칙의 밖이다).
    from dms.config import AGENT_TOOL_NAMES
    from dms_job_runner.runner import ALLOWED_TOOLS
    assert ALLOWED_TOOLS == AGENT_TOOL_NAMES



# 2026-09-17: dsync --dryrun(미리보기)은 복사 요약을 찍지 않아 files/bytes 가 항상
# null 이었다(컨펌 창 "(요약 없음)" 조사에서 발견) -- 지문이 이 요약의 해시라 사실상
# 상수였다. dryrun 이면 소스 walk 항목 수를 files 로, bytes 는 정직하게 null.
DSYNC_DRYRUN_STDOUT = """\
[2026-09-16T23:00:22] Walking source path
[2026-09-16T23:00:22] Walked 2 items in 0.003 secs (780.071 items/sec) ...
[2026-09-16T23:00:22] Walked 2 items in 0.004 seconds (453.712 items/sec)
[2026-09-16T23:00:22] Walking destination path
[2026-09-16T23:00:22] Walked 0 items in 0.001 secs (0.000 items/sec) ...
[2026-09-16T23:00:22] Walked 0 items in 0.001 seconds (0.000 items/sec)
[2026-09-16T23:00:22] Items     : 0
[2026-09-16T23:00:22] Completed sync
"""


def test_build_summary_dsync_dryrun_uses_source_walk_items():
    assert _build_summary("dsync", DSYNC_DRYRUN_STDOUT, 0, "/tmp/x", dryrun=True) == {
        "returncode": 0, "files": 2, "bytes": None, **_v2("dsync", True, source_items=2, tool_errors=0)}
    # dryrun 이 아니면(실행) 같은 출력은 여전히 모름 -- 복사 요약이 없으니 지어내지 않는다
    assert _build_summary("dsync", DSYNC_DRYRUN_STDOUT, 0, "/tmp/x") == {
        "returncode": 0, "files": None, "bytes": None,
        **_v2("dsync", copy_failed=0, create_failed=0, metadata_errors=0, write_back_failed=0, write_back_truncated=0,
              tool_errors=0)}


DRM_DRYRUN_STDOUT = """\
[2026-10-07T18:43:25] Walking /cephfs/managed/dms_test/suppgrp
[2026-10-07T18:43:25] Walked 6 items in 0.004 secs (1523.069 items/sec) ...
[2026-10-07T18:43:25] Walked 6 items in 0.006 seconds (1050.294 items/sec)

Type=DIR File=/cephfs/managed/dms_test/suppgrp
Type=REG File=/cephfs/managed/dms_test/suppgrp/ro/p.txt

"""


def test_build_summary_drm_dryrun_uses_walk_items():
    # 2026-10-12: rm 미리보기가 늘 files null(「삭제 대상 모름」)이었다 -- drm --dryrun 은 삭제 요약을 찍지 않는다.
    assert _build_summary("drm", DRM_DRYRUN_STDOUT, 0, "/tmp/x", dryrun=True) == {
        "returncode": 0, "files": 6, "bytes": None, **_v2("drm", True, target_items=6, tool_errors=0)}
    # 실행(dryrun 아님)은 같은 출력이면 여전히 모름 -- 실제로 지운 수를 walk 로 지어내지 않는다
    assert _build_summary("drm", DRM_DRYRUN_STDOUT, 0, "/tmp/x") == {
        "returncode": 0, "files": None, "bytes": None, **_v2("drm", tool_errors=0)}


def test_quiet_preview_never_trusts_a_walk_line():
    # 2026-10-12 보안 검토(불완전 수정): -q 는 진짜 walk 요약을 지우지만 drm 목록은 printf 라 남는다 -- 이름에 심은 가짜
    # 줄 하나가 「정확히 1개」를 만족했다. quiet 미리보기는 walk 줄을 믿지 않는다(옛 제어면·DB 변조 argv 대비).
    # d192: 상세도 계산하지 않는다(target_items·source_items 없음) -- quiet 표식만 남는다.
    fake_only = ("\nType=DIR File=/cephfs/managed/u/evil\n"
                 "[2026-10-12T01:00:00] Walked 1 items in 0.0 seconds (x)\n\n")
    assert _build_summary("drm", fake_only, 0, "/tmp/x", dryrun=True, quiet=True) == {
        "returncode": 0, "files": None, "bytes": None, **_v2("drm", True, quiet=True)}
    assert _build_summary("dsync", DSYNC_DRYRUN_STDOUT, 0, "/tmp/x", dryrun=True, quiet=True) == {
        "returncode": 0, "files": None, "bytes": None, **_v2("dsync", True, quiet=True)}
    # quiet 가 아니면 같은 출력의 가짜 줄 하나는 진짜 요약이 없으니 여전히 1개로 보인다 -- 그래서 제어면이 미리보기에
    # --quiet 를 빼는 것과 이 러너 가드가 짝이다(진짜 요약이 늘 있는 출력에서만 「정확히 1개」 규칙이 의미가 있다).
    assert _build_summary("drm", fake_only, 0, "/tmp/x", dryrun=True)["files"] == 1
    rec = _Recorder(rc=0, stdout=fake_only)
    _run(rec, _env(DMS_JR_TOOL="drm", DMS_JR_OPERATION="rm", DMS_JR_PHASE="preview",
                   DMS_JR_ARGV=json.dumps(["--quiet", "--dryrun", "/cephfs/managed/u"])))
    assert _summary(rec) == {"returncode": 0, "files": None, "bytes": None, **_v2("drm", True, quiet=True)}


def test_quiet_execution_counts_are_unknown_too():
    # d192: -q 실행도 도구가 아무것도 찍지 않는다(MFU_LOG_NONE -- ERROR 줄까지). 혹시 무언가 섞여 있어도(옛 빌드·변조) 개수를
    # 지어내지 않는다 -- 「0개 삭제」가 아니라 모름이다.
    assert _build_summary("drm", DRM_STDOUT, 0, "/tmp/x", quiet=True) == {
        "returncode": 0, "files": None, "bytes": None, **_v2("drm", quiet=True)}
    assert _build_summary("nsync", NSYNC_STDOUT, 0, "/tmp/x", quiet=True)["files"] is None


def test_run_job_drm_preview_fills_files_from_the_walk():
    rec = _Recorder(rc=0, stdout=DRM_DRYRUN_STDOUT)
    rc = _run(rec, _env(DMS_JR_TOOL="drm", DMS_JR_OPERATION="rm", DMS_JR_PHASE="preview",
                        DMS_JR_ARGV=json.dumps(["--dryrun", "/cephfs/managed/dms_test/suppgrp"])))
    assert rc == 0
    assert _summary(rec) == {"returncode": 0, "files": 6, "bytes": None,
                             **_v2("drm", True, target_items=6, tool_errors=0)}


def test_run_job_detects_dryrun_from_argv_and_fills_preview_files():
    rec = _Recorder(rc=0, stdout=DSYNC_DRYRUN_STDOUT)
    rc = _run(rec, _env(DMS_JR_TOOL="dsync", DMS_JR_OPERATION="sync", DMS_JR_PHASE="preview",
                        DMS_JR_ARGV=json.dumps(["--batch-files", "1000000", "--dryrun",
                                                "/cephfs/managed/a", "/cephfs/managed/b"])))
    assert rc == 0
    assert _summary(rec) == {"returncode": 0, "files": 2, "bytes": None,
                             **_v2("dsync", True, source_items=2, tool_errors=0)}


def test_nsync_hostfile_keeps_source_then_destination_order_as_ips():
    # 입력 순서·IP 순서·정렬 순서가 서로 다르게 -- 정렬·중복 제거 같은 재배열이 끼면 rank 의 역할(src/dst)이
    # 뒤집힌다(commands.nsync_role_map 은 위치로 역할을 준다). 정렬된 입력이면 그런 회귀를 못 잡는다.
    ips = {"dms-w5": "10.0.1.9", "dms-w2": "10.0.1.3", "dms-w0": "10.0.1.7"}

    def wait_hostfile(role=None):
        return (["dms-w5", "dms-w2"], "/tmp/s") if role == "source" else (["dms-w0"], "/tmp/d")

    def run_fn(cmd):
        if cmd[0] == "getent":
            return _R(returncode=0, stdout=f"{ips[cmd[-1]]} {cmd[-1]}\n")
        if cmd[0] == "ssh":
            return _R(returncode=0)
        return _R(returncode=0, stdout="ok")
    rec = _Recorder(run_fn=run_fn)
    rc = _run(rec, _nsync_env(), wait_hostfile=wait_hostfile)
    assert rc == 0
    assert _hostfile(rec) == "10.0.1.9 slots=2\n10.0.1.3 slots=2\n10.0.1.7 slots=2\n"


# ---- 비 UTF-8 파일 이름(2026-10-20 프로덕션: 스캔이 다 끝났는데 러너의 strict 디코드가 죽어 Failed) ----
# 가짜 run 은 str 을 돌려주므로 디코드 경로를 한 번도 안 지난다 -- 여기는 **실제 자식 프로세스**가 원시 바이트를 찍는다.

import sys  # noqa: E402

# 실 사고 이름: CP949 「다운로드」(b4 d9 bf ee b7 ce b5 e5) -- replace 하면 포탈 화면과 같은 "�ٿ�ε�".
CP949_NAME = b"\xb4\xd9\xbf\xee\xb7\xce\xb5\xe5"
BROKEN_PATH = b"/mirr24/gpu1/sy924.lee/tc_summary/" + CP949_NAME + b"/BCompare-3.3.5.15075.exe"
PRINT_STDOUT = (b"\ndscan report\ndirectory: /mirr24/gpu1/sy924.lee\n\nbroken paths\n  count: 1\n"
                b"  - " + BROKEN_PATH + b" [abnormal_time]\n\n")


def _report_bytes():
    hist = [{"bucket": "[0d,1d]", "min_age_days": 0, "max_age_days": 1, "bytes": 123}]
    head = json.dumps({
        "directory": "/mirr24/gpu1/sy924.lee", "generated_at_epoch": 1,
        "summary": {"total_entries": 510971, "total_files": 1, "total_directories": 0,
                    "total_symlinks": 0, "total_other": 0, "scan_errors": 0},
        "time_histograms": {"atime": hist, "mtime": hist, "ctime": hist},
        "broken_paths_total": 1, "broken_paths_limit": 100,
    })[:-1]
    # dscan 의 JSON 쓰기는 0x80 이상 바이트를 그대로 쓴다 -- 원시 바이트 리포트.
    return (head.encode() + b', "broken_paths": [{"path": "' + BROKEN_PATH
            + b'", "reasons": ["abnormal_time"]}]}')


def _py(code):
    return [sys.executable, "-c", code]


def test_subprocess_run_survives_non_utf8_output():
    from dms_job_runner import runner
    proc = runner._subprocess_run(_py(
        "import sys; sys.stdout.buffer.write(%r); sys.stderr.buffer.write(b'E\\xe5\\n')" % PRINT_STDOUT))
    assert proc.returncode == 0
    assert "�" in proc.stdout and "abnormal_time" in proc.stdout
    # surrogateescape 로 바꾸면 이 둘이 깨진다: 로그 파일·psycopg·JSON 응답이 서로게이트를 못 쓴다.
    proc.stdout.encode("utf-8")
    proc.stderr.encode("utf-8")


def test_subprocess_run_keeps_line_structure_for_parsers():
    # 깨진 바이트가 줄바꿈을 삼키면 walk 줄 개수 방어(parsers._DRM_WALKS)가 흔들린다 -- replace 는 ASCII 를 삼키지 않고
    # text 모드의 \r\n 정규화도 그대로다.
    from dms_job_runner import runner
    from dms_job_runner.parsers import parse_rm_dryrun_counts
    out = runner._subprocess_run(_py(
        "import sys; sys.stdout.buffer.write(b'Type=FILE File=/a/\\xe5\\n"
        "[2026-10-20T00:00:00] Walked 7 items in 0.1 seconds (1 items/sec)\\r\\n')")).stdout
    assert parse_rm_dryrun_counts(out) == (7, None)


def test_run_job_scan_with_non_utf8_name_succeeds_end_to_end(tmp_path):
    # 사고 모양 그대로: dscan --print 가 원시 바이트 경로를 찍고 rc 0 -- 잡은 성공, 개수는 리포트에서, 로그는 UTF-8.
    from dms_job_runner import runner
    (tmp_path / "dscan-report.json").write_bytes(_report_bytes())

    def run(cmd):
        if cmd[0] == "getent":
            return runner._subprocess_run(_py("print('10.0.0.1   w0')"))
        if cmd[0] in ("ssh", "sh", "chown"):
            return runner._subprocess_run(_py("pass"))
        return runner._subprocess_run(_py("import sys; sys.stdout.buffer.write(%r)" % PRINT_STDOUT))

    def write_text(path, content, *, append=False):
        if path == "/etc/passwd":
            return
        runner._write_text(path, content, append=append)

    env = {"DMS_JR_TOOL": "dscan", "DMS_JR_PROCESS_COUNT": "1", "DMS_JR_UID": "10001",
           "DMS_JR_GID": "10000", "DMS_JR_USERNAME": "alice", "DMS_JR_PROCESSES_PER_NODE": "1",
           "DMS_JR_ARTIFACT_DIR": str(tmp_path),
           "DMS_JR_ARGV": json.dumps(["--directory", "/mirr24/gpu1/sy924.lee",
                                      "--output", "$DMS_SCAN_REPORT", "--print"])}
    rc = run_job(env, run=run, write_text=write_text, read_text=lambda p: "", sleep=lambda s: None,
                 wait_hostfile=lambda: (["w0"], "/tmp/hostfile"))
    assert rc == 0
    summary = (tmp_path / "summary.json").read_bytes()
    assert summary.isascii()                                   # 제어면 read_contained_text 는 strict UTF-8
    assert json.loads(summary) == {"returncode": 0, "files": 510971, "bytes": 123, **_v2("dscan")}
    log = (tmp_path / "stdout.log").read_bytes().decode("utf-8")  # strict 로 읽힌다
    assert "BCompare-3.3.5.15075.exe [abnormal_time]" in log and "�" in log


# ---- 2026-11-26 스트리밍 러너 -- 파서 입력 동치(설계 §7.1 R6) ----
# 이 파일의 실측 픽스처를 compat 경로와 스트리밍 경로(실제 자식 프로세스)로 각각 흘려도 summary 가 전체 텍스트의 것과 같다.

_ECHO_CHILD = ("import sys; sys.stdout.buffer.write(open(sys.argv[1], 'rb').read()); sys.stdout.flush(); "
               "sys.exit(int(sys.argv[2]))")


@pytest.mark.parametrize("tool,text,dryrun", [("dsync", DSYNC_STDOUT, False), ("nsync", NSYNC_STDOUT, False),
                                              ("drm", DRM_STDOUT, False), ("dsync", DSYNC_DRYRUN_STDOUT, True),
                                              ("drm", DRM_DRYRUN_STDOUT, True)])
def test_streaming_and_compat_paths_give_the_full_text_summary(tmp_path, tool, text, dryrun):
    from dms_job_runner import stream
    want = _build_summary(tool, text, 0, "/tmp/x", dryrun=dryrun)
    (tmp_path / "o").write_bytes(text.encode())
    caps = [stream.compat(lambda command: _R(0, text))(["mpirun"], sink=stream.NullSink(), tracker=None),
            stream.run_streaming([sys.executable, "-c", _ECHO_CHILD, str(tmp_path / "o"), "0"],
                                 sink=stream.NullSink(), tracker=None)]
    for cap in caps:
        assert (cap.returncode, cap.stdout, cap.stderr, cap.overflow) == (0, text, "", None)
        assert _build_summary(tool, cap.stdout, 0, "/tmp/x", dryrun=dryrun, stderr=cap.stderr,
                              overflow=cap.overflow) == want


def test_run_job_writes_the_logs_and_the_last_progress_snapshot_through_write_text():
    # compat sink(TextSink): stdout.log·stderr.log·progress.json 을 write_text 로 한 번씩, summary.json 보다 먼저.
    rec = _Recorder(rc=0, stdout=DSYNC_STDOUT)
    assert _run(rec, _env(DMS_JR_TOOL="dsync", DMS_JR_OPERATION="sync")) == 0
    art = "/cephfs/dms/artifacts/j1/execution"
    assert rec.writes[f"{art}/stdout.log"] == DSYNC_STDOUT and rec.writes[f"{art}/stderr.log"] == ""
    snap = json.loads(rec.writes[f"{art}/progress.json"])
    assert (snap["tool"], snap["phase"], snap["ended"], snap["dryrun"]) == ("dsync", "done", True, False)
    assert "line" not in snap
