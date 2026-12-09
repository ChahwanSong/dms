"""2026-12-09 배치 사유 분석(실 배치 gpu1 전체 sync -- 1316 항목 중 Failed 237)의 러너 쪽 개선을 고정한다.

  F1·F3 dsync 중단 원인: 데이터 쓰기 ENOSPC 는 stdout ERROR 줄 없이 stderr 의 mfu_abort 레코드로만 끝난다(rc 255) --
        parsers.parse_dsync_abort 가 레코드 전체(errno 집합·꼬리 파일·쓰기/읽기)로 destination_full 을 가른다.
  F4    dsync 미리보기 링크 비교 실패(목록을 만든 뒤 소스 링크가 사라짐) -> preview_source_link_unreadable, op readlink.
  F5    원인 줄이 errno 꼬리 정규식 밖(short-read·백틱 없는 truncate)이면 표본이 비던 것 -> 표본 확장 + 대체 표본 copy.
  F6    속성(utime 등)만 ENOSPC 로 실패한 실행 -> destination_full_attributes(metadata_errors 줄 카운터).

고정 출력은 포크 7a3189c dsync 를 dms-k8s 실행 모양(--batch-files 1000000 --bufsize 4194304 --chown 0:0 -- dms-k8s 는 모든 잡이
root)으로 돌린 실측을 줄인 것이다(dms-k8s 세션의 실측 출력 -- E1·E2·fa·r16·C1·C7·R1·X2·X6). dms-ssc 의 실행 모양은 다르다(특권 root
잡은 --chown 없음, LDAP 잡은 --chown uid:gid -- execution_manifests._auto_chown). 판정은 errno·줄 모양만 보므로 그대로 쓴다.

dms-ssc 이식(dms-k8s 6149d550·eaf19640·e43cf72b 의 러너 부분 손 이식): 러너의 판정은 도구 출력·summary 만 보고 실행 신원(root ·
LDAP uid)을 입력으로 받지 않으므로 위 시험은 그대로 옮겼다. 맨 끝 「dms-ssc 전용」 절은 비 root(LDAP 신원) 잡에서만 생기는 출력을
더 고정한다 -- dms-k8s 는 모든 잡이 root 라 겪지 않는 경우다."""
from dms_job_runner import parsers, runner
from dms_job_runner.runner import _build_summary

TS = "[2026-12-09T00:30:06] "
IO = "/release/mpifileutils/src/common/mfu_io.c"
BANNER = ("--------------------------------------------------------------------------\n"
          "MPI_ABORT was invoked on rank 0 in communicator MPI_COMM_WORLD\nwith errorcode -1.\n")


def _abort(path, errno, text, line=1055, verb="write"):
    return f"ABORT: rank X on HOST: Failed to {verb} file {path} errno={errno} ({text}) @ {IO}:{line}\n"


def _err(rank, src, msg):
    return f"{TS}[{rank}] [{src}] ERROR: {msg}\n"


ENOSPC = "No space left on device"
E1_STDERR = _abort("/mnt/small/dst/d1/f21", 28, ENOSPC) + BANNER
# E2 unlinkonly: 제거 단계 unlink ENOSPC 10 + Remove failed + 쓰기 중단(실측 tool_errors 11).
E2_STDOUT = "".join(_err(0, "/release/mpifileutils/src/common/mfu_flist_remove.c:84",
                         f"Failed to unlink `/mnt/small/dst/d1/f{i:02d}' (errno=28 {ENOSPC})") for i in range(1, 11))
E2_STDOUT += _err(0, "/release/mpifileutils/src/common/mfu_flist_remove.c:761", "Remove failed for 10 of 10 items")
E2_STDERR = _abort("/mnt/small/dst/d1/f01", 28, ENOSPC) + _abort("/mnt/small/dst/d1/f04", 28, ENOSPC) + BANNER


def _reason(stdout, stderr, rc=255, *, dryrun=False, tool="dsync", **kw):
    return _build_summary(tool, stdout, rc, "/x", dryrun=dryrun, stderr=stderr, **kw)


# ---- F1·F3 중단 원인 ----

def test_write_enospc_abort_without_any_error_line_is_destination_full():
    # E1(실 배치 표본 없는 24건과 같은 모양): stdout 에 ERROR 줄 0, stderr 레코드 하나 -- 예전엔 tool_aborted.
    s = _reason("", E1_STDERR)
    assert s["reason"] == "destination_full" and s["aborted"] is True
    assert s["abort"] == {"op": "write", "errnos": [28], "site": "mfu_io.c:1055"}
    assert s["files"] is None and s["bytes"] is None                # 중단이면 반영 수는 모름 그대로


def test_earlier_phase_enospc_samples_do_not_decide_the_abort():
    # E2: 표본은 앞 단계 unlink ENOSPC 뿐이고 원인은 쓰기 중단 레코드다 -- 레코드로 정한다(표본 폴백 아님).
    s = _reason(E2_STDOUT, E2_STDERR)
    assert s["reason"] == "destination_full"
    assert [x["op"] for x in s["failure_samples"]] == ["unlink"] * 10 and s["tool_errors"] == 11


def test_unlink_enospc_samples_alone_do_not_rescue_a_non_space_abort():
    # 앞 단계 표본이 ENOSPC 여도 중단 레코드가 EIO 면 원인은 EIO -- 표본 폴백을 하지 않는다(예전과 같이 tool_aborted).
    s = _reason(E2_STDOUT, _abort("/d/f", 5, "Input/output error") + BANNER)
    assert s["reason"] == "tool_aborted" and s["abort"]["errnos"] == [5]


def test_quota_abort_is_destination_full_and_erofs_is_read_only():
    assert _reason("", _abort("/d/f", 122, "Disk quota exceeded") + BANNER)["reason"] == "destination_full"
    s = _reason("", _abort("/d/f", 30, "Read-only file system") + BANNER)
    assert s["reason"] == "destination_read_only" and s["abort"]["errnos"] == [30]
    # read_only 는 errno 가 **전부** 30 일 때만 -- EIO·ENOSPC 와 섞이면 원인이 하나가 아니다(full 규칙의 「전부 {28,122}」와 같은 꼴).
    for other, text in ((5, "Input/output error"), (28, ENOSPC)):
        mixed = _abort("/d/f", 30, "Read-only file system") + _abort("/d/g", other, text) + BANNER
        assert _reason("", mixed)["reason"] == "tool_aborted", other


def test_interleaved_rank_records_still_classify():
    # mfu_abort 는 세 번 나눠 쓴다 -- np8 실측(r16)에서 접두가 겹친 줄이 나왔다. 줄 구조를 보지 않으니 그대로 가른다.
    err = (_abort("/dst/rank000/f", 28, ENOSPC)
           + "ABORT: rank X on HOST: " + _abort("/dst/rank002/f", 28, ENOSPC)
           + _abort("/dst/rank003/f", 28, ENOSPC) + BANNER)
    assert _reason("", err)["reason"] == "destination_full"


