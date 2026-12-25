import pytest
from dms.execution import ExecStatus, ExecutionError, JobSpec
from dms.execution_volcano import VolcanoExecutionAdapter


class _FakeK8s:
    def __init__(self):
        self.created = []
        self.deleted = []
        self._objs = {}      # (kind, name) -> obj
        self.fail_create = False
        self.fail_delete = False

    def create(self, manifest):
        if self.fail_create:
            raise RuntimeError("boom")
        self.created.append(manifest)
        key = (manifest["kind"], manifest["metadata"]["name"])
        self._objs[key] = manifest

    def set_status(self, kind, name, status):
        self._objs.setdefault((kind, name), {"kind": kind})["status"] = status

    def get(self, kind, name, namespace):
        return self._objs.get((kind, name))

    def delete(self, kind, name, namespace):
        if self.fail_delete:
            raise RuntimeError("boom")
        self.deleted.append((kind, name))
        self._objs.pop((kind, name), None)

    def read_pod_log(self, name, namespace):
        return ""

    def list_pod_briefs(self, namespace, label_selector):
        # vcjob task 파드는 이 가짜가 만들지 않는다 -- 끝난 vcjob 의 시한 판정(_task_pod_deadline_exceeded)에겐 「파드 없음」
        # (= 종전 FAILED). 라이브 모양 판정은 test_timeout_enforcement 가 본다.
        return []


def _spec(phase="execution", op="scan", tool="dscan", cand=None, paths=None, artifact_base=None):
    return JobSpec(job_id="job123456789abc", phase=phase, operation=op, tool=tool,
                   dryrun=(phase == "preview"),
                   identity={"uid": 10001, "gid": 10000, "username": "alice"},
                   paths=paths or {"target": "/cephfs/dms/a", "storage": "cephfs-dms"},
                   options={}, candidates=cand or {"primary": ["dms-w1"]},
                   process_count=8, queue="dms-data", priority_class="dms-mid",
                   artifact_base=artifact_base or "file:///cephfs/dms/artifacts")


def _adapter(k8s, summaries=None):
    summaries = summaries or {}
    return VolcanoExecutionAdapter(
        k8s, job_image="reg/img:1", namespace="dms",
        storages_lookup=lambda n: {"mount_path": "/cephfs", "managed_root": "/cephfs/dms"},
        read_text=lambda path: summaries.get(path),
        artifact_base="file:///cephfs/dms/artifacts")


def test_submit_preflight_creates_pod():
    k8s = _FakeK8s()
    ref = _adapter(k8s).submit(_spec(phase="preflight"))
    assert ref.startswith("pod/")
    assert k8s.created[0]["kind"] == "Pod"


def test_submit_exec_preflight_creates_pod_not_vcjob():
    # the post-confirm re-validation phase must ALSO route to a preflight Pod,
    # not a Volcano Job (a vcjob named with "exec_preflight" underscores is
    # rejected by k8s -> submit 422).
    k8s = _FakeK8s()
    ref = _adapter(k8s).submit(_spec(phase="exec_preflight"))
    assert ref.startswith("pod/")
    assert k8s.created[0]["kind"] == "Pod"
    assert "_" not in k8s.created[0]["metadata"]["name"]


def _nsync_adapter(k8s):
    def storages_lookup(n):
        return {"cephfs-third": {"mount_path": "/cephfs-third", "managed_root": "/cephfs-third"},
                "cephfs-secondary": {"mount_path": "/cephfs-secondary",
                                     "managed_root": "/cephfs-secondary"}}.get(
            n, {"mount_path": "/cephfs", "managed_root": "/cephfs/dms"})
    return VolcanoExecutionAdapter(
        k8s, job_image="reg/img:1", namespace="dms", storages_lookup=storages_lookup,
        read_text=lambda p: None, artifact_base="file:///cephfs/dms/artifacts")


def _nsync_preflight_spec(phase="preflight"):
    return _spec(phase=phase, op="sync", tool="nsync",
                 cand={"source": ["dms-w1", "dms-w2"], "destination": ["dms-w4"]},
                 paths={"source": "/cephfs-third/a", "source_storage": "cephfs-third",
                        "destination": "/cephfs-secondary/b",
                        "destination_storage": "cephfs-secondary", "source_root": "/", "destination_root": "/"})


