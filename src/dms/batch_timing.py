"""배치 단계별 소요 시간(GET /api/admin/batches/{id}?view=timing, 2026-12-15)의 순수 집계 -- 저장소(BatchesRepository.timing_overview)가
SQL 로 읽은 시각을 화면 모양으로 접는다.

왜(2026-12-15 사용자 요청 「포탈에서 배치 작업이 얼마나 시간이 걸렸는지 요소별로 (프리뷰, 실제 수행, 등등) 보고 싶어」): 시각은 이미 다
남아 있다(state_transitions · data_jobs.exec_submitted_at · sched_wait_seconds · path_hold_*). 배치 단위로 모아 말하는 곳만 없었다.

**시도(attempt)** = 자식 요청 하나 + 그 최신 잡(list_items_detail 과 같은 「최신 잡 하나」). 대상은 **이번 회차**의 시도 전부다 --
실패분 재실행·일시중단 뒤 재시작으로 앞서 돌았던 시도도 그만큼 시간을 썼으므로 센다. 앞 회차(전체 재실행 이전)는 세지 않는다.

**단계(PHASES)** -- 시도 하나의 구간은 겹치지 않고 이어진다(합 = 그 시도의 전체 시간):
  start_wait      요청 생성 → 사전 점검 시작(계획·제출 대기)
  preflight       사전 점검
  preview         미리보기(dry-run) -- 미리보기 잡이 Volcano 큐에서 기다린 시간도 들어 있다(제출 순간 PreviewRunning 이 되고 첫 실행
                  관측을 따로 남기지 않는다 -- 화면 설명도 그렇게 말한다, 가르는 일은 BACKLOG)
  confirm         미리보기 완료 → 실행 시작(배치 확인 · 다른 항목의 미리보기 · 동시 실행 차례를 기다린 시간)
  path_wait       경로가 겹치는 앞선 작업이 끝나기를(클러스터에서 사라지기를) 기다린 시간(stepper 실행 관문 -- 2026-12-25)
  exec_preflight  실행 직전 재점검                    sched_wait     실행 잡 제출 → 첫 실행 관측(Volcano 대기)
  execution       실행
scan 은 preflight → sched_wait → execution, 미리보기 생략 배치는 preflight → exec_preflight 로 건너뛴다(없는 단계는 구간이 없다 --
0초가 아니다).

**앞선 작업 대기(path_wait)**는 관문이 든 구간(실행 제출 바로 앞 -- sync·rm 은 exec_preflight, scan 은 preflight)에서 떼어 낸다. 남아 있는 것은
기다린 길이(path_hold_seconds)와 지금(또는 끝날 때) 기다리기 시작한 시각(path_hold_at)뿐이라 자리는 규칙으로 정한다:
  기다리는 중·기다리다 끝남   구간의 끝. 재점검을 아직 내지 않았으면(phase_refs 에 없다) 구간 전체가 기다림이다 -- 하지 않은 점검을 세지 않는다
  기다림이 끝남               앞. scan 은 점검을 마치고 기다리므로 끝이다 -- 아직 제출하지 못한 진행 중인 scan 만 앞(지금은 기다리는 중이 아니다)
길이는 구간을 넘지 않는다. 재점검을 마친 뒤 기다린 드문 sync·rm 은 길이는 맞지만, 다 기다린 뒤에는 재점검이 기다린 시간만큼 뒤에 그려진다.

**대기와 실행을 못 가른 실행(unsplit)**: sched_wait_seconds 는 stepper 가 「도는 중」을 한 번이라도 봐야 남는다. 큐에서 오래 기다린 작은
잡이 두 확인 사이에 돌고 끝나면 제출부터 끝까지가 한 덩어리로 남고, 얼마가 대기인지 모른다(모름 ≠ 0). 확인 간격만 한 짧은 것
(UNSPLIT_OK_S 이하)은 오차와 같은 크기라 그냥 실행으로 두고, 그보다 길면 unsplit 이라고 말한다: 막대·합계에는 넣되 항목당
보통·가장 오래·오래 걸린 항목의 작업 시간에서는 뺀다(repositories/metrics 가 sched NULL 을 실행 시간에서 빼는 것과 같은 이유).

**포탈과 한 규칙**: 항목 하나의 구간은 포탈(frontend features/batches/timingModel.ts)도 잡 전이에서 같은 규칙으로 만든다(항목을
펼치면 1초마다 늘어나야 해서 화면이 계산한다). 두 구현은 공용 사례 frontend/src/features/batches/timingCases.json 을 양쪽
테스트(tests/test_batch_timing.py · timingModel.test.ts)가 함께 검사해 어긋나지 않게 한다 -- 규칙을 바꾸면 셋을 같이 고친다.

**시간은 두 가지로 센다**: wall_s = 그 단계에 있는 시도가 하나라도 있던 시간(동시에 돈 것은 한 번만 -- 사람이 기다린 시간)과
sum_s = 시도마다의 시간을 모두 더한 것. 항목 20개가 동시에 1분씩 돌면 wall 1분, sum 20분이다.

정확도: 상태는 stepper 가 몇 초 간격으로 확인해 적는다(틱) -- 단계마다 그만큼 오차가 있다. DB 가 신뢰 경계라 시각은 믿지 않는다:
못 읽는 시각은 없는 것으로, 거꾸로 선 시각은 앞 경계에 맞춰 0초로 접는다(음수·예외 없음). 시작을 모르는 시도는 unknown 으로 센다."""
from datetime import datetime, timezone

