import hashlib
import json
from types import SimpleNamespace

import pytest

from dms.execution import ExecutionError

ADMIN = {"Authorization": "Bearer tok-shared"}


def _digest(repo, tag):
    """레지스트리 대역이 주는 digest -- (리포, 태그)마다 다르고 결정적이다."""
    return "sha256:" + hashlib.sha256(f"{repo}:{tag}".encode()).hexdigest()


def _submit(client, *items):
    return client.post("/api/admin/releases",
                       json={"items": [{"component": c, "tag": t} for c, t in items]})


def _targets(client):
    r = client.get("/api/admin/releases/targets", headers=ADMIN)
    assert r.status_code == 200
    return r.json()["targets"]


class _FakeRunner:
    """observe만 쓰인다(읽기 전용) -- api는 patch를 부르면 안 된다(patch RBAC은
    컨트롤러에만 있다, 설계 §5)."""
    def __init__(self, images=None, security=None):
        self._images = images or {}   # (kind, workload) -> {container: image}
        # (kind, workload) -> {container: 정규화 securityContext}. 없으면 관측에 축 자체가 없다(구 스텁처럼).
        self._security = security or {}
        self.fail_observe = False

    def observe(self, *, kind, name):
        if self.fail_observe:
            raise ExecutionError("observe_failed", "down")
        images = self._images.get((kind, name))
        if images is None:
            return None
        obs = {"kind": kind, "generation": 1, "observed_generation": 1,
               "images": dict(images)}
        if (kind, name) in self._security:
            obs["security_contexts"] = dict(self._security[(kind, name)])
        return obs

    def patch_image(self, **kw):
        raise AssertionError("api must never patch")


@pytest.fixture
def rollout_client(client, monkeypatch):
    # 릴리스 제출·컨트롤 상태 PUT 은 세션 관리자만(admin_session_required, 2026-10-07) -- 공유 토큰은
    # 모든 노드 에이전트가 쥔 자격이라 그것으로 수정 전 이미지로 롤백할 수 있으면 안 된다. 세션 관리자로
    # 로그인해 두고 변경 호출엔 Bearer 헤더를 싣지 않는다(헤더가 세션보다 우선). 조회는 토큰 그대로 둔다.
    client.app.state.repos.accounts.create("opadm", "p", "admin", actor="t")
    assert client.post("/api/auth/login", json={"username": "opadm", "password": "p"}).status_code == 200
    # 레지스트리: dms/dms-agent 둘 다 응답. 개별 테스트가 monkeypatch로 덮는다.
    monkeypatch.setattr(
        "dms.api.routes_releases.fetch_repo_tags",
        lambda registry, repo: {"dms": ["d22", "d23"],
                                "dms-agent": ["dev5", "dev6"],
                                "dms-mpifileutils": ["d53", "d80"]}.get(repo))
    monkeypatch.setattr("dms.api.routes_releases.manifest_digest_lookup",
                        lambda registry, repo, tag: (_digest(repo, tag), False))
    client.app.state.rollout_runner = _FakeRunner({
        ("Deployment", "dms-api"): {"api": "pkg-01:5000/dms:d22"},
        ("Deployment", "dms-controller"): {"controller": "pkg-01:5000/dms:d22"},
        ("DaemonSet", "dms-agent"): {"agent": "pkg-01:5000/dms-agent:dev5"},
    })
    return client


def test_targets_expose_current_image_and_tags(rollout_client):
    r = rollout_client.get("/api/admin/releases/targets", headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert body["registry_ok"] is True
    by_comp = {t["component"]: t for t in body["targets"]}
    # 넷째 행 job-image(슬라이스 35): 워크로드 뒤에 온다.
    assert list(by_comp) == ["dms-agent", "dms-api", "dms-controller", "job-image"]
    assert by_comp["dms-agent"]["current_image"] == "pkg-01:5000/dms-agent:dev5"
    # 화면 순서: 최근 빌드 → 숫자를 고려한 내림차순(2026-10-08 리뷰 R4 -- 새 태그가 위에)
    assert by_comp["dms-agent"]["tags"] == ["dev6", "dev5"]
    assert by_comp["dms-agent"]["built"] == {} and by_comp["dms-agent"]["tags_truncated"] is False
    assert by_comp["dms-controller"]["container"] == "controller"


def _succeeded_build(client, *, images, tag, finished_at):
    repo = client.app.state.repos.builds
    bid = repo.create(source_path="/src", images=images, node_name="n1", actor="t", tag=tag)
    repo.finish(bid, state="Succeeded")
    client.app.state.repos.db.execute("UPDATE builds SET finished_at = :f WHERE build_id = :id",
                                      {"f": finished_at, "id": bid})
    return bid


def test_targets_order_recent_builds_first_then_natural_descending(rollout_client, monkeypatch):
    # 2026-10-08 리뷰 R4: 문자열 순서(d100 < d98)면 새 태그가 목록 중간에 묻혔다. 이 리포를 push 한
    # 최근 성공 빌드의 태그가 맨 위(빌드 완료 최신 먼저, built 에 완료 시각), 나머지는 숫자 고려 내림차순.
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags",
                        lambda registry, repo: {"dms": ["d100", "d98", "d99", "b1a2b3c4d", "px1"],
                                                "dms-agent": ["d98"], "dms-mpifileutils": []}.get(repo))
    _succeeded_build(rollout_client, images=["dms"], tag="d98", finished_at="2026-10-08T01:00:00Z")
    _succeeded_build(rollout_client, images=["dms", "dms-agent"], tag="b1a2b3c4d", finished_at="2026-10-08T02:00:00Z")
    # 레지스트리에 없는 태그(지운 빌드)는 「최근 빌드」로 내밀지 않는다
    _succeeded_build(rollout_client, images=["dms"], tag="d200", finished_at="2026-10-08T03:00:00Z")
    by = {t["component"]: t for t in rollout_client.get("/api/admin/releases/targets", headers=ADMIN).json()["targets"]}
    assert by["dms-api"]["tags"] == ["b1a2b3c4d", "d98", "px1", "d100", "d99"]
    assert by["dms-api"]["built"] == {"b1a2b3c4d": "2026-10-08T02:00:00Z", "d98": "2026-10-08T01:00:00Z"}
    # dms-agent 행엔 dms-agent 를 push 한 빌드만
    assert by["dms-agent"]["built"] == {} and by["job-image"]["built"] == {}