def test_submit_nsync_preflight_creates_source_and_dest_pods():
    # nsync preflight는 소스 노드(소스 읽기)와 목적지 노드(목적지 쓰기)에 각각 Pod를
    # 띄운다 -- 한 노드에서는 반대편이 마운트되지 않아 검증 불가.
    k8s = _FakeK8s()
    ref = _nsync_adapter(k8s).submit(_nsync_preflight_spec())
    assert ref.startswith("pods/") and "," in ref
    assert len(k8s.created) == 2
    pods = {p["spec"]["nodeSelector"]["kubernetes.io/hostname"]: p for p in k8s.created}
    assert set(pods) == {"dms-w1", "dms-w4"}          # source[0] + destination[0]
    src, dst = pods["dms-w1"], pods["dms-w4"]
    # role별 볼륨: 소스 Pod엔 목적지 스토리지가 없어야(그 노드에 미마운트), 반대도
    src_mp = {v["hostPath"]["path"] for v in src["spec"]["volumes"]}
    dst_mp = {v["hostPath"]["path"] for v in dst["spec"]["volumes"]}
    assert "/cephfs-third" in src_mp and "/cephfs-secondary" not in src_mp
    assert "/cephfs-secondary" in dst_mp and "/cephfs-third" not in dst_mp
    # 소스 Pod는 소스 읽기만, 목적지 Pod는 목적지 쓰기만 검사
    assert "source_not_readable" in src["spec"]["containers"][0]["command"][2]
    assert "destination_parent_not_writable" in dst["spec"]["containers"][0]["command"][2]
    assert "_" not in src["metadata"]["name"] and "_" not in dst["metadata"]["name"]


def test_poll_nsync_preflight_combines_fail_closed():
    k8s = _FakeK8s()
    a = _nsync_adapter(k8s)
    ref = a.submit(_nsync_preflight_spec())
    n1, n2 = ref.split("/", 1)[1].split(",")
    k8s.set_status("Pod", n1, {"phase": "Running"})
    k8s.set_status("Pod", n2, {"phase": "Succeeded"})
    assert a.poll(ref) == ExecStatus.RUNNING          # 하나라도 미완료면 RUNNING
    k8s.set_status("Pod", n1, {"phase": "Succeeded"})
    assert a.poll(ref) == ExecStatus.SUCCEEDED         # 전부 성공이라야 SUCCEEDED
    k8s.set_status("Pod", n2, {"phase": "Failed"})
    assert a.poll(ref) == ExecStatus.FAILED            # 하나라도 실패면 FAILED(fail-closed)


def test_terminate_nsync_preflight_deletes_both():
    k8s = _FakeK8s()
    a = _nsync_adapter(k8s)
    ref = a.submit(_nsync_preflight_spec())
    a.terminate(ref)
    assert len({name for _, name in k8s.deleted}) == 2


def test_submit_execution_creates_vcjob():
    k8s = _FakeK8s()
    ref = _adapter(k8s).submit(_spec(phase="execution"))
    assert ref.startswith("vcjob/")
    assert k8s.created[0]["kind"] == "Job"


def test_poll_pod_phase_mapping():
    k8s = _FakeK8s()
    a = _adapter(k8s)
    ref = a.submit(_spec(phase="preflight"))
    name = ref.split("/", 1)[1]
    k8s.set_status("Pod", name, {"phase": "Running"})
    assert a.poll(ref) == ExecStatus.RUNNING
    k8s.set_status("Pod", name, {"phase": "Succeeded"})
    assert a.poll(ref) == ExecStatus.SUCCEEDED


def test_poll_vcjob_state_mapping():
    k8s = _FakeK8s()
    a = _adapter(k8s)
    ref = a.submit(_spec(phase="execution"))
    name = ref.split("/", 1)[1]
    k8s.set_status("Job", name, {"state": {"phase": "Completed"}})
    assert a.poll(ref) == ExecStatus.SUCCEEDED
    k8s.set_status("Job", name, {"state": {"phase": "Failed"}})
    assert a.poll(ref) == ExecStatus.FAILED


