"""정책 배치 지정 상한의 서버·프런트 공용 계약(2026-12-15, placement 모듈 docstring).

실효 배치 지정 상한 = placement.batch_limit(기본값, override, 위생 상한) 이고 프런트 lib/fanoutLimits.batchLimit 이 미러다
(정책 화면·배치 생성 경고가 「정책 상한 N 까지만 적용됩니다」를 계산한다). 두 쪽이 갈라지면 화면이 계획과 다른 수를 말한다 --
이번 사고(지정 32 가 8 로 잘린 것이 화면 어디에도 없었다)의 같은 꼴이다. 그래서 사례를 한 파일(frontend/src/lib/
fanoutLimitCases.json)에 두고 이 시험과 fanoutLimits.test.ts 가 함께 읽는다(progressContract.json 선례). 한쪽만 고치면 빨간불.
expect "invalid" = 서버는 PlacementError("invalid_policy")(변조된 정책 행 -- fail-closed 거부), 프런트는 null(모름).
"""
import json
from pathlib import Path

import pytest

from dms.execution_manifests import MAX_PROCESSES_PER_WORKER
from dms.placement import INT4_MAX, PlacementError, batch_limit

CASES_FILE = Path(__file__).resolve().parent.parent / "frontend" / "src" / "lib" / "fanoutLimitCases.json"
CASES = json.loads(CASES_FILE.read_text())["cases"]


def test_cases_file_is_nonempty_and_covers_both_outcomes():
    # 추출 자기 검증 -- 파일이 비거나 한 갈래만 남으면 아래 매개변수 시험이 공허해진다.
    assert len(CASES) >= 10
    assert any(c["expect"] == "invalid" for c in CASES)
    assert any(isinstance(c["expect"], int) for c in CASES)
    # 위생 상한은 서버 상수와 같은 값만 쓴다(사례 파일이 다른 hi 를 지어내면 계약이 서버 규칙을 말하지 않는다)
    assert {c["hi"] for c in CASES} <= {INT4_MAX, MAX_PROCESSES_PER_WORKER}


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_batch_limit_matches_the_shared_cases(case):
    if case["expect"] == "invalid":
        with pytest.raises(PlacementError) as e:
            batch_limit(case["default"], case["override"], case["hi"])
        assert e.value.reason_code == "invalid_policy"
    else:
        assert batch_limit(case["default"], case["override"], case["hi"]) == case["expect"]