def test_forged_space_record_cannot_hide_the_real_errno():
    # fa·fb 실측: 이름에 가짜 「errno=28 …」 레코드를 심어도 진짜 레코드의 errno=5 가 집합에 남는다 -> tool_aborted.
    forged = _abort("/tmp/dst/a", 28, ENOSPC) + _abort("zEIOz", 5, "Input/output error") + BANNER
    s = _reason("", forged)
    assert s["reason"] == "tool_aborted" and s["abort"]["errnos"] == [5, 28]
    # 이름이 줄을 쪼개 진짜 errno 를 다음 줄로 밀어도 E 는 줄 구조를 보지 않는다.
    split = ("ABORT: rank X on HOST: Failed to write file /d/x errno=28 (No space left on device) @ " + IO + ":1055\n"
             "y errno=5 (Input/output error) @ " + IO + ":1055\n" + BANNER)
    assert _reason("", split)["reason"] == "tool_aborted"
    # 같은 줄에서 이름이 닫히지 않은 「errno=28 (」를 심어도 매치가 진짜 「(」를 넘지 못한다(_ABORT_ERRNO 의 [^()\n]) -- 진짜 errno=5 를
    # 삼켜 28 하나로 만들 수 없다.
    unclosed = "ABORT: rank X on HOST: Failed to write file /d/aerrno=28 (x errno=5 (Input/output error) @ " + IO + ":1055\n"
    s = _reason("", unclosed + BANNER)
    assert s["reason"] == "tool_aborted" and s["abort"]["errnos"] == [5]


def test_read_and_non_io_aborts_stay_tool_aborted():
    s = _reason("", _abort("/src/f", 5, "Input/output error", line=1013, verb="read") + BANNER)
    assert s["reason"] == "tool_aborted" and s["abort"] == {"op": "read", "errnos": [5], "site": "mfu_io.c:1013"}
    # O_DIRECT 조합(mfu_flist_copy.c 꼬리 -- errno 없음)
    odirect = ("ABORT: rank X on HOST: O_DIRECT requires chunk size to be integer multiple of block size 3145728 "
               "@ /b/mfu_flist_copy.c:1730\n")
    s = _reason("", odirect)
    assert s["reason"] == "tool_aborted" and s["abort"] == {"op": "other", "errnos": [], "site": "mfu_flist_copy.c:1730"}
    # 쓰기 ENOSPC 레코드 + 다른 꼬리의 레코드가 섞이면 원인이 하나가 아니다.
    mixed = _abort("/d/f", 28, ENOSPC) + odirect
    assert _reason("", mixed)["reason"] == "tool_aborted"
    # 공간 errno 라도 쓰기가 아니면(읽기 쪽 ENOSPC -- 소스 파일시스템 사정) 목적지 공간 부족이 아니다.
    s = _reason("", _abort("/s/f", 28, ENOSPC, line=1013, verb="read") + BANNER)
    assert s["reason"] == "tool_aborted" and s["abort"]["op"] == "read"
    # 쓰기 레코드의 이름이 「Failed to read file 」를 품으면 쓰기·읽기가 둘 다라 op other -- 판정은 None 쪽으로만 민다.
    s = _reason("", _abort("/d/Failed to read file x", 28, ENOSPC) + BANNER)
    assert s["reason"] == "tool_aborted" and s["abort"]["op"] == "other"
    # 「 @ 파일:줄」 꼬리가 없는 레코드(어디서 났는지 모름)는 mfu_io 라고 볼 수 없다 -- 빈 꼬리 목록의 all() 이 참이 되지 않게.
    no_tail = "ABORT: rank X on HOST: Failed to write file /d/f errno=28 (No space left on device)\n"
    s = _reason("", no_tail + BANNER)
    assert s["reason"] == "tool_aborted" and s["abort"] == {"op": "write", "errnos": [28], "site": None}
    # 배너만(libcircle·DTCMP 내부 중단 등)
    s = _reason("", BANNER)
    assert s["reason"] == "tool_aborted" and s["abort"] == {"op": "other", "errnos": [], "site": None}


def test_preview_and_drm_aborts_keep_tool_aborted():
    # 미리보기는 데이터를 쓰지 않는다 -- 실행 문구(destination_full)를 붙이지 않는다. drm 도 원인 판정 없음(상세만).
    assert _reason("", E1_STDERR, dryrun=True)["reason"] == "tool_aborted"
    s = _reason("", E1_STDERR, tool="drm")
    assert s["reason"] == "tool_aborted" and s["abort"]["op"] == "write"


def test_quiet_run_still_reads_the_abort_record():
    # -q 는 stdout 의 ERROR 줄을 지우지만 stderr 의 mfu_abort 레코드는 남는다.
    s = _reason("", E1_STDERR, quiet=True)
    assert s["reason"] == "destination_full" and s["abort"]["errnos"] == [28] and s["quiet"] is True


def test_truncated_stderr_head_drops_the_abort_cause():
    # stderr 파서 머리가 잘렸으면 뒤쪽 레코드(EIO 일 수 있다)를 못 봤다 -- 원인을 버리고 tool_aborted.
    overflow = {"truncated": False, "keep_gap": 0, "parse_lost": False, "head_text": None, "counters": {},
                "errno_lines": [], "aborted_seen": False, "stderr_truncated": True}
    s = _reason("", E1_STDERR, overflow=overflow)
    assert s["reason"] == "tool_aborted" and "abort" not in s and s["aborted"] is True


def test_stdout_overflow_with_a_gap_keeps_the_stderr_abort_cause():
    # stdout 넘침(링이 줄을 밀어냄)은 stderr 판정과 무관하다 -- dsync gap 경로가 abort 키를 잃지 않는다.
    head = TS + "Walking source path\n"
    overflow = {"truncated": True, "keep_gap": 3, "parse_lost": False, "head_text": head,
                "counters": {"tool_errors": 0, "copy_failed": 0, "create_failed": 0, "metadata_errors": 0},
                "errno_lines": [], "aborted_seen": False, "stderr_truncated": False}
    s = _reason(head, E1_STDERR, overflow=overflow)
    assert s["reason"] == "destination_full" and s["abort"]["errnos"] == [28] and s["output_truncated"] is True


def test_parse_dsync_abort_shape_and_bounds():
    assert parsers.parse_dsync_abort("") == (None, None)
    assert parsers.parse_dsync_abort(None) == (None, None)
    # 엉뚱한 꼬리 파일 이름(제어 문자)·긴 줄 번호는 site 로 싣지 않는다 -- summary 는 짧은 ASCII. 공백 없는 이름이라 꼬리 정규식
    # (\S+)에는 맞고 basename·줄 길이 검사에서 걸러진다.
    detail, cause = parsers.parse_dsync_abort("ABORT: rank X on HOST: x errno=28 (y) @ /a/bc\x01d.c:12\n")
    assert detail["site"] is None and cause is None
    detail, _ = parsers.parse_dsync_abort("ABORT: rank X on HOST: x errno=28 (y) @ /a/mfu_io.c:1234567\n")
    assert detail["site"] is None
    # site 는 마지막 꼬리(읽기 1013 뒤 쓰기 1055 -- 마지막 레코드).
    two = _abort("/s/f", 5, "Input/output error", line=1013, verb="read") + _abort("/d/g", 28, ENOSPC) + BANNER
    assert parsers.parse_dsync_abort(two)[0]["site"] == "mfu_io.c:1055"
    many = "".join(_abort("/d", n, "x") for n in range(1, 20)) + BANNER
    assert len(parsers.parse_dsync_abort(many)[0]["errnos"]) == 8
    # 범위 밖 errno(0 「Success」·4096 이상)는 보이지 않고(-1 표식은 errnos 에 싣지 않는다) 원인을 막는다 -- ENOSPC 와 함께여도 full 아님.
    for bad, text in ((0, "Success"), (5000, "Unknown error 5000")):
        s = _reason("", _abort("/d/f", 28, ENOSPC) + _abort("/d/g", bad, text) + BANNER)
        assert s["reason"] == "tool_aborted" and s["abort"]["errnos"] == [28], bad


# ---- F4 미리보기 링크 ----