def _no_digests(monkeypatch):
    """태그 목록과 함께 매니페스트 조회도 답하지 않는 레지스트리."""
    monkeypatch.setattr("dms.api.routes_releases.manifest_digest_lookup", lambda *a: (None, False))


def test_truncated_tag_list_does_not_block_a_tag_beyond_the_page_cap(rollout_client, monkeypatch):
    # 2026-10-08 리뷰 R5: 페이지 상한에 걸려 잘린 목록에 없다고 "없다"고 단정하면 실제로 있는
    # 태그를 잘못 막는다 -- 검증 안 됨으로 통과(tag_verified false). 잘리지 않은 목록은 그대로 422.
    from dms.registry import TagList

    def truncated(registry, repo):
        out = TagList(["d22", "d23"])
        out.truncated = True
        return out
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags", truncated)
    _no_digests(monkeypatch)
    body = rollout_client.get("/api/admin/releases/targets", headers=ADMIN).json()
    assert body["registry_ok"] is True and body["targets"][1]["tags_truncated"] is True
    r = rollout_client.post("/api/admin/releases", json={"items": [{"component": "dms-api", "tag": "d999"}]})
    assert r.status_code == 202 and r.json()["tag_verified"] is False
    assert r.json()["unpinned"] == ["dms-api"]
    rows = rollout_client.app.state.repos.db.query(
        "SELECT message, payload FROM events WHERE event_type = 'release_tag_unverified'")
    assert rows and json.loads(rows[-1]["payload"])["reason"] == "tag list truncated"   # 레지스트리 무응답과 구분
    assert rows[-1]["message"].startswith("tag list truncated;")


def test_truncated_list_keeps_recent_build_tags_selectable(rollout_client, monkeypatch):
    # 잘린 목록에 없다고 「최근 빌드」에서 빼면 고르기 전용 드롭다운에서 방금 빌드한 태그를 고를 길이 없다.
    from dms.registry import TagList

    def truncated(registry, repo):
        out = TagList(["d1"])
        out.truncated = True
        return out
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags", truncated)
    _succeeded_build(rollout_client, images=["dms"], tag="d999", finished_at="2026-10-08T02:00:00Z")
    row = [t for t in rollout_client.get("/api/admin/releases/targets", headers=ADMIN).json()["targets"]
           if t["component"] == "dms-api"][0]
    assert row["tags"][0] == "d999" and row["built"] == {"d999": "2026-10-08T02:00:00Z"}


def test_natural_key_never_raises_on_odd_tags():
    from dms.api.routes_releases import _natural_key
    tags = ["²", "1²", "①", "9" * 5000, "١٢", "", "-", "..", "d007", "d7", "d10"]
    ordered = sorted(tags, key=_natural_key, reverse=True)     # 예외 없이 정렬된다
    assert ordered.index("d10") < ordered.index("d7")
    assert _natural_key("d007") == _natural_key("d7")          # 앞 0 은 같은 수


def test_targets_query_registry_once_per_repository(rollout_client, monkeypatch):
    # api/controller는 같은 dms 리포를 쓴다 -- 한 응답을 만드는 데 같은 리포를 두 번
    # 때리면 폴링 화면이 레지스트리 부하를 두 배로 만든다.
    calls = []

    def counting(registry, repo):
        calls.append(repo)
        return ["d22", "d23"]
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags", counting)
    rollout_client.get("/api/admin/releases/targets", headers=ADMIN)
    # job-image 행(mfu 리포) 몫이 하나 늘지만, 같은 리포 중복 조회는 여전히 없다.
    assert sorted(calls) == ["dms", "dms-agent", "dms-mpifileutils"]


def test_targets_survive_registry_outage(rollout_client, monkeypatch):
    # 레지스트리가 죽어도 화면 전체가 죽으면 안 된다(설계 §7) -- 빈 목록 + 경고
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags",
                        lambda registry, repo: None)
    r = rollout_client.get("/api/admin/releases/targets", headers=ADMIN)
    assert r.status_code == 200
    assert r.json()["registry_ok"] is False
    assert all(t["tags"] == [] for t in r.json()["targets"])