from .domain import TERMINAL_DATA_JOB_STATES, TERMINAL_REQUEST_STATES

PHASES = ("start_wait", "preflight", "preview", "confirm", "path_wait", "exec_preflight", "sched_wait", "execution")
# 도구·점검이 실제로 돈 단계(나머지는 기다린 시간) -- 「오래 걸린 항목」의 순위 기준이다.
WORK_PHASES = ("preflight", "preview", "exec_preflight", "execution")
# 단계마다 싣는 구간 수 상한. 넘으면 가장 좁은 틈부터 메운다 -- 화면 막대는 수백 px 라 그 틈은 보이지 않는다(wall_s 는 합치기 전 값).
SPAN_CAP = 40
# 「오래 걸린 항목」 수.
SLOWEST = 5
_JOB_TERMINAL = frozenset(s.value for s in TERMINAL_DATA_JOB_STATES)
_REQUEST_TERMINAL = frozenset(s.value for s in TERMINAL_REQUEST_STATES)
# 대기와 실행을 가르지 못한 구간을 그냥 실행으로 두는 상한(초) -- 확인 간격(5초 틱, 작업이 밀리면 수십 초)과 같은 크기다.
UNSPLIT_OK_S = 30


def _ended_in_queue(job_state, reason_code) -> bool:
    """실행을 제출했지만 첫 실행 관측(sched_wait_seconds) 없이 끝난 잡이 큐에서 기다리다 끝난 것인가: 취소, 그리고 대기 중에만 거는 두
    관문(stepper._raise_if_blocked·_raise_if_cpu_short -- Executing·Running 의 종단이라 상태는 Rejected 가 아니라 **Failed** 다)."""
    return job_state in ("Cancelled", "Rejected") or (
        job_state == "Failed" and reason_code in ("node_excluded_at_step", "node_cpu_insufficient_at_step"))


def _ts(value):
    """DB 시각(db.utc_now_iso 의 「YYYY-MM-DDTHH:MM:SSZ」 그 모양만) → epoch 초 또는 None. iso_epoch(strptime)보다 수십 배 빠르다 --
    1만 항목이면 시각이 8만 개고, 그동안 API 프로세스가 다른 요청을 처리하지 못한다. 2000년대가 아닌 해는 못 읽은 것으로 본다: 모양만
    맞는 「0001-…」·「9999-…」 한 칸이 수천 년짜리 축을 만들어 화면이 그 배치를 통째로 못 그린다(리뷰 재현)."""
    if not isinstance(value, str) or len(value) != 20 or value[:2] != "20" or value[10] != "T" or value[19] != "Z":
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        return None


