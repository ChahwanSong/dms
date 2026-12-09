"""배치 사유 요약(GET /api/admin/batches/{id}?view=reasons, 2026-12-09 dms-k8s 3f039ceb·68d61a2a·fcd9f3dc·b9eaae5a 이식)의 순수
집계 -- 저장소(BatchesRepository.reason_overview)가 SQL 로 읽은 행을 화면 모양으로 접는다.

왜(2026-12-09 사용자 요청 「진행중이거나 완료된 배치작업 안에 실패/거부/취소된 항목들의 사유를 분류해서 모아서 예쁘게 summary
및 visualization」): dms-ssc 프로덕션 배치(「gpu1 전체 sync」 -- 1316 항목 중 Failed 237: destination_full 163·tool_aborted 61·
sync_items_failed 6·execution_failed 6·preview_failed 1)에서 운영자가 항목을 하나씩 열어 사유를 손으로 모아야 했다. 여기서 두
층을 접는다:

  groups         항목의 reason_code 를 상태(실패·거부·취소)별로 센 것 -- 항목 표 거르기(view=items 의 status·reason)와 같은
                 열이다.
  failed_detail  실패 항목의 자식 최신 잡 result_summary(v2)에서 본 근거 -- 같은 tool_aborted 라도 「쓰기 중 ENOSPC」인지
                 「읽기 중 EIO」인지는 항목 사유가 말하지 않는다.

DB 가 신뢰 경계다: result_summary 는 러너 출력 파싱이고 실패 표본(failure_samples)은 경로 이름에 심은 가짜 줄로 **더해질** 수
있다(dms_job_runner.parsers 모듈 docstring). 그래서 이 모듈은 모양을 믿지 않는다 -- 깨진 JSON·dict 아님·detail_version 이 2 가
아닌 summary 는 「읽음」에 넣지 않고(jobs_read 밖 = 모름), 연산·도구 이름은 짧은 소문자 이름일 때만 그대로 세며 그 밖은
UNKNOWN 으로, errno 는 1–4095 정수(bool 아님)만 센다. 어떤 행도 예외를 던지지 않는다(요약 GET 이 500 이 되지 않게). 응답에는 경로
문자열을 싣지 않는다(failure_samples[].path 는 읽지 않는다 -- 집계만). 러너가 dsync summary 에 싣는 카운터(metadata_errors·
write_back_failed·write_back_truncated)도 읽지 않는다 -- 잡 상세 화면의 몫이고, 여기는 잡마다 errno·연산·중단·도구만 센다.

미리보기 단계 실패도 result_summary 에 있다: stepper._poll_preview 의 실패·시간초과는 _surface_failed_artifact(promote_counts=
False)로 summary 를 **result_summary** 에 남긴다(data_jobs.set_artifact). preview_summary 는 **성공한** 미리보기의 사본(set_preview)
이라 실패 근거가 아니다 -- 미리보기를 통과하고 실행 전(exec_preflight·제출)에 실패한 잡은 result_summary 가 없고 preview_summary
만 있는데, 그 dry-run 요약을 실패 근거로 세면 지어낸 근거다. 그래서 result_summary 하나만 읽고, 없으면 모름(jobs_read 밖)이다.
미리보기 생략 배치(ssc 2026-12-09 이식)의 자식은 미리보기 사본 없이 원자 승인으로 실행에 들지만 실패 summary 는 같은
result_summary 에 남으므로 같은 판정이다.

abort 키(2026-12-09 러너 parsers.abort_detail -- dsync·drm 중단의 stderr 레코드: {"op": "write"|"read"|"other", "errnos": [int],
"site": "mfu_io.c:1055"}): 있으면 op 를 abort_ops 로, errnos 를 잡의 errno 집합에 더해 센다(site 는 세지 않는다). 없으면(그 전 잡
이미지·다른 도구·stderr 가 잘린 중단) 무시한다 -- aborted(bool, stderr 의 MPI 중단 흔적)만으로도 중단 수는 센다.

항목 근거(batch_items.failure_evidence, dms-k8s BACKLOG 「사유 요약의 실패 근거 상한」 해소 -- b9eaae5a): 첫 판은 요약 GET 마다 최신
Failed 5000개의 자식 최신 잡 result_summary(큰 JSON)를 다시 읽어서, 5만 항목 배치가 대부분 실패하면 근거가 표본이었다. 이제 항목이
**Failed 로 종단하는 순간 한 번**(BatchesRepository.finish_item_if_materialized -- 자식 결과를 항목에 옮기는 CAS 와 같은 UPDATE) 그
잡에서 failed_detail 이 잡마다 세는 것만 뽑은 작은 사전(failure_evidence -- 읽었나·errno 집합·중단·중단 연산·실패 연산 집합·도구;
경로 없음, 목록 상한 EVIDENCE_LIST_CAP)을 정규 JSON(evidence_json -- 같은 근거 = 같은 글자)으로 남기고, 요약은 Failed 항목 **전부**의
근거를 같은 글자끼리 GROUP BY 해 센다(상한 없음 -- 많아야 배치 크기). 근거가 없는 Failed 항목(이 기능 전에 끝났거나 롤링 배포 중
옛 파드가 기록한 항목)만 예전처럼 최신 FAILED_DETAIL_CAP 개의 result_summary 를 읽는다(legacy -- capped 는 이제 「옛 항목 중 상한
밖은 읽지 않았다」). 저장된 근거도 DB 값이라 믿지 않는다 -- 읽을 때 같은 판정(_normalized)을 다시 건다(깨진 값 = 읽지 못한 잡).
쓰는 모양과 legacy 행이 같은 정규화·같은 집계(_aggregate)를 지나므로 둘이 섞여도 뜻이 같다. 한계: 이 칸을 모르는 옛 이미지로
되돌린 동안에는 재실행이 근거를 지우지 않고 실패 기록이 근거를 쓰지 않아, 그 사이 다시 돌아 실패한 항목에 앞 회차의 근거가 남을 수
있다(새 이미지로 다시 올린 뒤 그 항목의 다음 종단이 덮는다)."""
import json
import re