def _src_link(rank, name, errno=2, text="No such file or directory"):
    return _err(rank, "/release/mpifileutils/src/common/mfu_util.c:1028",
                f"Failed to read source link `/t/src/d/{name}' readlink() (errno={errno} {text})")


def _pair(rank, name):
    return _err(rank, "/release/mpifileutils/src/dsync/dsync.c:2215",
                f"Failed to readlink on /t/src/d/{name} and/or /t/dst/d/{name}. Assuming contents are different.")


def _walk_enoent(name):
    return _err(0, "/release/mpifileutils/src/common/mfu_flist_walk.c:516",
                f"Failed to stat: '/t/src/d/{name}' (errno=2 No such file or directory)")


C1 = "".join(_src_link(r, f"vl_{i}") + _pair(r, f"vl_{i}") for r, i in ((0, 1), (0, 2), (1, 3)))


def test_source_link_vanished_during_preview_is_its_own_reason():
    s = _reason(C1, "", 1, dryrun=True)
    assert s["reason"] == "preview_source_link_unreadable"
    assert {x["op"] for x in s["failure_samples"]} == {"readlink"}         # 예전엔 「read」(소스 읽기 실패처럼 보였다)
    assert "_source_links_gone" not in s                                    # 내부 근거는 summary 에 싣지 않는다
    # walk ENOENT 가 함께 있어도(소스가 바뀌는 중 -- C7 실측) 같은 사유.
    assert _reason(_walk_enoent("vw_1") + C1, "", 1, dryrun=True)["reason"] == "preview_source_link_unreadable"
    # ENOTDIR(상위가 바뀜)·EINVAL(링크가 아닌 것으로 바뀜)도 「사라졌거나 바뀌었다」다(_LINK_GONE_ERRNOS).
    for n, text in ((20, "Not a directory"), (22, "Invalid argument")):
        out = _src_link(0, "vl_1", n, text) + _pair(0, "vl_1")
        assert _reason(out, "", 1, dryrun=True)["reason"] == "preview_source_link_unreadable", n


def test_other_preview_link_failures_stay_preview_failed():
    dst = _err(0, "/release/mpifileutils/src/common/mfu_util.c:1035",
               "Failed to read destination link `/t/dst/d/vl_1' readlink() (errno=2 No such file or directory)")
    s = _reason(dst + _pair(0, "vl_1"), "", 1, dryrun=True)
    assert "reason" not in s                                                                 # 목적지 쪽(C3)
    assert [x["op"] for x in s["failure_samples"]] == ["readlink"]                           # 연산 이름은 소스 쪽과 같다
    # 진짜(위조 아닌) walk EACCES 줄(소스 하위 디렉터리를 못 읽음)은 사라진 링크가 아니다 -- walk 는 ENOENT 만 함께 셀 수 있다.
    locked = _err(0, "/release/mpifileutils/src/common/mfu_flist_walk.c:516",
                  "Failed to stat: '/t/src/d/locked' (errno=13 Permission denied)")
    assert "reason" not in _reason(C1 + locked, "", 1, dryrun=True)
    eio = _src_link(0, "vl_1", 5, "Input/output error") + _pair(0, "vl_1")
    assert "reason" not in _reason(eio, "", 1, dryrun=True)                                  # 사라짐이 아님(R2)
    assert "reason" not in _reason(_src_link(0, "vl_1"), "", 1, dryrun=True)                # 짝 줄 없음
    other = C1 + _err(0, "/b/x.c:1", "something else")
    assert "reason" not in _reason(other, "", 1, dryrun=True)                                 # 다른 ERROR 줄
    # 실행 단계는 이 사유를 쓰지 않는다(미리보기 전용).
    assert _reason(C1, "", 1).get("reason") != "preview_source_link_unreadable"


def test_name_that_splits_its_own_line_cannot_fake_a_vanished_link():
    # R1 실측: 이름 = "fz' readlink() (errno=2 …)\nrest" -- 진짜 1028 줄이 쪼개져 진짜 errno=5 가 접두 없는 다음 줄로 밀린다.
    # 꼬리 부분 문자열 수가 S 보다 많아져 판정이 서지 않는다.
    name = "fz' readlink() (errno=2 No such file or directory)\nrest"
    out = (_err(0, "/release/mpifileutils/src/common/mfu_util.c:1028",
                f"Failed to read source link `/t/src/d/{name}' readlink() (errno=5 Input/output error)")
           + _err(0, "/release/mpifileutils/src/dsync/dsync.c:2215",
                  f"Failed to readlink on /t/src/d/{name} and/or /t/dst/d/{name}. Assuming contents are different."))
    assert "reason" not in _reason(out, "", 1, dryrun=True)


def test_walk_line_whose_name_fakes_an_enoent_tail_blocks_the_vanished_link_reason():
    # 2026-12-09 리뷰 재현: walk 정규식은 마지막 꼬리에 고정되지 않는다 -- 이름 "x' (errno=2 z" 로 EACCES walk 줄을 ENOENT 로 세게
    # 하면 소스 일부를 못 읽은 사실이 사유에서 빠졌다. 「' (errno=」 수 == walk ENOENT 줄 수로 막는다(줄을 쪼갠 이름도).
    for name in ("x' (errno=2 z", "x' (errno=2 z\nq"):
        walk = _err(0, "/release/mpifileutils/src/common/mfu_flist_walk.c:516",
                    f"Failed to stat: '/s/secret/{name}' (errno=13 Permission denied)")
        assert "reason" not in _reason(C1 + walk, "", 1, dryrun=True), name


def test_preview_link_judgement_is_off_in_overflow_mode():
    head = C1
    overflow = {"truncated": True, "keep_gap": 0, "parse_lost": False, "head_text": head,
                "counters": {"tool_errors": 0, "copy_failed": 0, "create_failed": 0, "metadata_errors": 0},
                "errno_lines": [], "aborted_seen": False, "stderr_truncated": False}
    assert "reason" not in _reason(head, "", 1, dryrun=True, overflow=overflow)


# ---- F5 표본 확장 ----

COPY_SRC = "/release/mpifileutils/src/common/mfu_flist_copy.c"


def test_short_read_cause_becomes_a_sample_without_inventing_an_errno():
    # X6 실측(복사 중 소스가 줄어듦): 원인 줄 1791(errno 없음) + Failed to copy 2256.
    out = (_err(1, f"{COPY_SRC}:1791", "Source file `/s/d/f1' shorter than expected size of 4 bytes")
           + _err(1, f"{COPY_SRC}:2256", "Failed to copy `/s/d/f1' to `/t/d/f1'"))
    s = _reason(out, "", 1)
    assert s["failure_samples"] == [{"op": "short-read", "path": "/s/d/f1", "errno": None}]
    assert s["reason"] == "sync_items_failed" and s["copy_failed"] == 1
    # --direct 의 문구(1774 「exceeded short read limit, maybe shorter than expected」)도 같은 표본이다.
    direct = (_err(1, f"{COPY_SRC}:1774", "Source file `/s/d/f1' exceeded short read limit, maybe shorter than expected "
                                          "size of 4 bytes")
              + _err(1, f"{COPY_SRC}:2256", "Failed to copy `/s/d/f1' to `/t/d/f1'"))
    assert _reason(direct, "", 1)["failure_samples"] == [{"op": "short-read", "path": "/s/d/f1", "errno": None}]


