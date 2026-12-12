"""롤아웃의 k8s I/O. 기존 K8sClient(create/get/delete/read_pod_log)를 확장하지
않는다 -- 네 개의 기존 테스트 페어가 그 계약을 구조적으로 구현하고 있고, 그중
apps/v1 동사가 필요한 것은 하나도 없다(설계 §4). 좁은 Protocol을 여기 따로 두고,
같은 구체 클래스 KubernetesClient가 구조적 타이핑으로 둘 다 만족한다 --
BuildRunner가 러너 수준에서 분리하되 클라이언트는 공유한 것과 같은 방식이다."""
import logging
from typing import Protocol

from .execution import ExecutionError

logger = logging.getLogger(__name__)


class WorkloadClient(Protocol):
    def patch_workload(self, kind: str, name: str, namespace: str,
                       body: dict) -> None: ...
    def get_workload(self, kind: str, name: str, namespace: str) -> "dict | None":
        """정규화된 상태 dict(rollout_status.normalize_*) 또는 404면 None."""
        ...


def image_patch_body(container: str, image: str,
                     init_container: "str | None" = None,
                     annotations: "dict | None" = None) -> dict:
    # strategic merge patch: containers는 name을 patchMergeKey로 병합된다.
    # JSON merge patch는 배열 전체를 교체해 env/volumeMounts를 날린다(설계 §4).
    pod_spec: dict = {"containers": [{"name": container, "image": image}]}
    if init_container:
        # api/controller의 migrate initContainer도 같은 새 이미지로 함께 올린다 --
        # 본 컨테이너만 패치하면 새 파드가 구 이미지로 migrate한 뒤 신 앱을 구식
        # 스키마 위에 띄운다(슬라이스 16 설계 §2.2).
        #
        # 이 절은 initContainer가 **실제로 있는** 워크로드에만 붙여야 한다. patchMergeKey
        # 병합은 이름이 없으면 조용히 새 항목을 추가하므로, dms-agent처럼 migrate
        # initContainer가 없는 워크로드에 넣으면 병합이 아니라 없던 컨테이너를 만들어
        # 파드 기동을 통째로 망가뜨린다. 그래서 COMPONENTS[...]["init_container"]가
        # 있을 때만(=키가 있는 컴포넌트만) 붙인다.
        pod_spec["initContainers"] = [{"name": init_container, "image": image}]
    template: dict = {"spec": pod_spec}
    if annotations:
        # 파드 템플릿 어노테이션(같은 태그 재배포, 2026-12-12)은 이미지와 **한 patch** 로 보낸다 -- 둘로 나누면 롤아웃이 두
        # 번 일어나고, 그 사이에 죽으면 반만 적용된 채 남는다. 지도(map)라 다른 키는 병합에서 그대로 남는다.
        template["metadata"] = {"annotations": dict(annotations)}
    return {"spec": {"template": template}}


class RolloutRunner:
    def __init__(self, k8s, *, namespace):
        self._k8s = k8s
        self._ns = namespace

    def patch_image(self, *, kind, name, container, image,
                    init_container=None, annotations=None) -> None:
        try:
            self._k8s.patch_workload(
                kind, name, self._ns,
                image_patch_body(container, image, init_container, annotations))
        except Exception as exc:
            raise ExecutionError("patch_failed", str(exc)[:200]) from exc

    def observe(self, *, kind, name):
        try:
            return self._k8s.get_workload(kind, name, self._ns)
        except Exception as exc:
            raise ExecutionError("observe_failed", str(exc)[:200]) from exc

    def pod_briefs(self, *, selector) -> list[dict]:
        # best-effort 진단 채널(DaemonSet 타임아웃의 멈춘 노드 사유, 설계 §3) --
        # 이것이 실패해도 롤아웃 판정을 막으면 안 된다. 소비자가 RolloutWatcher
        # 하나뿐이라 Protocol로 선언하지 않는다(WorkloadClient는 두 메서드 유지).
        try:
            return self._k8s.list_pod_briefs(self._ns, selector)
        except Exception as exc:
            logger.warning("pod briefs failed selector=%s: %s", selector, exc)
            return []

    def try_pod_briefs(self, *, selector) -> "list[dict] | None":
        """pod_briefs 와 같되 실패를 None(모름)으로 구분한다(2026-11-23) -- API 시작 게이트가 「형제 파드 없음」과 「k8s 를
        못 봄」을 갈라야 한다(못 보면 DB 의 api_base_checks 로 대신 판정한다). pod_briefs 의 [] 접기는 RolloutWatcher 계약
        그대로 둔다."""
        try:
            return self._k8s.list_pod_briefs(self._ns, selector)
        except Exception as exc:
            logger.warning("pod briefs failed selector=%s: %s", selector, exc)
            return None


class StubRolloutRunner:
    """클러스터가 없을 때(execution_backend != "volcano") 쓰는 결정적 페어.
    patch를 기록하고, observe는 패치된 이미지로 즉시 수렴한 정규화 dict를 준다."""
    def __init__(self):
        self.patched = []        # (kind, name, container, image)
        self._images = {}        # (kind, name) -> {container: image}
        self._annotations = {}   # (kind, name) -> 파드 템플릿 어노테이션(실물처럼 병합해 쌓인다)

    def patch_image(self, *, kind, name, container, image,
                    init_container=None, annotations=None) -> None:
        # init_container는 받되 _images에 넣지 않는다 -- 실 observe(rollout_status의
        # _images)도 spec.template.spec.containers만 읽어 initContainer 이미지를
        # 보고하지 않는다. 여기 넣으면 페어가 실물보다 더 많은 것을 아는 셈이 된다.
        self.patched.append((kind, name, container, image))
        self._images.setdefault((kind, name), {})[container] = image
        # 어노테이션은 observe 로 돌려줘야 한다 -- 잊으면 재배포 행이 매 틱 다시 patch 되다 rollout_timeout 으로 끝난다.
        self._annotations.setdefault((kind, name), {}).update(annotations or {})

    def observe(self, *, kind, name):
        images = self._images.get((kind, name))
        if images is None:
            return None
        annotations = dict(self._annotations.get((kind, name), {}))
        # security_contexts 는 빈 사전 -- 스텁은 securityContext 를 모른다(정규화 키 집합만 맞추고, 드리프트 배지는
        # 컨테이너 항목이 없으니 None(모름)이다 -- 클러스터 없는 경로에 거짓 배지가 뜨지 않게).
        if kind == "DaemonSet":
            return {"kind": "DaemonSet", "generation": 1, "observed_generation": 1,
                    "desired_number_scheduled": 1, "updated_number_scheduled": 1,
                    "number_ready": 1, "number_unavailable": 0,
                    "number_misscheduled": 0, "images": dict(images),
                    "security_contexts": {}, "template_annotations": annotations}
        return {"kind": "Deployment", "generation": 1, "observed_generation": 1,
                "replicas": 1, "status_replicas": 1, "updated_replicas": 1,
                "ready_replicas": 1, "conditions": [], "images": dict(images),
                "security_contexts": {}, "template_annotations": annotations}

    def pod_briefs(self, *, selector) -> list[dict]:
        return []

    def try_pod_briefs(self, *, selector) -> "list[dict] | None":
        return None        # 클러스터가 없다 -- 형제 파드를 모른다(게이트는 DB 기록으로만 판정)