def test_targets_survive_workload_read_failure(rollout_client):
    # 워크로드 읽기 실패도 같은 강등 원칙 -- current_image만 null이 되고 화면은 산다
    rollout_client.app.state.rollout_runner.fail_observe = True
    r = rollout_client.get("/api/admin/releases/targets", headers=ADMIN)
    assert r.status_code == 200
    # job-image 의 current 는 observe 가 아니라 resolve(DB→env)라 이 실패와 무관 --
    # conftest 는 env(job_image)가 비어 있어 None 으로 접힌다(결과적으로 전 행 None).
    assert all(t["current_image"] is None for t in r.json()["targets"])


def test_submit_orders_components_server_side(rollout_client):
    r = rollout_client.post(
        "/api/admin/releases",
        json={"items": [{"component": "dms-controller", "tag": "d23"},
                        {"component": "dms-agent", "tag": "dev6"}]})
    assert r.status_code == 202
    items = r.json()["items"]
    assert [i["component"] for i in items] == ["dms-agent", "dms-controller"]
    assert items[0]["image"] == f"pkg-01:5000/dms-agent:dev6@{_digest('dms-agent', 'dev6')}"
    assert all(i["state"] == "Pending" for i in items)


def test_unknown_component_and_duplicates_rejected(rollout_client):
    r = rollout_client.post("/api/admin/releases",
                            json={"items": [{"component": "nope", "tag": "t"}]})
    assert r.status_code == 422 and r.json()["detail"] == "unknown_component"
    r = rollout_client.post(
        "/api/admin/releases",
        json={"items": [{"component": "dms-api", "tag": "d23"},
                        {"component": "dms-api", "tag": "d23"}]})
    assert r.status_code == 422 and r.json()["detail"] == "unknown_component"
    r = rollout_client.post("/api/admin/releases", json={"items": []})
    assert r.status_code == 422 and r.json()["detail"] == "unknown_component"


def test_rejected_submits_write_nothing(rollout_client):
    # 거절은 릴리스 행을 남기면 안 된다 -- 남으면 active()가 비지 않아 다음 롤아웃이
    # rollout_in_progress로 영원히 막힌다.
    r = rollout_client.post("/api/admin/releases",
                            json={"items": [{"component": "dms-api", "tag": "ghost"}]})
    # 거절 사유까지 고정한다 -- 인증 403 으로 거절돼도 "아무것도 안 남음"은 참이라 그대로면 공허해진다.
    # (2026-12-12: 같은 태그는 더는 거절이 아니라 재배포라 없는 태그로 거절을 만든다.)
    assert r.status_code == 422 and r.json()["detail"] == "unknown_tag"
    body = rollout_client.get("/api/admin/releases", headers=ADMIN).json()
    assert body["history"] == [] and body["current"] == {}


def test_unknown_tag_enforced_only_when_registry_answers(rollout_client, monkeypatch):
    r = rollout_client.post("/api/admin/releases",
                            json={"items": [{"component": "dms-api", "tag": "ghost"}]})
    assert r.status_code == 422 and r.json()["detail"] == "unknown_tag"
    # 레지스트리 침묵 -> 통과시키고 ImagePullBackOff로 드러나게 한다(잘못된 차단보다 낫다)
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags",
                        lambda registry, repo: None)
    _no_digests(monkeypatch)
    r = rollout_client.post("/api/admin/releases",
                            json={"items": [{"component": "dms-api", "tag": "ghost"}]})
    assert r.status_code == 202


def test_malformed_tag_is_rejected_even_when_registry_is_silent(rollout_client,
                                                                monkeypatch):
    # 태그 문자열은 이미지 참조에 그대로 들어간다 -- 형식 검증은 레지스트리 응답
    # 여부와 무관하게 항상 강제한다(fail-open은 "존재하는가"에만 적용된다).
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags",
                        lambda registry, repo: None)
    for bad in ("", "  ", "-lead", "has space", "a" * 200, "tag:extra", "../evil"):
        r = rollout_client.post(
            "/api/admin/releases",
            json={"items": [{"component": "dms-api", "tag": bad}]})
        assert r.status_code == 422 and r.json()["detail"] == "unknown_tag", bad


# --- 같은 태그 재배포·digest 고정(2026-12-12) ---
# 예전엔 같은 태그를 422 same_tag 로 거절했다(IfNotPresent 라 재적용이 무의미했다). 사용자 요청으로 같은 버전 태그도 다시
# 배포할 수 있게 하면서, 모든 릴리스가 제출 때 읽은 digest 로 이미지를 고정하고 라이브와 같은 태그는 재시작을 강제한다.

def test_same_tag_is_redeployed_pinned_to_the_registry_digest(rollout_client):
    r = _submit(rollout_client, ("dms-api", "d22"))
    assert r.status_code == 202, r.text
    body = r.json()
    row = body["items"][0]
    assert row["image"] == f"pkg-01:5000/dms:d22@{_digest('dms', 'd22')}"
    assert (row["tag"], row["digest"], row["redeploy"]) == ("d22", _digest("dms", "d22"), True)
    assert body["unpinned"] == [] and body["tag_verified"] is True