@pytest.mark.parametrize("status", [None, {}, {"state": {}}, {"state": {"phase": ""}}])
def test_poll_a_vcjob_volcano_has_not_picked_up_is_pending(status):
    # 2026-12-25 라이브 재현: Volcano 컨트롤러가 멈춘 사이 만든 vcjob 엔 상태가 없다. FAILED 로 읽으면 잡은 실패로 끝나고 vcjob 은 나중에 떠서 돈다.
    k8s = _FakeK8s()
    a = _adapter(k8s)
    ref = a.submit(_spec(phase="execution"))
    obj = k8s._objs[("Job", ref.split("/", 1)[1])]
    obj["metadata"]["creationTimestamp"] = "2026-12-25T00:00:00Z"
    if status is not None:
        obj["status"] = status
    assert a.poll(ref) == ExecStatus.PENDING
    assert a.no_status_since(ref) == "2026-12-25T00:00:00Z" and a.no_status_since("vcjob/other") == ""
    obj["status"] = {"state": {"phase": "Running"}}
    assert a.poll(ref) == ExecStatus.RUNNING and a.no_status_since(ref) == ""


@pytest.mark.parametrize("phase", ["Terminated", "SomethingNew"])
def test_poll_a_phase_that_is_not_known_to_be_alive_is_failed(phase):
    k8s = _FakeK8s()
    a = _adapter(k8s)
    ref = a.submit(_spec(phase="execution"))
    k8s.set_status("Job", ref.split("/", 1)[1], {"state": {"phase": phase}})
    assert a.poll(ref) == ExecStatus.FAILED


def test_poll_missing_is_failed():
    a = _adapter(_FakeK8s())
    assert a.poll("vcjob/nonexistent") == ExecStatus.FAILED


def test_read_summary_reads_artifact():
    k8s = _FakeK8s()
    spec = _spec(phase="execution")
    # 픽스처는 실 summary 계약의 핵심 모양이다: runner _build_summary 는 핵심 3키
    # {"returncode","files","bytes"} 를 늘 쓰고 d192 부터 상세 키를 더한다(슬라이스 15 §2.3).
    # 옛 {"files": 3} 은 사문 계약의 박제였다(BACKLOG §2.5). 등식 단언을 유지해
    # read_summary 가 키를 거르거나 변환하지 않는 pass-through 임도 함께 고정한다.
    a = _adapter(k8s, summaries={
        "/cephfs/dms/artifacts/job123456789abc/execution/summary.json":
            '{"returncode": 0, "files": 3, "bytes": 50}'})
    ref = a.submit(spec)
    assert a.read_summary(ref) == {"returncode": 0, "files": 3, "bytes": 50}


def test_read_summary_missing_is_none():
    a = _adapter(_FakeK8s())
    ref = a.submit(_spec())
    assert a.read_summary(ref) is None


def test_read_summary_deeply_nested_json_is_none():
    # 2026-12-10: 상한(1 MiB) 안의 깊은 중첩은 json.loads 가 RecursionError -- 성공 분기(stepper)는 이 호출을 감싸지 않으니
    # 새면 잡이 step_error 루프에 낀다. 모름(None)으로 접는다.
    deep = "[" * 200_000 + "]" * 200_000
    a = _adapter(_FakeK8s(), summaries={"/cephfs/dms/artifacts/job123456789abc/execution/summary.json": deep})
    ref = a.submit(_spec(phase="execution"))
    assert a.read_summary(ref) is None


def test_read_summary_reconstructs_from_labels():
    """컨트롤러 재시작 흉내: 새 어댑터 인스턴스(_summary_paths 빈 상태)가 같은 k8s의
    오브젝트 라벨(dms.io/job-id, dms.io/phase)에서 summary 경로를 재구성한다."""
    k8s = _FakeK8s()
    summaries = {
        "/cephfs/dms/artifacts/job123456789abc/execution/summary.json":
            '{"returncode": 0, "files": 3, "bytes": 50}'}
    a1 = _adapter(k8s, summaries=summaries)
    ref = a1.submit(_spec(phase="execution"))
    a2 = VolcanoExecutionAdapter(
        k8s, job_image="reg/img:1", namespace="dms",
        storages_lookup=lambda n: {"mount_path": "/cephfs", "managed_root": "/cephfs/dms"},
        read_text=lambda path: summaries.get(path),
        artifact_base="file:///cephfs/dms/artifacts")
    assert ref not in a2._summary_paths
    assert a2.read_summary(ref) == {"returncode": 0, "files": 3, "bytes": 50}