def test_bare_truncate_line_is_a_sample_with_its_errno():
    out = (_err(0, f"{COPY_SRC}:1877", "Failed to truncate destination file: /t/d/f1 (errno=28 No space left on device)")
           + _err(0, f"{COPY_SRC}:2256", "Failed to copy `/s/d/f1' to `/t/d/f1'"))
    s = _reason(out, "", 1)
    assert s["failure_samples"] == [{"op": "truncate", "path": "/t/d/f1", "errno": 28}]
    assert s["reason"] == "destination_full"


def test_copy_line_is_a_fallback_sample_only_when_its_cause_was_not_sampled():
    cause = _err(0, f"{COPY_SRC}:2092", "Failed to open input file `/s/a' (errno=2 No such file or directory)")
    out = (cause + _err(0, f"{COPY_SRC}:2256", "Failed to copy `/s/a' to `/t/a'")
           + _err(0, f"{COPY_SRC}:2256", "Failed to copy `/s/b' to `/t/b'"))
    s = _reason(out, "", 1)
    assert s["failure_samples"] == [{"op": "open", "path": "/s/a", "errno": 2},
                                    {"op": "copy", "path": "/s/b", "errno": None}]
    # 합성 「Failed to copy … (errno=」(옛 고정값)은 한 줄이 두 모양에 걸린다 -- 표본은 하나.
    synth = _err(0, f"{COPY_SRC}:2256", "Failed to copy `/s/c' to `/t/c' (errno=28 No space left on device)")
    assert len(_reason(synth, "", 1)["failure_samples"]) == 1
    # 같은 소스의 대체 copy 줄이 두 번(여러 rank 가 한 파일의 청크를 썼다)이어도 표본은 하나.
    dup = _err(0, f"{COPY_SRC}:2256", "Failed to copy `/s/d' to `/t/d'")
    assert parsers.failure_samples(dup + dup) == [{"op": "copy", "path": "/s/d", "errno": None}]


def test_sample_cap_and_order_hold_across_line_shapes():
    lines = []
    for i in range(8):
        lines.append(_err(0, f"{COPY_SRC}:1791", f"Source file `/s/{i}' shorter than expected size of 4 bytes"))
        lines.append(_err(0, f"{COPY_SRC}:2256", f"Failed to copy `/s/{i}' to `/t/{i}'"))
    samples = _reason("".join(lines), "", 1)["failure_samples"]
    assert [x["path"] for x in samples] == [f"/s/{i}" for i in range(8)] and len(samples) == 8
    many = "".join(_err(0, f"{COPY_SRC}:2256", f"Failed to copy `/s/{i}' to `/t/{i}'") for i in range(30))
    assert len(_reason(many, "", 1)["failure_samples"]) == 10


def test_overflow_candidates_are_split_into_errno_and_plain():
    kind = parsers.sample_line_kind
    assert kind(_err(0, f"{COPY_SRC}:1791", "Source file `/s/x' shorter than expected size of 4 bytes")[:-1]) == "plain"
    assert kind(_err(0, f"{COPY_SRC}:2256", "Failed to copy `/s/x' to `/t/x'")[:-1]) == "plain"
    assert kind(_err(0, f"{COPY_SRC}:1877", "Failed to truncate destination file: /t/x (errno=28 x)")[:-1]) == "errno"
    assert kind(_err(0, f"{COPY_SRC}:2092", "Failed to open input file `/s/x' (errno=13 x)")[:-1]) == "errno"
    # 한 줄이 두 모양에 걸리면 앞 모양(errno 꼬리 줄) -- SampleWindow 와 같은 우선순위.
    assert kind(_err(0, f"{COPY_SRC}:2256", "Failed to copy `/s/x' to `/t/x' (errno=28 x)")[:-1]) == "errno"
    assert kind(TS + "Walking source path") is None


def _short_copy(i):
    return (_err(0, f"{COPY_SRC}:1791", f"Source file `/s/sr{i}' shorter than expected size of 300000 bytes")
            + _err(0, f"{COPY_SRC}:2256", f"Failed to copy `/s/sr{i}' to `/t/sr{i}'"))


def test_errno_less_samples_never_push_a_space_errno_out_of_the_window():
    # 2026-12-09 리뷰 재현: short-read·copy 10쌍 뒤의 ENOSPC·EROFS 줄이 표본 창(10) 밖으로 밀려 사유가 일반 사유로 떨어졌다.
    # errno 표본은 따로 앞 10개 -- errno null 표본은 남은 칸만 쓴다.
    pairs = "".join(_short_copy(i) for i in range(10))
    mknod = _err(0, f"{COPY_SRC}:1273", "File `/t/fifo0' mknod() failed (errno=28 No space left on device)")
    s = _reason(pairs + mknod, "", 1)
    assert s["reason"] == "destination_full"
    assert s["failure_samples"][-1] == {"op": "mknod", "path": "/t/fifo0", "errno": 28}
    assert [x["op"] for x in s["failure_samples"]] == ["short-read"] * 9 + ["mknod"]
    erofs = _err(0, f"{COPY_SRC}:1273", "File `/t/fifo0' mknod() failed (errno=30 Read-only file system)")
    assert _reason(pairs + erofs, "", 1)["reason"] == "destination_read_only"
    # 갱신 단계(복사 단계 뒤)의 chown EDQUOT, 원인 줄이 표본 모양이 아닌 sparse 쓰기 오류(대체 copy 10개) 뒤에도.
    chown = "".join(_err(0, f"{COPY_SRC}:485", f"Failed to change ownership on `/t/old{i}' lchown() "
                                                f"(errno=122 Disk quota exceeded)") for i in range(3))
    assert _reason(pairs + chown, "", 1)["reason"] == "destination_full"
    sparse = "".join(_err(0, f"{COPY_SRC}:2037", f"Write error when copying from `/s/sp{i}' to `/t/sp{i}'")
                     + _err(0, f"{COPY_SRC}:2256", f"Failed to copy `/s/sp{i}' to `/t/sp{i}'") for i in range(10))
    assert _reason(sparse + chown, "", 1)["reason"] == "destination_full"


def test_sample_window_stops_at_ten_errno_samples_and_is_linear_in_memory():
    errs = "".join(_err(0, f"{COPY_SRC}:2092", f"Failed to open input file `/s/e{i}' (errno=13 Permission denied)")
                   for i in range(15))
    samples = parsers.failure_samples(errs)
    assert [x["path"] for x in samples] == [f"/s/e{i}" for i in range(10)]
    # errno null 몫도 상한에서 멈춘다 -- 64 MiB 머리의 copy 줄 전부를 쥐지 않는다(_plain ≤ 10, _seen = 표본 경로뿐 ≤ 2×상한).
    window = parsers.SampleWindow()
    window.feed("".join(_err(0, f"{COPY_SRC}:2256", f"Failed to copy `/s/c{i}' to `/t/c{i}'") for i in range(500)))
    assert len(window._plain) == 10 and len(window._seen) <= 20
    assert [x["path"] for x in window.samples()] == [f"/s/c{i}" for i in range(10)]
    # 조각 둘(넘침 모드의 머리 + 넘친 구간)은 한 창 -- 머리의 원인 표본이 넘친 구간의 같은 경로 copy 줄을 막는다.
    head = _err(0, f"{COPY_SRC}:2092", "Failed to open input file `/s/a' (errno=13 Permission denied)")
    rest = _err(0, f"{COPY_SRC}:2256", "Failed to copy `/s/a' to `/t/a'")
    assert parsers.failure_samples(head, rest) == parsers.failure_samples(head + rest) == [
        {"op": "open", "path": "/s/a", "errno": 13}]


# ---- F6 속성만 ----

def _utime(rank, path, errno=28, text=ENOSPC):
    return _err(rank, f"{COPY_SRC}:650", f"Failed to change timestamps on `{path}' utime() (errno={errno} {text})")