# 상태 순서 = 화면이 그리는 순서(실패 → 거부 → 취소). 성공 밖의 종단 항목(batch_orchestrator._ITEM_NOT_RUN 과 같은 집합 -- 그 이름은
# 확인 단계의 뜻이다. 여기 Failed 에는 도구가 돌다 멈춘 실행 실패(destination_full·tool_aborted -- 일부 반영됐을 수 있다)도 들어 있어
# 「실행되지 않음」이라고 말하지 않는다). 거울이라 tests/test_batch_reason_evidence.py 가 같음을 고정한다.
REASON_STATUSES = ("Failed", "Rejected", "Cancelled")
# 상태마다 싣는 사유 그룹 상한 -- 사유 코드는 「접두:세부」(…_submit_failed:<오류문>)라 세부가 항목마다 다르면 그룹이 항목 수만큼
# 생길 수 있다. 넘친 그룹은 groups_omitted 에 수만 남긴다(지우지 않고 말한다).
GROUP_CAP = 50
# 그룹마다 싣는 seq 표본 수(가장 작은 seq 부터) -- 「예: 항목 3·7·12」.
SAMPLE_SEQS = 5
# 근거(failure_evidence)가 저장되지 않은 옛 Failed 항목(legacy -- 모듈 docstring 「항목 근거」)에서 잡 summary 를 읽는 상한(최신 seq
# 부터) -- 50000 항목 배치에서 잡 summary 를 전부 읽지 않는다. 넘으면 capped. 근거가 저장된 항목에는 상한이 없다.
FAILED_DETAIL_CAP = 5000
# 항목 근거의 판(failure_evidence 의 "v"). 모르는 판은 읽지 못한 잡으로 센다(_stored) -- 모양을 바꾸면 올리고 읽는 쪽을 함께 고친다.
EVIDENCE_VERSION = 1
# 항목 근거 하나에 싣는 errno·연산 목록 상한(작은 값부터). 정상 러너는 표본(parsers._FAILURE_SAMPLES_MAX 몫 -- SampleWindow) +
# abort.errnos(≤ parsers._ABORT_ERRNOS_MAX) 몇 개라 닿지 않는다 -- 위조 표본이 항목마다 큰 근거를 남기지 않게. 넘치면 *_more 참을
# 남기고 집계는 그 잡을 OTHER(접힌 키를 가진 잡)에 센다(_fold 와 같은 뜻).
EVIDENCE_LIST_CAP = 32
# 항목 표 거르기(view=items&reason=)에서 「사유 기록 없음(reason_code NULL)」을 가리키는 표지. 사유 코드는 식별자(소문자·밑줄,
# 세부는 「:」 뒤)라 「-」 하나와 겹치지 않는다(변조 행이 「-」를 담으면 그 행은 이 표지로 찾을 수 없다 -- 화면 거르기만의 문제).
REASON_NONE = "-"
# 근거 사전(errnos·ops·tools·abort_ops)마다 싣는 키 상한. 정상 러너는 표본 ≤10·연산 이름 몇 가지라 닿지 않는다 -- 위조 표본이
# 응답을 키 수천 개로 키우지 않게 많은 순 상위만 싣고 나머지는 OTHER 하나로 접는다. OTHER 도 다른 키와 같은 「잡 수」다 -- 접힌 키를
# 하나라도 가진 잡을 한 번 센다(잡 하나가 접힌 errno 여럿을 가져도 1번 -- 키별 수를 더하면 jobs_read 를 넘겨 포탈의 비율이 100% 를
# 넘었다, dms-k8s 2026-12-09 리뷰).
DETAIL_KEY_CAP = 30
UNKNOWN = "unknown"
OTHER = "other"
# 러너 summary v2 의 머리 키 값(dms_job_runner.runner.SUMMARY_DETAIL_VERSION). 제어면이 러너 패키지를 import 하지 않는다(이미지가
# 다르다 -- metrics._SUMMARY_V2_LIKE 와 같은 거울).
_SUMMARY_V2 = 2
# 연산 이름: 러너가 내는 모양(nsync 「[a-z][a-z-]{0,31}」, dsync·drm 동사 「[a-z]{1,16}」·고정 이름 -- short-read·fsync·close 포함) 그대로.
# 밖은 UNKNOWN.
_OP_RE = re.compile(r"[a-z][a-z-]{0,31}")
# 도구 이름: data_jobs.tool(dsync·nsync·drm·dscan -- 계획이 정한 값). 밖(변조)은 UNKNOWN, NULL(계획 전)도 UNKNOWN.
_TOOL_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_ABORT_OPS = ("write", "read", "other")
_ERRNO_MAX = 4095    # 리눅스 MAX_ERRNO -- 그 위는 errno 가 아니다