def test_read_summary_reconstruction_missing_object_is_none():
    """오브젝트가 사라졌으면(또는 라벨 없으면) 재구성 불가 → None."""
    k8s = _FakeK8s()
    a = VolcanoExecutionAdapter(
        k8s, job_image="reg/img:1", namespace="dms",
        storages_lookup=lambda n: {"mount_path": "/cephfs", "managed_root": "/cephfs/dms"},
        read_text=lambda path: None,
        artifact_base="file:///cephfs/dms/artifacts")
    assert a.read_summary("vcjob/nonexistent") is None


def test_terminate_idempotent_and_error():
    k8s = _FakeK8s()
    a = _adapter(k8s)
    ref = a.submit(_spec(phase="execution"))
    a.terminate(ref)
    a.terminate(ref)  # 이미 삭제 — 멱등
    assert len(k8s.deleted) >= 1
    k8s.fail_delete = True
    ref2 = _adapter(k8s).submit(_spec(phase="execution", op="rm", tool="drm",
                                      paths={"target": "/cephfs/dms/x", "storage": "cephfs-dms",
                                             "managed_root": "/cephfs/dms"}))
    with pytest.raises(ExecutionError):
        a.terminate(ref2)


def test_submit_failure_raises():
    k8s = _FakeK8s(); k8s.fail_create = True
    with pytest.raises(ExecutionError):
        _adapter(k8s).submit(_spec())


def test_poll_vcjob_inqueue_maps_to_pending():
    """Volcano Inqueue 상태는 PENDING으로 매핑."""
    k8s = _FakeK8s()
    a = _adapter(k8s)
    ref = a.submit(_spec(phase="execution"))
    name = ref.split("/", 1)[1]
    k8s.set_status("Job", name, {"state": {"phase": "Inqueue"}})
    assert a.poll(ref) == ExecStatus.PENDING


def test_volumes_mount_artifact_base_dedicated_even_when_nested_under_storage():
    """artifact_base 가 storage mount 하위여도 **전용 볼륨**으로 ARTIFACT_MOUNT 에
    마운트한다(2026-09-09). 예전의 '중첩 생략'은 파드 안 경로를 <storage>/.../artifacts
    로 만들어 요청자 uid 도구가 공용 디렉터리(base 의 부모)를 통과해야 했다 -- 그
    부모가 root:root 770 이면 rank.sh/리포트가 EACCES. 호스트 마운트 자체는 두 개
    (/cephfs 와 /cephfs/dms/artifacts)지만 파드 안에서는 다른 경로라 중첩이 아니다."""
    from dms.artifact_base import ARTIFACT_MOUNT
    k8s = _FakeK8s()
    a = _adapter(k8s)  # mount_path=/cephfs, artifact=/cephfs/dms/artifacts (nested)
    ref = a.submit(_spec(phase="execution"))
    pod = k8s.created[0]["spec"]["tasks"][0]["template"]["spec"]
    by_host = {v["hostPath"]["path"]: v for v in pod["volumes"]}
    assert set(by_host) == {"/cephfs", "/cephfs/dms/artifacts"}, by_host
    mounts = {m["mountPath"]: m["name"] for m in pod["containers"][0]["volumeMounts"]}
    from dms.execution_volcano import volume_name
    assert mounts["/cephfs"] == volume_name("/cephfs")  # RFC 1123 이름(2026-09-15)
    assert mounts[ARTIFACT_MOUNT] == "dms-artifact-base"
    assert by_host["/cephfs/dms/artifacts"]["name"] == "dms-artifact-base"
    env = {e["name"]: e["value"] for e in pod["containers"][0]["env"]}
    assert env["DMS_JR_ARTIFACT_DIR"].startswith(ARTIFACT_MOUNT + "/")


def test_volumes_include_artifact_base_when_independent():
    """artifact_base가 독립 경로면 별도 마운트."""
    k8s = _FakeK8s()
    def storages_lookup(n):
        return {"mount_path": "/data", "managed_root": "/data/dms"}
    a = VolcanoExecutionAdapter(
        k8s, job_image="reg/img:1", namespace="dms",
        storages_lookup=storages_lookup,
        read_text=lambda path: None,
        artifact_base="file:///cephfs/dms/artifacts")
    spec = _spec(phase="execution", artifact_base="file:///cephfs/dms/artifacts")
    ref = a.submit(spec)
    volumes = k8s.created[0]["spec"]["tasks"][0]["template"]["spec"]["volumes"]
    paths = {v["hostPath"]["path"] for v in volumes}
    assert "/data" in paths, f"/data not in {paths}"
    assert "/cephfs/dms/artifacts" in paths, f"/cephfs/dms/artifacts not in {paths}"


