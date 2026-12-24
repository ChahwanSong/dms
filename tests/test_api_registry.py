import pytest

ADMIN = {"Authorization": "Bearer tok-shared"}


def _patch_digests(monkeypatch, fn, *, absent=None):
    """대상 태그 조회와 사용 중 태그 대조(둘 다 manifest_digest_lookup)가 볼 digest 표.
    absent = None 일 때 대상 태그 조회가 「없음 확정」이냐(2026-11-11 -- 404 와 무응답 502 를 가르는 값)."""
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.manifest_digest_lookup",
                        lambda registry, repo, tag: (fn(registry, repo, tag), bool(absent)))


class _FakeRunner:
    def __init__(self, images):
        self._images = images

    def observe(self, *, kind, name):
        images = self._images.get((kind, name))
        return None if images is None else {"kind": kind, "images": dict(images)}


@pytest.fixture
def reg_client(client, monkeypatch):
    # 레지스트리 태그 삭제는 세션 관리자만(admin_session_required, 2026-10-07) -- 공유 토큰은 모든 노드
    # 에이전트가 쥔 자격이다. 세션 관리자로 로그인해 두고 삭제 호출엔 Bearer 헤더를 싣지 않는다(헤더가
    # 세션보다 우선). 목록 조회는 토큰 그대로 둔다(토큰 조회는 계속 된다).
    client.app.state.repos.accounts.create("opadm", "p", "admin", actor="t")
    assert client.post("/api/auth/login", json={"username": "opadm", "password": "p"}).status_code == 200
    # live: dms d74(api·controller), agent be9168b17. 매니페스트(동봉본)는 실
    # deploy/k8s 파일이 아니라 **고정 목**으로 준다 -- 실 파일을 읽게 두면 배포
    # 태그 bump 커밋마다 이 테스트가 깨진다(d80 정렬에서 실제로 깨졌다). 여기서
    # 고정하는 값이 아래 in_use 단언의 유일한 근거다: dms d74·agent d53·mfu d53.
    monkeypatch.setattr("dms.api.routes_registry.manifest_images",
                        lambda: {"dms-api": "pkg-01:5000/dms:d74",
                                 "dms-controller": "pkg-01:5000/dms:d74",
                                 "dms-agent": "pkg-01:5000/dms-agent:d53"})
    monkeypatch.setattr("dms.api.routes_registry.manifest_job_image",
                        lambda: "pkg-01:5000/dms-mpifileutils:d53")
    client.app.state.rollout_runner = _FakeRunner({
        ("Deployment", "dms-api"): {"api": "pkg-01:5000/dms:d74"},
        ("Deployment", "dms-controller"): {"controller": "pkg-01:5000/dms:d74"},
        ("DaemonSet", "dms-agent"): {"agent": "pkg-01:5000/dms-agent:be9168b17"},
    })
    # 레지스트리 태그: dms 는 d74(사용 중)+b99d(미사용), 나머지는 각각 몇 개.
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.fetch_repo_tags",
        lambda registry, repo: {
            "dms": ["b99d97238", "d74"],
            "dms-mpifileutils": ["b99d97238", "d53"],
            "dms-agent": ["b99d97238", "be9168b17", "d53"],
        }.get(repo))
    return client


def test_list_marks_in_use_tags(reg_client):
    r = reg_client.get("/api/admin/registry/images", headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert body["registry"] == "pkg-01:5000"
    by_repo = {x["repository"]: x for x in body["repositories"]}
    # 세 리포가 의존 순서로 온다.
    assert list(by_repo) == ["dms-mpifileutils", "dms", "dms-agent"]
    dms = {t["tag"]: t["in_use"] for t in by_repo["dms"]["tags"]}
    assert dms == {"d74": True, "b99d97238": False}      # d74 live+manifest, b99d 미사용
    agent = {t["tag"]: t["in_use"] for t in by_repo["dms-agent"]["tags"]}
    assert agent["be9168b17"] is True                    # live agent
    assert agent["d53"] is True                          # 동봉 매니페스트 agent 태그
    assert agent["b99d97238"] is False
    mfu = {t["tag"]: t["in_use"] for t in by_repo["dms-mpifileutils"]["tags"]}
    assert mfu["d53"] is True                            # 동봉 job image 태그
    assert mfu["b99d97238"] is False


def test_list_orders_tags_newest_first_with_numbers_compared_as_numbers(reg_client, monkeypatch):
    # 2026-11-11 B52: fetch_repo_tags 는 사전식(d1, d10, d11, d2, d9)이다 -- 그대로 내보내면 자릿수 경계에서 최신 태그가
    # 목록 중간에 묻힌다. 릴리스 드롭다운과 같은 규칙(숫자 고려 내림차순)으로 낸다.
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.fetch_repo_tags",
                        lambda registry, repo: sorted(["d1", "d10", "d100", "d11", "d2", "d9", "d99"]))
    body = reg_client.get("/api/admin/registry/images", headers=ADMIN).json()
    dms = next(x for x in body["repositories"] if x["repository"] == "dms")
    assert [t["tag"] for t in dms["tags"]] == ["d100", "d99", "d11", "d10", "d9", "d2", "d1"]


