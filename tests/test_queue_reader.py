"""큐 리더(슬라이스 17 설계 §2.1·§4)의 계약.

핵심은 세 상태의 비뭉개짐이다: 403(예외 전파)·404/CRD 부재(None)·빈 목록([])이
각각 다른 결과로 나와야 한다. 여기서 한 번 접히면 어떤 상위 계층도 되살릴 수 없다.
KubernetesClient 쪽은 test_k8s_read_pod_log.py 와 같은 인스턴스 페이크 주입으로
kwargs(_request_timeout)와 좌표를 못박는다 -- .venv 에 kubernetes 가 없어 실제
ApiException 타입은 만들 수 없고, 클라이언트가 보는 것도 status 속성뿐이다."""
import sys

import pytest

from dms.execution_volcano import (KubernetesClient, ROLLOUT_REQUEST_TIMEOUT_SECONDS, vcjob_brief)
from dms.queue_reader import (CONDITION_MESSAGE_MAX, DMS_QUEUE, StubQueueReader,
                              VolcanoQueueReader)


class _FakeK8s:
    """리더가 쓰는 두 메서드만 가진 페어(K8sClient 와 같은 구조적 타이핑 관례)."""
    def __init__(self, queue=None, podgroups=None):
        self.queue = queue
        self.podgroups = podgroups

    def get_queue(self, name):
        self.requested = name
        return self.queue

    def list_podgroups(self, namespace):
        self.listed = namespace
        return self.podgroups


def test_read_queue_extracts_only_name_and_state():
    # Queue 에서 읽는 것은 state 하나다(설계 §2.1) -- phase 카운터는 omitempty
    # (키 부재=0)인 데다 PodGroup 으로 유도되므로 여기서 읽지 않는다.
    k8s = _FakeK8s(queue={"metadata": {"name": "dms-data"},
                          "status": {"state": "Open", "running": 2},
                          "spec": {"weight": 1}})
    reader = VolcanoQueueReader(k8s, namespace="dms")
    assert reader.read_queue() == {"name": "dms-data", "state": "Open"}
    assert k8s.requested == DMS_QUEUE


def test_read_queue_unknown_stays_none():
    assert VolcanoQueueReader(_FakeK8s(queue=None),
                              namespace="dms").read_queue() is None


def test_read_queue_without_status_has_null_state():
    # 막 생성된 큐는 status 가 없을 수 있다 -- state 만 null 로 강등, 죽지 않는다
    k8s = _FakeK8s(queue={"metadata": {"name": "dms-data"}})
    assert VolcanoQueueReader(k8s, namespace="dms").read_queue() == {
        "name": "dms-data", "state": None}


def test_read_podgroups_filters_by_queue_and_normalizes():
    # PodGroup 에는 DMS 라벨이 없고 이름 접미(-<uid>)는 문서화된 계약이 아니다 --
    # 네임스페이스 list 후 spec.queue 필터가 유일하게 안전한 경로다(설계 §2.1).
    # 모양은 2026-10-16 에 의도적으로 넓혔다(큐 현황 상세화): 왜 기다리는지(가장 최근
    # condition 의 reason/message), priorityClassName, 소유 vcjob 이름 -- 없는 것은 None.
    k8s = _FakeK8s(podgroups={"items": [
        {"metadata": {"name": "job-a-uid1",
                      "creationTimestamp": "2026-08-10T00:00:00Z",
                      "ownerReferences": [{"apiVersion": "batch.volcano.sh/v1alpha1",
                                           "kind": "Job", "name": "job-a"}]},
         "spec": {"queue": "dms-data", "minMember": 3, "priorityClassName": "dms-mid"},
         "status": {"phase": "Pending", "conditions": [
             {"type": "Unschedulable", "reason": "NotEnoughResources",
              "message": "3/3 tasks in gang unschedulable",
              "lastTransitionTime": "2026-08-10T00:00:05Z"}]}},
        {"metadata": {"name": "other-uid2"},
         "spec": {"queue": "default", "minMember": 1},
         "status": {"phase": "Running"}},                # 다른 큐 -- 제외
        {"metadata": {"name": "job-c-uid3"},
         "spec": {"queue": "dms-data"}},                 # status/시각 없음 -- null 강등
    ]})
    reader = VolcanoQueueReader(k8s, namespace="dms")
    assert reader.read_podgroups() == [
        {"name": "job-a-uid1", "phase": "Pending", "min_member": 3,
         "created_at": "2026-08-10T00:00:00Z", "priority_class": "dms-mid",
         "reason": "NotEnoughResources", "message": "3/3 tasks in gang unschedulable",
         "vcjob": "job-a"},
        {"name": "job-c-uid3", "phase": None, "min_member": None,
         "created_at": None, "priority_class": None, "reason": None, "message": None,
         "vcjob": None},
    ]
    assert k8s.listed == "dms"