def _iso(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _seconds(value):
    """0 이상 정수 초 또는 None(모름 -- 0 과 다르다)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _split_path_wait(segments: list, row: dict, *, submitted: bool, live: bool) -> None:
    """실행 제출 바로 앞의 구간에서 앞선 작업을 기다린 시간을 떼어 낸다 -- 자리의 규칙은 모듈 docstring."""
    at = len(segments) - (2 if submitted else 1)
    phase, s, e = segments[at]
    since, waited = _ts(row.get("path_hold_at")), _seconds(row.get("path_hold_seconds")) or 0
    if phase not in ("preflight", "exec_preflight") or since is None and waited == 0:
        return
    ref = (row.get("phase_refs") or {}).get("exec_preflight")
    if since is not None and phase == "exec_preflight" and not (isinstance(ref, str) and ref):
        segments[at] = ("path_wait", s, e)
        return
    if since is not None:
        waited += max(0, e - since)
    waited = min(waited, e - s)
    if since is not None or phase == "preflight" and (submitted or not live):
        segments[at:at + 1] = [(phase, s, e - waited), ("path_wait", e - waited, e)]
    else:
        segments[at:at + 1] = [("path_wait", s, s + waited), (phase, s + waited, e)]


def attempt_segments(row: dict, now: int) -> "tuple[list, bool, bool] | None":
    """시도 하나 → ([(단계, 시작, 끝)], 진행 중인가, unsplit(모듈 docstring)) 또는 None(시작 시각을 모른다). 진행 중이면 마지막 구간의
    끝이 now 다.

    row: request_created_at · request_state · request_ended_at · job_state(None = 잡 없음) · job_reason · exec_submitted_at ·
    sched_wait_seconds · path_hold_at · path_hold_seconds · phase_refs(기다리는 잡만) 와 각 상태에 처음 들어간 시각 preflight_at · preview_at · confirm_at · executing_at · running_at, 종단 시각 ended_at."""
    start = _ts(row.get("request_created_at"))
    if start is None:
        return None
    job_state = row.get("job_state")
    if job_state is None:
        live = row.get("request_state") not in _REQUEST_TERMINAL
        end = now if live else _ts(row.get("request_ended_at"))
    else:
        live = job_state not in _JOB_TERMINAL
        end = now if live else _ts(row.get("ended_at"))
    if end is None:
        return None
    # 실행의 시작 = 실행 잡 제출 시각. 없으면(그 칸 이전의 옛 잡) Running 으로 들어간 시각.
    exec_at = _ts(row.get("exec_submitted_at"))
    submitted = exec_at is not None
    if exec_at is None:
        exec_at = _ts(row.get("running_at"))
    marks = [("start_wait", start)]
    for phase, key in (("preflight", "preflight_at"), ("preview", "preview_at"), ("confirm", "confirm_at"),
                       ("exec_preflight", "executing_at")):
        at = _ts(row.get(key))
        if at is not None:
            marks.append((phase, at))
    if exec_at is not None:
        marks.append(("execution", exec_at))
    # 경계를 앞에서부터 단조로 맞추고(끝을 넘지도 않게) 이웃 경계 사이를 구간으로 만든다.
    end = max(end, start)
    at = start
    bounds = []
    for phase, t in marks:
        at = min(max(at, t), end)
        bounds.append((phase, at))
    segments = [(phase, s, bounds[i + 1][1] if i + 1 < len(bounds) else end) for i, (phase, s) in enumerate(bounds)]
    _split_path_wait(segments, row, submitted=exec_at is not None, live=live)
    wait = _seconds(row.get("sched_wait_seconds")) if submitted else None
    if submitted:
        _, s, e = segments.pop()
        if wait is not None:
            cut = min(s + wait, e)
            segments += [("sched_wait", s, cut), ("execution", cut, e)]
        elif live or _ended_in_queue(job_state, row.get("job_reason")):
            segments.append(("sched_wait", s, e))
        else:
            segments.append(("execution", s, e))
    phase, s, e = segments[-1]
    return segments, live, phase == "execution" and wait is None and not live and e - s > UNSPLIT_OK_S


def union(intervals) -> list:
    """[(시작, 끝)] → 겹치거나 맞닿은 것을 합친 정렬된 [[시작, 끝]]."""
    out: list = []
    for s, e in sorted(intervals):
        if out and s <= out[-1][1]:
            if e > out[-1][1]:
                out[-1][1] = e
        else:
            out.append([s, e])
    return out


def _length(spans) -> int:
    return sum(e - s for s, e in spans)


def _capped(spans: list) -> list:
    """구간을 SPAN_CAP 개까지 -- 가장 넓은 틈 SPAN_CAP-1 개만 남기고 나머지는 메운다."""
    if len(spans) <= SPAN_CAP:
        return spans
    gaps = sorted(range(1, len(spans)), key=lambda i: (spans[i - 1][1] - spans[i][0], i))[:SPAN_CAP - 1]
    out, begin = [], 0
    for i in [*sorted(gaps), len(spans)]:
        out.append([spans[begin][0], spans[i - 1][1]])
        begin = i
    return out


def _median(values: list):
    """정렬된 목록의 중앙값(초, 정수) 또는 None."""
    n = len(values)
    if n == 0:
        return None
    mid = n // 2
    return values[mid] if n % 2 else (values[mid - 1] + values[mid]) // 2


def overview(rows, *, as_of: str, round_info: dict, items: dict) -> dict:
    """시도 행 전부 → 응답. items = {request_id: {"seq", "index"}} -- 지금 항목이 가리키는 시도만(앞선 시도는 seq 를 모른다).

      as_of           이 값들을 잰 서버 시각. 진행 중 값은 화면이 여기서부터 이어 센다(브라우저 시계와 무관하게).
      round           {seq(0 = 처음 만든 회차), started_at, via}
      attempts        시도 수 · retries 그중 지금 항목이 가리키지 않는 것(다시 돌리기 전의 시도, 고치거나 지우거나 CSV 로 바꾼 항목의
                      시도 -- 어느 쪽인지는 모른다) · live 진행 중 수 · unknown 시각을 못 읽어 뺀 수
      started_at·ended_at  첫 시도의 시작 · 마지막 시도의 끝(진행 중이면 null). 시도가 없으면 둘 다 null
      wall_s          시도가 하나라도 살아 있던 시간 · span_s 처음부터 끝(또는 지금)까지 -- 둘의 차 = 아무것도 돌지 않던 사이
      wait_s          wall_s 중 어느 시도도 WORK_PHASES 에 있지 않던 시간(확인을 기다린 밤 등 -- 기다리기만 한 시간)
      phases          있는 단계만, 흐름 순: {key, count, live, unsplit, wall_s, sum_s, median_s(끝난 것의 중앙값), max_s, max_seq(모르면
                      null), max_live, first_s, last_s, spans: [[시작, 끝]]} -- *_s 자리는 started_at 부터의 초. median_s·max_s 는
                      unsplit 을 빼고 재며, 잴 것이 없으면 null 이다
      slowest         작업 시간(WORK_PHASES, unsplit 실행 제외)이 긴 순 {seq, index, request_id, live, unsplit, work_s, total_s,
                      phase(지금 또는 마지막 단계), phases: {단계: 초}}"""
    now = _ts(as_of)
    per: dict = {p: [] for p in PHASES}          # 단계 → [(시작, 끝, 진행 중, request_id, unsplit)]
    whole, ranked = [], []
    live_total = unknown = 0
    for row in rows:
        got = attempt_segments(row, now)
        if got is None:
            unknown += 1
            continue
        segments, live, unsplit = got
        rid = row["request_id"]
        live_total += live
        whole.append((segments[0][1], segments[-1][2]))
        times: dict = {}
        for i, (phase, s, e) in enumerate(segments):
            per[phase].append((s, e, live and i == len(segments) - 1, rid, unsplit and phase == "execution"))
            times[phase] = times.get(phase, 0) + (e - s)
        item = items.get(rid)
        if item is not None:
            work = sum(times.get(p, 0) for p in WORK_PHASES if not (unsplit and p == "execution"))
            if work > 0:
                ranked.append((-work, item["seq"], {
                    "seq": item["seq"], "index": item["index"], "request_id": rid, "live": live, "unsplit": unsplit,
                    "work_s": work, "total_s": segments[-1][2] - segments[0][1], "phase": segments[-1][0], "phases": times}))
    out = {"as_of": as_of, "round": round_info, "attempts": len(rows),
           "retries": sum(1 for r in rows if r["request_id"] not in items), "live": live_total, "unknown": unknown,
           "started_at": None, "ended_at": None, "wall_s": 0, "span_s": 0, "wait_s": 0, "phases": [], "slowest": []}
    if not whole:
        return out
    origin = min(s for s, _ in whole)
    last = max(e for _, e in whole)
    for phase in PHASES:
        entries = per[phase]
        if not entries:
            continue
        spans = union((s, e) for s, e, *_ in entries)
        measured = [x for x in entries if not x[4]]
        done = sorted(e - s for s, e, live, *_ in measured if not live)
        # 가장 긴 것 -- 같은 길이면 seq 를 아는 것, 그다음 작은 seq(폴링마다 흔들리지 않게).
        top = max(measured, default=None,
                  key=lambda x: (x[1] - x[0], x[3] in items, -items[x[3]]["seq"] if x[3] in items else 0))
        out["phases"].append({
            "key": phase, "count": len(entries), "live": sum(1 for x in entries if x[2]), "unsplit": len(entries) - len(measured),
            "wall_s": _length(spans), "sum_s": sum(e - s for s, e, *_ in entries), "median_s": _median(done),
            "max_s": None if top is None else top[1] - top[0],
            "max_seq": items[top[3]]["seq"] if top is not None and top[3] in items else None,
            "max_live": top is not None and top[2],
            "first_s": spans[0][0] - origin, "last_s": spans[-1][1] - origin,
            "spans": [[s - origin, e - origin] for s, e in _capped(spans)]})
    ranked.sort(key=lambda x: x[:2])
    wall = _length(union(whole))
    out.update(started_at=_iso(origin), ended_at=None if live_total else _iso(last), wall_s=wall, span_s=last - origin,
               wait_s=wall - _length(union((s, e) for p in WORK_PHASES for s, e, *_ in per[p])), slowest=[r for _, _, r in ranked[:SLOWEST]])
    return out