def test_list_reports_unreachable_repo_distinct_from_empty(reg_client, monkeypatch):
    # None(무응답) 과 [](태그 0개) 는 다른 값이다 -- 화면이 "조회 실패"를 말할 수 있어야.
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.fetch_repo_tags",
                        lambda registry, repo: None if repo == "dms" else [])
    body = reg_client.get("/api/admin/registry/images", headers=ADMIN).json()
    by_repo = {x["repository"]: x for x in body["repositories"]}
    assert by_repo["dms"]["reachable"] is False and by_repo["dms"]["tags"] == []
    assert by_repo["dms-agent"]["reachable"] is True and by_repo["dms-agent"]["tags"] == []


def test_delete_refuses_in_use_tag_before_touching_registry(reg_client, monkeypatch):
    called = {"digest": 0, "delete": 0}
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.manifest_digest_lookup",
                        lambda *a: called.__setitem__("digest", called["digest"] + 1))
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.manifest_digest_lookup",
                        lambda *a: called.__setitem__("digest", called["digest"] + 1))
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest",
                        lambda *a: called.__setitem__("delete", called["delete"] + 1))
    r = reg_client.delete("/api/admin/registry/images/dms/d74")
    assert r.status_code == 409 and r.json()["detail"] == "registry_tag_in_use"
    # 레지스트리를 아예 건드리지 않고 거절한다.
    assert called == {"digest": 0, "delete": 0}


def test_delete_unknown_repo_is_422(reg_client):
    r = reg_client.delete("/api/admin/registry/images/nope/b99d97238")
    assert r.status_code == 422 and r.json()["detail"] == "unknown_registry_repo"


def test_delete_unused_tag_resolves_digest_then_deletes(reg_client, monkeypatch):
    seen = {}
    # 태그마다 다른 digest(사용 중 d74 와 공유하지 않음 — 공유는 test_delete_refuses_unused_tag_sharing_a_digest_… 가 본다).
    _patch_digests(monkeypatch, lambda registry, repo, tag: "sha256:" + ("a" if tag == "b99d97238" else "c") * 64)
    def _del(registry, repo, digest):
        seen["digest"] = digest
        return "ok"
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest", _del)
    r = reg_client.delete("/api/admin/registry/images/dms/b99d97238")
    assert r.status_code == 200
    assert r.json()["deleted"] == "dms:b99d97238"
    assert seen["digest"] == "sha256:" + "a" * 64


def test_delete_maps_registry_delete_disabled_to_409(reg_client, monkeypatch):
    _patch_digests(monkeypatch, lambda registry, repo, tag: "sha256:" + ("b" if tag == "b99d97238" else "c") * 64)
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest",
                        lambda *a: "disabled")
    r = reg_client.delete("/api/admin/registry/images/dms/b99d97238")
    assert r.status_code == 409 and r.json()["detail"] == "registry_delete_disabled"


def test_delete_missing_tag_is_404(reg_client, monkeypatch):
    # 레지스트리가 그 태그는 없다고 답했다 -- 이미 없음(같은 digest 의 별칭과 함께 지워졌을 수 있다).
    _patch_digests(monkeypatch, lambda *a: None, absent=True)
    r = reg_client.delete("/api/admin/registry/images/dms/b99d97238")
    assert r.status_code == 404 and r.json()["detail"] == "registry_tag_not_found"