def test_volumes_nsync_job_mounts_each_storage_only_on_its_own_task():
    """nsync 미리보기·실행 vcjob 은 task 마다 자기 쪽 스토리지만 붙인다(2026-10-22 dmsk8s 실증 -- 예전엔 모든 task
    에 양쪽을 붙여, 반대편 마운트 루트가 없는 노드에서 FailedMount 로 gang 이 영원히 안 섰다). 런처는 데이터
    스토리지 없이 아티팩트 base 만(러너가 nsync 에선 데이터 경로를 만지지 않는다 -- --role-mode map)."""
    k8s = _FakeK8s()
    def storages_lookup(n):
        if n == "storage-third":
            return {"mount_path": "/cephfs-third", "managed_root": "/cephfs-third/dms"}
        if n == "storage-secondary":
            return {"mount_path": "/cephfs-secondary", "managed_root": "/cephfs-secondary/dms"}
        return {"mount_path": "/cephfs", "managed_root": "/cephfs/dms"}
    a = VolcanoExecutionAdapter(
        k8s, job_image="reg/img:1", namespace="dms",
        storages_lookup=storages_lookup,
        read_text=lambda path: None,
        artifact_base="file:///cephfs/dms/artifacts")
    spec = _spec(phase="execution", op="sync", tool="nsync",
                 cand={"source": ["dms-src1"], "destination": ["dms-dst1"]},
                 paths={"source": "/cephfs-third/a", "source_storage": "storage-third",
                        "destination": "/cephfs-secondary/b", "destination_storage": "storage-secondary", "source_root": "/", "destination_root": "/"})
    for phase in ("preview", "execution"):
        k8s.created.clear()
        a.submit(_spec(phase=phase, op="sync", tool="nsync", cand=spec.candidates, paths=spec.paths))
        tasks = {t["name"]: t["template"]["spec"] for t in k8s.created[0]["spec"]["tasks"]}
        paths = {n: {v["hostPath"]["path"] for v in s["volumes"]} for n, s in tasks.items()}
        assert paths == {"launcher": {"/cephfs/dms/artifacts"},
                         "source-worker": {"/cephfs-third", "/cephfs/dms/artifacts"},
                         "destination-worker": {"/cephfs-secondary", "/cephfs/dms/artifacts"}}, (phase, paths)
        for n, s in tasks.items():      # 컨테이너 마운트도 같은 볼륨 집합(이름 짝이 어긋나면 파드 생성 422)
            assert ({m["name"] for m in s["containers"][0]["volumeMounts"]}
                    == {v["name"] for v in s["volumes"]}), n


def test_volumes_dsync_job_mounts_both_storages_on_every_task():
    """코로케이션 dsync(primary)는 한 노드가 두 스토리지를 함께 마운트한다 -- 모든 task 에 양쪽."""
    k8s = _FakeK8s()
    def storages_lookup(n):
        return {"s-a": {"mount_path": "/mnt-a"}, "s-b": {"mount_path": "/mnt-b"}}[n]
    a = VolcanoExecutionAdapter(
        k8s, job_image="reg/img:1", namespace="dms", storages_lookup=storages_lookup,
        read_text=lambda path: None, artifact_base="file:///cephfs/dms/artifacts")
    a.submit(_spec(phase="execution", op="sync", tool="dsync", cand={"primary": ["dms-w1"]},
                   paths={"source": "/mnt-a/x", "source_storage": "s-a",
                          "destination": "/mnt-b/y", "destination_storage": "s-b", "source_root": "/", "destination_root": "/"}))
    for t in k8s.created[0]["spec"]["tasks"]:
        assert {v["hostPath"]["path"] for v in t["template"]["spec"]["volumes"]} == {
            "/mnt-a", "/mnt-b", "/cephfs/dms/artifacts"}, t["name"]


