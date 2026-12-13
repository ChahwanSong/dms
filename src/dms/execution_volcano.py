"""Volcano/k8s 실행 어댑터. k8s 접근은 주입된 K8sClient 뒤, 아티팩트 읽기는 read_text 뒤."""
import hashlib
import json
import logging
import re
import threading
from typing import Protocol

from .artifact_base import ARTIFACT_MOUNT, strip_scheme
from .execution import ExecStatus, ExecutionError
from .execution_manifests import build_preflight_pod, build_volcano_job

logger = logging.getLogger(__name__)

_POD_PHASE = {"Pending": ExecStatus.PENDING, "Running": ExecStatus.RUNNING,
              "Succeeded": ExecStatus.SUCCEEDED, "Failed": ExecStatus.FAILED,
              "Unknown": ExecStatus.FAILED}
_VCJOB_PHASE = {"Pending": ExecStatus.PENDING, "Running": ExecStatus.RUNNING,
                "Inqueue": ExecStatus.PENDING,
                "Completed": ExecStatus.SUCCEEDED, "Completing": ExecStatus.RUNNING,
                "Failed": ExecStatus.FAILED, "Aborted": ExecStatus.FAILED,
                "Aborting": ExecStatus.RUNNING, "Terminating": ExecStatus.RUNNING,
                "Restarting": ExecStatus.RUNNING}
_KIND = {"pod": "Pod", "vcjob": "Job"}

# k8s 볼륨 이름 = RFC 1123 label(소문자·숫자·'-', 63자 이하, 양끝 영숫자). 2026-09-15
# 프로덕션 사고: 이름을 mount_path 에서 슬래시만 '-' 로 바꿔 만들어 /mgmt_storage 가
# "mgmt_storage"(밑줄) 로 남았고 apiserver 가 422(spec.volumes[0].name Invalid value)로
# 거부 -> 모든 잡이 preflight submit_failed. 테스트베드(/cephfs)에선 드러나지 않았다.
_VOLUME_NAME_MAX = 63
_VOLUME_NAME_RE = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?$")


def volume_name(mount_path: str) -> str:
    """mount_path -> 결정적·RFC 1123 준수 볼륨 이름. 허용 밖 문자 연속은 '-' 하나로
    접고(밑줄·대문자·점·비ASCII 전부), 경로 sha256 앞 8자를 **항상** 덧붙인다 --
    슬러그만 쓰면 /data_1 과 /data-1 이 같은 이름으로 충돌해 한 파드 안에서 apiserver
    가 중복 이름을 거부한다. 길이 상한은 슬러그 쪽을 잘라 지킨다. 이름은 스펙 내부
    (volumes ↔ volumeMounts 짝) 에서만 쓰여 바깥 계약이 없다."""
    slug = re.sub(r"[^a-z0-9]+", "-", mount_path.lower()).strip("-")
    digest = hashlib.sha256(mount_path.encode()).hexdigest()[:8]
    slug = slug[:_VOLUME_NAME_MAX - len(digest) - 1].rstrip("-") or "root"
    name = f"{slug}-{digest}"
    assert _VOLUME_NAME_RE.fullmatch(name) and len(name) <= _VOLUME_NAME_MAX, name
    return name

# 롤아웃 apiserver 호출의 요청 상한(초). urllib3 기본값은 무제한이라 apiserver 가 멈추면
# 틱이 영원히 블록된다 -- 이 저장소의 리스는 갱신되지 않으므로(controller.run_all_once 가
# 틱마다 새로 획득한다) 리스 max(interval*3, 30)=30초가 만료되고 다른 파드가 같은 루프에
# 진입한다. 롤아웃은 자기 자신을 재시작하는 경로라 여기서 막히는 것이 특히 나쁘다.
# 한 틱의 최악은 apiserver 호출 2회다 -- observe 뒤 spec 이미지가 목표와 달라
# 재패치하는 크래시 복구 경로(rollout_watcher.run_once)가 그것이다. observe 와
# pod_briefs 가 함께 나가는 경로는 없다: 회수(_reclaim, pod_briefs 를 부르는 유일한
# 자리)는 observe 앞에서 판정하고 즉시 반환한다. 10초면 최악 20초 < 30초.
# 설정 키로 빼지 않는다: 운영자가 튜닝할 값이 아니라 리스 TTL 과 맞물린 내부 불변식이고,
# 노출하면 리스보다 큰 값이 설정돼 이 가드가 그대로 무력화될 수 있다.
ROLLOUT_REQUEST_TIMEOUT_SECONDS = 10


def _deadline_exceeded(obj) -> bool:
    """Pod가 activeDeadlineSeconds로 죽었는지. kubelet은 status.phase=Failed 와 함께
    status.reason=DeadlineExceeded를 쓴다. 확실하지 않으면 False —
    오분류(멀쩡한 실패를 TimedOut으로)보다 보수적 유지가 낫다."""
    status = obj.get("status") or {}
    if status.get("reason") == "DeadlineExceeded":
        return True
    for cond in (status.get("conditions") or []):
        if cond.get("reason") == "DeadlineExceeded":
            return True
    return False


def _vcjob_deadline_exceeded(obj) -> bool:
    """Volcano Job이 deadline으로 죽었는지. 파드와 필드 위치가 다르다: v1.15.0 CRD의
    Job.status.conditions[] 항목은 {lastTransitionTime, status}만 갖고 reason/message는
    status.state에만 있다 — status.reason이나 conditions[].reason을 보면 영원히 못 잡는다.
    파드와 마찬가지로 불확실하면 False(FAILED 유지).

    DMS 매니페스트의 시한 초과는 대개 이 신호를 남기지 **않는다**(dms-k8s 2026-11-04 라이브 기능 점검 PO-04 실측, ssc 이식
    2026-12-09): 시한은 task 파드에 걸리고 정책 PodFailed→AbortJob 이 vcjob 을 {phase: Aborted}(reason·message 없음)로
    끝낸다 -- 그래서 poll 은 이것이 False 인 끝난 vcjob 의 task 파드를 따로 본다(VolcanoExecutionAdapter.
    _task_pod_deadline_exceeded). 이 함수는 state 에 사유를 싣는 판·경로를 위해 남는다."""
    state = (obj.get("status") or {}).get("state") or {}
    if state.get("reason") == "DeadlineExceeded":
        return True
    return "DeadlineExceeded" in (state.get("message") or "")