def test_delete_with_unresponsive_registry_is_502_not_already_gone(reg_client, monkeypatch):
    # 2026-11-11 리뷰: 무응답·5xx·인증 실패도 digest 가 None 이다 -- 이를 404 registry_tag_not_found 로 내면 화면이 아무것도
    # 못 지운 삭제를 「이미 없음」(성공 쪽)으로 센다. 지웠는지 모르는 것은 레지스트리 오류(502)다.
    deleted = []
    _patch_digests(monkeypatch, lambda *a: None, absent=False)
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest",
                        lambda registry, repo, digest: deleted.append(digest) or "ok")
    r = reg_client.delete("/api/admin/registry/images/dms/b99d97238")
    assert r.status_code == 502 and r.json()["detail"] == "registry_error"
    assert deleted == []


def test_list_and_delete_are_admin_only(client):
    client.post("/api/auth/signup", json={"username": "u1", "password": "p"})
    client.post("/api/auth/login", json={"username": "u1", "password": "p"})
    assert client.get("/api/admin/registry/images").status_code in (401, 403)
    assert client.delete("/api/admin/registry/images/dms/x").status_code in (401, 403)



def test_effective_db_job_image_tag_is_in_use(reg_client):
    # T4(2026-11-03): 포탈로 릴리스한 잡 이미지(control_state.job_image)는 동봉 매니페스트와 달라도 지금 잡이 쓰는 태그다 —
    # 「안 쓰는 태그」로 보여 지울 수 있으면 다음 잡이 ImagePullBackOff.
    reg_client.app.state.repos.control.set_job_image("pkg-01:5000/dms-mpifileutils:b99d97238", actor="t")
    body = reg_client.get("/api/admin/registry/images", headers=ADMIN).json()
    mfu = {t["tag"]: t["in_use"] for r in body["repositories"] if r["repository"] == "dms-mpifileutils" for t in r["tags"]}
    assert mfu["b99d97238"] is True and mfu["d53"] is True       # DB 실효값 + 동봉값 둘 다 보호
    r = reg_client.delete("/api/admin/registry/images/dms-mpifileutils/b99d97238")
    assert r.status_code == 409 and r.json()["detail"] == "registry_tag_in_use"


def test_delete_refuses_unused_tag_sharing_a_digest_with_an_in_use_tag(reg_client, monkeypatch):
    # 레지스트리 삭제는 digest 단위 — 안 쓰는 별칭(b99d97238)이 사용 중 d74 와 같은 digest 면 지우면 d74 도 사라진다.
    digests = {("dms", "b99d97238"): "sha256:same", ("dms", "d74"): "sha256:same"}
    deleted = []
    _patch_digests(monkeypatch, lambda registry, repo, tag: digests.get((repo, tag)))
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest",
                        lambda registry, repo, digest: deleted.append(digest) or "ok")
    r = reg_client.delete("/api/admin/registry/images/dms/b99d97238")
    assert r.status_code == 409 and r.json()["detail"] == "registry_digest_in_use"
    assert deleted == []
    # digest 가 다르면 그대로 지운다.
    digests[("dms", "b99d97238")] = "sha256:other"
    r = reg_client.delete("/api/admin/registry/images/dms/b99d97238")
    assert r.status_code == 200 and deleted == ["sha256:other"]


# --- digest 로 고정된 이미지(2026-12-12) ---

PINNED = "sha256:" + "d" * 64


def test_pinned_live_and_job_images_mark_their_tag_not_the_digest_hex(reg_client):
    # 「마지막 콜론 뒤」로 읽으면 고정 이미지의 태그가 64자리 hex 로 나와, 라이브가 쓰는 태그가 「안 쓰는 태그」로 보인다.
    reg_client.app.state.rollout_runner._images[("Deployment", "dms-api")] = {"api": f"pkg-01:5000/dms:b99d97238@{PINNED}"}
    reg_client.app.state.repos.control.set_job_image(f"pkg-01:5000/dms-mpifileutils:b99d97238@{PINNED}", actor="t")
    body = reg_client.get("/api/admin/registry/images", headers=ADMIN).json()
    by = {r["repository"]: {t["tag"]: t["in_use"] for t in r["tags"]} for r in body["repositories"]}
    assert by["dms"]["b99d97238"] is True and by["dms-mpifileutils"]["b99d97238"] is True
    for repo in ("dms", "dms-mpifileutils"):
        r = reg_client.delete(f"/api/admin/registry/images/{repo}/b99d97238")
        assert r.status_code == 409 and r.json()["detail"] == "registry_tag_in_use"