def _one_pg(**over):
    item = {"metadata": {"name": "pg-1"}, "spec": {"queue": "dms-data"}, "status": {}}
    for key, value in over.items():
        item[key] = {**item[key], **value}
    return VolcanoQueueReader(_FakeK8s(podgroups={"items": [item]}),
                              namespace="dms").read_podgroups()[0]


def test_read_podgroups_takes_newest_condition_not_list_order():
    # "왜 기다리나"는 가장 최근 condition 의 것이다 -- 목록 순서가 아니라 lastTransitionTime.
    # 시각이 같으면 뒤에 있는 것. 시각 없는 항목은 시각 있는 항목을 이기지 못한다.
    pg = _one_pg(status={"conditions": [
        {"reason": "new", "message": "m-new", "lastTransitionTime": "2026-08-10T00:00:09Z"},
        {"reason": "old", "message": "m-old", "lastTransitionTime": "2026-08-10T00:00:01Z"},
        {"reason": "no-ts", "message": "m-no-ts"},
    ]})
    assert (pg["reason"], pg["message"]) == ("new", "m-new")
    tie = _one_pg(status={"conditions": [
        {"reason": "first", "lastTransitionTime": "2026-08-10T00:00:01Z"},
        {"reason": "second", "lastTransitionTime": "2026-08-10T00:00:01Z"},
    ]})
    assert tie["reason"] == "second"


def test_read_podgroups_degrades_malformed_fields_per_item():
    # k8s 오브젝트는 신뢰 입력이 아니다 -- 모양이 깨진 필드는 그 필드만 None, 항목은 남는다(설계 §4).
    pg = _one_pg(metadata={"ownerReferences": "not-a-list"},
                 spec={"priorityClassName": 7},
                 status={"conditions": [None, "x", {"reason": "", "message": 3}]})
    assert (pg["vcjob"], pg["priority_class"], pg["reason"], pg["message"]) == (
        None, None, None, None)
    assert pg["name"] == "pg-1"


def test_read_podgroups_owner_must_be_volcano_job():
    # 같은 kind 이름(Job)이라도 batch/v1 소유자는 DMS vcjob 이 아니다 -- 대조 열쇠로 쓰지 않는다.
    pg = _one_pg(metadata={"ownerReferences": [
        {"apiVersion": "batch/v1", "kind": "Job", "name": "k8s-job"},
        {"apiVersion": "batch.volcano.sh/v1alpha1", "kind": "Job", "name": "dms-sync-preview-abc"}]})
    assert pg["vcjob"] == "dms-sync-preview-abc"
    assert _one_pg(metadata={"ownerReferences": [
        {"apiVersion": "batch/v1", "kind": "Job", "name": "k8s-job"}]})["vcjob"] is None


def test_read_podgroups_clips_long_condition_message():
    # Unschedulable message 는 노드마다 사유를 나열해 클러스터 크기만큼 길어진다 -- 5초 폴링
    # 응답이 PodGroup 수 x 노드 수로 부풀지 않게 상한에서 자른다(말줄임표로 잘림 표시).
    pg = _one_pg(status={"conditions": [{"message": "x" * (CONDITION_MESSAGE_MAX + 50)}]})
    assert len(pg["message"]) == CONDITION_MESSAGE_MAX
    assert pg["message"].endswith("…")


def test_read_podgroups_distinguishes_absent_from_empty():
    # None(CRD 부재)과 [](빈 큐)는 다른 결과여야 한다(설계 §4).
    assert VolcanoQueueReader(_FakeK8s(podgroups=None),
                              namespace="dms").read_podgroups() is None
    assert VolcanoQueueReader(_FakeK8s(podgroups={"items": []}),
                              namespace="dms").read_podgroups() == []


def test_stub_pair_is_deterministic_without_cluster():
    # 기본 백엔드가 stub 이다(config.py) -- 이 페어가 없으면 모든 로컬·CI 에서
    # /api/admin/metrics/queue 가 500 이다(설계 §2.5).
    stub = StubQueueReader()
    assert stub.read_queue() == {"name": DMS_QUEUE, "state": "Open"}
    assert stub.read_podgroups() == []