X2 = (TS + "Updating timestamps on newly copied files\n" + TS + "Completed updating timestamps\n"
      + _utime(1, "/t/d/f1") + TS + "Completed sync\n")


def test_attribute_only_enospc_is_its_own_reason():
    s = _reason(X2, "", 1)
    assert s["reason"] == "destination_full_attributes"
    assert (s["metadata_errors"], s["tool_errors"], s["copy_failed"], s["create_failed"]) == (1, 1, 0, 0)


def test_any_non_attribute_error_line_keeps_destination_full():
    copy = _err(0, f"{COPY_SRC}:2256", "Failed to copy `/s/a' to `/t/a'")
    assert _reason(X2 + copy, "", 1)["reason"] == "destination_full"
    mkdir = _err(0, f"{COPY_SRC}:1029", "Create `/t/n' mkdir() failed (errno=28 No space left on device)")
    assert _reason(X2 + mkdir, "", 1)["reason"] == "destination_full"
    walk = _err(0, "/release/mpifileutils/src/common/mfu_flist_walk.c:516",
                "Failed to stat: '/s/x' (errno=13 Permission denied)")
    assert _reason(X2 + walk, "", 1)["reason"] == "destination_full"
    # 속성 실패가 ENOSPC 가 아니면(EPERM 만) 공간 사유가 아니다.
    eperm = TS + "Updating timestamps on newly copied files\n" + _utime(0, "/t/x", 1, "Operation not permitted")
    assert _reason(eperm, "", 1).get("reason") != "destination_full_attributes"


def test_attribute_failures_on_a_successful_run_get_no_reason():
    # X1 실측: 새로 복사한 파일의 utime ENOSPC 는 반환값을 버려 rc 0 -- 사유 없음, 줄 수만 싣는다.
    s = _reason(X2, "", 0)
    assert "reason" not in s and s["metadata_errors"] == 1


def test_metadata_errors_counts_lines_including_overflow():
    assert ("metadata_errors", parsers._DSYNC_META_ERROR) in parsers.LINE_COUNTERS
    head = X2
    overflow = {"truncated": True, "keep_gap": 0, "parse_lost": False, "head_text": head,
                "counters": {"tool_errors": 5, "copy_failed": 0, "create_failed": 0, "metadata_errors": 5},
                "errno_lines": [], "aborted_seen": False, "stderr_truncated": False}
    s = _reason(head, "", 1, overflow=overflow)
    assert (s["metadata_errors"], s["tool_errors"]) == (6, 6) and s["reason"] == "destination_full_attributes"


def test_new_reason_codes_are_in_the_runner_set():
    assert {runner.DESTINATION_FULL_ATTRIBUTES, runner.PREVIEW_SOURCE_LINK_UNREADABLE} <= runner.TOOL_FAILURE_REASONS


# ---- 지연 쓰기 오류(포크가 fsync·close 실패를 그 파일의 복사 실패로 센다 -- BACKLOG 「dsync 지연 쓰기 오류가 버려진다」) ----
# 포크 줄 모양(결정): "Failed to fsync|close output file `<목적지>' (errno=N …)"(ERROR) → 비우기 실패면 "Failed to truncate destination file:
# <목적지> (errno=N …)"(ERROR), 성공이면 "Truncated `<목적지>' to 0 bytes after a failed write-back; the next sync copies it again"(WARN --
# 수준 단어 없음) → 「Failed to copy `src' to `dst'」(rc 1).

WB_WALKS = (TS + "Walking source path\n" + TS + "Walked 3 items in 0.001 seconds (2489.3 items/sec)\n"
            + TS + "Walking destination path\n" + TS + "Walked 0 items in 0.001 seconds (0.0 items/sec)\n"
            + TS + "Copying items to destination\n" + TS + "Creating 1 directories\n" + TS + "Creating 2 files.\n"
            + TS + "Copying data.\n")
WB_FINAL = (TS + "Started: Dec-09-2026,00:30:06\n" + TS + "Completed: Dec-09-2026,00:30:06\n" + TS + "Seconds: 0.049\n"
            + TS + "Items: 3\n" + TS + "  Directories: 1\n" + TS + "  Files: 2\n" + TS + "  Links: 0\n"
            + TS + "Data: 10.000 B (10 bytes)\n" + TS + "Rate: 204.082 B/s (10 bytes in 0.049 seconds)\n"
            + TS + "Updating timestamps on newly copied files\n" + TS + "Completed updating timestamps\n"
            + TS + "Completed sync\n")
EDQUOT = "Disk quota exceeded"
EIO = "Input/output error"


def _writeback(op, name, errno, text, *, truncate_errno=None, warn_before_copy=True):
    """한 파일의 지연 쓰기 실패 블록(포크 줄 모양 그대로 -- 위 주석)."""
    fail = _err(0, f"{COPY_SRC}:{262 if op == 'fsync' else 268}", f"Failed to {op} output file `/t/d/{name}' (errno={errno} {text})")
    if truncate_errno is None:
        after = TS + f"Truncated `/t/d/{name}' to 0 bytes after a failed write-back; the next sync copies it again\n"
    else:
        after = _err(0, f"{COPY_SRC}:274", f"Failed to truncate destination file: /t/d/{name} (errno={truncate_errno} {EIO})")
    copy = _err(0, f"{COPY_SRC}:2256", f"Failed to copy `/s/d/{name}' to `/t/d/{name}'")
    return fail + (after + copy if warn_before_copy else copy + after)


def test_writeback_heads_map_to_their_own_ops():
    assert parsers._mfu_op("Failed to fsync output file ", " ") == "fsync"
    assert parsers._mfu_op("Failed to close output file ", " ") == "close"
    # 기존 머리는 그대로(긴 접두 우선 규칙).
    assert parsers._mfu_op("Failed to open output file ", " ") == "open"
    assert parsers._mfu_op("Failed to copy ", "' to `") == "copy"


def test_fsync_enospc_is_destination_full_and_the_warn_line_is_not_an_error():
    for warn_before_copy in (True, False):
        out = WB_WALKS + _writeback("fsync", "f1", 28, ENOSPC, warn_before_copy=warn_before_copy) + WB_FINAL
        s = _reason(out, "", 1)
        assert s["reason"] == "destination_full"
        assert s["failure_samples"] == [{"op": "fsync", "path": "/t/d/f1", "errno": 28}]   # 대체 copy 표본은 같은 경로라 빠진다
        # WARN 「Truncated …」는 ERROR 가 아니다 -- tool_errors = fsync 줄 + copy 줄.
        assert (s["tool_errors"], s["copy_failed"], s["create_failed"], s["metadata_errors"]) == (2, 1, 0, 0)
        assert s["files"] == s["copied_items"] == 2 and s["bytes"] == 10          # Items 3 − 「Failed to copy」 1


def test_close_edquot_is_destination_full():
    out = WB_WALKS + _writeback("close", "f2", 122, EDQUOT) + WB_FINAL
    s = _reason(out, "", 1)
    assert s["reason"] == "destination_full"
    assert s["failure_samples"] == [{"op": "close", "path": "/t/d/f2", "errno": 122}]