def _reason_key(v):
    """reason_code 칸 → 문자열 또는 None(사유 기록 없음). TEXT 열이지만 sqlite 는 다른 타입을 담을 수 있다 -- 문자열로 접는다."""
    if v is None:
        return None
    return v if isinstance(v, str) else str(v)


def groups_of(count_rows, sample_rows, *, statuses_known) -> dict:
    """GROUP BY (status, reason_code) 행 → {item_total, status_counts, groups, groups_omitted, group_cap}.

    count_rows  [{"status", "reason_code", "n"}] -- 배치의 전 항목(상태 무관 -- status_counts 의 재료).
    sample_rows [{"status", "reason_code", "seq"}] -- 실패·거부·취소 그룹마다 seq 가 작은 SAMPLE_SEQS 개(창 함수).
    statuses_known  0 으로 먼저 까는 상태(item_overview 의 status_counts 와 같은 뜻 -- 0 은 정상값, 모르는 상태는 이름 그대로).
    groups 는 상태 순서(REASON_STATUSES) 다음 수 내림차순, 같은 수면 사유 코드 순(없음은 끝) -- 응답이 폴링마다 흔들리지 않게."""
    counts = {s: 0 for s in statuses_known}
    total = 0
    per_status: dict = {s: {} for s in REASON_STATUSES}
    for row in count_rows:
        n = int(row["n"])
        total += n
        status = row["status"]
        if not isinstance(status, str):
            continue
        counts[status] = counts.get(status, 0) + n
        if status in per_status:
            key = _reason_key(row["reason_code"])
            per_status[status][key] = per_status[status].get(key, 0) + n
    samples: dict = {}
    for row in sample_rows:
        key = (row["status"], _reason_key(row["reason_code"]))
        seqs = samples.setdefault(key, [])
        if len(seqs) < SAMPLE_SEQS:
            seqs.append(int(row["seq"]))
    groups, omitted = [], {}
    for status in REASON_STATUSES:
        ranked = sorted(per_status[status].items(), key=lambda kv: (-kv[1], kv[0] is None, kv[0] or ""))
        for code, n in ranked[:GROUP_CAP]:
            groups.append({"status": status, "reason_code": code, "count": n,
                           "seqs": sorted(samples.get((status, code), []))})
        rest = ranked[GROUP_CAP:]
        if rest:
            omitted[status] = {"groups": len(rest), "count": sum(n for _, n in rest)}
    return {"item_total": total, "status_counts": counts, "groups": groups, "groups_omitted": omitted,
            "group_cap": GROUP_CAP}