# ---- KubernetesClient.get_queue / list_podgroups ----

class _FakeCustom:
    """호출마다 **어느 메서드가 불렸는지**를 op 태그로 함께 기록한다
    (test_rollout_runner 의 _FakeApps 가 Deployment/DaemonSet 라우팅 실수를 잡으려
    쓰는 것과 같은 패턴). 태그 없이 위치 인자만 모으면 두 호출의 모양이
    (group, version, ?, ?) 로 우연히 같아서 구분이 사라진다 -- 실제로 get_queue 를
    list_namespaced_custom_object 로 바꿔치기해도 전 테스트가 초록이었다.
    queues 는 cluster-scoped GET, podgroups 는 namespaced LIST 로 스코프 자체가
    다르므로, 뒤바뀌면 런타임에 엉뚱한 엔드포인트를 때린다."""

    def __init__(self, *, fail_status=None, result=None):
        self.calls = []
        self._fail = fail_status
        self._result = result

    def _maybe_fail(self):
        if self._fail is not None:
            exc = RuntimeError("api error")
            exc.status = self._fail   # ApiException 덕타이핑(get_workload:380 관례)
            raise exc

    def get_cluster_custom_object(self, group, version, plural, name, **kw):
        self.calls.append(("get_cluster", group, version, plural, name, kw))
        self._maybe_fail()
        return self._result

    def list_namespaced_custom_object(self, group, version, namespace, plural, **kw):
        self.calls.append(("list_namespaced", group, version, namespace, plural, kw))
        self._maybe_fail()
        return self._result


def _k8s(custom):
    c = KubernetesClient("dms")
    c._custom = custom
    c._ensure = lambda: None          # in-cluster config 로드를 건너뛴다
    return c


def test_get_queue_passes_request_timeout_and_coordinates():
    custom = _FakeCustom(result={"status": {"state": "Open"}})
    assert _k8s(custom).get_queue("dms-data") == {"status": {"state": "Open"}}
    op, group, version, plural, name, kw = custom.calls[0]
    # op 까지 단언한다: queues 는 cluster-scoped 라 반드시 GET 이어야 하고,
    # resourceNames 기반 RBAC 는 list 에 적용되지 않는다. 위치 인자만 보면
    # list_namespaced_custom_object 로 바꿔도 모양이 같아 통과해 버린다.
    assert (op, group, version, plural, name) == (
        "get_cluster", "scheduling.volcano.sh", "v1beta1", "queues", "dms-data")
    # urllib3 기본은 무제한 -- 이 kwarg 가 빠지면 apiserver 멈춤이 5초 폴링의
    # 스레드풀을 고갈시킨다(설계 §1-8). _preload_content 를 못박은
    # test_k8s_read_pod_log 와 같은 방식으로 kwarg 자체를 고정한다.
    assert kw.get("_request_timeout") == ROLLOUT_REQUEST_TIMEOUT_SECONDS


def test_list_podgroups_passes_request_timeout_and_coordinates():
    custom = _FakeCustom(result={"items": []})
    assert _k8s(custom).list_podgroups("dms") == {"items": []}
    op, group, version, namespace, plural, kw = custom.calls[0]
    # 반대 방향도 같이 못박는다: podgroups 는 namespaced 라 cluster-scoped GET 으로
    # 부르면 런타임에 존재하지 않는 엔드포인트를 때린다.
    assert (op, group, version, namespace, plural) == (
        "list_namespaced", "scheduling.volcano.sh", "v1beta1", "dms", "podgroups")
    assert kw.get("_request_timeout") == ROLLOUT_REQUEST_TIMEOUT_SECONDS


def test_404_folds_to_none_but_403_raises():
    # 404 = CRD/오브젝트 부재 -> None(화면 "알 수 없음"). 403 은 올려서 라우트가
    # 로그와 함께 그 축만 강등한다 -- 어느 쪽도 빈 결과로 접히면 안 된다(설계 §4).
    assert _k8s(_FakeCustom(fail_status=404)).get_queue("dms-data") is None
    assert _k8s(_FakeCustom(fail_status=404)).list_podgroups("dms") is None
    with pytest.raises(RuntimeError):
        _k8s(_FakeCustom(fail_status=403)).get_queue("dms-data")
    with pytest.raises(RuntimeError):
        _k8s(_FakeCustom(fail_status=403)).list_podgroups("dms")


