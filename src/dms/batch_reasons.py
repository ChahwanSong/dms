"""배치 사유 요약(GET /api/admin/batches/{id}?view=reasons, 2026-12-09)의 순수 집계 -- 저장소(BatchesRepository.reason_overview)가
SQL 로 읽은 행을 화면 모양으로 접는다.

왜(2026-12-09 사용자 요청 「진행중이거나 완료된 배치작업 안에 실패/거부/취소된 항목들의 사유를 분류해서 모아서 예쁘게 summary
및 visualization」): 실제 배치(1316 항목 중 Failed 237 -- destination_full 163·tool_aborted 61·sync_items_failed 6·
execution_failed 6·preview_failed 1)에서 운영자가 항목을 하나씩 열어 사유를 손으로 모아야 했다. 여기서 두 층을 접는다:

  groups         항목의 reason_code 를 상태(실패·거부·취소)별로 센 것 -- 항목 표의 ?status=&reason= 거르기와 같은 열이다.
  failed_detail  실패 항목의 자식 최신 잡 result_summary(v2)에서 본 근거 -- 같은 tool_aborted 라도 「쓰기 중 ENOSPC」인지
                 「읽기 중 EIO」인지는 항목 사유가 말하지 않는다.

DB 가 신뢰 경계다: result_summary 는 러너 출력 파싱이고 실패 표본(failure_samples)은 경로 이름에 심은 가짜 줄로 **더해질** 수
있다(dms_job_runner.parsers 모듈 docstring). 그래서 이 모듈은 모양을 믿지 않는다 -- 깨진 JSON·dict 아님·detail_version 이 2 가
아닌 summary 는 「읽음」에 넣지 않고(jobs_read 밖 = 모름), 연산·도구 이름은 짧은 소문자 이름일 때만 그대로 세며 그 밖은
UNKNOWN 으로, errno 는 1–4095 정수(bool 아님)만 센다. 어떤 행도 예외를 던지지 않는다(요약 GET 이 500 이 되지 않게). 응답에는 경로
문자열을 싣지 않는다(failure_samples[].path 는 읽지 않는다 -- 집계만).

미리보기 단계 실패도 result_summary 에 있다: stepper._poll_preview 의 실패·시간초과는 _surface_failed_artifact(promote_counts=
False)로 summary 를 **result_summary** 에 남긴다(data_jobs.set_artifact). preview_summary 는 **성공한** 미리보기의 사본(set_preview)
이라 실패 근거가 아니다 -- 미리보기를 통과하고 실행 전(exec_preflight·제출)에 실패한 잡은 result_summary 가 없고 preview_summary
만 있는데, 그 dry-run 요약을 실패 근거로 세면 지어낸 근거다. 그래서 result_summary 하나만 읽고, 없으면 모름(jobs_read 밖)이다.

abort 키(2026-12-09 러너 parsers.abort_detail -- dsync·drm 중단의 stderr 레코드: {"op": "write"|"read"|"other", "errnos": [int],
"site": "mfu_io.c:1055"}): 있으면 op 를 abort_ops 로, errnos 를 잡의 errno 집합에 더해 센다(site 는 세지 않는다). 없으면(그 전 잡
이미지·다른 도구·stderr 가 잘린 중단) 무시한다 -- aborted(bool,
stderr 의 MPI 중단 흔적)만으로도 중단 수는 센다."""
import json
import re