def test_a_live_image_already_pinned_to_the_same_tag_is_still_a_redeploy(rollout_client):
    # 비교는 digest 를 뗀 리포·태그다 -- 같은 태그로 다시 빌드했으면 digest 가 달라도 「같은 태그」이고, digest 까지 같으면
    # (재시작만) 이미지 글자도 같다. 어느 쪽이든 재시작을 강제해야 한다.
    runner = rollout_client.app.state.rollout_runner
    for live in (_digest("dms", "older-build"), _digest("dms", "d22")):
        runner._images[("Deployment", "dms-api")] = {"api": f"pkg-01:5000/dms:d22@{live}"}
        row = _submit(rollout_client, ("dms-api", "d22")).json()["items"][0]
        assert row["redeploy"] is True and row["digest"] == _digest("dms", "d22")
        rollout_client.app.state.repos.releases.finish(row["id"], state="Applied")


def test_a_different_tag_is_pinned_but_not_a_redeploy(rollout_client):
    # 「새 태그」도 고정한다 -- 이 이력에 없는 태그라도 설치기·다른 컴포넌트의 릴리스로 노드에 옛 내용이 캐시돼 있을 수 있다.
    row = _submit(rollout_client, ("dms-api", "d23")).json()["items"][0]
    assert row["image"] == f"pkg-01:5000/dms:d23@{_digest('dms', 'd23')}" and row["redeploy"] is False
    db = rollout_client.app.state.repos.db
    assert db.query_one("SELECT redeploy FROM releases WHERE id = :i", {"i": row["id"]})["redeploy"] is None
    # 레지스트리 주소가 다른 라이브의 같은 이름 태그는 다른 이미지다(이미지 글자가 바뀌어 새 파드가 뜬다).
    rollout_client.app.state.repos.releases.finish(row["id"], state="Applied")
    rollout_client.app.state.rollout_runner._images[("Deployment", "dms-api")] = {"api": "old:5000/dms:d23"}
    assert _submit(rollout_client, ("dms-api", "d23")).json()["items"][0]["redeploy"] is False


def test_one_request_reads_each_tag_digest_once(rollout_client, monkeypatch):
    # api·controller 가 따로 물으면 그 사이 같은 태그로 push 가 끼어 둘이 다른 내용으로 고정된다 -- 한 번 읽어 나눠 쓴다.
    calls = []

    def moving(registry, repo, tag):
        calls.append((repo, tag))
        return _digest(repo, f"{tag}-{len(calls)}"), False
    monkeypatch.setattr("dms.api.routes_releases.manifest_digest_lookup", moving)
    items = _submit(rollout_client, ("dms-controller", "d22"), ("dms-api", "d22"),
                    ("dms-agent", "dev5")).json()["items"]
    by = {i["component"]: i["digest"] for i in items}
    assert by["dms-api"] == by["dms-controller"] != by["dms-agent"]
    assert sorted(calls) == [("dms", "d22"), ("dms-agent", "dev5")]


@pytest.mark.parametrize("unreadable", ["observe_failed", "missing", "digest_only"])
def test_unknown_live_image_is_treated_as_possibly_the_same(rollout_client, unreadable):
    # 라이브를 못 읽으면(관측 실패·워크로드 없음·태그 없는 참조) 「다른 태그」라고 단정하지 않는다. 단정하면 digest 까지 같은
    # 재배포가 어노테이션 없이 patch 돼 파드가 그대로인데 Applied 로 닫힌다.
    if unreadable == "missing":
        rollout_client.app.state.rollout_runner = _FakeRunner()
    elif unreadable == "observe_failed":
        rollout_client.app.state.rollout_runner.fail_observe = True
    else:
        rollout_client.app.state.rollout_runner._images[("Deployment", "dms-api")] = {
            "api": f"pkg-01:5000/dms@{_digest('dms', 'd22')}"}
    r = _submit(rollout_client, ("dms-api", "d23"))
    assert r.status_code == 202 and r.json()["items"][0]["redeploy"] is True


@pytest.mark.parametrize("live_readable", [True, False])
def test_redeploy_without_a_digest_is_refused(rollout_client, monkeypatch, live_readable):
    # 같은(또는 같을 수 있는) 태그인데 지금 내용을 모르면 거절한다 -- 태그만으로 patch 하면 고정이 풀리고 노드마다 캐시된
    # 옛 내용이 섞인다. 거절은 아무것도 남기지 않는다.
    monkeypatch.setattr("dms.api.routes_releases.manifest_digest_lookup", lambda *a: (None, False))
    rollout_client.app.state.rollout_runner.fail_observe = not live_readable
    r = _submit(rollout_client, ("dms-agent", "dev6"), ("dms-api", "d22")) if live_readable else (
        _submit(rollout_client, ("dms-api", "d23")))
    assert r.status_code == 409 and r.json()["detail"] == "release_digest_unavailable"
    repos = rollout_client.app.state.repos
    assert repos.releases.list() == []
    assert repos.db.query("SELECT id FROM events WHERE event_type = 'release_unpinned'") == []


