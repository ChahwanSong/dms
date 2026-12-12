"""포탈 단계·상태 설명(frontend/src/lib/stateHelp.json, 2026-10-12)의 키가 서버 상태 목록과 같은지 -- 새 상태를 서버에 더하고
설명을 빠뜨리면(툴팁이 조용히 사라진다) 또는 없어진 상태의 설명이 남으면 여기서 빨개진다."""
import json
from pathlib import Path

from dms.api.routes_batches import _TERMINAL_BATCH
from dms.batch_orchestrator import _BATCH_DRIVEN
from dms.domain import DataJobState, RequestState

HELP = json.loads((Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "stateHelp.json").read_text())


def test_request_and_job_help_cover_every_server_state():
    assert set(HELP["request"]) == {s.value for s in RequestState}
    assert set(HELP["job"]) == {s.value for s in DataJobState}
    assert set(HELP["job_batch_child"]) <= set(HELP["job"])


def test_batch_help_covers_every_batch_state():
    # Cancelling(2026-10-16): 취소 라우트가 쓰는 비종단 상태 -- orchestrator 가 굴리지 않고 종단도 아니라 위 두 목록 밖이다.
    # Deleting(2026-11-19): 배치 단위 백그라운드 삭제의 묘비 -- 비종단, 되돌리기 없음(repositories/batches.DELETING).
    # Pausing·Paused(2026-12-12): 배치 일시중단 -- 끄는 중·재시작을 기다림(repositories/batches.PAUSE_STATES), 둘 다 비종단이고 굴리지 않는다.
    assert set(HELP["batch"]) == (set(_BATCH_DRIVEN) | set(_TERMINAL_BATCH)
                                  | {"Cancelling", "Deleting", "Pausing", "Paused"})


def test_stopped_child_help_keys():
    # 배치 일시중단으로 꺼진 자식(2026-12-12): DB 상태는 Cancelled 라 위 request·job 표(= 서버 열거)에 넣지 않고 따로 둔다.
    assert set(HELP["stopped_child"]) == {"request", "job"}


def test_stage_help_keys():
    # pre_preview_omitted(2026-12-08 d54 실증 nit ③): 미리보기 생략 승인 잡의 구획 ① 「사전 점검(미리보기 생략)」.
    assert set(HELP["stage"]) == {"pre_scan", "pre_previewed", "pre_preview_omitted", "gate", "gate_batch_child",
                                  "exec_scan", "exec_previewed"}