# 끝난(실패한) vcjob phase -- 시한 초과를 task 파드에서 확인하는 상태(VolcanoExecutionAdapter._task_pod_deadline_exceeded).
# Terminated 는 TerminateJob 정책이 내는데 DMS 매니페스트엔 그 정책이 없다(_VCJOB_PHASE 밖 -- 종전 FAILED 그대로).
_VCJOB_ENDED_PHASES = ("Failed", "Aborted")

# vcjob 이름을 라벨 셀렉터 값으로 넣기 전 형식 검사(k8s 라벨 값 문법). 이름은 phase ref -- DB(phase_refs)에서 읽은 값이라
# 변조될 수 있고(DB 가 신뢰 경계), 쉼표·연산자가 섞이면 셀렉터가 넓어져 남의 파드로 판정한다. 시한 판정
# (VolcanoExecutionAdapter._task_pod_deadline_exceeded)만 쓴다.
_LABEL_VALUE_RE = re.compile(r"[A-Za-z0-9]([-A-Za-z0-9_.]{0,61}[A-Za-z0-9])?")


class K8sClient(Protocol):
    def create(self, manifest: dict) -> None: ...
    def get(self, kind: str, name: str, namespace: str) -> "dict | None": ...
    def delete(self, kind: str, name: str, namespace: str) -> None:
        """대상이 이미 없으면 조용히 무시(404 삼킴) — 멱등 종료 계약."""
        ...
    def read_pod_log(self, name: str, namespace: str) -> str: ...
    # 슬라이스 25: vcjob 파드는 이름을 모르므로 라벨로 찾는다. 구현은 이미 있었지만
    # Protocol 에 없어 계약 문서가 실제 의존을 숨기고 있었다(설계 §1-4). 각 항목의
    # "deleting"(2026-10-08) = deletionTimestamp 있음(Terminating) -- 요청 삭제 정리
    # (purge_runner)가 「아직 남은 객체」에 Terminating 도 세려고 쓴다. "reason"(2026-12-09) = 파드
    # status.reason(없으면 None) -- 끝난 vcjob 의 시한 초과 판정(VolcanoExecutionAdapter.
    # _task_pod_deadline_exceeded)이 kubelet 의 DeadlineExceeded 를 본다.
    def list_pod_briefs(self, namespace: str, label_selector: str, field_selector: "str | None" = None) -> list: ...
    # 요청 삭제 정리(2026-10-08, purge_runner.sweep): 라벨로 vcjob 을 찾는다 --
    # [{"name", "deleting", "uid"}]. phase_refs 에 없는 vcjob(제출 직후 크래시)도 회수해야 한다.
    # uid 는 launcher 파드의 ownerReference 와 대조해 「이 잡의 vcjob 의 launcher」를 전체
    # job_id 로 확인하는 데 쓴다(이름은 job_id[:12] 만 담는다 -- 2026-10-09 검증 지적).
    def list_vcjob_briefs(self, namespace: str, label_selector: str) -> list: ...


# vcjob 의 끝난 상태(status.state.phase) -- 파드를 더 만들지 않는다. 그 밖(Pending·Running·Restarting·모름)은 살아 있는 것이다.
_VCJOB_FINISHED = ("Completed", "Failed", "Terminated", "Aborted")

_POD_UNFINISHED = "status.phase!=Succeeded,status.phase!=Failed"
# vcjob 목록의 쪽 크기 -- 끝난 vcjob 은 TTL(기본 24시간) 동안 남고 하나가 ~10KB 다. 한 번에 받으면 1만 5천 개에서 호출 하나가 파드 상한(1Gi)에 닿는다.
_VCJOB_PAGE = 500

_CONTROL_PLANE_LABELS = ("node-role.kubernetes.io/control-plane",
                         "node-role.kubernetes.io/master")


def _pod_ready(pod) -> bool:
    """V1Pod 의 status.conditions 에 Ready == "True" 가 있는가. 조건 목록이 없거나 모양이 다르면 False."""
    for cond in (getattr(pod.status, "conditions", None) or []):
        if getattr(cond, "type", None) == "Ready":
            return getattr(cond, "status", None) == "True"
    return False


def node_addresses_from(node_list: dict) -> list:
    """V1NodeList.to_dict() -> [{"name", "ip", "control_plane"}]. 순수 함수(테스트용).
    InternalIP 가 없는 노드는 ip=None 으로 남긴다(모름 ≠ 없음 -- 지어내지 않는다)."""
    out = []
    for item in (node_list or {}).get("items") or []:
        meta = item.get("metadata") or {}
        labels = meta.get("labels") or {}
        ip = None
        for addr in ((item.get("status") or {}).get("addresses") or []):
            if addr.get("type") == "InternalIP" and addr.get("address"):
                ip = addr["address"]
                break
        out.append({"name": meta.get("name"), "ip": ip,
                    "control_plane": any(k in labels for k in _CONTROL_PLANE_LABELS)})
    return out