def test_fsync_eio_falls_to_the_generic_copy_failure_reason():
    # 공간·읽기 전용이 아닌 errno 는 사유 규칙 2·3 에 안 걸린다 -- copy_failed > 0 이라 규칙 7(sync_items_failed).
    out = WB_WALKS + _writeback("fsync", "f1", 5, EIO) + WB_FINAL
    s = _reason(out, "", 1)
    assert s["reason"] == "sync_items_failed"
    assert s["failure_samples"] == [{"op": "fsync", "path": "/t/d/f1", "errno": 5}]
    # 비우기까지 실패하면 그 줄도 표본(백틱 없는 truncate)이고 ERROR 로 센다.
    out = WB_WALKS + _writeback("close", "f1", 5, EIO, truncate_errno=5) + WB_FINAL
    s = _reason(out, "", 1)
    assert s["reason"] == "sync_items_failed" and s["tool_errors"] == 3
    assert s["failure_samples"] == [{"op": "close", "path": "/t/d/f1", "errno": 5},
                                    {"op": "truncate", "path": "/t/d/f1", "errno": 5}]


def test_writeback_failure_next_to_attribute_failures_is_not_attributes_only():
    # 갱신 단계의 utime ENOSPC 와 섞여도 지연 쓰기 실패는 속성 줄이 아니다 -- copy_failed 1, tool_errors > metadata_errors.
    final = WB_FINAL.replace(TS + "Completed sync\n", _utime(1, "/t/d/old") + TS + "Completed sync\n")
    out = WB_WALKS + _writeback("fsync", "f1", 28, ENOSPC) + final
    s = _reason(out, "", 1)
    assert s["reason"] == "destination_full"
    assert (s["metadata_errors"], s["tool_errors"], s["copy_failed"]) == (1, 3, 1)
    # 「Failed to copy」가 없는 (가상의) 출력이라도 fsync 줄이 ERROR 로 세져 등식(tool_errors == metadata_errors)이 깨진다.
    lone = _err(0, f"{COPY_SRC}:262", f"Failed to fsync output file `/t/d/f1' (errno=28 {ENOSPC})")
    assert _reason(X2 + lone, "", 1)["reason"] == "destination_full"


def _overflow_summary(out, rc=1, head=4096):
    from dms_job_runner import stream
    feeds = (stream.stdout_feed(head_max=head, keep_half=1024), stream.stderr_feed(head_max=2048))

    class R:
        returncode, stdout, stderr = rc, out, ""
    cap = stream.compat(lambda cmd: R(), feeds=feeds)(["mpirun"], sink=stream.NullSink(), tracker=None)
    assert cap.overflow is not None and cap.overflow["truncated"] is True
    return _build_summary("dsync", cap.stdout, rc, "/x", stderr=cap.stderr, overflow=cap.overflow)


def test_writeback_failures_read_the_same_in_overflow_mode():
    warns = "".join(TS + f"Original file exists, skip the creation: `/t/d/w{i}'\n" for i in range(400))
    for where in ("head", "overflowed"):
        block = _writeback("fsync", "f1", 28, ENOSPC) + _writeback("close", "f2", 5, EIO, truncate_errno=5)
        out = WB_WALKS + (block + warns if where == "head" else warns + block) + WB_FINAL
        full, over = _reason(out, "", 1), _overflow_summary(out)
        assert over["output_truncated"] is True, where
        assert over["reason"] == full["reason"] == "destination_full", where
        assert over["failure_samples"] == full["failure_samples"], where
        assert [x["op"] for x in full["failure_samples"]] == ["fsync", "close", "truncate"]
        for key in ("tool_errors", "copy_failed", "create_failed", "metadata_errors", "write_back_failed",
                    "write_back_truncated"):
            assert over[key] == full[key], (where, key)
        assert (full["write_back_failed"], full["write_back_truncated"]) == (2, 1), where   # f2 는 비우기 실패


# ---- 「비웠다」의 근거(2026-12-09 리뷰): 표본(앞 10개)이 아니라 줄 카운터 write_back_failed·write_back_truncated ----

def test_writeback_counters_say_whether_the_file_was_emptied():
    assert ("write_back_failed", parsers._DSYNC_WRITE_BACK_FAILED) in parsers.LINE_COUNTERS
    assert ("write_back_truncated", parsers._DSYNC_WRITE_BACK_TRUNCATED) in parsers.LINE_COUNTERS
    for warn_before_copy in (True, False):
        ok = _reason(WB_WALKS + _writeback("fsync", "f1", 28, ENOSPC, warn_before_copy=warn_before_copy) + WB_FINAL, "", 1)
        assert (ok["write_back_failed"], ok["write_back_truncated"]) == (1, 1)
    bad = _reason(WB_WALKS + _writeback("close", "f1", 5, EIO, truncate_errno=5) + WB_FINAL, "", 1)
    assert (bad["write_back_failed"], bad["write_back_truncated"]) == (1, 0)
    # 지연 쓰기 실패가 없는 dsync 실행은 0(정상값). 미리보기·drm 은 싣지 않는다(해당 없음 = 키 없음, 0 으로 채우지 않는다).
    plain = _reason(WB_WALKS + WB_FINAL, "", 0)
    assert (plain["write_back_failed"], plain["write_back_truncated"]) == (0, 0)
    preview = _reason(WB_WALKS, "", 0, dryrun=True)
    drm = _reason(E2_STDOUT, "", 1, tool="drm")
    for s in (preview, drm):
        assert "write_back_failed" not in s and "write_back_truncated" not in s


def _window_full_block():
    """리뷰 재현 출력: 다른 실패 9개(rank 0) + /t/d/B 의 fsync 실패(rank 1) -- 포크는 비우기 결과를 배리어 뒤 「Failed to copy」와 함께
    찍으므로 B 의 비우기 실패 줄은 앞 실패들의 「Failed to copy」보다도 뒤다."""
    opens = "".join(_err(0, f"{COPY_SRC}:300", f"Failed to open output file `/t/d/x{i}' (errno=13 Permission denied)")
                    for i in range(9))
    fsync = _err(1, f"{COPY_SRC}:334", f"Failed to fsync output file `/t/d/B' (errno=5 {EIO})")
    copies = "".join(_err(0, f"{COPY_SRC}:2480", f"Failed to copy `/s/d/x{i}' to `/t/d/x{i}'") for i in range(9))
    tail = (_err(1, f"{COPY_SRC}:2480", "Failed to copy `/s/d/B' to `/t/d/B'")
            + _err(1, f"{COPY_SRC}:2487", f"Failed to truncate destination file: /t/d/B (errno=5 {EIO})"))
    return opens + fsync + copies + tail


def test_truncate_failure_outside_the_sample_window_is_still_counted():
    # 표본 창(errno 10개)이 fsync B 에서 차 비우기 실패 줄이 표본에 없다 -- 예전 포탈은 「같은 경로 truncate 표본 없음 = 비웠다」로 읽어
    # 원래 크기로 남은 B 를 「0 바이트로 비워 둡니다 -- 다시 복사합니다」로 보였다. 카운터는 창과 무관하게 (1, 0) -- 넘침 모드도 같다.
    warns = "".join(TS + f"Original file exists, skip the creation: `/t/d/w{i}'\n" for i in range(400))
    for where in ("head", "overflowed"):
        block = _window_full_block()
        out = WB_WALKS + (block + warns if where == "head" else warns + block) + WB_FINAL
        full, over = _reason(out, "", 1), _overflow_summary(out)
        for s in (full, over):
            samples = s["failure_samples"]
            assert len(samples) == 10 and samples[-1] == {"op": "fsync", "path": "/t/d/B", "errno": 5}, where
            assert all(x["op"] != "truncate" for x in samples), where
            assert (s["write_back_failed"], s["write_back_truncated"]) == (1, 0), where
            assert s["reason"] == "sync_items_failed", where