def _summary(text):
    """result_summary 원문 → dict 또는 None(없음·깨진 JSON·dict 아님 -- 모름). 예외를 던지지 않는다."""
    if not isinstance(text, str) or text == "":
        return None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _errno(v):
    """errno 값 → 1–4095 정수 또는 None. bool 은 int 의 하위 타입이라 따로 막는다(true 가 errno 1 로 세지지 않게). 0 은 nsync 의
    「unknown error」라 러너가 이미 null 로 바꾼다(parsers._sample) -- 여기서도 errno 가 아니다."""
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v if 0 < v <= _ERRNO_MAX else None


def _name(v, pattern):
    return v if isinstance(v, str) and pattern.fullmatch(v) else UNKNOWN


def _fold(counter: dict, job_keys=None) -> dict:
    """많은 순 상위 DETAIL_KEY_CAP 개만, 나머지는 OTHER 하나로 합친다(위 상수 주석). 키 순서는 수 내림차순 → 키 순.

    job_keys  잡마다 센 (키 집합, 잡 수) 목록(errnos·ops -- 잡 하나가 키 여럿; 같은 근거 글자의 항목들은 한 쌍으로 온다) -- 주면
              OTHER = 접힌 키를 하나라도 가진 잡 수. None 이면 잡 하나가 키 하나뿐인 사전(tools·abort_ops)이라 접힌 키의 수를 더한
              것이 곧 잡 수다."""
    ranked = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(ranked) <= DETAIL_KEY_CAP:
        return dict(ranked)
    kept = dict(ranked[:DETAIL_KEY_CAP - 1])
    if job_keys is None:
        kept[OTHER] = kept.get(OTHER, 0) + sum(n for _, n in ranked[DETAIL_KEY_CAP - 1:])
    else:
        # 글자 그대로 「other」인 키(연산·도구 이름 패턴이 허용한다)가 상위에 있으면 같은 칸에 합쳐지므로 그 잡도 한 번만 센다.
        kept[OTHER] = sum(n for keys, n in job_keys if any(k == OTHER or k not in kept for k in keys))
    return kept


def _bump(counter: dict, key, n: int = 1) -> None:
    counter[key] = counter.get(key, 0) + n


def _capped(values: list) -> "tuple[list, bool]":
    """정렬된 목록 → (앞 EVIDENCE_LIST_CAP 개, 넘쳤나)."""
    return values[:EVIDENCE_LIST_CAP], len(values) > EVIDENCE_LIST_CAP