def test_every_job_and_preflight_hostpath_is_type_directory():
    """잡·preflight 파드의 hostPath 는 모두 type: Directory 다(2026-11-23 미마운트 노드 사고 이식 리뷰). 무타입이면 kubelet 이
    미마운트 노드에 빈 로컬 디렉터리를 만들어 쓰고, 그 디렉터리가 다른 노드 파드에겐 「빈 base」로 보인다 -- 이 type 을 빼면
    사고 경로가 조용히 다시 열린다. execution_volcano._volumes 의 dict 는 type 이 없고 매니페스트로 바꾸는
    execution_manifests._pod_volumes 가 붙인다 -- 그 한 곳을 모든 파드 모양에서 고정한다."""
    def vols(manifest):
        if manifest["kind"] == "Pod":
            return [manifest["spec"]["volumes"]]
        return [t["template"]["spec"]["volumes"] for t in manifest["spec"]["tasks"]]

    nsync_paths = _nsync_preflight_spec().paths
    cases = [
        (_adapter, _spec(phase="preflight")),
        (_adapter, _spec(phase="exec_preflight")),
        (_adapter, _spec(phase="execution")),
        (_nsync_adapter, _nsync_preflight_spec()),
        (_nsync_adapter, _spec(phase="preview", op="sync", tool="nsync",
                               cand={"source": ["dms-w1"], "destination": ["dms-w4"]}, paths=nsync_paths)),
        (_nsync_adapter, _spec(phase="execution", op="sync", tool="nsync",
                               cand={"source": ["dms-w1"], "destination": ["dms-w4"]}, paths=nsync_paths)),
    ]
    seen = 0
    for make, spec in cases:
        k8s = _FakeK8s()
        make(k8s).submit(spec)
        assert k8s.created, spec.phase
        for manifest in k8s.created:
            for volumes in vols(manifest):
                assert volumes, (spec.phase, manifest["metadata"]["name"])
                for v in volumes:
                    assert v["hostPath"]["type"] == "Directory", (spec.phase, v)
                    seen += 1
    assert seen >= 12


# ---- 슬라이스 24 §2.1 층2: raise 가 submit_failed 로 접히되 조용하지 않다 ----

def test_unknown_tool_submit_folds_into_submit_failed_with_the_tool_in_detail():
    # 층2 raise 는 어댑터 blanket except 가 submit_failed 로 접는다(설계 §4) --
    # 사유는 층1(unknown_tool)보다 거칠지만 detail 이 원인을 보존하고, 여기 도달
    # 자체가 층1이 뚫렸다는 회귀 신호다. k8s 에는 아무것도 만들지 않아야 한다.
    k8s = _FakeK8s()
    with pytest.raises(ExecutionError) as e:
        _adapter(k8s).submit(_spec(tool="dwalk"))
    assert e.value.reason_code == "submit_failed"
    assert "dwalk" in e.value.detail
    assert k8s.created == []


# ---- 슬라이스 30 Task 3: KubernetesClient lazy-init 이중검사의 결정적 커버 ----
# (클래스 pragma: no cover 는 유지 -- 표기는 실 k8s API 경로(실증 대상)의 것이고,
#  여기서는 lazy-init 로직 3계약만 스레드 경주 없이 결정적으로 검증한다)

def _fake_kubernetes(monkeypatch, *, fail_apps_once=False):
    # kubernetes 는 venv 에 없다(실측) -- _ensure 안의 `import kubernetes` 가
    # sys.modules 를 먼저 보는 것을 이용해 대역을 꽂는다(새 의존성 0).
    import sys
    from types import SimpleNamespace

    state = {"load_calls": 0, "fail_apps": fail_apps_once}

    def load_incluster_config():
        state["load_calls"] += 1

    def apps():
        if state["fail_apps"]:
            state["fail_apps"] = False       # 1회성 -- 일시 장애의 재현
            raise RuntimeError("apps init failed")
        return "apps"

    fake = SimpleNamespace(
        config=SimpleNamespace(load_incluster_config=load_incluster_config),
        client=SimpleNamespace(CoreV1Api=lambda: "core",
                               CustomObjectsApi=lambda: "custom",
                               AppsV1Api=apps))
    monkeypatch.setitem(sys.modules, "kubernetes", fake)
    return state


def test_k8s_client_partial_init_failure_keeps_the_gate_closed(monkeypatch):
    # "_core 는 마지막에"(execution_volcano._ensure 주석)의 행동적 의미: 세 핸들
    # 중 하나라도 못 만들면 게이트(_core)가 닫힌 채 남아야 다음 호출이 재시도한다.
    # _core 를 먼저 대입하는 리팩터가 들어오면 게이트가 반쯤 초기화된 채 열려,
    # 이후 _apps 사용처(예: 롤아웃 observe)가 None 으로 터진다 -- 슬라이스 14 가
    # 이중검사를 넣은 바로 그 창의 순서 짝이다.
    from dms.execution_volcano import KubernetesClient
    state = _fake_kubernetes(monkeypatch, fail_apps_once=True)
    c = KubernetesClient("dms")
    with pytest.raises(RuntimeError):
        c._ensure()
    assert c._core is None                   # 게이트는 닫힌 채여야 한다
    c._ensure()                              # 일시 장애가 걷히면 재시도가 완주한다
    assert (c._core, c._custom, c._apps) == ("core", "custom", "apps")
    assert state["load_calls"] == 2          # 실패 1 + 성공 1 -- 재시도의 증거