def test_a_different_tag_without_a_digest_passes_unpinned_and_says_so(rollout_client, monkeypatch, db):
    # 레지스트리 장애 중의 되돌림 길은 남긴다. 태그 존재(tag_verified)와 다른 사실이라 따로 말한다: 여기선 태그는 목록으로
    # 확인됐고 digest 만 못 읽었다.
    monkeypatch.setattr("dms.api.routes_releases.manifest_digest_lookup",
                        lambda registry, repo, tag: (None if repo == "dms" else _digest(repo, tag), False))
    r = _submit(rollout_client, ("dms-agent", "dev6"), ("dms-api", "d23"))
    assert r.status_code == 202
    body = r.json()
    assert body["unpinned"] == ["dms-api"] and body["tag_verified"] is True
    by = {i["component"]: i for i in body["items"]}
    assert (by["dms-api"]["image"], by["dms-api"]["digest"]) == ("pkg-01:5000/dms:d23", None)
    assert by["dms-agent"]["digest"] == _digest("dms-agent", "dev6")
    events = db.query("SELECT event_type, payload FROM events WHERE event_type IN ('release_tag_unverified', 'release_unpinned')")
    assert [e["event_type"] for e in events] == ["release_unpinned"]
    assert json.loads(events[0]["payload"]) == {"components": ["dms-api"], "tags": {"dms-api": "d23"}}


def _released(client, component, tag):
    """그 태그를 한 번 릴리스해 적용까지 끝낸다(이력에 digest 로 고정한 Applied 행이 남는다)."""
    r = _submit(client, (component, tag))
    assert r.status_code == 202
    client.app.state.repos.releases.finish(r.json()["items"][0]["id"], state="Applied")


def _registry_down(monkeypatch):
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags", lambda registry, repo: None)
    monkeypatch.setattr("dms.api.routes_releases.manifest_digest_lookup", lambda *a: (None, False))


def test_rollback_during_a_registry_outage_is_pinned_from_history(rollout_client, monkeypatch):
    # digest 로 받은 이미지는 노드 캐시에 태그 이름이 없다 -- 태그만 쓰면 캐시가 있어도 pull 하다 멈춘다. 전에 적용한 digest 로 고정한다.
    # 이력은 이미지 글자로 찾는다: api 로 낸 이력을 controller·다른 컴포넌트가 나눠 쓴다.
    _released(rollout_client, "dms-api", "d23")
    _registry_down(monkeypatch)
    r = _submit(rollout_client, ("dms-controller", "d23"), ("dms-agent", "dev6"))
    assert r.status_code == 202
    by = {i["component"]: i for i in r.json()["items"]}
    want = _digest("dms", "d23")
    assert (by["dms-controller"]["image"], by["dms-controller"]["digest"]) == (f"pkg-01:5000/dms:d23@{want}", want)
    assert by["dms-agent"]["digest"] is None and r.json()["unpinned"] == ["dms-agent"]     # 이력이 없는 것만 태그로
    assert r.json()["tag_verified"] is False                                              # 레지스트리에 물어보지 못한 것은 그대로 말한다


def test_history_is_not_used_when_only_the_digest_lookup_failed(rollout_client, monkeypatch):
    # 레지스트리는 살아 있다(태그 목록은 읽힌다) -- 노드가 새 빌드를 받을 수 있으니 옛 digest 로 굳히지 않는다.
    _released(rollout_client, "dms-api", "d23")
    _no_digests(monkeypatch)
    body = _submit(rollout_client, ("dms-api", "d23")).json()
    assert body["items"][0]["digest"] is None and body["unpinned"] == ["dms-api"]


@pytest.mark.parametrize("images, used", [(["dms"], False), (["dms-agent"], True)])
def test_history_is_not_used_after_the_tag_was_rebuilt(rollout_client, monkeypatch, images, used):
    _released(rollout_client, "dms-api", "d23")
    _succeeded_build(rollout_client, images=images, tag="d23", finished_at="2099-01-01T00:00:00Z")
    _registry_down(monkeypatch)
    item = _submit(rollout_client, ("dms-api", "d23")).json()["items"][0]
    assert (item["digest"] is not None) is used


def test_a_tag_the_registry_denies_is_unknown_even_when_listed(rollout_client, monkeypatch):
    # 목록에는 남았는데 매니페스트가 없다(지워진 태그) -- 확인된 부재라 digest 모름(409·통과)이 아니라 기존 unknown_tag 다.
    monkeypatch.setattr("dms.api.routes_releases.manifest_digest_lookup", lambda *a: (None, True))
    for tag in ("d22", "d23"):
        r = _submit(rollout_client, ("dms-api", tag))
        assert r.status_code == 422 and r.json()["detail"] == "unknown_tag"


def test_readable_digest_verifies_a_tag_the_list_could_not(rollout_client, monkeypatch, db):
    # 태그 목록은 침묵·잘림이어도 그 태그의 digest 를 읽었으면 있는 태그다 -- 「존재 미확인」 경고를 내지 않는다.
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags", lambda registry, repo: None)
    body = _submit(rollout_client, ("dms-api", "d999")).json()
    assert body["tag_verified"] is True and body["unpinned"] == []
    assert db.query("SELECT id FROM events WHERE event_type IN ('release_tag_unverified', 'release_unpinned')") == []