def test_writeback_counters_count_record_heads_only():
    # 이름의 줄바꿈이 실패 줄·WARN 줄을 쪼개도 머리 한 번(다른 줄 카운터와 같다) -- 이은 표본 하나와 맞는다.
    s = _reason(WB_WALKS + _writeback("fsync", "a\nb", 28, ENOSPC) + WB_FINAL, "", 1)
    assert (s["write_back_failed"], s["write_back_truncated"]) == (1, 1)
    assert s["failure_samples"] == [{"op": "fsync", "path": "/t/d/a\\nb", "errno": 28}]
    # 줄 머리가 아닌 같은 문구(경로 속)는 세지 않는다.
    inside = _err(0, f"{COPY_SRC}:300",
                  "Failed to open output file `/t/d/x Truncated `y' to 0 bytes after a failed write-back' (errno=13 Permission denied)")
    s = _reason(WB_WALKS + inside + WB_FINAL, "", 1)
    assert (s["write_back_failed"], s["write_back_truncated"]) == (0, 0)
    # 위조 한계(문서화된 동작): 이름에 「\n[ts] Truncated `」를 심으면 비우기 수만 는다 -- 바뀌는 것은 포탈 안내 문구뿐이고 사유·다른
    # 카운터는 그대로다(parsers._DSYNC_WRITE_BACK_FAILED 주석).
    forged = "x\n" + TS + "Truncated `y"
    real = _reason(WB_WALKS + _writeback("close", "f1", 28, ENOSPC, truncate_errno=5) + WB_FINAL, "", 1)
    fake = _reason(WB_WALKS + _writeback("close", "f1", 28, ENOSPC, truncate_errno=5)
                   + _err(0, f"{COPY_SRC}:300", f"Failed to open output file `/t/d/{forged}' (errno=13 Permission denied)")
                   + WB_FINAL, "", 1)
    assert (real["write_back_failed"], real["write_back_truncated"]) == (1, 0)
    assert (fake["write_back_failed"], fake["write_back_truncated"]) == (1, 1)
    assert fake["reason"] == real["reason"] == "destination_full" and fake["copy_failed"] == real["copy_failed"] == 1
    # 진짜 비우기 실패 줄은 지우지 못한다 -- 표본에 보이면 포탈은 수보다 그것을 믿는다(writeBackState: 뒤의 같은 경로 truncate).
    ops = [(x["op"], x["path"]) for x in fake["failure_samples"]]
    assert ops.index(("truncate", "/t/d/f1")) > ops.index(("close", "/t/d/f1"))


# ---- dms-ssc 전용: 비 root(LDAP 신원) 잡의 출력 -------------------------------------------------------------------------------
# dms-ssc 의 일반 잡은 LDAP 사용자 uid:gid 로 돈다(runuser + execution_manifests._auto_chown 의 --chown uid:gid). 판정 규칙은 errno 만
# 보므로 신원과 무관하지만, 비 root 에서만 나는 errno(EACCES·EPERM)가 공간·읽기 전용 사유로 새지 않는지를 여기서 못 박는다.

EACCES = "Permission denied"
EPERM = "Operation not permitted"


def test_ssc_eacces_abort_record_stays_tool_aborted():
    # 쓰기 중 권한 거부(예: NFS 서버 쪽에서 목적지 디렉터리의 권한·소유가 도중에 바뀜 -- LDAP 신원은 그 uid 의 권한만 쓴다)로 mfu_pwrite 가
    # 중단 -- 공간·읽기 전용이 아니라 원인 판정 없음(tool_aborted). summary 의 abort 상세는 그대로 남아 포탈이 errno 13 을 보인다(사유
    # 문구를 꾸며 내지 않는다).
    s = _reason("", _abort("/t/d/f1", 13, EACCES) + BANNER)
    assert s["reason"] == "tool_aborted" and s["aborted"] is True
    assert s["abort"] == {"op": "write", "errnos": [13], "site": "mfu_io.c:1055"}
    assert "_abort_class" not in s
    # 공간 errno 와 섞여도 원인이 하나가 아니다(전부 {28,122} 일 때만 destination_full) -- 권한 거부를 공간 부족으로 말하지 않는다.
    mixed = _abort("/t/d/f1", 13, EACCES) + _abort("/t/d/f2", 28, ENOSPC) + BANNER
    s = _reason("", mixed)
    assert s["reason"] == "tool_aborted" and s["abort"]["errnos"] == [13, 28]


# 비 root 갱신 단계(dsync.c 2386-2401 -> mfu_flist_file_sync_meta: 이미 있는 목적지 항목의 소유·모드·시각 중 소스와 **다른 칸만** 맞춘다).
# 새로 복사한 항목은 --chown uid:gid 로 자기 소유라 속성 실패가 없다. 남의 소유인 기존 목적지 항목은 다른 칸마다 EPERM 이다(비 root 는
# 남의 파일을 lchown·chmod·utime 하지 못한다 -- 자기 uid 로 가져오는 lchown 도). 그런데 포크는 **lchown EPERM 을 로그 없이** 실패로만
# 센다(mfu_flist_copy.c mfu_copy_ownership 의 「errno != EPERM 일 때만 찍는다」 -- 7a3189c 484, rc -1). chmod·utime EPERM 은 ERROR
# 줄(512·650)로 찍는다. 그래서 속성 줄 수(metadata_errors)는 실패한 칸 수보다 작을 수 있고, 소유만 다른 항목뿐이면 ERROR 줄 0 개의
# rc 1 이다(아래 F6h-EPERM 실측).
LDAP_REFRESH_WALKS = (TS + "Overriding destination ownership: uid=set gid=set\n"
                      + TS + "Walking source path\n" + TS + "Walked 7 items in 0.001 seconds (7000.0 items/sec)\n"
                      + TS + "Walking destination path\n" + TS + "Walked 5 items in 0.001 seconds (5000.0 items/sec)\n"
                      + TS + "Comparing file sizes and modification times of 4 items\n"
                      + TS + "Started   : Dec-09-2026, 00:30:06\n" + TS + "Completed : Dec-09-2026, 00:30:06\n"
                      + TS + "Seconds   : 0.001\n" + TS + "Items     : 4\n"
                      + TS + "Item Rate : 4 items in 0.000500 seconds (8000.000000 items/sec)\n"
                      + TS + "Copying items to destination\n" + TS + "Creating 1 directories\n" + TS + "Creating 2 files.\n"
                      + TS + "Copying data.\n")


def _ldap_refresh_run(attrs):
    """비 root 실행 하나: 기존 목적지 항목 4개(walk 비교 블록 -- 콜론 앞 패딩이라 최종 블록으로 세지 않는다) + 새 항목 3개 복사(최종
    Items 3) + 갱신 단계의 속성 줄 attrs. 줄 모양은 포크 실측(F6h·X2)이고 실행 둘레는 F6h 갱신 단계 모양을 본떠 맞춘 것이다."""
    return LDAP_REFRESH_WALKS + WB_FINAL.replace(TS + "Completed sync\n", attrs + TS + "Completed sync\n")


def _ldap_attr_eperm_run(errno=1, text=EPERM):
    """남의 소유인 기존 목적지 항목 4개 -- old0·old1 은 시각이, oldp0·oldp1 은 모드가 소스와 달라 utime 2 + chmod 2 = 속성 줄 4. 넷 다
    소유도 달라 lchown 도 실패했지만 EPERM 이라 줄이 없다(위 주석)."""
    attrs = (_utime(0, "/t/d/old0", errno, text) + _utime(1, "/t/d/old1", errno, text)
             + _err(0, f"{COPY_SRC}:512", f"Failed to change permissions on `/t/d/oldp0' chmod() (errno={errno} {text})")
             + _err(1, f"{COPY_SRC}:512", f"Failed to change permissions on `/t/d/oldp1' chmod() (errno={errno} {text})"))
    return _ldap_refresh_run(attrs)