# 상태 순서 = 화면이 그리는 순서(실패 → 거부 → 취소). 성공 밖의 종단 항목(batch_orchestrator._ITEM_NOT_RUN 과 같은 집합 -- 그 이름은
# 확인 단계의 뜻이다. 여기 Failed 에는 도구가 돌다 멈춘 실행 실패(destination_full·tool_aborted -- 일부 반영됐을 수 있다)도 들어 있어
# 「실행되지 않음」이라고 말하지 않는다).
REASON_STATUSES = ("Failed", "Rejected", "Cancelled")
# 상태마다 싣는 사유 그룹 상한 -- 사유 코드는 「접두:세부」(…_submit_failed:<오류문>)라 세부가 항목마다 다르면 그룹이 항목 수만큼
# 생길 수 있다. 넘친 그룹은 groups_omitted 에 수만 남긴다(지우지 않고 말한다).
GROUP_CAP = 50
# 그룹마다 싣는 seq 표본 수(가장 작은 seq 부터) -- 「예: 항목 3·7·12」.
SAMPLE_SEQS = 5
# failed_detail 이 읽는 실패 항목 상한(최신 seq 부터) -- 50000 항목 배치에서 잡 summary 를 전부 읽지 않는다. 넘으면 capped.
FAILED_DETAIL_CAP = 5000
# 항목 표 거르기(view=items&reason=)에서 「사유 기록 없음(reason_code NULL)」을 가리키는 표지. 사유 코드는 식별자(소문자·밑줄,
# 세부는 「:」 뒤)라 「-」 하나와 겹치지 않는다(변조 행이 「-」를 담으면 그 행은 이 표지로 찾을 수 없다 -- 화면 거르기만의 문제).
REASON_NONE = "-"
# 근거 사전(errnos·ops·tools·abort_ops)마다 싣는 키 상한. 정상 러너는 표본 ≤10·연산 이름 몇 가지라 닿지 않는다 -- 위조 표본이
# 응답을 키 수천 개로 키우지 않게 많은 순 상위만 싣고 나머지는 OTHER 하나로 접는다. OTHER 도 다른 키와 같은 「잡 수」다 -- 접힌 키를
# 하나라도 가진 잡을 한 번 센다(잡 하나가 접힌 errno 여럿을 가져도 1번 -- 키별 수를 더하면 jobs_read 를 넘겨 포탈의 비율이 100% 를
# 넘었다, 2026-12-09 리뷰).
DETAIL_KEY_CAP = 30
UNKNOWN = "unknown"
OTHER = "other"
# 러너 summary v2 의 머리 키 값(dms_job_runner.runner.SUMMARY_DETAIL_VERSION). 제어면이 러너 패키지를 import 하지 않는다(이미지가
# 다르다 -- metrics._SUMMARY_V2_LIKE 와 같은 거울).
_SUMMARY_V2 = 2
# 연산 이름: 러너가 내는 모양(nsync 「[a-z][a-z-]{0,31}」, dsync·drm 동사 「[a-z]{1,16}」·고정 이름) 그대로. 밖은 UNKNOWN.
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

    job_keys  잡마다 센 키 집합의 목록(errnos·ops -- 잡 하나가 키 여럿) -- 주면 OTHER = 접힌 키를 하나라도 가진 잡 수. None 이면
              잡 하나가 키 하나뿐인 사전(tools·abort_ops)이라 접힌 키의 수를 더한 것이 곧 잡 수다."""
    ranked = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(ranked) <= DETAIL_KEY_CAP:
        return dict(ranked)
    kept = dict(ranked[:DETAIL_KEY_CAP - 1])
    if job_keys is None:
        kept[OTHER] = kept.get(OTHER, 0) + sum(n for _, n in ranked[DETAIL_KEY_CAP - 1:])
    else:
        # 글자 그대로 「other」인 키(연산·도구 이름 패턴이 허용한다)가 상위에 있으면 같은 칸에 합쳐지므로 그 잡도 한 번만 센다.
        kept[OTHER] = sum(1 for keys in job_keys if any(k == OTHER or k not in kept for k in keys))
    return kept


def _bump(counter: dict, key) -> None:
    counter[key] = counter.get(key, 0) + 1


def failed_detail(rows, *, jobs_total: int) -> dict:
    """실패 항목의 자식 최신 잡 행 → failed_detail.

    rows        [{"seq", "result_summary"(원문), "tool"}] -- 자식 잡이 있는 Failed 항목, 최신 seq 부터 FAILED_DETAIL_CAP 개까지.
    jobs_total  자식 잡이 있는 Failed 항목 전체 수(상한과 무관) -- capped 판정과 화면 각주 「N개 중 M개 기준」의 재료.

      jobs_scanned  실제로 살핀 행 수(≤ cap)          jobs_read  그중 summary v2 를 읽은 수(나머지 = 요약 없음·옛 형식·깨짐 = 모름)
      aborted       읽은 잡 중 중단 흔적(aborted 참 또는 abort 키) 수
      abort_ops     abort.op 별 수(write·read·other, 밖은 unknown -- abort 키가 있는 잡만)
      errnos        errno(문자열 키) 별 잡 수 -- 잡 하나는 같은 errno 를 여러 번 가져도 1번(failure_samples[].errno ∪ abort.errnos)
      ops           실패 연산 별 잡 수(failure_samples[].op, 잡당 1번)
      tools         도구 별 잡 수(살핀 행 전부 -- data_jobs.tool 이 권위: list_items_detail 의 job_tool 과 같은 규칙)
      capped·cap    살피지 못한 잡이 있는가(jobs_total > jobs_scanned -- 상한에 닿았거나 잘린 범위에 잡 없는 항목이 있었다) · 상한
    errnos·ops 의 비율 분모는 jobs_read 다(읽지 못한 잡의 errno 는 모름 -- 0 이 아니다). 키마다 값은 jobs_read 를 넘지 않는다(접힌
    OTHER 도 잡 단위 -- _fold)."""
    tools: dict = {}
    errnos: dict = {}
    ops: dict = {}
    abort_ops: dict = {}
    read = aborted = 0
    scanned = 0
    errno_sets, op_sets = [], []     # 잡마다 센 키 집합 -- _fold 가 OTHER 를 잡 단위로 센다
    for row in rows:
        scanned += 1
        _bump(tools, _name(row.get("tool"), _TOOL_RE))
        s = _summary(row.get("result_summary"))
        version = None if s is None else s.get("detail_version")
        if isinstance(version, bool) or version != _SUMMARY_V2:
            continue
        read += 1
        job_errnos, job_ops = set(), set()
        abort = s.get("abort")
        if s.get("aborted") is True or isinstance(abort, dict):
            aborted += 1
        if isinstance(abort, dict):
            op = abort.get("op")
            _bump(abort_ops, op if op in _ABORT_OPS else UNKNOWN)
            listed = abort.get("errnos")
            if isinstance(listed, list):
                job_errnos.update(e for e in map(_errno, listed) if e is not None)
        samples = s.get("failure_samples")
        if isinstance(samples, list):
            for sample in samples:
                if not isinstance(sample, dict):
                    continue
                job_ops.add(_name(sample.get("op"), _OP_RE))
                e = _errno(sample.get("errno"))
                if e is not None:
                    job_errnos.add(e)
        job_errno_keys = {str(e) for e in job_errnos}
        for e in job_errno_keys:
            _bump(errnos, e)
        for op in job_ops:
            _bump(ops, op)
        if job_errno_keys:
            errno_sets.append(job_errno_keys)
        if job_ops:
            op_sets.append(job_ops)
    return {"jobs_total": jobs_total, "jobs_scanned": scanned, "jobs_read": read, "aborted": aborted,
            "abort_ops": _fold(abort_ops), "errnos": _fold(errnos, errno_sets), "ops": _fold(ops, op_sets),
            "tools": _fold(tools),
            "capped": jobs_total > scanned, "cap": FAILED_DETAIL_CAP}


def reason_matches(reason_code, wanted: str) -> bool:
    """항목 표 거르기(view=items&reason=) -- wanted 가 REASON_NONE 이면 사유 기록 없음(NULL), 아니면 정확 일치."""
    if wanted == REASON_NONE:
        return reason_code is None
    return _reason_key(reason_code) == wanted