class VolcanoExecutionAdapter:
    def __init__(self, k8s, *, job_image, namespace, storages_lookup, read_text,
                 artifact_base):
        self._k8s = k8s
        # job_image 도 artifact_base 와 같은 계약(슬라이스 35): str(고정값) 또는
        # 0-인자 callable(호출 시점 해석). 생성자 캡처를 피해야 포탈 릴리스의
        # job-image 오버라이드가 재시작 없이 다음 잡부터 반영된다.
        self._job_image_fn = (job_image if callable(job_image)
                              else (lambda: job_image))
        self._namespace = namespace
        self._storages = storages_lookup
        self._read_text = read_text
        # summary 경로 fallback 재구성용. str(고정값) 또는 0-인자 callable(호출
        # 시점 해석) 둘 다 받는다: 설계 §2.1 이 생성자 캡처를 금지하는 이유는
        # §1-7 -- base 변경 후 컨트롤러가 재시작하면 in-flight 잡의 summary 를 옛
        # 경로에서 찾게 된다. wiring 은 resolve 클로저를 넘기고, 고정 문자열을
        # 넘기는 기존 테스트·스텁 조립은 람다로 감싸 그대로 산다.
        self._artifact_base_fn = (artifact_base if callable(artifact_base)
                                  else (lambda: artifact_base))
        self._summary_paths = {}   # ref -> artifact summary.json path (in-memory 빠른 경로)

    def _volumes(self, spec, *, role=None):
        # 데이터 스토리지 mount_path + 아티팩트 base 를 수집해 hostPath 볼륨으로.
        # role: nsync(preflight·미리보기·실행 전부)는 소스/목적지가 disjoint 노드라 각 role
        # 파드에는 해당 스토리지만 마운트해야 한다 — 반대편 스토리지는 그 노드에 없어
        # type:Directory hostPath 가 FailedMount 로 gang 을 못 세운다(2026-10-22 dmsk8s 실증:
        # 실행 vcjob 이 양쪽을 붙여 ContainerCreating 에 묶였다 -- 옛 테스트베드는 반대편
        # 마운트 루트가 빈 디렉터리로 남아 있어 가려졌다). role="launcher" 는 데이터 스토리지
        # 없이 아티팩트 base 만(nsync 런처는 데이터 경로를 만지지 않는다 -- 런처의 데이터
        # 접근은 drm 봉쇄 재확인뿐이고 그건 primary 런처다). role=None 은 양쪽(코로케이션
        # dsync, scan·rm 의 primary)을 마운트.
        if role == "launcher":
            snames = []
        elif spec.operation == "sync":
            if role == "source":
                snames = [spec.paths.get("source_storage")]
            elif role == "destination":
                snames = [spec.paths.get("destination_storage")]
            else:
                snames = [spec.paths.get("source_storage"),
                          spec.paths.get("destination_storage")]
        else:
            snames = [spec.paths.get("storage")]
        mount_paths = []
        for sname in snames:
            if sname:
                mount_paths.append(self._storages(sname)["mount_path"])
        # 다른 경로가 상위(ancestor)면 하위 경로는 커버되므로 생략 — 중첩 마운트 방지.
        # 후행 슬래시로 "/cephfs" 가 "/cephfs-third" 를 잘못 삼키지 않게 함.
        minimal = []
        for p in mount_paths:
            covered = any(p != q and p.startswith(q.rstrip("/") + "/")
                          for q in mount_paths)
            if covered or p in minimal:
                continue
            minimal.append(p)
        volumes = [{"name": volume_name(mp),
                    "hostPath": {"path": mp}, "mountPath": mp} for mp in minimal]
        # 아티팩트 base 는 **항상 전용 볼륨**으로 ARTIFACT_MOUNT 에(2026-09-09,
        # artifact_base.ARTIFACT_MOUNT 주석). 예전엔 스토리지 마운트가 base 의 상위면
        # 생략했는데(중첩 방지), 그러면 파드 안 경로가 <storage>/.../artifacts 라
        # 요청자 uid 도구가 공용 디렉터리(base 의 부모)를 통과해야 했다 -- 그 부모를
        # root:root 770 으로 잠그면 rank.sh 실행·리포트 쓰기가 EACCES 로 죽는다.
        # 전용 마운트는 마운트 루트가 base 자체라 부모 권한을 보지 않는다. hostPath 는
        # 접두사만 벗긴 base(설계 §2.2: 전체 치환은 경로 중간 file:// 까지 지운다).
        volumes.append({"name": "dms-artifact-base",
                        "hostPath": {"path": strip_scheme(spec.artifact_base)},
                        "mountPath": ARTIFACT_MOUNT})
        return volumes

    # phases that run as a single preflight Pod (not a Volcano Job): the initial
    # preflight AND the post-confirm re-validation. Both must route to
    # build_preflight_pod, else the re-check would be built as a Volcano Job with
    # an "exec_preflight" phase in its name (underscore -> invalid -> 422).
    _PREFLIGHT_PHASES = ("preflight", "exec_preflight")

    def _preflight_pod(self, spec, node, role):
        return build_preflight_pod(
            spec, job_image=self._job_image_fn(), namespace=self._namespace,
            volumes=self._volumes(spec, role=role), node=node, role=role)

    def unrecorded_refs(self, job_id, recorded) -> list:
        """이 잡(라벨 dms.io/job-id = **전체** id)의 살아 있는 객체 중 recorded(phase_refs 값들)에 없는 것의 ref(dms-k8s 이식 --
        일시중단이 끈 잡을 다시 지울 때만 쓴다, batch_cancel.reterminate_jobs).

        create 뒤 ref 기록이 끊긴 객체(중단과 겹친 제출)는 phase_refs 에 없어 terminate 로 닿지 않는데 jobs_still_in_cluster 는
        「남았다」고 세므로, 이것이 없으면 배치가 그 작업이 스스로 끝날 때까지 Pausing 에 머문다. vcjob 은 라벨로, 파드는 preflight
        파드만(라벨 dms.io/phase 가 있는 것 -- vcjob 의 launcher·worker 는 phase 라벨이 없고 vcjob 을 지우면 함께 간다). 삭제 중인
        것은 뺀다. dms-k8s 의 제출 채택(B3 _create_or_adopt)·stepper 회수는 ssc 에 없다.
        job_id 가 라벨 값 문법이 아니면 아무것도 고르지 않는다(DB 신뢰 경계 -- 셀렉터가 넓어지지 않게)."""
        if not isinstance(job_id, str) or not _LABEL_VALUE_RE.fullmatch(job_id):
            return []
        pods, vcjobs = set(), set()
        for ref in recorded or ():
            prefix, _, rest = str(ref or "").partition("/")
            if prefix in ("pod", "pods"):
                pods.update(rest.split(","))
            elif prefix == "vcjob":
                vcjobs.add(rest)
        sel = f"dms.io/job-id={job_id}"
        out = []
        for v in self._k8s.list_vcjob_briefs(self._namespace, sel):
            n = v.get("name")
            if isinstance(n, str) and n and n not in vcjobs and v.get("deleting") is not True:
                out.append(f"vcjob/{n}")
        for p in self._k8s.list_pod_briefs(self._namespace, f"{sel},dms.io/phase"):
            n = p.get("name")
            if isinstance(n, str) and n and n not in pods and p.get("deleting") is not True:
                out.append(f"pod/{n}")
        return out

    def jobs_still_in_cluster(self, job_ids) -> "set[str]":
        """이 잡들 가운데 클러스터에서 **아직 돌고 있거나 앞으로 돌 수 있는** 것(2026-12-12 배치 일시중단 -- batch_cancel.finish_pause).
        - 끝나지 않은 파드. 삭제 중(Terminating)도 남은 것이다: 종료 유예 동안 도구는 목적지에 계속 쓸 수 있다. 끝난 파드(Succeeded·Failed)는
          세지 않는다 -- 앞 단계의 preflight 파드는 pod-gc 까지 남는다.
        - 지워지지 않았고 끝나지도 않은 vcjob: 큐에서 기다리면 파드가 아직 없다 -- 파드만 보면 삭제가 실패한 vcjob 이 「없음」으로 보이고
          나중에 떠서 돈다.
        조회는 배치 크기와 무관하게 세 번이다: Volcano 의 task 파드(라벨 volcano.sh/job-name), preflight 파드(라벨 dms.io/phase), vcjob.
        worker·preflight·vcjob 은 dms.io/job-id(전체 id)로, dms 라벨이 없는 launcher 는 vcjob 이름 끝의 job_id[:12] 로 가른다 -- 앞 12자가
        같은 다른 잡을 세면 조금 더 기다릴 뿐이다(호출자가 지우는 것은 그 잡의 ref·전체 id 라벨뿐이다). 조회 실패는 올린다(모름)."""
        wanted = {j for j in job_ids if isinstance(j, str) and j}
        if not wanted:
            return set()
        by_prefix = {}
        for j in wanted:
            by_prefix.setdefault(j[:12], set()).add(j)
        live = set()
        for selector in ("volcano.sh/job-name", "dms.io/job-id,dms.io/phase"):
            # 끝난 파드는 apiserver 가 거른다 -- 하루치(pod-gc·vcjob TTL 24h)가 쌓여 큰 배치 뒤엔 수천 개라, 받아서 버리면 호출마다 몇 초다.
            for p in self._k8s.list_pod_briefs(self._namespace, selector, field_selector=_POD_UNFINISHED):
                if p.get("phase") in ("Succeeded", "Failed"):
                    continue
                labels = p.get("labels") or {}
                jid = labels.get("dms.io/job-id")
                if jid is not None:
                    live.update({jid} & wanted)
                else:
                    live |= by_prefix.get(str(labels.get("volcano.sh/job-name") or "")[-12:], set())
        for v in self._k8s.list_vcjob_briefs(self._namespace, "dms.io/job-id"):
            if v.get("deleting") is not True and v.get("phase") not in _VCJOB_FINISHED:
                live.update({(v.get("labels") or {}).get("dms.io/job-id")} & wanted)
        return live

    def submit(self, spec) -> str:
        try:
            if spec.phase in self._PREFLIGHT_PHASES:
                # nsync = disjoint source/destination pools ("primary" 없음). 소스
                # 노드에서는 목적지 쓰기를, 목적지 노드에서는 소스 읽기를 검증할 수
                # 없으므로 preflight를 양쪽 노드에 각각 띄운다(role src/dst). 복합
                # ref "pods/<src>,<dst>"로 반환 — poll/terminate가 둘 다 다룬다.
                if "primary" not in spec.candidates and spec.candidates.get("source"):
                    src = self._preflight_pod(spec, spec.candidates["source"][0], "source")
                    dst = self._preflight_pod(
                        spec, spec.candidates["destination"][0], "destination")
                    self._k8s.create(src)
                    self._k8s.create(dst)
                    return "pods/" + ",".join(
                        [src["metadata"]["name"], dst["metadata"]["name"]])
                nodes = (spec.candidates.get("primary")
                         or spec.candidates.get("source") or ["dms-w1"])
                manifest = self._preflight_pod(spec, nodes[0], None)
                prefix = "pod"
            elif "primary" not in spec.candidates:
                # nsync 미리보기·실행 vcjob: task 마다 자기 쪽 스토리지만(_volumes 주석).
                manifest = build_volcano_job(
                    spec, job_image=self._job_image_fn(), namespace=self._namespace,
                    volumes=self._volumes(spec, role="launcher"),
                    role_volumes={r: self._volumes(spec, role=r)
                                  for r in ("source", "destination")})
                prefix = "vcjob"
            else:
                manifest = build_volcano_job(
                    spec, job_image=self._job_image_fn(), namespace=self._namespace,
                    volumes=self._volumes(spec))
                prefix = "vcjob"
            self._k8s.create(manifest)
        except Exception as exc:
            raise ExecutionError("submit_failed", str(exc)[:200]) from exc
        name = manifest["metadata"]["name"]
        ref = f"{prefix}/{name}"
        base = strip_scheme(spec.artifact_base)  # 접두사 전용(설계 §2.2)
        self._summary_paths[ref] = f"{base}/{spec.job_id}/{spec.phase}/summary.json"
        return ref

    def _poll_pod(self, name) -> ExecStatus:
        obj = self._k8s.get("Pod", name, self._namespace)
        if obj is None:
            return ExecStatus.FAILED
        status = _POD_PHASE.get((obj.get("status") or {}).get("phase"), ExecStatus.FAILED)
        if status == ExecStatus.FAILED and _deadline_exceeded(obj):
            return ExecStatus.TIMED_OUT
        return status

    def poll(self, ref) -> ExecStatus:
        prefix, name = ref.split("/", 1)
        if prefix == "pods":
            # 복합 preflight(nsync src+dst): fail-closed 결합 — 하나라도 TIMED_OUT이면
            # TIMED_OUT(deadline이 곧 실패의 특수 케이스이므로 fail-closed와 같은 우선순위),
            # 그 다음 하나라도 FAILED면 FAILED, 전부 SUCCEEDED라야 SUCCEEDED,
            # 그 외(진행 중)는 RUNNING.
            statuses = [self._poll_pod(n) for n in name.split(",")]
            if any(s == ExecStatus.TIMED_OUT for s in statuses):
                return ExecStatus.TIMED_OUT
            if any(s == ExecStatus.FAILED for s in statuses):
                return ExecStatus.FAILED
            if all(s == ExecStatus.SUCCEEDED for s in statuses):
                return ExecStatus.SUCCEEDED
            return ExecStatus.RUNNING
        if prefix == "pod":
            return self._poll_pod(name)
        obj = self._k8s.get(_KIND[prefix], name, self._namespace)
        if obj is None:
            return ExecStatus.FAILED
        phase = ((obj.get("status") or {}).get("state") or {}).get("phase")
        status = _VCJOB_PHASE.get(phase, ExecStatus.FAILED)
        if status == ExecStatus.FAILED and (
                _vcjob_deadline_exceeded(obj)
                or (phase in _VCJOB_ENDED_PHASES and self._task_pod_deadline_exceeded(name))):
            return ExecStatus.TIMED_OUT
        return status

    def _task_pod_deadline_exceeded(self, name) -> bool:
        """끝난(Failed·Aborted) vcjob 의 task 파드 중 하나라도 activeDeadlineSeconds 로 죽었는가(dms-k8s 2026-11-04 기능 점검
        결함 #4, ssc 이식 2026-12-09).

        왜 파드를 보나: 시한은 vcjob spec 이 아니라 task 파드에 건다(execution_manifests._apply_task_deadlines). 파드가
        DeadlineExceeded 로 죽으면 정책 PodFailed→AbortJob 이 vcjob 을 끝내는데, 라이브 Volcano 는 그때 status.state 에
        {phase: Aborted} 만 남긴다(reason·message 없음 -- dms-k8s PO-04 실측). state 만 보면(_vcjob_deadline_exceeded)
        실행·미리보기의 시한 초과가 늘 FAILED 라 stepper 의 TimedOut 분기에 닿지 못하고 execution_failed·preview_failed 로
        끝났다. Volcano 의 abort 는 Succeeded·Failed 파드를 남기고 나머지만 지우므로(PodRetainPhaseSoft) 시한으로 죽은 파드는
        vcjob 이 있는 동안 남는다 -- 조회는 read_log 와 같은 Volcano 라벨(volcano.sh/job-name)이다.

        판정: 파드 phase Failed + status.reason DeadlineExceeded(kubelet 이 둘을 한 번에 쓴다 -- _poll_pod 와 같은 신호). 하나라도
        그러면 시한 초과다: 모든 task 에 같은 시한이 걸려 있고, 다른 파드의 평범한 실패가 먼저였다면 abort 가 나머지(Running)를
        지워 대개 시한에 닿을 파드가 남지 않는다(복합 preflight 의 「하나라도 TIMED_OUT」과 같은 규칙). 파드가 없거나(지워짐)
        신호가 없으면 False -- 종전 FAILED(불확실하면 보수적, slice7 결정).

        조회 실패는 poll_failed 로 던진다 -- False 로 접지 않는다(모름 ≠ 시한 아님): 잡은 지금 상태에 남고 run_once 의 step_error
        뒤 다음 틱이 다시 읽는다(같은 poll 의 vcjob GET 실패와 같은 길 -- 끝난 vcjob 과 남은 파드는 다음 틱에도 그대로다).
        _read_vcjob_logs 도 나열 실패를 같은 poll_failed 로 던지지만 길은 다르다: stepper 는 그것을 박제 실패
        (_archive_diag 의 diag_archive_failed)로 삼키고 종단한다 -- 로그는 없어도 판정은 이미 났기 때문이다. 이 조회는 판정
        자체라 삼키면 시한 초과를 FAILED 로 굳히므로 던진다.

        이름이 라벨 값 문법이 아니면 셀렉터를 만들지 않고 False(DB 신뢰 경계 -- ref 는 phase_refs 에서 읽은 값이라 변조될 수
        있다. purge_runner.parse_ref 가 ref 이름을 문법으로 거른 뒤에야 쓰는 것과 같은 이유: 쉼표가 섞인 이름은 셀렉터를 넓혀
        남의 파드로 판정한다)."""
        if not _LABEL_VALUE_RE.fullmatch(name):
            return False
        try:
            briefs = self._k8s.list_pod_briefs(self._namespace, f"volcano.sh/job-name={name}")
        except Exception as exc:
            raise ExecutionError("poll_failed", str(exc)[:200]) from exc
        return any(b.get("phase") == "Failed" and b.get("reason") == "DeadlineExceeded" for b in briefs or ())

    def read_summary(self, ref):
        path = self._summary_paths.get(ref)
        if path is None:
            path = self._reconstruct_summary_path(ref)
            if path is None:
                return None
        text = self._read_text(path)
        if not text:
            return None
        try:
            return json.loads(text)
        except (ValueError, TypeError, RecursionError):
            # RecursionError(2026-12-10 dms-k8s 579f0d55 이식): 상한(1 MiB) 안의 깊은 중첩 JSON("[" * 20만)은 json.loads 가
            # RecursionError 를 낸다 -- 성공 분기(stepper._poll_execution·_poll_preview)는 이 호출을 감싸지 않아 새면 잡이
            # step_error 루프에 낀다. ssc 에선 잡 실행 신원이 쓸 수 있는 파일이다(stepper._summary_store_problem). 모름(None)이다.
            return None

    def _reconstruct_summary_path(self, ref):
        """컨트롤러 재시작으로 _summary_paths가 유실됐을 때 k8s 오브젝트 라벨에서
        summary.json 경로를 재구성한다. build_volcano_job/build_preflight_pod가
        dms.io/job-id(전체 job_id)와 dms.io/phase 라벨을 이미 붙여둔다."""
        prefix, name = ref.split("/", 1)
        if prefix not in _KIND:      # 복합 preflight ref("pods") 등 — summary 없음
            return None
        obj = self._k8s.get(_KIND[prefix], name, self._namespace)
        if obj is None:
            return None
        labels = ((obj.get("metadata") or {}).get("labels") or {})
        job_id = labels.get("dms.io/job-id")
        phase = labels.get("dms.io/phase")
        if not job_id or not phase:
            return None
        # 호출 시점 해석(설계 §2.1) + 접두사 전용 스킴 제거(설계 §2.2).
        return f"{strip_scheme(self._artifact_base_fn())}/{job_id}/{phase}/summary.json"

    def terminate(self, ref) -> None:
        prefix, name = ref.split("/", 1)
        names = name.split(",") if prefix == "pods" else [name]
        kind = "Pod" if prefix in ("pod", "pods") else _KIND[prefix]
        try:
            for n in names:
                self._k8s.delete(kind, n, self._namespace)
        except Exception as exc:
            raise ExecutionError("terminate_failed", str(exc)[:200]) from exc

    def read_log(self, ref):
        """(pod, log, waiting_reason) 목록. log=None 은 "얻을 수 없었다"(파드 소실/
        미기동)고, waiting_reason 은 왜 없는지의 별 채널이다(ImagePullBackOff 류)
        -- null 을 합성 문자열로 뭉개지 않는다(설계 §2.1). 빈 문자열은 정상값이다(러너가 그 지점까지 못 감 --
        2026-10-02 부터 정상 launcher 로그엔 워커마다 DMS_JR_WORKER_READY 줄, 준비 실패 시 DMS_EXEC_REASON= 마커)."""
        prefix, name = ref.split("/", 1)
        if prefix == "vcjob":
            return self._read_vcjob_logs(name)
        if prefix not in ("pod", "pods"):
            # 슬라이스 25 로 vcjob 이 열렸다 -- 이 거절은 미지 prefix 방어로만 남는다.
            raise ExecutionError("log_not_available", prefix)
        out = []
        for pod in name.split(","):
            try:
                out.append((pod, self._k8s.read_pod_log(pod, self._namespace), None))
            except Exception as exc:
                # 파드가 이미 GC됐거나 아직 로그가 없다 — 그 항목만 비우고 계속한다.
                # 다만 RBAC 거부·설정 오류·프로그래밍 버그도 여기로 떨어져 "GC됐다"와
                # 똑같이 렌더된다. 반환 계약은 그대로 두고 흔적만 남긴다.
                logger.warning("read_pod_log failed pod=%s: %s", pod, exc)
                out.append((pod, None, None))
        return out

    def _read_vcjob_logs(self, name):
        """vcjob 파드는 Volcano 자기 라벨(volcano.sh/job-name=<vcjob>)로 찾는다 --
        launcher 는 dms.io 라벨이 없고(§1-4), ref 에 이름이 있어 vcjob GET 도
        불요하다. launcher(이름 접미 -launcher-, §1-1 의 결정적 명명) 항상 +
        그 외는 Failed 만: 성공 워커의 sshd 로그는 노이즈고 남는 파드는 실패
        원인 파드다(§1-2). launcher 가 앞 -- 박제 상한(항목 4)이 잘라도
        launcher 가 살아야 한다. per-pod 실패는 pod 경로와 같은 null 접기지만,
        **list 호출 자체의 예외는 poll_failed 로 던진다**: 403 이 "로그 없음"으로
        렌더되는 사고(:393-398 교훈)를 조회 계층에서 반복하지 않는다. 파드가
        하나도 없으면 빈 목록이다 -- 이건 실패가 아니라 "0 항목"이라는 정보다."""
        try:
            briefs = self._k8s.list_pod_briefs(
                self._namespace, f"volcano.sh/job-name={name}")
        except Exception as exc:
            raise ExecutionError("poll_failed", str(exc)[:200]) from exc
        launchers = [b for b in briefs if "-launcher-" in b["name"]]
        failed = [b for b in briefs
                  if "-launcher-" not in b["name"] and b.get("phase") == "Failed"]
        out = []
        for brief in [*launchers, *failed]:
            pod = brief["name"]
            try:
                out.append((pod, self._k8s.read_pod_log(pod, self._namespace),
                            brief.get("waiting_reason")))
            except Exception as exc:
                logger.warning("read_pod_log failed pod=%s: %s", pod, exc)
                out.append((pod, None, brief.get("waiting_reason")))
        return out