class _VcjobK8s:
    def __init__(self, items):
        self.items, self.gets, self.selectors = items, [], []

    def _found(self, want):
        if isinstance(self.items, Exception):
            raise self.items
        return [i for i in self.items if want(i)]

    def get(self, kind, name, namespace):
        self.gets.append((kind, name, namespace))
        return next(iter(self._found(lambda i: i["metadata"]["name"] == name)), None)

    def list_vcjob_briefs(self, namespace, selector):
        self.selectors.append((namespace, selector))
        return [vcjob_brief(i) for i in self._found(lambda i: "(" not in selector or i["metadata"]["labels"]["dms.io/job-id"] in selector)]


def _vc(job_id, phase=None, **meta):
    return {"metadata": {"name": f"dms-sync-execution-{job_id}", "labels": {"dms.io/job-id": job_id},
                         "creationTimestamp": "2026-12-25T00:00:00Z", **meta},
            **({"status": {"state": {"phase": phase}}} if phase else {})}


def _names(*job_ids):
    return {j: f"dms-sync-execution-{j}" for j in job_ids}


def test_read_unpicked_returns_only_work_without_a_status():
    items = [_vc("a1"), _vc("a2", "Pending"), _vc("a3", "Completed"), _vc("a4", deletionTimestamp="2026-12-25T00:00:01Z"),
             _vc("a6", labels={"dms.io/job-id": "other"})]
    k8s = _VcjobK8s(items)
    asked = _names("a4", "a3", "a2", "a1", "a5", "a6", "x,y in (z)")           # a5 = 이미 없다, a6 = 이름만 같은 남의 것
    want = [{"vcjob": "dms-sync-execution-a1", "job_id": "a1", "created_at": "2026-12-25T00:00:00Z"}]
    assert VolcanoQueueReader(k8s, namespace="dms").read_unpicked(asked) == want
    # 몇 개면 이름으로 읽는다 -- 라벨 목록은 하루치 끝난 vcjob 을 apiserver 가 전부 훑게 한다(5초 폴링). 라벨 값이 될 수 없는 id 는 묻지 않는다.
    assert k8s.selectors == [] and {n for _, n, _ in k8s.gets} == {f"dms-sync-execution-a{i}" for i in range(1, 7)}
    many = {**asked, **_names(*(f"n{i}" for i in range(20)))}
    assert VolcanoQueueReader(k8s, namespace="dms").read_unpicked(many) == want
    assert len(k8s.selectors) == 1 and "x,y" not in k8s.selectors[0][1]


@pytest.mark.parametrize("count, lists", [(0, []), (10, []), (11, [11]), (250, [100, 100, 50]), (301, [1])])
def test_read_unpicked_finds_everything_whatever_the_count(count, lists):
    ids = [f"j{i:04d}" for i in range(count)]
    k8s = _VcjobK8s([_vc(i) for i in ids])
    assert len(VolcanoQueueReader(k8s, namespace="dms").read_unpicked(_names(*ids))) == count
    assert [sel.count(",") + 1 for _, sel in k8s.selectors] == lists             # 301 = 라벨이 있는 것 전부를 한 번에


def test_read_unpicked_raises_when_the_lookup_fails():
    for count in (1, 20):
        with pytest.raises(RuntimeError):                  # 모름은 [] 가 아니다 -- 라우트가 null 로 낸다
            VolcanoQueueReader(_VcjobK8s(RuntimeError("403")), namespace="dms").read_unpicked(_names(*(f"a{i}" for i in range(count))))
    assert StubQueueReader().read_unpicked(_names("a1")) == []


@pytest.mark.parametrize("kind, method", [("Job", "get_namespaced_custom_object"), ("Pod", "read_namespaced_pod_status")])
def test_reading_one_object_has_a_deadline(monkeypatch, kind, method):
    # 답하지 않는 apiserver 에 stepper(단일 스레드)와 5초 폴링 라우트가 끝없이 매달리지 않게.
    seen = {}

    class _Api:
        def __getattr__(self, name):
            def call(*args, **kw):
                seen[name] = kw
                return type("O", (), {"to_dict": lambda self: {}})()
            return call
    k8s = _k8s(_Api())
    k8s._core = k8s._custom
    monkeypatch.setitem(sys.modules, "kubernetes", type(sys)("kubernetes"))
    k8s.get(kind, "x", "dms")
    assert seen[method]["_request_timeout"] == ROLLOUT_REQUEST_TIMEOUT_SECONDS