def test_releasing_a_tag_that_is_being_built_is_refused(rollout_client, monkeypatch):
    # 빌드는 이미지를 하나씩 push 한다 -- 도중에 같은 태그를 릴리스하면 어떤 리포는 새 내용, 어떤 리포는 옛 내용으로 고정된다.
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags", lambda registry, repo: ["d22", "d23"])
    repos = rollout_client.app.state.repos
    bid = repos.builds.create(source_path="/src", images=["dms", "dms-agent"], node_name="n1", actor="t", tag="d22")
    r = _submit(rollout_client, ("dms-api", "d22"))
    assert r.status_code == 409 and r.json()["detail"] == "release_tag_building"
    assert repos.releases.list() == []
    # 그 빌드가 만들지 않는 리포(같은 태그여도)·다른 태그는 막지 않는다.
    r = _submit(rollout_client, ("job-image", "d22"), ("dms-api", "d23"))
    assert r.status_code == 202
    repos.releases.finish(r.json()["items"][0]["id"], state="Applied")
    repos.builds.finish(bid, state="Succeeded")
    assert _submit(rollout_client, ("dms-api", "d22")).status_code == 202        # 빌드가 끝나면 된다


def test_building_check_uses_the_derived_tag_of_an_untagged_build(rollout_client):
    repos = rollout_client.app.state.repos
    bid = repos.builds.create(source_path="/src", images=["dms"], node_name="n1", actor="t")
    r = _submit(rollout_client, ("dms-api", "b" + bid[:8]))
    assert r.status_code == 409 and r.json()["detail"] == "release_tag_building"


def test_release_audit_records_digest_and_redeploy(rollout_client):
    _submit(rollout_client, ("dms-api", "d22"))
    entry = next(e for e in rollout_client.app.state.repos.control.audit_entries(limit=3)
                 if e["mutation_class"] == "release")
    after = entry["after_state"] if isinstance(entry["after_state"], dict) else json.loads(entry["after_state"])
    assert [(i["digest"], i["redeploy"]) for i in after["items"]] == [(_digest("dms", "d22"), True)]


def test_targets_report_the_pinned_digest_and_the_tags_current_digest(rollout_client):
    pinned = _digest("dms", "older-build")
    rollout_client.app.state.rollout_runner._images[("Deployment", "dms-api")] = {
        "api": f"pkg-01:5000/dms:d22@{pinned}"}
    rollout_client.app.state.repos.control.set_job_image(
        f"pkg-01:5000/dms-mpifileutils:d53@{_digest('dms-mpifileutils', 'd53')}", actor="t")
    by = {t["component"]: t for t in _targets(rollout_client)}
    # current_image 는 라이브 글자 그대로(digest 포함).
    assert by["dms-api"]["current_image"] == f"pkg-01:5000/dms:d22@{pinned}"
    assert (by["dms-api"]["live_digest"], by["dms-api"]["tag_digest"]) == (pinned, _digest("dms", "d22"))
    # 고정 안 된 라이브 -- live_digest 만 null 이다.
    assert (by["dms-controller"]["live_digest"], by["dms-controller"]["tag_digest"]) == (None, _digest("dms", "d22"))
    assert by["job-image"]["live_digest"] == by["job-image"]["tag_digest"] == _digest("dms-mpifileutils", "d53")


def test_targets_digest_lookup_is_bounded_and_never_fails_the_screen(rollout_client, monkeypatch):
    calls = []

    def lookup(result):
        def fn(registry, repo, tag):
            calls.append((repo, tag))
            return result
        return fn
    path = "dms.api.routes_releases.manifest_digest_lookup"
    # 못 읽음·없음은 null 이고, 같은 (리포, 태그)는 한 번만 묻는다(api·controller). 잡 이미지는 미설정이라 묻지 않는다.
    for result in ((None, False), (None, True)):
        calls.clear()
        monkeypatch.setattr(path, lookup(result))
        assert all(t["tag_digest"] is None for t in _targets(rollout_client))
        assert sorted(calls) == [("dms", "d22"), ("dms-agent", "dev5")]
    # 예산을 넘기면 남은 행은 묻지 않는다 -- 레지스트리가 느려도 화면이 조회 수만큼 더 늦어지지 않는다.
    calls.clear()
    clock = [0.0]

    def slow(registry, repo, tag):
        calls.append((repo, tag))
        clock[0] += 3.0
        return _digest(repo, tag), False
    monkeypatch.setattr(path, slow)
    # 모듈의 이름만 바꾼다 -- time.monotonic 자체를 바꾸면 TestClient 의 이벤트 루프 시계까지 멈춘다.
    monkeypatch.setattr("dms.api.routes_releases.time", SimpleNamespace(monotonic=lambda: clock[0]))
    by = {t["component"]: t for t in _targets(rollout_client)}
    assert calls == [("dms-agent", "dev5")]
    assert by["dms-agent"]["tag_digest"] and by["dms-api"]["tag_digest"] is None
    # 태그 목록도 못 읽은 레지스트리엔 더 묻지 않는다. 다른 레지스트리의 라이브도 묻지 않는다.
    calls.clear()
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags", lambda registry, repo: None)
    _targets(rollout_client)
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags", lambda registry, repo: ["d22"])
    rollout_client.app.state.rollout_runner = _FakeRunner({("Deployment", "dms-api"): {"api": "old:5000/dms:d22"}})
    _targets(rollout_client)
    assert calls == []


def test_history_exposes_redeploy_as_a_boolean(rollout_client):
    # 옛 API 가 만든 행(NULL)은 false 다 -- 화면이 null 을 따로 다루지 않게.
    repos = rollout_client.app.state.repos
    old = repos.releases.create_batch(
        items=[{"component": "dms-agent", "image": "pkg-01:5000/dms-agent:dev4", "tag": "dev4"}], actor="t")[0]
    repos.releases.finish(old["id"], state="Applied")
    _submit(rollout_client, ("dms-api", "d22"))
    body = rollout_client.get("/api/admin/releases", headers=ADMIN).json()
    assert [(h["component"], h["redeploy"], h["digest"]) for h in body["history"]] == [
        ("dms-api", True, _digest("dms", "d22")), ("dms-agent", False, None)]
    assert body["current"]["dms-agent"]["redeploy"] is False