class KubernetesClient:  # pragma: no cover - 실증 대상
    """실 kubernetes 파이썬 클라이언트 기반 K8sClient. in-cluster config를
    최초 메서드 호출 시점까지 lazy 하게 미룬다 — 클러스터 밖 단위 테스트가
    이 클래스를 생성만 하고(config 로드 없이) mock으로 대체해 사용하기 때문."""
    _VC = {"group": "batch.volcano.sh", "version": "v1alpha1", "plural": "jobs"}
    _WORKLOAD_KINDS = ("Deployment", "DaemonSet")

    def __init__(self, namespace):
        self._namespace = namespace
        self._core = None
        self._custom = None
        self._apps = None
        self._init_lock = threading.Lock()

    def _ensure(self):
        # 병렬 진입(예: /api/admin/metrics/infra 가 세 컴포넌트를 스레드풀로 동시에
        # observe) 시 _core 를 세팅했지만 _apps 를 아직 못 세팅한 창에서 다른 스레드가
        # None 인 _apps 를 만지지 않도록 이중검사 잠금으로 세 핸들의 세팅을 원자화한다.
        if self._core is not None:
            return
        with self._init_lock:
            if self._core is not None:
                return
            import kubernetes
            kubernetes.config.load_incluster_config()
            core = kubernetes.client.CoreV1Api()
            self._custom = kubernetes.client.CustomObjectsApi()
            self._apps = kubernetes.client.AppsV1Api()
            self._core = core  # _core 는 마지막에 — 나머지 두 핸들이 준비된 뒤 게이트 해제

    def create(self, manifest):
        self._ensure()
        if manifest["kind"] == "Pod":
            self._core.create_namespaced_pod(self._namespace, manifest)
        else:
            self._custom.create_namespaced_custom_object(
                self._VC["group"], self._VC["version"], self._namespace,
                self._VC["plural"], manifest)

    def get(self, kind, name, namespace):
        self._ensure()
        import kubernetes
        try:
            if kind == "Pod":
                obj = self._core.read_namespaced_pod_status(name, namespace)
                return obj.to_dict()
            return self._custom.get_namespaced_custom_object(
                self._VC["group"], self._VC["version"], namespace,
                self._VC["plural"], name)
        except kubernetes.client.ApiException as exc:
            if exc.status == 404:
                return None
            raise

    def delete(self, kind, name, namespace):
        self._ensure()
        import kubernetes
        try:
            if kind == "Pod":
                self._core.delete_namespaced_pod(name, namespace)
            else:
                self._custom.delete_namespaced_custom_object(
                    self._VC["group"], self._VC["version"], namespace,
                    self._VC["plural"], name)
        except kubernetes.client.ApiException as exc:
            if exc.status != 404:
                raise

    def read_pod_log(self, name, namespace):
        self._ensure()
        # _preload_content=True로 두면 클라이언트가 본문을 역직렬화하면서 bytes의 repr을
        # 문자열로 돌려주는 경우가 있다 — 실증에서 포탈에 b'DMS_PREFLIGHT_OK\n' 이 그대로
        # 노출됐다. 원시 응답을 받아 우리가 직접 디코드한다.
        resp = self._core.read_namespaced_pod_log(name, namespace, _preload_content=False)
        data = getattr(resp, "data", resp)
        if isinstance(data, bytes):
            return data.decode("utf-8", errors="replace")
        return str(data)

    def _check_kind(self, kind):
        # 검증은 try 밖에서 한다 -- 안에서 터지면 프로그래밍 오류가 _log_forbidden 을
        # 거쳐 API 오류처럼 새어 나간다. _ensure 보다도 먼저다: 잘못된 kind 는
        # apiserver 연결과 무관하게 확정적으로 틀렸다.
        if kind not in self._WORKLOAD_KINDS:
            raise ValueError(f"unsupported workload kind: {kind}")

    def patch_workload(self, kind, name, namespace, body):
        self._check_kind(kind)
        self._ensure()
        # 콘텐츠 타입을 명시한다 -- 생략하면 클라이언트 기본값이
        # application/json-patch+json(RFC 6902, 최상위가 배열)이라 이 dict 본문은
        # apiserver 가 422 로 거절한다(설계 §4). kubernetes>=36 에서만 받는 kwarg다
        # (pyproject 의 하한 근거).
        content_type = "application/strategic-merge-patch+json"
        try:
            if kind == "Deployment":
                self._apps.patch_namespaced_deployment(
                    name, namespace, body, _content_type=content_type,
                    _request_timeout=ROLLOUT_REQUEST_TIMEOUT_SECONDS)
            else:
                self._apps.patch_namespaced_daemon_set(
                    name, namespace, body, _content_type=content_type,
                    _request_timeout=ROLLOUT_REQUEST_TIMEOUT_SECONDS)
        except Exception as exc:
            self._log_forbidden("patch", kind, name, namespace, exc)
            raise

    def get_workload(self, kind, name, namespace):
        from .rollout_status import normalize_daemonset, normalize_deployment
        self._check_kind(kind)
        self._ensure()
        try:
            if kind == "Deployment":
                obj = self._apps.read_namespaced_deployment(
                    name, namespace,
                    _request_timeout=ROLLOUT_REQUEST_TIMEOUT_SECONDS)
                return normalize_deployment(obj.to_dict())
            obj = self._apps.read_namespaced_daemon_set(
                name, namespace, _request_timeout=ROLLOUT_REQUEST_TIMEOUT_SECONDS)
            return normalize_daemonset(obj.to_dict())
        except Exception as exc:
            # ApiException 타입 대신 status 속성으로 판별한다 -- .venv에 kubernetes가
            # 없어 테스트가 그 타입을 만들 수 없고, 클라이언트가 보는 것도 status뿐이다.
            # (실 패키지 35.0.0/36.0.2 로 ApiException.status 존재를 확인했다 --
            #  duck-typing 이 실 클라이언트에서도 동작한다.)
            if getattr(exc, "status", None) == 404:
                return None
            self._log_forbidden("get", kind, name, namespace, exc)
            raise

    def _log_forbidden(self, verb, kind, name, namespace, exc):
        # RBAC 거부(403)가 "객체가 없다"와 똑같이 렌더된 read_pod_log 사고의 교훈 --
        # 403은 로그에서 즉시 구분돼야 한다(설계 §4).
        if getattr(exc, "status", None) == 403:
            logger.error("workload %s forbidden(403, RBAC?) %s %s/%s",
                         verb, kind, namespace, name)

    def list_node_addresses(self) -> list:
        """클러스터 노드의 이름·InternalIP·control-plane 여부(2026-09-09, 컨트롤
        상태의 no_proxy 힌트용). 읽기 전용 -- ClusterRole dms-api-nodes-readonly."""
        self._ensure()
        nodes = self._core.list_node(_request_timeout=ROLLOUT_REQUEST_TIMEOUT_SECONDS)
        return node_addresses_from(nodes.to_dict())

    def list_pod_briefs(self, namespace, label_selector, field_selector=None):
        self._ensure()
        extra = {} if field_selector is None else {"field_selector": field_selector}
        pods = self._core.list_namespaced_pod(
            namespace, label_selector=label_selector, **extra,
            _request_timeout=ROLLOUT_REQUEST_TIMEOUT_SECONDS)
        briefs = []
        for pod in pods.items:
            # waiting 컨테이너가 여럿이면 전부 모은다(중복 제거, 등장 순서 유지).
            # 하나만 채택하면 보고되는 원인이 컨테이너 순서에 좌우된다 -- 사이드카가
            # ImagePullBackOff 인데 주 컨테이너의 CrashLoopBackOff 만 보이는 식이다.
            # 순수 진단 채널이라 정보를 버리는 쪽보다 다 보여주는 쪽이 낫다.
            reasons = []
            for cs in (pod.status.container_statuses or []):
                waiting = getattr(cs.state, "waiting", None)
                if waiting is not None and waiting.reason:
                    if waiting.reason not in reasons:
                        reasons.append(waiting.reason)   # 예: ImagePullBackOff
            reason = ",".join(reasons) or None   # 단일 컨테이너면 이전과 같은 문자열
            briefs.append({
                "name": pod.metadata.name,
                # 라벨(2026-12-12) -- 라벨 **존재**로 고른 목록에서 어느 잡의 파드인지 가른다(jobs_still_in_cluster).
                "labels": dict(pod.metadata.labels or {}),
                "node": pod.spec.node_name,
                "images": {c.name: c.image for c in pod.spec.containers},
                "phase": pod.status.phase or "",
                # kubelet 이 activeDeadlineSeconds 로 죽인 파드는 phase Failed + reason DeadlineExceeded(_task_pod_deadline_exceeded).
                # 사유 없음 = None(V1PodStatus 기본). getattr 은 위 waiting 과 같은 관용 -- 속성이 없는 객체도 「사유 없음」이다.
                # 다른 소비자(purge·rollout·base_monitor)는 이 키를 읽지 않는다.
                "reason": getattr(pod.status, "reason", None),
                "waiting_reason": reason,
                # Terminating(삭제 요청됨, 아직 존재) -- 요청 삭제 정리가 「남은 객체」로 센다.
                "deleting": pod.metadata.deletion_timestamp is not None,
                # 파드 Ready 조건(2026-11-23) -- API 시작 게이트가 「서비스 중인 형제 파드가 있나」를 본다(api/base_monitor).
                # 다른 소비자(RolloutWatcher·purge)는 이 키를 읽지 않는다. 조건이 없으면 False(모름을 Ready 로 접지 않는다).
                "ready": _pod_ready(pod),
            })
        return briefs

    def list_vcjob_briefs(self, namespace, label_selector):
        """라벨로 Volcano Job 을 나열한다 -- [{"name", "deleting", "uid", "labels", "phase"}](요청 삭제 정리, purge_runner.sweep). custom
        objects API 는 원시 JSON(camelCase)이라 deletionTimestamp 를 그대로 본다. 404(CRD 부재)는 빈 목록이 아니라
        예외다 -- 「vcjob 없음」으로 접으면 Volcano 가 빠진 클러스터에서 정리가 남은 객체를 못 본 채 파일로 넘어간다.

        쪽(_VCJOB_PAGE)마다 요약만 남기고 본문을 버린다(2026-12-12). 쪽 하나라도 실패하면(continue 만료 410 포함) 예외다 -- 일부만 본
        목록을 전부로 돌려주면 남은 작업을 「없음」으로 읽는다."""
        self._ensure()
        out, page = [], {}
        while True:
            resp = self._custom.list_namespaced_custom_object(
                self._VC["group"], self._VC["version"], namespace, self._VC["plural"],
                label_selector=label_selector, limit=_VCJOB_PAGE, **page,
                _request_timeout=ROLLOUT_REQUEST_TIMEOUT_SECONDS) or {}
            for item in resp.get("items") or []:
                meta = item.get("metadata") or {}
                out.append({"name": meta.get("name"),
                            "deleting": meta.get("deletionTimestamp") is not None,
                            "uid": meta.get("uid"),
                            # 어느 잡의 vcjob 인가·끝났나(2026-12-12 -- jobs_still_in_cluster). 상태가 없으면 None(아직 시작 전)이다.
                            "labels": dict(meta.get("labels") or {}),
                            "phase": ((item.get("status") or {}).get("state") or {}).get("phase")})
            token = (resp.get("metadata") or {}).get("continue")
            if not token:
                return out
            page = {"_continue": token}

    # 슬라이스 17(큐 가시성): scheduling.volcano.sh 는 잡 제출용 _VC(batch.volcano.sh)
    # 와 다른 그룹이다. queues 는 cluster-scoped, podgroups 는 namespaced.
    _SCHED = {"group": "scheduling.volcano.sh", "version": "v1beta1"}

    def get_queue(self, name):
        """이름 지정 Queue GET. 404 는 None 으로 접는다: CRD 부재(Volcano 미설치)
        또는 큐 오브젝트 부재 -- 어느 쪽도 "빈 큐"가 아니라 "알 수 없음"이다(설계
        §4). _request_timeout 필수: urllib3 기본은 무제한이라 5초 폴링 라우트가
        apiserver 멈춤에 스레드풀째 매달린다(설계 §1-8)."""
        self._ensure()
        try:
            return self._custom.get_cluster_custom_object(
                self._SCHED["group"], self._SCHED["version"], "queues", name,
                _request_timeout=ROLLOUT_REQUEST_TIMEOUT_SECONDS)
        except Exception as exc:
            if getattr(exc, "status", None) == 404:
                return None
            self._log_forbidden("get", "Queue", name, "-", exc)
            raise

    def list_podgroups(self, namespace):
        """네임스페이스 PodGroup list(필터는 리더의 몫 -- PodGroup 엔 DMS 라벨이
        없어 셀렉터를 못 쓴다). 404 접기·타임아웃은 get_queue 와 같은 이유."""
        self._ensure()
        try:
            return self._custom.list_namespaced_custom_object(
                self._SCHED["group"], self._SCHED["version"], namespace,
                "podgroups", _request_timeout=ROLLOUT_REQUEST_TIMEOUT_SECONDS)
        except Exception as exc:
            if getattr(exc, "status", None) == 404:
                return None
            self._log_forbidden("list", "PodGroup", "*", namespace, exc)
            raise