def _errno_list(v) -> list:
    """errno 목록 칸 → 유효한 errno 의 정렬된 중복 없는 목록(목록이 아니면 빈 목록)."""
    if not isinstance(v, list):
        return []
    return sorted({e for e in map(_errno, v) if e is not None})


def failure_evidence(result_summary, tool) -> dict:
    """잡 하나(result_summary 원문, data_jobs.tool) → 항목 근거(모듈 docstring 「항목 근거」). 예외를 던지지 않는다.

      {"v": EVIDENCE_VERSION, "tool": 이름|unknown, "read": False}                      summary 가 없거나 깨졌거나 v2 가 아니다(모름)
      {"v", "tool", "read": True, "aborted": bool, "abort_op": write|read|other|unknown|None(abort 키 없음),
       "errnos": [int ...](failure_samples[].errno ∪ abort.errnos, 잡당 한 번 -- 작은 값부터), "ops": [이름 ...](실패 연산, 잡당 한 번),
       "errnos_more"·"ops_more": True(목록이 EVIDENCE_LIST_CAP 을 넘었을 때만)}
    판정은 failed_detail 이 잡마다 하던 것 그대로다(도구는 summary 가 아니라 data_jobs.tool 이 권위 -- list_items_detail 의 job_tool 과
    같은 규칙). 경로(failure_samples[].path)·site 는 싣지 않는다. 크기: 문자열은 짧은 ASCII 이름(패턴 밖 = unknown)뿐, 정수는
    1–4095, 목록은 EVIDENCE_LIST_CAP 개까지."""
    ev = {"v": EVIDENCE_VERSION, "tool": _name(tool, _TOOL_RE), "read": False}
    s = _summary(result_summary)
    version = None if s is None else s.get("detail_version")
    if isinstance(version, bool) or version != _SUMMARY_V2:
        return ev
    errnos, ops = set(), set()
    abort = s.get("abort")
    abort_op = None
    if isinstance(abort, dict):
        op = abort.get("op")
        abort_op = op if isinstance(op, str) and op in _ABORT_OPS else UNKNOWN
        errnos.update(_errno_list(abort.get("errnos")))
    samples = s.get("failure_samples")
    if isinstance(samples, list):
        for sample in samples:
            if not isinstance(sample, dict):
                continue
            ops.add(_name(sample.get("op"), _OP_RE))
            e = _errno(sample.get("errno"))
            if e is not None:
                errnos.add(e)
    ev.update(read=True, aborted=s.get("aborted") is True or isinstance(abort, dict), abort_op=abort_op)
    ev["errnos"], errnos_more = _capped(sorted(errnos))
    ev["ops"], ops_more = _capped(sorted(ops))
    if errnos_more:
        ev["errnos_more"] = True
    if ops_more:
        ev["ops_more"] = True
    return ev


# 잡 없는 Failed 항목의 근거(자식 요청이 없거나 잡이 만들어지기 전에 끝났다) -- 실패 근거의 분모(jobs_total) 밖이다. NULL 대신 이 표지를
# 남기는 이유: failure_evidence IS NULL 이 「근거를 남기지 않은 옛 항목(legacy)」 하나만 뜻하게(그래야 새 항목만 있는 배치의 요약은
# data_jobs 를 전혀 읽지 않는다 -- BatchesRepository.reason_overview).
NO_JOB_EVIDENCE = {"v": EVIDENCE_VERSION, "job": False}


def evidence_json(ev: dict) -> str:
    """항목 근거 → 저장 글자. 정규형(키 정렬·공백 없음 -- 목록은 failure_evidence 가 이미 정렬)이라 같은 근거는 같은 글자다 --
    reason_overview 가 그 글자로 GROUP BY 해 5만 항목을 수십 행으로 센다."""
    return json.dumps(ev, sort_keys=True, separators=(",", ":"))