@pytest.mark.parametrize("repo,where", [("dms", "live"), ("dms-mpifileutils", "job")])
def test_delete_refuses_a_tag_whose_digest_is_pinned(reg_client, monkeypatch, repo, where):
    # 같은 태그로 다시 빌드한 뒤: 라이브는 옛 digest 에 고정돼 있고 그 태그(d74)는 새 digest 로 옮겨 갔다. 옛 digest 를
    # 가리키는 다른 태그를 지우면 라이브 이미지가 사라진다 -- 사용 중 태그의 지금 digest 만 대조해서는 안 잡힌다.
    if where == "live":
        reg_client.app.state.rollout_runner._images[("Deployment", "dms-api")] = {"api": f"pkg-01:5000/dms:d74@{PINNED}"}
    else:
        reg_client.app.state.repos.control.set_job_image(f"pkg-01:5000/{repo}:d53@{PINNED}", actor="t")
    digests = {"b99d97238": PINNED}
    deleted = []
    _patch_digests(monkeypatch, lambda registry, r, tag: digests.get(tag, "sha256:" + "e" * 64))
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest",
                        lambda registry, r, digest: deleted.append(digest) or "ok")
    r = reg_client.delete(f"/api/admin/registry/images/{repo}/b99d97238")
    assert r.status_code == 409 and r.json()["detail"] == "registry_digest_in_use" and deleted == []
    digests["b99d97238"] = "sha256:" + "f" * 64
    assert reg_client.delete(f"/api/admin/registry/images/{repo}/b99d97238").status_code == 200


def test_rolling_release_protects_its_target_tag_and_digest(reg_client, monkeypatch):
    # 진행 중 릴리스의 목표는 아직 라이브에 안 보인다 -- 지우면 롤아웃 도중 pull 이 실패한다. 끝나면(여기선 실패) 풀린다.
    repos = reg_client.app.state.repos
    row = repos.releases.create_batch(
        items=[{"component": "dms-agent", "image": f"pkg-01:5000/dms-agent:b99d97238@{PINNED}",
                "tag": "b99d97238", "digest": PINNED, "redeploy": False}], actor="t")[0]
    body = reg_client.get("/api/admin/registry/images", headers=ADMIN).json()
    agent = next(r for r in body["repositories"] if r["repository"] == "dms-agent")
    assert {t["tag"]: t["in_use"] for t in agent["tags"]}["b99d97238"] is True
    r = reg_client.delete("/api/admin/registry/images/dms-agent/b99d97238")
    assert r.status_code == 409 and r.json()["detail"] == "registry_tag_in_use"
    _patch_digests(monkeypatch, lambda registry, repo, tag: PINNED if tag == "alias" else "sha256:" + "e" * 64)
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest", lambda *a: "ok")
    r = reg_client.delete("/api/admin/registry/images/dms-agent/alias")          # 같은 digest 의 별칭
    assert r.status_code == 409 and r.json()["detail"] == "registry_digest_in_use"
    repos.releases.finish(row["id"], state="Failed", reason_code="rollout_timeout")
    assert reg_client.delete("/api/admin/registry/images/dms-agent/alias").status_code == 200


def test_delete_refuses_when_an_in_use_tag_cannot_be_looked_up(reg_client, monkeypatch):
    # 2026-12-13 이식 검토: 사용 중 태그의 조회가 실패하면 그 태그가 같은 digest 를 쓰는지 **모르는** 것이다. 「공유 안 함」으로 접으면
    # 아직 고정되지 않은 라이브 이미지(포탈 첫 릴리스 전·손 apply)가 별칭과 함께 지워진다. 레지스트리가 없다고 답한 것만 건너뛴다.
    deleted, other = [], {"answer": (None, False)}
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.manifest_digest_lookup",
                        lambda registry, repo, tag: ("sha256:" + "a" * 64, False) if tag == "b99d97238" else other["answer"])
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest",
                        lambda registry, repo, digest: deleted.append(digest) or "ok")
    r = reg_client.delete("/api/admin/registry/images/dms/b99d97238")
    assert r.status_code == 502 and r.json()["detail"] == "registry_error" and deleted == []
    other["answer"] = (None, True)
    assert reg_client.delete("/api/admin/registry/images/dms/b99d97238").status_code == 200 and len(deleted) == 1