def test_concurrent_rollout_is_409(rollout_client):
    rollout_client.post("/api/admin/releases",
                        json={"items": [{"component": "dms-api", "tag": "d23"}]})
    r = rollout_client.post("/api/admin/releases",
                            json={"items": [{"component": "dms-agent", "tag": "dev6"}]})
    assert r.status_code == 409 and r.json()["detail"] == "rollout_in_progress"


def test_submit_rejected_during_maintenance(rollout_client):
    rollout_client.put("/api/admin/control-state",
                       json={"maintenance": True, "drain": False, "reason": "정비"})
    r = rollout_client.post("/api/admin/releases",
                            json={"items": [{"component": "dms-api", "tag": "d23"}]})
    assert r.status_code == 503 and r.json()["detail"] == "maintenance_mode"


def test_list_carries_current_and_history(rollout_client):
    rollout_client.post("/api/admin/releases",
                        json={"items": [{"component": "dms-api", "tag": "d23"}]})
    r = rollout_client.get("/api/admin/releases", headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert body["current"]["dms-api"]["tag"] == "d23"
    assert body["history"][0]["component"] == "dms-api"


def test_internal_columns_never_leave_the_api(rollout_client):
    # seq(누가 head인가)와 progress(DaemonSet 회수 시계의 내부 상태)는 저장소
    # 내부 값이다 -- routes_builds._detail과 같은 관례로 응답에서 뺀다. SELECT *가
    # 그대로 나가면 내부 컬럼이 조용히 공개 스키마가 된다.
    posted = rollout_client.post(
        "/api/admin/releases",
        json={"items": [{"component": "dms-api", "tag": "d23"}]}).json()
    body = rollout_client.get("/api/admin/releases", headers=ADMIN).json()
    rows = (posted["items"] + body["history"] + list(body["current"].values()))
    assert rows, "검사할 행이 없으면 이 테스트는 아무것도 증명하지 못한다"
    for row in rows:
        assert "seq" not in row and "progress" not in row, row
        assert row["component"] == "dms-api"        # 나머지 필드는 그대로 나간다


def test_submit_writes_release_audit_with_actor(rollout_client):
    rollout_client.post("/api/admin/releases",
                        json={"items": [{"component": "dms-api", "tag": "d23"}]})
    entries = rollout_client.app.state.repos.control.audit_entries(limit=3)
    entry = next(e for e in entries if e["mutation_class"] == "release")
    # 릴리스는 세션 관리자만 낼 수 있으므로(2026-10-07) 감사 actor 는 그 로그인 이름 그대로다(접두 없음).
    # 토큰 actor 의 token: 접두 의미는 test_api_control 이 토큰이 되는 감사 경로로 고정한다.
    assert entry["actor"] == "opadm"


def test_submit_writes_exactly_one_release_audit_row(rollout_client):
    # create_batch가 트랜잭션 안에서 이미 감사 행을 쓴다 -- 라우터가 하나 더 쓰면
    # 같은 제출이 감사 로그에 두 번 나타난다.
    rollout_client.post("/api/admin/releases",
                        json={"items": [{"component": "dms-api", "tag": "d23"},
                                        {"component": "dms-agent", "tag": "dev6"}]})
    entries = rollout_client.app.state.repos.control.audit_entries(limit=20)
    assert len([e for e in entries if e["mutation_class"] == "release"]) == 1


def test_releases_are_admin_only(client):
    client.post("/api/auth/signup", json={"username": "u1", "password": "p"})
    client.post("/api/auth/login", json={"username": "u1", "password": "p"})
    assert client.get("/api/admin/releases").status_code in (401, 403)
    assert client.get("/api/admin/releases/targets").status_code in (401, 403)
    assert client.post("/api/admin/releases", json={"items": []}).status_code in (401, 403)


def test_submit_reports_unverified_when_repo_is_silent(rollout_client, db,
                                                       monkeypatch):
    """슬라이스 28(BACKLOG §2.3): fail-open 은 유지하되 침묵을 걷어낸다.
    리포별 부분 침묵(dms 는 응답, dms-agent 만 None)으로 검증의 리포 단위
    granularity 까지 고정한다 -- 응답한 리포의 태그는 정상 검증되고(dev 태그가
    목록에 있어 통과), 침묵 리포만 미검증으로 표시된다."""
    monkeypatch.setattr(
        "dms.api.routes_releases.fetch_repo_tags",
        lambda registry, repo: {"dms": ["d22", "d23"]}.get(repo))  # dms-agent 는 None
    monkeypatch.setattr("dms.api.routes_releases.manifest_digest_lookup",
                        lambda registry, repo, tag: (_digest(repo, tag) if repo == "dms" else None, False))
    r = rollout_client.post(
        "/api/admin/releases",
        json={"items": [{"component": "dms-api", "tag": "d23"},
                        {"component": "dms-agent", "tag": "dev9"}]})
    assert r.status_code == 202
    assert r.json()["tag_verified"] is False
    events = db.query(
        "SELECT payload FROM events WHERE event_type = 'release_tag_unverified'")
    assert len(events) == 1
    assert "dms-agent" in events[0]["payload"]
    assert "dms-api" not in events[0]["payload"]   # 검증된 컴포넌트는 안 싣는다


def test_submit_verified_when_registry_answers(rollout_client, db):
    # 정상 경로: 레지스트리가 답했고 태그가 존재 -- 플래그 true, 이벤트 0건.
    # 이벤트가 정상 제출마다 쌓이면 "경고"의 의미가 죽는다(늑대 소년).
    r = rollout_client.post("/api/admin/releases",
                            json={"items": [{"component": "dms-api", "tag": "d23"}]})
    assert r.status_code == 202
    assert r.json()["tag_verified"] is True
    assert db.query("SELECT id FROM events"
                    " WHERE event_type = 'release_tag_unverified'") == []


def test_rejected_submit_leaves_no_unverified_event(rollout_client, db,
                                                    monkeypatch):
    # 레지스트리 침묵 + 형식 불량 태그 -> 422 거절. 거절엔 커밋된 것이 없으므로
    # "건너뛰고 통과시켰다"는 사실 자체가 없다 -- 이벤트도 없어야 한다.
    # (현행도 그렇다 -- 이 테스트는 이벤트 기록이 create_batch 앞으로 끌려가는
    # 회귀를 막는 그물이다.)
    monkeypatch.setattr("dms.api.routes_releases.fetch_repo_tags",
                        lambda registry, repo: None)
    r = rollout_client.post("/api/admin/releases",
                            json={"items": [{"component": "dms-api", "tag": "has space"}]})
    assert r.status_code == 422
    assert db.query("SELECT id FROM events"
                    " WHERE event_type = 'release_tag_unverified'") == []



# --- securityContext 드리프트(2026-10-26, BACKLOG 「securityContext 드리프트는 배지가 못 본다」) -------------------------

def _sc(**over):
    from dms.rollout_status import security_context_view
    base = {"runAsUser": 0, "runAsGroup": 0, "allowPrivilegeEscalation": False,
            "readOnlyRootFilesystem": True, "capabilities": {"drop": ["ALL"]}}
    base.update(over)
    return security_context_view({k: v for k, v in base.items() if v is not None})


def _with_security(client, api_sc, controller_sc):
    runner = client.app.state.rollout_runner
    runner._security = {("Deployment", "dms-api"): {"api": api_sc},
                        ("Deployment", "dms-controller"): {"controller": controller_sc}}


def test_targets_report_no_security_drift_when_live_matches_the_bundled_manifest(rollout_client):
    # 동봉 매니페스트(이 체크아웃의 deploy/k8s 40/41) = root 계약. 라이브가 같으면 [](같음) -- None(모름)과 다르다.
    _with_security(rollout_client, _sc(), _sc())
    by = {t["component"]: t for t in rollout_client.get("/api/admin/releases/targets", headers=ADMIN).json()["targets"]}
    assert by["dms-api"]["security_drift"] == [] and by["dms-controller"]["security_drift"] == []
    # 비교 대상 밖: 에이전트(privileged 파드)·job-image(워크로드 아님)는 늘 None.
    assert by["dms-agent"]["security_drift"] is None and by["job-image"]["security_drift"] is None


def test_targets_report_the_differing_fields_of_a_65532_site(rollout_client):
    # BACKLOG 의 그 사고: 40/41 을 apply 하지 않아 새(root) 이미지를 옛 65532 securityContext 로 굴리는 사이트.
    _with_security(rollout_client, _sc(runAsUser=65532, runAsGroup=None, runAsNonRoot=True), _sc())
    by = {t["component"]: t for t in rollout_client.get("/api/admin/releases/targets", headers=ADMIN).json()["targets"]}
    assert by["dms-api"]["security_drift"] == [
        {"field": "runAsUser", "live": 65532, "manifest": 0},
        {"field": "runAsGroup", "live": None, "manifest": 0},
        {"field": "runAsNonRoot", "live": True, "manifest": None},
    ]
    assert by["dms-controller"]["security_drift"] == []


def test_security_drift_is_unknown_never_a_false_alarm(rollout_client, monkeypatch):
    # 모름은 None: 관측에 축이 없음(구 스텁·구 서버)·관측 실패·라이브 값을 못 읽음·동봉본을 못 읽음.
    def _targets():
        return {t["component"]: t["security_drift"]
                for t in rollout_client.get("/api/admin/releases/targets", headers=ADMIN).json()["targets"]}
    assert _targets()["dms-api"] is None                              # 관측에 security_contexts 축 없음
    _with_security(rollout_client, None, _sc())                        # 라이브를 정규화 못 함(None)
    assert _targets()["dms-api"] is None and _targets()["dms-controller"] == []
    monkeypatch.setattr("dms.api.routes_releases.manifest_security_contexts",
                        lambda: {"dms-api": None, "dms-controller": None})
    _with_security(rollout_client, _sc(runAsUser=65532), _sc(runAsUser=65532))
    assert _targets()["dms-api"] is None and _targets()["dms-controller"] is None
    rollout_client.app.state.rollout_runner.fail_observe = True
    assert all(v is None for v in _targets().values())