def _normalized(value) -> "dict | None":
    """근거 사전(쓰는 모양 또는 DB 에서 읽은 값) → 집계가 믿는 모양, None = 잡 없음 표지(집계 밖). DB 가 신뢰 경계라 저장된 근거도
    쓸 때와 같은 판정을 다시 건다: dict 아님·모르는 판 = 읽지 못한 잡(도구 unknown), 이름은 패턴, errno 는 범위, 목록은 상한,
    abort_op 가 있으면 중단이다(쓰는 쪽과 같은 함의 -- 변조 행이 abort_ops 를 aborted 보다 크게 만들지 않게)."""
    v = value.get("v") if isinstance(value, dict) else None
    if isinstance(v, bool) or v != EVIDENCE_VERSION:
        return {"tool": UNKNOWN, "read": False}
    if value.get("job") is False:
        return None
    ev = {"tool": _name(value.get("tool"), _TOOL_RE), "read": value.get("read") is True}
    if not ev["read"]:
        return ev
    op = value.get("abort_op")
    abort_op = None if op is None else (op if isinstance(op, str) and op in (*_ABORT_OPS, UNKNOWN) else UNKNOWN)
    ops = value.get("ops")
    ev["errnos"], errnos_more = _capped(_errno_list(value.get("errnos")))
    ev["ops"], ops_more = _capped(sorted({_name(o, _OP_RE) for o in ops}) if isinstance(ops, list) else [])
    ev.update(aborted=value.get("aborted") is True or abort_op is not None, abort_op=abort_op,
              errnos_more=errnos_more or value.get("errnos_more") is True,
              ops_more=ops_more or value.get("ops_more") is True)
    return ev


def _stored(text) -> "dict | None":
    """batch_items.failure_evidence 원문 → _normalized. 깨진 JSON·dict 아님은 읽지 못한 잡(예외 없음)."""
    return _normalized(_summary(text))


def _aggregate(weighted) -> dict:
    """[(정규화된 근거, 잡 수)] → failed_detail 의 집계 칸. 근거 행(같은 글자끼리 묶음)과 legacy 행(잡 하나씩)이 이 한 몸통을 지난다."""
    tools: dict = {}
    errnos: dict = {}
    ops: dict = {}
    abort_ops: dict = {}
    scanned = read = aborted = 0
    errno_sets, op_sets = [], []     # 잡마다 센 (키 집합, 잡 수) -- _fold 가 OTHER 를 잡 단위로 센다
    for ev, n in weighted:
        scanned += n
        _bump(tools, ev["tool"], n)
        if not ev["read"]:
            continue
        read += n
        if ev["aborted"]:
            aborted += n
        if ev["abort_op"] is not None:
            _bump(abort_ops, ev["abort_op"], n)
        # 목록이 상한을 넘었던 잡은 OTHER(접힌 키를 가진 잡)에 센다 -- 키를 지어내지도, 잡을 빠뜨리지도 않는다.
        job_errnos = {str(e) for e in ev["errnos"]} | ({OTHER} if ev["errnos_more"] else set())
        job_ops = set(ev["ops"]) | ({OTHER} if ev["ops_more"] else set())
        for e in job_errnos:
            _bump(errnos, e, n)
        for op in job_ops:
            _bump(ops, op, n)
        if job_errnos:
            errno_sets.append((job_errnos, n))
        if job_ops:
            op_sets.append((job_ops, n))
    return {"jobs_scanned": scanned, "jobs_read": read, "aborted": aborted, "abort_ops": _fold(abort_ops),
            "errnos": _fold(errnos, errno_sets), "ops": _fold(ops, op_sets), "tools": _fold(tools)}