@pytest.mark.parametrize("what,blocked,free", [
    ("live", "dms-agent", "dms-mpifileutils"), ("no_container", "dms-agent", "dms-mpifileutils"),
    ("rolling", "dms", None), ("job", "dms-mpifileutils", "dms")])
def test_delete_refuses_when_what_is_in_use_cannot_be_read(reg_client, monkeypatch, what, blocked, free):
    # 2026-12-13: 라이브·진행 중 릴리스·실효 잡 이미지를 읽지 못하면 「안 쓰는 중」이 아니라 모름이다 -- 예전엔 그 보호만 빠진 채 지워서, apiserver 가
    # 잠깐 끊긴 사이 라이브 에이전트가 쓰는 태그를 지울 수 있었다(고정된 이미지는 다음 재스케줄에서 pull 이 실패한다).
    state, deleted = reg_client.app.state, []

    def boom(*a, **kw):
        raise RuntimeError("unreadable")
    runner = state.rollout_runner
    if what == "live":
        real = runner.observe
        monkeypatch.setattr(runner, "observe", lambda *, kind, name: boom() if kind == "DaemonSet" else real(kind=kind, name=name))
    elif what == "no_container":
        runner._images[("DaemonSet", "dms-agent")] = {"other": "x"}
    elif what == "rolling":
        monkeypatch.setattr(state.repos.releases, "active", boom)
    else:
        monkeypatch.setattr(state.repos.control, "control_state", boom)
    _patch_digests(monkeypatch, lambda registry, repo, tag: "sha256:" + ("a" if tag == "b99d97238" else "c") * 64)
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest",
                        lambda registry, repo, digest: deleted.append(repo) or "ok")
    tag = "old" if blocked == "dms-agent" else "b99d97238"
    r = reg_client.delete(f"/api/admin/registry/images/{blocked}/{tag}")
    assert r.status_code == 503 and r.json()["detail"] == "registry_usage_unknown" and deleted == []
    assert reg_client.get("/api/admin/registry/images", headers=ADMIN).status_code == 200      # 목록은 아는 만큼 보인다
    if free is not None:                                                                       # 읽은 리포는 막지 않는다
        assert reg_client.delete(f"/api/admin/registry/images/{free}/b99d97238").status_code == 200 and deleted == [free]


def test_refusal_for_unknown_usage_says_in_the_log_what_could_not_be_read(reg_client, monkeypatch, caplog):
    # 화면 문구는 「잠시 후 다시」뿐이라, 계속되면 운영자가 볼 곳은 로그다. 목록 조회는 폴링이라 남기지 않는다.
    def boom(*, kind, name):
        raise RuntimeError("apiserver timed out")
    monkeypatch.setattr(reg_client.app.state.rollout_runner, "observe", boom)
    reg_client.get("/api/admin/registry/images", headers=ADMIN)
    assert "usage unknown" not in caplog.text
    assert reg_client.delete("/api/admin/registry/images/dms-agent/old").status_code == 503
    assert "usage unknown (DaemonSet/dms-agent: RuntimeError: apiserver timed out)" in caplog.text


def test_reference_without_a_tag_protects_latest(reg_client, monkeypatch):
    reg_client.app.state.rollout_runner._images[("DaemonSet", "dms-agent")] = {"agent": "pkg-01:5000/dms-agent"}      # 손 apply
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest", lambda *a: pytest.fail("라이브 이미지를 지웠다"))
    r = reg_client.delete("/api/admin/registry/images/dms-agent/latest")
    assert r.status_code == 409 and r.json()["detail"] == "registry_tag_in_use"


def test_a_workload_that_does_not_exist_is_known_not_unknown(reg_client, monkeypatch):
    reg_client.app.state.rollout_runner._images.pop(("DaemonSet", "dms-agent"))                # 첫 설치 전 -- observe None
    _patch_digests(monkeypatch, lambda registry, repo, tag: "sha256:" + ("a" if tag == "old" else "c") * 64)
    monkeypatch.setattr("dms.api.routes_registry.registry_mod.delete_manifest", lambda *a: "ok")
    assert reg_client.delete("/api/admin/registry/images/dms-agent/old").status_code == 200