def test_k8s_client_second_ensure_is_a_fast_path(monkeypatch):
    # 바깥 검사(락 없는 조기 반환): 초기화 후의 매 호출이 락을 잡으면 안 된다 --
    # 폴링 경로(틱마다 observe)가 전부 이 앞을 지난다. load_calls 만으로는 바깥
    # 검사 삭제를 못 잡는다(안쪽 검사가 재초기화를 막아 초록으로 남는다) -- 두 번째
    # 호출 전에 "잡히면 터지는" 락으로 갈아끼워 락 비접촉 자체를 단언한다.
    from dms.execution_volcano import KubernetesClient

    class _MustNotBeTaken:
        def __enter__(self):
            raise AssertionError("fast path 가 락을 잡았다 -- 바깥 검사가 사라졌다")

        def __exit__(self, *args):
            return False

    state = _fake_kubernetes(monkeypatch)
    c = KubernetesClient("dms")
    c._ensure()
    c._init_lock = _MustNotBeTaken()
    c._ensure()
    assert state["load_calls"] == 1


def test_k8s_client_recheck_after_lock_wait_skips_reinit(monkeypatch):
    # 이중검사의 **안쪽** 검사를 결정적으로 재현한다: "락 대기 중 다른 스레드가
    # 초기화를 끝낸" 상황을, __enter__ 에서 핸들을 채우는 가짜 락으로 흉내 낸다
    # (실 스레드 경주는 타이밍 비결정 -- flaky 를 만들지 않는다). 안쪽 검사가
    # 없으면 두 번째 진입자가 이미 쓰이고 있는 핸들 셋을 통째로 갈아치운다.
    from dms.execution_volcano import KubernetesClient
    state = _fake_kubernetes(monkeypatch)
    c = KubernetesClient("dms")

    class _LockThatLosesTheRace:
        def __enter__(self):
            c._core, c._custom, c._apps = "core", "custom", "apps"

        def __exit__(self, *args):
            return False

    c._init_lock = _LockThatLosesTheRace()
    c._ensure()
    assert state["load_calls"] == 0          # 재초기화 없음 -- 안쪽 검사가 이빨
    assert (c._core, c._custom, c._apps) == ("core", "custom", "apps")


@pytest.mark.parametrize("kind", ["Pod", "Job"])
def test_delete_gives_up_on_an_apiserver_that_does_not_answer(monkeypatch, kind):
    # 2026-12-25 검토에서 측정: 시한이 없으면 연결만 받고 답하지 않는 apiserver 에 45초가 지나도 돌아오지 않는다 -- 취소 라우트와
    # 컨트롤러의 단일 스레드가 거기 묶인다.
    import sys
    from types import SimpleNamespace
    from dms.execution_volcano import KubernetesClient
    monkeypatch.setitem(sys.modules, "kubernetes", SimpleNamespace(client=SimpleNamespace(ApiException=KeyError)))   # 시험 환경엔 없다
    seen = []
    c = KubernetesClient.__new__(KubernetesClient)
    c._ensure = lambda: None
    c._core = SimpleNamespace(delete_namespaced_pod=lambda *a, **kw: seen.append(kw))
    c._custom = SimpleNamespace(delete_namespaced_custom_object=lambda *a, **kw: seen.append(kw))
    c.delete(kind, "x", "dms")
    assert [kw.get("_request_timeout") for kw in seen] == [10]


def test_terminate_tries_every_pod_of_a_combined_ref():
    k8s, tried = _FakeK8s(), []

    def delete(kind, name, namespace):
        tried.append(name)
        if name == "src":
            raise RuntimeError("403")
    k8s.delete = delete
    with pytest.raises(ExecutionError, match="terminate_failed"):
        _adapter(k8s).terminate("pods/src,dst")
    assert tried == ["src", "dst"]