def failed_detail(legacy_rows=(), *, legacy_total: int = 0, evidence_rows=()) -> dict:
    """실패 항목의 근거 → failed_detail(모듈 docstring 「항목 근거」). legacy_total·evidence_rows 는 **키워드 전용**이다 -- 위치로
    넘기면 옛 행 수와 근거 행이 자리를 바꿔도 조용히 받아들여진다(호출은 reason_overview 하나).

    evidence_rows  [{"failure_evidence"(원문), "n"}] -- 근거를 남긴 Failed 항목 전부를 같은 글자끼리 묶은 것(상한 없음). 잡 없음
                   표지(NO_JOB_EVIDENCE)는 분모 밖이다.
    legacy_rows    [{"seq", "result_summary"(원문), "tool"}] -- 근거가 NULL 이고 자식 잡이 있는 Failed 항목의 최신 잡, 최신 seq 부터
                   FAILED_DETAIL_CAP 개까지.
    legacy_total   근거가 NULL 이고 자식 잡이 있는 Failed 항목 전체 수(상한과 무관).

      jobs_total     자식 잡이 있는 Failed 항목 수 = 근거 행(잡 없음 표지 제외) + legacy_total -- 화면 각주 「N개 중」의 재료
      jobs_scanned   실제로 살핀 잡 수 = 근거 행 전부 + legacy 로 읽은 행     jobs_read  그중 summary v2 를 읽은 수(나머지 = 모름)
      legacy_total   그중 근거가 저장되지 않은 옛 항목 수(0 = 옛 항목 없음)
      legacy_scanned 옛 항목 중 result_summary 를 실제로 읽은 수(≤ cap)
      aborted       읽은 잡 중 중단 흔적(aborted 참 또는 abort 키) 수
      abort_ops     abort.op 별 수(write·read·other, 밖은 unknown -- abort 키가 있는 잡만)
      errnos        errno(문자열 키) 별 잡 수 -- 잡 하나는 같은 errno 를 여러 번 가져도 1번(failure_samples[].errno ∪ abort.errnos)
      ops           실패 연산 별 잡 수(failure_samples[].op, 잡당 1번)
      tools         도구 별 잡 수(살핀 잡 전부 -- data_jobs.tool 이 권위: list_items_detail 의 job_tool 과 같은 규칙)
      capped·cap    옛 항목 중 살피지 못한 것이 있는가(legacy_total > legacy_scanned -- 상한에 닿았거나 잘린 범위에 잡 없는 항목이
                    있었다; 근거 행은 늘 전부 살피므로 jobs_total > jobs_scanned 와 같다) · 옛 항목 상한(FAILED_DETAIL_CAP)
    errnos·ops 의 비율 분모는 jobs_read 다(읽지 못한 잡의 errno 는 모름 -- 0 이 아니다). 키마다 값은 jobs_read 를 넘지 않는다(접힌
    OTHER 도 잡 단위 -- _fold). 키 이름은 dms-k8s 2026-12-09 첫 판과 같고 legacy_* 둘만 더했다(옛 포탈은 모르는 키를 무시한다)."""
    weighted = []
    stored = 0
    for row in evidence_rows:
        n = int(row["n"])
        ev = _stored(row.get("failure_evidence"))
        if ev is None:
            continue
        stored += n
        weighted.append((ev, n))
    legacy_scanned = 0
    for row in legacy_rows:
        legacy_scanned += 1
        weighted.append((_normalized(failure_evidence(row.get("result_summary"), row.get("tool"))), 1))
    out = _aggregate(weighted)
    return {"jobs_total": stored + legacy_total, **out, "legacy_total": legacy_total, "legacy_scanned": legacy_scanned,
            "capped": legacy_total > legacy_scanned, "cap": FAILED_DETAIL_CAP}


def reason_matches(reason_code, wanted: str) -> bool:
    """항목 표 거르기(view=items&reason= 의 검색어 갈래 -- routes_batches._item_matches) -- wanted 가 REASON_NONE 이면 사유 기록
    없음(NULL), 아니면 정확 일치. 검색어 없는 SQL 갈래(BatchesRepository.item_seq_page)도 같은 규칙이다(IS NULL · = :r)."""
    if wanted == REASON_NONE:
        return reason_code is None
    return _reason_key(reason_code) == wanted