def test_ssc_ldap_attribute_only_eperm_keeps_no_tool_reason():
    # dms-ssc 결정(2026-12-09 이식 -- 「지금 동작 유지 + 시험 고정 + BACKLOG」): 갱신 단계에서 남의 소유인 기존 목적지 항목의 utime·chmod 가
    # EPERM(1)으로 실패하면(rc 1) ENOSPC·EDQUOT 가 없으니 F6 destination_full_attributes 가 아니고 복사·생성 실패도 없어 도구 사유가
    # 없다 -- 제어면이 지금처럼 execution_failed 로 접는다. 같은 신원으로 다시 실행해도 풀리지 않는다(포탈 경고 문구의 결정과 함께).
    # 새 사유가 필요한지는 BACKLOG(「LDAP EPERM 속성 실패의 결정」)에 남긴다. dms-k8s 는 모든 잡이 root 라 이 경우를 겪지 않는다.
    s = _reason(_ldap_attr_eperm_run(), "", 1)
    assert "reason" not in s
    assert (s["metadata_errors"], s["tool_errors"], s["copy_failed"], s["create_failed"]) == (4, 4, 0, 0)
    assert (s["write_back_failed"], s["write_back_truncated"]) == (0, 0)
    assert [(x["op"], x["errno"]) for x in s["failure_samples"]] == [("utime", 1)] * 2 + [("chmod", 1)] * 2
    assert s["files"] == s["copied_items"] == 3                                 # 새로 복사한 항목 수는 그대로 반영
    assert runner._derive_reason("dsync", parsers.parse_tool_detail("dsync", _ldap_attr_eperm_run(), "", False)) is None
    # 경계: 같은 속성 줄이 EDQUOT 면(비 root 잡도 쿼터에 걸린다) F6 사유다 -- 판정은 신원이 아니라 errno 로 갈린다.
    assert _reason(_ldap_attr_eperm_run(122, EDQUOT), "", 1)["reason"] == "destination_full_attributes"


# F6h-EPERM 실측(dms-k8s 세션, 포크 7a3189c, materials/reason1209/tests/samples/out-f6 -- 기존 목적지 파일 하나를 1234:1234 로 바꿔 두고
# lchown 에 EPERM 을 주입한 갱신 단계 실행) 그대로: stdout 에 ERROR 줄이 하나도 없고 stderr 는 mpirun 의 「Exit code: 1」 배너뿐이다
# (MPI_ABORT 아님 -- 「the job has been aborted」 문구는 중단 흔적이 아니다).
F6H_EPERM_STDOUT = "".join("[2026-12-09T00:33:43] " + ln + "\n" for ln in (
    "Overriding destination ownership: uid=set gid=set",
    "Walking source path", "Walking /tmp/samples/src",
    "Walked 14 items in 0.001 secs (10864.403 items/sec) ...",
    "Walked 14 items in 0.001 seconds (9563.619 items/sec)",
    "Walking destination path", "Walking /tmp/samples/dst",
    "Walked 14 items in 0.001 secs (27465.844 items/sec) ...",
    "Walked 14 items in 0.001 seconds (24931.261 items/sec)",
    "Comparing file sizes and modification times of 9 items",
    "Started   : Dec-09-2026, 00:33:43", "Completed : Dec-09-2026, 00:33:43", "Seconds   : 0.001", "Items     : 9",
    "Item Rate : 9 items in 0.000523 seconds (17199.336488 items/sec)",
    "Updating timestamps on newly copied files", "Completed updating timestamps", "Completed sync"))
F6H_EPERM_STDERR = ("--------------------------------------------------------------------------\n"
                    "Primary job  terminated normally, but 1 process returned\n"
                    "a non-zero exit code. Per user-direction, the job has been aborted.\n"
                    "--------------------------------------------------------------------------\n"
                    "--------------------------------------------------------------------------\n"
                    "mpirun detected that one or more processes exited with non-zero status, thus causing\n"
                    "the job to be terminated. The first process to do so was:\n\n"
                    "  Process name: [[59858,1],0]\n"
                    "  Exit code:    1\n"
                    "--------------------------------------------------------------------------\n")


def test_ssc_silent_lchown_eperm_leaves_no_error_line_and_no_reason():
    # 소유만 다른 남의 기존 항목뿐인 비 root 갱신(모드·시각은 같다): rc 1 인데 ERROR 줄이 0 이다 -- metadata_errors 0 이라 포탈의 속성
    # 경고 줄(metadata_errors > 0)도 뜨지 않고 사유도 없다 -> 제어면이 execution_failed 로 접는다(실마리 없음). 지금 동작 유지 -- 같은
    # BACKLOG 항목(「LDAP EPERM 속성 실패의 결정」)에 이 경우도 남긴다.
    s = _reason(F6H_EPERM_STDOUT, F6H_EPERM_STDERR, 1)
    assert "reason" not in s and "aborted" not in s and "failure_samples" not in s
    assert (s["metadata_errors"], s["tool_errors"], s["copy_failed"], s["create_failed"]) == (0, 0, 0, 0)
    assert (s["write_back_failed"], s["write_back_truncated"]) == (0, 0)
    assert s["files"] is None          # 데이터 복사 없는 갱신뿐 -- 최종 블록이 없다(walk 비교 블록 「Items     :」는 세지 않는다)
    detail = parsers.parse_tool_detail("dsync", F6H_EPERM_STDOUT, F6H_EPERM_STDERR, False)
    assert runner._derive_reason("dsync", detail) is None


def test_ssc_ldap_mixed_eperm_and_quota_attribute_failures_follow_the_k8s_rule():
    # dms-ssc 결정(2026-12-09 리뷰): 규칙 2a 는 dms-k8s 그대로 둔다 -- 표본 errno 에 ENOSPC·EDQUOT 가 하나라도 있고 ERROR 줄 전부가 속성
    # 줄이면 destination_full_attributes 다. EPERM 줄(남의 소유 항목)이 섞여도 그렇다: 포탈 문구의 「공간을 확보한 뒤 다시 실행하면 속성을
    # 다시 맞춥니다」는 EPERM 항목에는 거짓이지만 쿼터에 걸린 사실은 참이고, 바꾸기 전에도 공간 사유(destination_full)였다. 표본 창(errno
    # 10개) 밖의 EDQUOT 은 보지 못한다(사유 규칙 2 공통) -- EPERM 10줄 뒤면 사유 없음. 둘 다 BACKLOG 「LDAP EPERM 속성 실패의 결정」에.
    quota = _utime(1, "/t/d/q0", 122, EDQUOT)
    s = _reason(_ldap_refresh_run("".join(_utime(0, f"/t/d/old{i}", 1, EPERM) for i in range(3)) + quota), "", 1)
    assert s["reason"] == "destination_full_attributes" and (s["metadata_errors"], s["tool_errors"]) == (4, 4)
    assert [x["errno"] for x in s["failure_samples"]] == [1, 1, 1, 122]
    late = _reason(_ldap_refresh_run("".join(_utime(0, f"/t/d/old{i}", 1, EPERM) for i in range(10)) + quota), "", 1)
    assert "reason" not in late and (late["metadata_errors"], late["tool_errors"]) == (11, 11)
    assert [x["errno"] for x in late["failure_samples"]] == [1] * 10
