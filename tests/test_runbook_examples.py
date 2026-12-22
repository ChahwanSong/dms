"""운영 런북(deploy/README.md)의 스토리지 등록 API 예시를 실제 앱에 보낸다(2026-12-22).

등록에 필수 칸(Site)이 생기면서 예시가 422 로 거부되는 본문이 됐는데 아무 시험도 빨간불이 아니었다 -- 예시가 `curl -sf` 라 운영자에게는
사유 없이 종료 코드만 남는다. 본문은 베껴 적지 않고 문서에서 뽑는다(베끼면 문서만 낡는다).
"""
import json
import pathlib
import re

README = pathlib.Path(__file__).parents[1] / "deploy" / "README.md"


def test_storage_create_example_is_accepted(client):
    found = re.findall(r'-X POST "\$API/api/admin/storages"[^\n]*? -d \'(\{.*?\})\'', README.read_text(encoding="utf-8"), re.S)
    assert len(found) == 1, "§6-4 의 스토리지 등록 예시를 찾지 못했다 -- 문서 모양이 바뀌었으면 이 정규식도 고친다"
    body = json.loads(re.sub(r"<[^<>]*>", "x", found[0].replace("<마운트 경로>", "/mnt/x")))
    r = client.post("/api/admin/storages", json=body, headers={"Authorization": "Bearer tok-shared"})
    assert r.status_code == 201, r.text
    assert r.json()["site"] == "x"                       # 필수 칸을 문서가 실제로 싣는다
