"""설치기 단계(deploy/install.sh — 2026-11-03 ⑦, 설계 v6 8-1 S1~S13·8-2): 단계 순서, S4 뒤 멈춤(PAUSE)과 `--stage S5` 재개, S5 대조 FAIL,
S7 종료 코드 처리, in-cluster 대 external, 멱등 재실행, `--plan` 무변경, C 애드온 비적용, 감지 FAIL 정지, 설정 해시 재시작, --context 필수.
리뷰 1(2026-11-03): 단계별 멈춤 조건 표(STOPS — 판정·사유 문구·다음 단계 없음·적용되면 안 되는 층), S10 「사전 검사 → Cluster」 순서, migrate
선삭제 순서, 재개 명령의 플래그·env, env DMS_NS 차단, 가드 allow-image(레지스트리·CNPG), --adopt db 의 S9 dry-run, 빈 --stage·--only, S12 의
verify 인자·FAIL 뒤 S13, S13 첫 관리자. T9(2026-11-03): SSA 충돌 안내(관리자 이름·--force-conflicts — --adopt 는 P 에만), 감지 WARN 을 그 항목의
단계가 센다, 감지 FAIL 줄의 항목 이름. 2026-11-16(설계 D6 — 입구 = 클러스터의 Traefik): S8 = traefik 판정 stop 이면 멈춤(사유) → TLS →
platform/ingress SSA → ingress-probe.sh(앱 전이면 --tls-only). verify.sh·ingress-probe.sh 의 판정 자체는 test_install_verify.py.

실제 sh(dash)로 install.sh 를 돌린다. 클러스터·도우미는 전부 가짜다:
  - PATH 앞의 kubectl 심(fixtures/install_stages/fake_kubectl.py) — 세계 JSON 을 읽고 고쳐 써서 apply·create·annotate 가 다음 실행에 보인다.
  - deploy/ 의 도우미(install-detect.py·pg-secrets.py·…·push-images.sh·verify.sh·ingress-probe.sh·guard-images.sh)는 같은 가짜
    (fixtures/install_stages/fake_helper.py)로 바꿔 놓고 인자·모드를 기록한다 — 판정 로직 자체는 각 도우미의 테스트가 본다.
  - render.sh 도 가짜(층 디렉터리와 render.env 만) — 렌더 계약은 test_platform_registry_contract·test_addons_render 가 본다.
  - curl 심(레지스트리 HEAD — FAKE_CURL_404 의 repo:tag|digest 만 404, FAKE_CURL_000 은 연결 실패, 태그 digest 는 FAKE_DIGESTS, `/v2/` 는
    FAKE_CURL_V2(기본 200)).
이 호스트의 진짜 kubectl(실 테스트베드)은 절대 부르지 않는다.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from overlay_render import KUBECTL, doc, images, needs_kubectl

REPO = Path(__file__).resolve().parent.parent
DEPLOY = REPO / "deploy"
FIX = REPO / "tests" / "fixtures" / "install_stages"
PY_HELPERS = ("install-detect.py", "pg-secrets.py", "selinux-probe.py", "pull-probe.py", "shared-storage-probe.py",
              "pg-path-probe.py", "images-lock.py")
SH_HELPERS = ("preflight-cluster.sh", "verify.sh", "push-images.sh", "ingress-probe.sh", "overlays/guard-images.sh")
ALL = ["S1", "S2", "S2b", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S9b", "S10", "S11", "S12", "S13"]

FAKE_RENDER = r'''#!/bin/sh
echo "$*" >> "$FAKE_RENDER_LOG"
site=$1
HERE=$(CDPATH= cd "$(dirname "$0")" && pwd)
OUT="$HERE/.rendered/$site"
for d in app platform/priorityclass platform/registry platform/ingress platform/db-volumes platform/db-cluster platform/db-backup \
         platform/db-probe addons/cnpg; do mkdir -p "$OUT/$d"; done
# render.env 의 입구 키(2026-11-16 설계 D3): INGRESS_LAYERS·INGRESS_CLASS·TRAEFIK_ENTRYPOINT·PORTAL_TLS_SECRET·PORTAL_DOMAIN(필수)·PORTAL_VIP.
{ echo "SITE=$site"; echo "REGISTRY_MODE=${FAKE_RMODE:-in-cluster}"; echo "REGISTRY=${FAKE_REGISTRY:-10.96.0.50:5000}"
  echo "REGISTRY_CLUSTER_IP=${FAKE_RCIP-10.96.0.50}"; echo "REGISTRY_PORT=5000"; echo "REGISTRY_TLS_VERIFY=${FAKE_TLS:-false}"
  echo "ADDON_REGISTRY=${FAKE_ADDON_REGISTRY:-10.96.0.50:5000}"; echo "SHARED_DIR=/srv/shared"
  echo 'INGRESS_LAYERS="platform/ingress"'; echo "INGRESS_CLASS=traefik"; echo "TRAEFIK_ENTRYPOINT=websecure"
  echo "PORTAL_TLS_SECRET=dms-portal-tls"; echo "PORTAL_DOMAIN=${FAKE_DOMAIN-portal.example}"; echo "PORTAL_VIP=${FAKE_VIP-}"; } > "$OUT/render.env"
[ -z "${FAKE_PIN:-}" ] || echo "$FAKE_PIN" > "$OUT/app/kube-context"
echo "PLATFORM: $OUT/platform/priorityclass"
echo "INGRESS: $OUT/platform/ingress"
echo "RENDERED: $OUT/app"
'''

FAKE_CURL = r'''#!/bin/sh
echo "$*" >> "$FAKE_CURL_LOG"
for a; do url=$a; done
case "$url" in */v2/) printf "${FAKE_CURL_V2:-200}"; exit 0 ;; esac
p=${url#*/v2/}; repo=${p%%/manifests/*}; tag=${p##*/manifests/}
code=200
case " ${FAKE_CURL_404:-} " in *" $repo:$tag "*) code=404 ;; esac
case " ${FAKE_CURL_000:-} " in *" $repo:$tag "*) code=000 ;; esac
case " $* " in *" -o /dev/null "*) printf '%s' "$code"; exit 0 ;; esac
# 헤더를 읽는 호출(install.sh manifest_head — 2026-12-12): 진짜 레지스트리처럼 CRLF 헤더 + -w 줄. FAKE_DIGESTS 의 "<repo:tag>=<digest>".
[ "$code" != 000 ] || { printf 'http_code: 000\n'; exit 7; }
printf 'HTTP/1.1 %s X\r\n' "$code"
[ -n "${FAKE_CURL_NOT_V2:-}" ] || printf 'Docker-Distribution-Api-Version: registry/2.0\r\n'
if [ "$code" = 200 ]; then
  d=""; for kv in ${FAKE_DIGESTS:-}; do [ "${kv%%=*}" = "$repo:$tag" ] && d=${kv#*=}; done
  case "$tag" in sha256:*) d=$tag ;; esac
  [ -z "$d" ] || printf 'Docker-Content-Digest: %s\r\n' "$d"
fi
printf '\r\nhttp_code: %s\n' "$code"
'''

APP = ["10.96.0.50:5000/dms:d7", "10.96.0.50:5000/dms-agent:d7", "10.96.0.50:5000/dms-mpifileutils:d7"]


def installed_world(**over):
    w = {"contexts": ["known"], "ns": ["dms", "cnpg-system"],
         "secrets": {"dms/dms-secrets": {"rv": "10"}, "dms/dms-pg-app": {}, "dms/dms-portal-tls": {"type": "kubernetes.io/tls"},
                     "dms/dms-registry-http": {}},
         "cm_rv": "5", "gen": {"deploy/dms-api": "3", "deploy/dms-controller": "3", "ds/dms-agent": "2"},
         # .spec.template(파드 템플릿) — 심 kubectl 은 템플릿이 바뀔 때만(app_bumps·처음 만듦·rollout restart) 이 글자를 바꾼다.
         "tmpl": {"deploy/dms-api": "tmpl-api-0", "deploy/dms-controller": "tmpl-controller-0", "ds/dms-agent": "tmpl-agent-0"},
         "annotations": {w: "cm=5,secret=10" for w in ("deploy/dms-api", "deploy/dms-controller", "ds/dms-agent")},
         "cronjob_last": "2026-11-03T07:17:04Z", "jobs": {}, "cluster": {"instances": "3", "ready": "3", "primary": "dms-pg-1"},
         "api_image": APP[0], "masters": "cp1", "app_images": list(APP)}
    w.update(over)
    return w


def fresh_world(**over):
    w = {"contexts": ["known"], "ns": [], "secrets": {"dms/dms-portal-tls": {"type": "kubernetes.io/tls"}}, "cm_rv": "1",
         "gen": {}, "tmpl": {}, "annotations": {}, "cronjob_last": "", "jobs": {}, "cluster": None, "api_image": APP[0], "masters": "cp1",
         "app_images": list(APP)}
    w.update(over)
    return w


# 새 클러스터 — 입구(Traefik)는 클러스터 운영자가 이미 깔아 둔 것(C, 2026-11-16 전제 — DMS 는 설치하지 않는다).
FRESH_DETECT = {"priorityclass": "A install 1 PASS", "registry": "A install 1 PASS", "traefik": "C reuse 0 PASS",
                "ingress": "A install 1 PASS", "cnpg": "A install 1 PASS", "volcano": "C reuse 0 PASS", "db": "A install 1 PASS"}


class Rig:
    def __init__(self, tmp_path, real_render=False):
        self.tmp = tmp_path
        d = tmp_path / "deploy"
        if real_render:
            # 실제 렌더러(render.sh)와 오버레이·base·층 — render.env 의 키·RENDERED 줄을 설치기가 그대로 읽는지(명시 태그라 kubectl 을 부르지 않는다).
            d.mkdir(parents=True)
            for sub in ("overlays", "k8s", "platform", "addons"):
                shutil.copytree(DEPLOY / sub, d / sub, ignore=shutil.ignore_patterns("values.env", "__pycache__"))
            shutil.copy(DEPLOY / "overlays" / "testbed-k8s" / "values.env", d / "overlays" / "testbed-k8s" / "values.env")
            for name in ("render.sh", "versions.env"):
                shutil.copy(DEPLOY / name, d / name)
        else:
            (d / "overlays").mkdir(parents=True)
            (d / "k8s").mkdir()
            shutil.copy(DEPLOY / "k8s" / "00-namespace.yaml", d / "k8s" / "00-namespace.yaml")
            (d / "render.sh").write_text(FAKE_RENDER)
        shutil.copy(DEPLOY / "install.sh", d / "install.sh")
        shutil.copy(DEPLOY / "images.lock", d / "images.lock")
        shutil.copy(FIX / "fake_helper.py", d / "_fake_helper.py")
        for n in PY_HELPERS:
            (d / n).write_text("import os, runpy, sys\nsys.argv = [sys.argv[0], %r] + sys.argv[1:]\n"
                               "runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), '_fake_helper.py'), "
                               "run_name='__main__')\n" % n)
        for n in SH_HELPERS:
            up = "../" * n.count("/")
            (d / n).write_text('#!/bin/sh\nexec python3 "$(CDPATH= cd "$(dirname "$0")" && pwd)/%s_fake_helper.py" %s "$@"\n'
                               % (up, n.rsplit("/", 1)[-1]))
        b = tmp_path / "bin"
        b.mkdir()
        (b / "kubectl").write_text('#!/bin/sh\nexec python3 %s "$@"\n' % (FIX / "fake_kubectl.py"))
        (b / "curl").write_text(FAKE_CURL)
        for f in b.iterdir():
            f.chmod(0o755)
        self.deploy = d
        self.world_path = tmp_path / "world.json"
        self.scenario_path = tmp_path / "scenario.json"
        self.logs = {k: tmp_path / f"{k}.log" for k in ("kube", "helper", "render", "curl")}
        self.scenario({})

    def world(self, w=None):
        if w is not None:
            self.world_path.write_text(json.dumps(w))
        return json.loads(self.world_path.read_text())

    def scenario(self, s):
        self.scenario_path.write_text(json.dumps(s))

    def reset_logs(self):
        for p in self.logs.values():
            if p.exists():
                p.unlink()

    def run(self, *args, **env):
        e = {"PATH": f"{self.tmp / 'bin'}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}", "HOME": str(self.tmp),
             "FAKE_WORLD": str(self.world_path), "FAKE_SCENARIO": str(self.scenario_path),
             "FAKE_KUBE_LOG": str(self.logs["kube"]), "FAKE_HELPER_LOG": str(self.logs["helper"]),
             "FAKE_RENDER_LOG": str(self.logs["render"]), "FAKE_CURL_LOG": str(self.logs["curl"]),
             "POLL_INTERVAL": "0", "DB_WAIT_SECONDS": "2", "PYTHONDONTWRITEBYTECODE": "1"}
        e.update(env)
        r = subprocess.run(["sh", str(self.deploy / "install.sh"), *args], env=e, capture_output=True, text=True, timeout=120)
        r.all = r.stdout + r.stderr
        return r

    def kube(self):
        p = self.logs["kube"]
        return p.read_text().splitlines() if p.exists() else []

    def helpers(self):
        p = self.logs["helper"]
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def helper_calls(self, name):
        return [h["argv"] for h in self.helpers() if h["name"] == name]


def stages(r):
    return re.findall(r"(?m)^STAGE: (\S+) (\S+)$", r.stdout)


def cluster_calls(rig):
    return [c for c in rig.kube() if not c.startswith("config get-contexts")]


def assert_context(rig, ctx="known"):
    calls = cluster_calls(rig)
    bad = [c for c in calls if not c.startswith(f"--context {ctx} ")]
    assert not bad, bad


MUTATING = re.compile(r"(^| )(apply|create|delete|annotate|patch|label|replace|scale|set|edit)( |$)|rollout restart")


def mutations(rig):
    return [c for c in cluster_calls(rig) if MUTATING.search(c) and "--dry-run=server" not in c]


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


# --- --context 필수 ------------------------------------------------------------------------------------------------------------

def test_context_is_mandatory_and_nothing_touches_a_cluster_without_it(rig):
    rig.world(installed_world())
    r = rig.run("--site", "testbed-k8s", KUBE_CONTEXT="known")      # env 만으로는 안 된다(설치기는 명시 플래그)
    assert r.returncode == 2 and "--context" in r.stderr, r.all
    assert rig.kube() == [] and rig.helpers() == []


def test_unknown_context_stops_before_touching_a_cluster(rig):
    rig.world(installed_world())
    r = rig.run("--context", "nope")
    assert r.returncode == 2 and "nope" in r.stderr
    assert cluster_calls(rig) == []


def test_render_pinned_to_another_context_is_refused(rig):
    rig.world(installed_world())
    r = rig.run("--context", "known", "--only", "S1", FAKE_PIN="dmsk8s")
    assert r.returncode == 2 and "dmsk8s" in r.all
    assert mutations(rig) == []


@pytest.mark.parametrize("bad", [["--context", "known", "--plan", "--stage", "S5"], ["--context", "known", "--stage", "S99"],
                                 ["--context", "known", "--only", "S3,S77"], ["--context", "known", "--dry-run"],
                                 ["--context", "known", "--stage", "S5", "--only", "S6"],
                                 ["--context", "known", "--upgrade-addon", "Bad Name"],
                                 # 빈 값(2026-11-03 ⑦ 리뷰 1 — `--only ""` 는 S1~S13 전부(변경), `--only ,` 는 아무것도 안 하고 PASS 였다)
                                 ["--context", "known", "--only", ""], ["--context", "known", "--stage", ""],
                                 ["--context", "known", "--only", ","], ["--context", "known", "--only=,"], ["--context", "known", "--only="],
                                 ["--context", "known", "--stage="], ["--context", "known", "--plan", "--only", ","]])
def test_usage_errors_exit_2_before_touching_a_cluster(rig, bad):
    rig.world(installed_world())
    r = rig.run(*bad)
    assert r.returncode == 2, (bad, r.all)
    assert cluster_calls(rig) == []


# --- 단계 순서 · S4 뒤 멈춤 · --stage S5 재개 ------------------------------------------------------------------------------------

def test_fresh_install_runs_s1_to_s4_then_pauses_with_push_commands(rig):
    rig.world(fresh_world())
    rig.scenario({"detect": FRESH_DETECT, "images-lock.py compare-registry": {"rc": 1},
                  "pg-secrets.py init-secrets": {"add_secrets": ["dms/dms-secrets"]},
                "pg-secrets.py ensure-app": {"add_secrets": ["dms/dms-pg-app"]}})
    r = rig.run("--context", "known", "--site", "testbed-k8s")
    assert r.returncode == 10, r.all
    assert stages(r) == [("S1", "PASS"), ("S2", "PASS"), ("S2b", "PASS"), ("S3", "PASS"), ("S4", "PASS"), ("S5", "PAUSE")]
    assert r.stdout.strip().splitlines()[-1] == "RESULT: PAUSE"
    assert "docker://10.96.0.50:5000/dest:tag" in r.stdout                      # push-images.sh --print 출력(레지스트리 ClusterIP)
    assert "--stage S5" in r.stdout
    assert rig.helper_calls("push-images.sh") == [["--registry", "10.96.0.50:5000", "--print"]]   # A 경로 — lock 전부
    assert rig.helper_calls("pull-probe.py") == []                              # S6 는 아직
    calls = cluster_calls(rig)
    # S2: ns → 시크릿, S4: PriorityClass SSA → http 시크릿 → 레지스트리 SSA → rollout → port-forward
    order = [next(i for i, c in enumerate(calls) if pat in c) for pat in (
        "apply -f", "apply --server-side --field-manager=dms-install -k", "create secret generic dms-registry-http",
        "platform/registry", "rollout status deploy/dms-registry", "port-forward svc/dms-registry")]
    assert order == sorted(order), calls
    assert any("platform/priorityclass" in c and "--server-side" in c for c in calls)
    secret = next(c for c in calls if "dms-registry-http" in c and "create" in c)
    assert "--from-file=http-secret=/dev/stdin" in secret and rig.world()["stdin_lengths"] == [64]   # 값은 argv 에 없다
    pg = [a[-1] for a in rig.helper_calls("pg-secrets.py")]
    assert pg[:3] == ["ensure-app", "init-secrets", "check"]
    assert_context(rig)


def test_resume_with_stage_s5_continues_to_the_end(rig):
    rig.world(fresh_world())
    rig.scenario({"detect": FRESH_DETECT, "images-lock.py compare-registry": {"rc": [1, 0]},
                  "pg-secrets.py init-secrets": {"add_secrets": ["dms/dms-secrets"]},
                "pg-secrets.py ensure-app": {"add_secrets": ["dms/dms-pg-app"]}})
    assert rig.run("--context", "known", "--site", "testbed-k8s").returncode == 10
    rig.reset_logs()
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--stage", "S5")
    assert r.returncode == 0, r.all
    assert [s for s, _ in stages(r)] == ALL[ALL.index("S5"):]
    assert rig.helper_calls("selinux-probe.py") == [] and rig.helper_calls("preflight-cluster.sh") == []   # 앞 단계는 다시 돌지 않는다
    w = rig.world()
    assert "dms-pg-dump-install" in w["created_jobs"]                           # 첫 덤프(성공한 덤프가 아직 없다)
    assert any(p.endswith("/app") for p in w["applied"])
    assert w["annotations"]["deploy/dms-api"] == "cm=%s,secret=1" % w["cm_rv"]
    modes = [a[a.index("--mode") + 1] for a in rig.helper_calls("pg-path-probe.py")]
    assert modes == ["pv-check", "precheck", "contrast"]
    applied = [p.split("/.rendered/testbed-k8s/")[-1] for p in w["applied"]]
    # 설치 순서: 입구(DMS Ingress — Traefik 은 건드리지 않는다) → CNPG → DB 층(volumes → cluster → backup) → 앱
    order = ["platform/ingress", "addons/cnpg", "platform/db-volumes", "platform/db-cluster", "platform/db-backup", "app"]
    assert [p for p in applied if p in order] == order, applied
    pp = rig.helper_calls("pull-probe.py")
    assert pp[0][:6] == ["--context", "known", "--namespace", "dms", "--render-env", pp[0][5]] and pp[0][5].endswith("render.env")
    assert "--nodes" in pp[-1] and pp[-1][pp[-1].index("--nodes") + 1] == "cp1"     # S11 마스터 사전 pull
    assert pp[-1][pp[-1].index("--image") + 1] == APP[0]
    assert_context(rig)


def test_rerun_on_an_installed_cluster_is_idempotent(rig):
    rig.world(installed_world())
    for _ in range(2):
        rig.reset_logs()
        r = rig.run("--context", "known", "--site", "testbed-k8s")
        assert r.returncode == 0, r.all
        assert [s for s, _ in stages(r)] == ALL and r.stdout.strip().endswith("RESULT: PASS")
        muts = mutations(rig)
        assert not [c for c in muts if " create " in f" {c} "], muts                # 시크릿·Job·ns 를 다시 만들지 않는다
        assert not [c for c in muts if "rollout restart" in c], muts                # 설정이 그대로면 재시작 없음
        assert not [c for c in muts if "/addons/" in c], muts                       # D= 서드파티는 no-op
        ssa = sorted(c.split("/.rendered/testbed-k8s/")[-1] for c in muts if "--server-side" in c)
        assert ssa == ["platform/db-backup", "platform/db-cluster", "platform/db-volumes", "platform/ingress",
                       "platform/priorityclass", "platform/registry"], ssa
        assert all("--field-manager=dms-install" in c for c in muts if "--server-side" in c)
        app = [c for c in muts if c.endswith("/app") and " apply " in f" {c} "]
        assert len(app) == 1 and "--server-side" not in app[0]                      # 앱은 client-side
        assert rig.world().get("created_jobs") is None
        assert_context(rig)


# --- S5 대조 ---------------------------------------------------------------------------------------------------------------------

def test_only_s5_with_a_lock_mismatch_fails_instead_of_pausing(rig):
    rig.world(installed_world())
    rig.scenario({"images-lock.py compare-registry": {"rc": 1, "out": "FAIL cloudnative-pg:1.30.1 태그가 다른 digest"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5")
    assert r.returncode == 1, r.all
    assert stages(r) == [("S5", "FAIL")] and "RESULT: FAIL" in r.stdout and "PAUSE" not in r.stdout
    assert "skopeo copy" in r.stdout                                            # 고치는 길(push 명령)을 같이 보인다
    cr = rig.helper_calls("images-lock.py")
    assert cr and cr[0][:3] == ["compare-registry", "--registry-url", "http://127.0.0.1:41234"]   # port-forward 로
    assert any("port-forward svc/dms-registry :5000" in c for c in cluster_calls(rig))
    # port-forward 는 설치기가 끝나면 남지 않는다(2026-11-03 ⑦ 실측 — 함수를 & 로 돌리면 kill 이 서브셸만 죽였다).
    pids = [int(p) for p in Path(str(rig.world_path) + ".pf-pids").read_text().split()]
    assert pids
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_s5_fails_when_a_dms_image_tag_is_missing_from_the_registry(rig):
    # 옛 install.sh 의 in-cluster 게이트(2026-11-03 ④ 리뷰 2)를 S5·S11 로 옮겼다 — S5 미완이면 apply 전에 한 줄 사유로 멈춘다.
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5", FAKE_CURL_404="dms-agent:d7")
    assert r.returncode == 1 and "dms-agent:d7(HTTP 404)" in r.all, r.all
    assert "build-and-push.sh" in r.stdout
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11", FAKE_CURL_404="dms-agent:d7")
    assert r.returncode == 1 and "S5 미완" in r.all
    assert not [c for c in mutations(rig) if c.endswith("/app")]


def test_s5_reports_a_port_forward_that_never_listens(rig):
    rig.world(installed_world(pf_fail=True))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5")
    assert r.returncode == 1 and "port-forward 가 열리지 않았다" in r.all and "unable to forward port" in r.all
    assert rig.helper_calls("images-lock.py") == []


def test_s5_unknown_registry_is_unknown_not_fail(rig):
    rig.world(installed_world())
    rig.scenario({"images-lock.py compare-registry": {"rc": 4}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5")
    assert r.returncode == 4 and stages(r) == [("S5", "UNKNOWN")]


# --- S7 종료 코드 ----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("probe_rc, rc, stage, continues", [(0, 0, "PASS", True), (3, 0, "WARN", True), (1, 1, "FAIL", False),
                                                             (4, 4, "UNKNOWN", False), (2, 2, "FAIL", False)])
def test_s7_exit_codes(rig, probe_rc, rc, stage, continues):
    rig.world(installed_world())
    rig.scenario({"shared-storage-probe.py": {"rc": probe_rc}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--stage", "S7")
    assert r.returncode == rc, r.all
    got = dict(stages(r))
    assert got["S7"] == stage
    assert ("S8" in got) is continues
    if probe_rc == 3:
        assert r.stdout.strip().endswith("RESULT: WARN")
    argv = rig.helper_calls("shared-storage-probe.py")[0]
    assert argv[argv.index("--shared-dir") + 1] == "/srv/shared" and argv[argv.index("--image") + 1] == APP[0]


# --- external 대 in-cluster ---------------------------------------------------------------------------------------------------

def test_external_registry_site_skips_the_registry_layer_and_compares_the_site_registry(rig):
    ext = ["reg.example:5000/dms:d7", "reg.example:5000/dms-agent:d7", "reg.example:5000/dms-mpifileutils:d7"]
    w = installed_world(app_images=ext, api_image=ext[0])
    del w["secrets"]["dms/dms-registry-http"]
    rig.world(w)
    rig.scenario({"detect": {"registry": "- skip 0 INFO"}})
    env = {"FAKE_RMODE": "external", "FAKE_RCIP": "", "FAKE_REGISTRY": "reg.example:5000", "FAKE_ADDON_REGISTRY": "reg.example:5000"}
    r = rig.run("--context", "known", "--only", "S4,S5,S6", **env)
    assert r.returncode == 0, r.all
    calls = cluster_calls(rig)
    assert not [c for c in calls if "port-forward" in c or "dms-registry" in c], calls
    assert [c for c in mutations(rig) if "--server-side" in c][0].endswith("platform/priorityclass")
    cr = rig.helper_calls("images-lock.py")[0]
    assert cr[:3] == ["compare-registry", "--registry-url", "http://reg.example:5000"] and "--skip" in cr
    assert cr[cr.index("--skip") + 1] == "registry"                              # 레지스트리 자기 이미지는 이 사이트에 필요 없다
    pp = rig.helper_calls("pull-probe.py")[0]
    assert "--render-env" not in pp and pp[pp.index("--image") + 1] == ext[0]
    curls = rig.logs["curl"].read_text()
    assert "http://reg.example:5000/v2/dms/manifests/d7" in curls and "--noproxy" in curls

    # external 에서 lock 이 다르면 push 명령은 그 REGISTRY 로(인터넷 노드가 lock 전부를 사이트 레지스트리로 — ⑥ 리뷰 2)
    rig.scenario({"detect": {"registry": "- skip 0 INFO"}, "images-lock.py compare-registry": {"rc": 1}})
    r = rig.run("--context", "known", "--only", "S5", **env)
    assert r.returncode == 1 and rig.helper_calls("push-images.sh")[-1][:2] == ["--registry", "reg.example:5000"]


def test_c_cnpg_lock_line_is_skipped_and_never_installed(rig):
    rig.world(installed_world())
    rig.scenario({"detect": {"cnpg": "C reuse 0 PASS", "traefik": "C! reuse 0 WARN"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5,S8,S9")
    assert r.returncode == 0, r.all
    cr = rig.helper_calls("images-lock.py")[0]
    assert cr[cr.index("--skip") + 1] == "cloudnative-pg"
    muts = mutations(rig)
    assert not [c for c in muts if "/addons/" in c], muts                           # C 는 다시 설치하지 않는다(설계 8-2)
    assert not [c for c in muts if "create namespace" in c]
    assert not [c for c in muts if "traefik" in c.lower() or "kube-system" in c], muts   # Traefik 은 DMS 가 바꾸지 않는다(2026-11-16)
    assert [c for c in muts if c.endswith("platform/ingress")]                      # DMS 소유 입구 층(Ingress)은 적용한다
    dry = [c for c in cluster_calls(rig) if "--dry-run=server" in c]
    assert len(dry) == 1 and dry[0].endswith("platform/db-cluster")              # 9443 경로 = Cluster CR dry-run(최종 판정)


def test_a_addons_are_installed_in_order_with_namespaces_first(rig):
    w = installed_world()
    w["ns"] = ["dms"]
    rig.world(w)
    rig.scenario({"detect": {"ingress": "A install 1 PASS", "cnpg": "A install 1 PASS"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8,S9")
    assert r.returncode == 0, r.all
    muts = mutations(rig)
    # ns 는 처음부터 DMS 라벨로 SSA(2026-11-03 ⑦ 리뷰 1 — 라벨 없이 만들고 층 SSA 전에 끊기면 다음 감지가 그 ns 를 「남의 것」(P)으로 봤다)
    ns_ssa = [i for i, c in enumerate(muts) if c.endswith("apply --server-side --field-manager=dms-install -f -")]
    i_ing = next(i for i, c in enumerate(muts) if c.endswith("platform/ingress"))
    i_cnpg = next(i for i, c in enumerate(muts) if c.endswith("addons/cnpg"))
    assert len(ns_ssa) == 1 and i_ing < ns_ssa[0] < i_cnpg, muts
    assert not [c for c in muts if "create namespace" in c]
    w = rig.world()
    assert w["ns_applied"] == ["cnpg-system"]
    assert all(w["ns_labels"][n] == {"app.kubernetes.io/managed-by": "dms-install"} for n in w["ns_applied"])
    probes = [h for h in rig.helpers() if h["name"] == "ingress-probe.sh"]
    assert len(probes) == 1                                                          # 입구 층 SSA 뒤 Traefik 경유 확인 한 번
    assert any(p.endswith("platform/ingress") for p in probes[0]["applied"])
    guards = [a[0].split("/.rendered/testbed-k8s/")[-1] for a in rig.helper_calls("guard-images.sh")]
    assert guards == ["addons/cnpg"]                                                 # Ingress 층에는 이미지가 없다 — 가드 없음


def test_upgrade_and_adopt_flags_reach_detection_and_ssa(rig):
    rig.world(installed_world())
    rig.scenario({"detect": {"registry": "P adopt 1 WARN", "cnpg": "D< upgrade 1 PASS"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S4,S9", "--adopt", "registry", "--upgrade-addon", "cnpg")
    assert r.returncode == 0, r.all
    det = rig.helper_calls("install-detect.py")[0]
    assert det[det.index("--adopt") + 1] == "registry" and det[det.index("--upgrade-addon") + 1] == "cnpg"
    reg = [c for c in mutations(rig) if c.endswith("platform/registry")]
    assert reg and "--force-conflicts" in reg[0]
    assert "dms-pg-dump-pre-upgrade-" in " ".join(rig.world()["created_jobs"])     # CNPG 업그레이드 직전 덤프(설계 6-5)
    g = [a for a in rig.helper_calls("guard-images.sh") if a[0].endswith("addons/cnpg")]
    assert g and "--allow-image-change" in g[0]


# --- 감지 정지 · --plan ----------------------------------------------------------------------------------------------------------

def test_detection_fail_stops_at_s1_before_any_change(rig):
    rig.world(installed_world())
    rig.scenario({"detect": {"db": "X stop 0 FAIL"}, "install-detect.py detect": {"rc": 1}})
    r = rig.run("--context", "known", "--site", "testbed-k8s")
    assert r.returncode == 1 and stages(r) == [("S1", "FAIL")], r.all
    assert mutations(rig) == []


def test_volcano_to_install_without_a_layer_stops_at_s1(rig):
    rig.world(installed_world())
    rig.scenario({"detect": {"volcano": "A install 1 PASS"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s")
    assert r.returncode == 1 and stages(r) == [("S1", "FAIL")] and "addons/volcano" in r.all
    assert mutations(rig) == []


@pytest.mark.parametrize("world", [fresh_world, installed_world])
def test_plan_changes_nothing(rig, world):
    rig.world(world())
    rig.scenario({"detect": FRESH_DETECT if world is fresh_world else {}})
    before = rig.world()
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--plan")
    assert r.returncode == 0, r.all
    assert [s for s, _ in stages(r)] == ["S1", "S2", "S3"]
    assert mutations(rig) == []
    assert rig.world() == before                                                   # 세계가 그대로
    modes = [(h["name"], next((a for a in h["argv"] if a in ("detect", "plan", "check", "ensure-app", "init-secrets")), None))
             for h in rig.helpers()]
    allowed = {("preflight-cluster.sh", None), ("install-detect.py", "detect"), ("install-detect.py", "plan"), ("pg-secrets.py", "check")}
    assert set(modes) <= allowed, modes
    assert ("install-detect.py", "plan") in modes
    assert_context(rig)


def test_plan_reports_a_bad_secret_but_still_shows_the_plan(rig):
    rig.world(installed_world())
    rig.scenario({"pg-secrets.py check": {"rc": 1, "out": "FAIL: DMS_DATABASE_URL 이 어긋난다: host"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--plan")
    assert r.returncode == 1 and ("S2", "FAIL") in stages(r) and ("S3", "PASS") in stages(r), r.all
    assert mutations(rig) == []


# --- S2 · S10 · S11 ------------------------------------------------------------------------------------------------------------

def test_missing_tls_secret_warns_at_s2_and_stops_at_s8_before_the_ingress_layer(rig):
    # 2026-11-03 ⑦ 리뷰 1: 인증서를 쓰는 곳은 S8(입구 층) 뿐이다(설계 8-1 S2 판정 「—」) — S2 는 알리기만, S8 이 SSA 전에 멈춘다.
    # 2026-11-16: 입구 층 = platform/ingress(Traefik 이 Ingress 의 tls 로 읽는다 — 없으면 TRAEFIK DEFAULT CERT).
    w = installed_world()
    del w["secrets"]["dms/dms-portal-tls"]
    rig.world(w)
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S2")
    assert r.returncode == 0 and stages(r) == [("S2", "WARN")], r.all
    assert "create secret tls dms-portal-tls" in r.all and "S8" in r.all
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--stage", "S8")
    assert r.returncode == 1 and stages(r) == [("S8", "FAIL")], r.all
    assert "create secret tls dms-portal-tls" in r.all and "--stage S8" in r.all
    assert not [c for c in mutations(rig) if c.endswith("platform/ingress")]
    assert rig.helper_calls("ingress-probe.sh") == []


def test_s2b_selinux_fail_and_unknown_stop(rig):
    rig.world(installed_world())
    for probe_rc, rc in ((1, 1), (4, 4), (0, 0)):
        rig.scenario({"selinux-probe.py": {"rc": probe_rc}})
        r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S2b")
        assert r.returncode == rc, (probe_rc, r.all)
    assert "--image" not in rig.helper_calls("selinux-probe.py")[0]                # 기본: 프로브가 Cilium 이미지를 찾는다
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S2b", SELINUX_PROBE_IMAGE="docker.io/library/busybox:1.36")
    argv = rig.helper_calls("selinux-probe.py")[-1]
    assert r.returncode == 0 and argv[argv.index("--image") + 1] == "docker.io/library/busybox:1.36"   # Cilium 없는 클러스터


@pytest.mark.parametrize("ready, rc, stage", [("3", 0, "PASS"), ("2", 0, "WARN"), ("0", 1, "FAIL")])
def test_s10_poll_verdicts(rig, ready, rc, stage):
    rig.world(installed_world(cluster={"instances": "3", "ready": ready, "primary": "dms-pg-1"}))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S10", DB_WAIT_SECONDS="1")
    assert r.returncode == rc and stages(r) == [("S10", stage)], r.all


def test_s10_first_dump_failure_is_reported_not_waited_out(rig):
    rig.world(installed_world(cronjob_last="", new_job_state="Failed"))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S10")
    assert r.returncode == 1 and "첫 덤프 실패" in r.all


@pytest.mark.parametrize("prev, restart", [("cm=5,secret=10", False), ("cm=4,secret=10", True), ("cm=5,secret=9", True)])
def test_s11_restarts_only_when_config_changed(rig, prev, restart):
    w = installed_world()
    w["annotations"] = {k: prev for k in w["annotations"]}
    rig.world(w)
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r.returncode == 0, r.all
    got = rig.world()
    assert bool(got.get("restarts")) is restart
    if restart:
        assert got["restarts"] == ["deploy/dms-api", "deploy/dms-controller", "ds/dms-agent"]
    assert set(got["annotations"].values()) == {"cm=5,secret=10"}
    guard = rig.helper_calls("guard-images.sh")
    assert guard and guard[0][0].endswith("/app") and guard[0][1:] == ["--context", "known"]


def test_s11_template_change_does_not_double_restart(rig):
    w = installed_world(app_bumps=True, app_changes_config=True)
    rig.world(w)
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r.returncode == 0, r.all
    assert not rig.world().get("restarts")                                       # 템플릿이 바뀌어 이미 새 파드로 돌았다


def test_s11_release_then_config_change_restarts_deployments(rig):
    # 2026-11-16 d31: 포탈 release(image 만 strategic-merge) 뒤 오버레이 태그를 따라잡는 첫 S11 — client-side apply 가 last-applied 어노테이션만
    # 바꿔 Deployment 의 generation 만 오르고 파드 템플릿은 그대로다. 같이 바뀐 CM(KEEP_ROUNDS "5"→"10")을 보고 셋 다 다시 띄워야 한다 —
    # generation 으로 판정하던 옛 S11 은 ds/dms-agent 만 다시 띄우고 api·controller 를 옛 env 로 남겼다.
    rig.world(installed_world(app_meta_only=True, app_changes_config=True))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r.returncode == 0, r.all
    got = rig.world()
    assert got["restarts"] == ["deploy/dms-api", "deploy/dms-controller", "ds/dms-agent"], r.all
    assert "설정이 바뀌어 다시 띄웠다: deploy/dms-api deploy/dms-controller ds/dms-agent" in r.all
    assert set(got["annotations"].values()) == {"cm=6,secret=10"}


def test_s11_restart_decision_reads_pod_template_not_generation():
    # 「이번 apply 가 파드를 바꿨나」는 .spec.template 지문으로만 본다 — Deployment 의 metadata.generation 은 어노테이션만 바뀌어도 오른다.
    src = (DEPLOY / "install.sh").read_text(encoding="utf-8")
    body = src[src.index("\nstage_S11() {"):src.index("\nstage_S12() {")]           # S11 과 그 도우미(tmpl_sum·config_rev)
    body = "\n".join(ln for ln in body.splitlines() if not ln.lstrip().startswith("#"))   # 「왜」 주석은 generation 을 말한다
    assert "metadata.generation" not in body
    assert "jsonpath={.spec.template}'" in body and "cksum" in body


def test_s11_guard_refusal_stops_before_apply(rig):
    rig.world(installed_world())
    rig.scenario({"guard-images.sh": {"rc": 3}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r.returncode == 1 and "ALLOW_IMAGE_CHANGE" in r.all
    assert not [c for c in mutations(rig) if " apply " in f" {c} "]


# --- S11 DaemonSet 대기 — 노드 수 비례(2026-11-17: 6노드 사이트에서 ds/dms-agent 롤링 ~600초가 고정 180초 대기에 「시간 초과」로 끊겼다) ----------

def _rollout_timeouts(rig, target):
    """심 kubectl 로그에서 `rollout status <target> --timeout=<N>s` 의 N 들(부른 순서)."""
    return [int(re.search(r"--timeout=(\d+)s", c).group(1)) for c in cluster_calls(rig) if f" rollout status {target} " in f" {c} "]


# [INFO] 줄의 값은 상한(kubectl --timeout)이다 — 「최대 N초」로 보인다(리뷰 2026-11-17: 「N초 기다린다」는 이미 수렴해 바로 끝나는 재실행에서도 늘
# 그만큼 기다린다고 읽혔다).
@pytest.mark.parametrize("desired, max_unavailable, env, want, why", [
    ("2", "1", {}, 300, "ds/dms-agent: 최대 300초 기다린다(노드 2대 ÷ 동시 1 → 2차례 × 150초)"),     # 라이브 테스트베드 모양
    ("6", "1", {}, 900, "ds/dms-agent: 최대 900초 기다린다(노드 6대 ÷ 동시 1 → 6차례 × 150초)"),     # 사용자 사례(노드당 ~100초 × 6 = ~600초)
    ("1", "1", {}, 180, "최대 180초 기다린다(노드 1대 ÷ 동시 1 → 1차례 × 150초 = 150초 < 하한 ROLLOUT_TIMEOUT)"),
    ("6", "25%", {}, 450, "최대 450초 기다린다(노드 6대 ÷ 동시 2 → 3차례 × 150초)"),                # 퍼센트는 노드 수 기준 올림(1.5 → 2) — DS 컨트롤러와 같다
    ("10", "10%", {}, 1500, "노드 10대 ÷ 동시 1 → 10차례"),
    ("6", "0", {}, 900, "동시 1 → 6차례"),                                                 # 0 은 컨트롤러도 1 로 쓴다
    ("6", "", {}, 900, "동시 1 → 6차례"),                                                  # 못 읽음 → 1(더 기다리는 쪽)
    ("6", "08%", {}, 900, "동시 1 → 6차례"),                                               # 앞자리 0 은 8진수 산술에 넣지 않는다(모름 → 1)
    ("", "1", {}, 180, "최대 180초 기다린다(노드 수를 읽지 못했다(모름) — 하한 ROLLOUT_TIMEOUT)"),    # 모름 ≠ 0
    ("0", "1", {}, 180, "최대 180초 기다린다(노드 0대 ÷ 동시 1 → 0차례 × 150초 = 0초 < 하한"),       # 0 은 정상값 → 하한
    ("6", "1", {"ROLLOUT_TIMEOUT_PER_NODE": "200"}, 1200, "최대 1200초 기다린다(노드 6대 ÷ 동시 1 → 6차례 × 200초)"),
    ("6", "1", {"ROLLOUT_TIMEOUT": "1000"}, 1000, "최대 1000초 기다린다(노드 6대 ÷ 동시 1 → 6차례 × 150초 = 900초 < 하한 ROLLOUT_TIMEOUT)"),
    ("6", "1", {"ROLLOUT_TIMEOUT": "0"}, 0, "ds/dms-agent: 시간 제한 없이 기다린다(ROLLOUT_TIMEOUT=0)"),  # kubectl --timeout=0s = 끝날 때까지 — 그대로 존중
], ids=["testbed-2", "user-6", "floor-1", "pct-25", "pct-10", "mu-0", "mu-unreadable", "mu-octal", "n-unreadable", "n-0",
        "per-node-200", "floor-1000", "floor-0"])
def test_s11_daemonset_wait_scales_with_node_count(rig, desired, max_unavailable, env, want, why):
    rig.world(installed_world(ds_status={"ds/dms-agent": {"desired": desired, "max_unavailable": max_unavailable}}))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11", **env)
    assert r.returncode == 0 and stages(r) == [("S11", "PASS")], r.all
    assert _rollout_timeouts(rig, "ds/dms-agent") == [want], r.all
    floor = int(env.get("ROLLOUT_TIMEOUT", "180"))                                 # Deployment 대기는 그대로 ROLLOUT_TIMEOUT
    assert _rollout_timeouts(rig, "deploy/dms-api") == [floor] and _rollout_timeouts(rig, "deploy/dms-controller") == [floor]
    assert "  [INFO] ds/dms-agent: " in r.stdout and why in r.stdout, r.stdout     # 기다리기 전에 계산을 보인다


def test_s11_daemonset_node_count_read_error_falls_back_to_the_floor(rig):
    # 읽기 실패(빈 값이 아니라 kubectl 오류)도 모름 — 0 으로 읽어 「노드 0대」로 만들지 않는다.
    rig.world(installed_world(ds_status={"ds/dms-agent": {"desired": "6"}},
                              fail={"desiredNumberScheduled": [1, 'Error from server (Forbidden): daemonsets.apps "dms-agent" is forbidden']}))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r.returncode == 0, r.all
    assert _rollout_timeouts(rig, "ds/dms-agent") == [180] and "최대 180초 기다린다(노드 수를 읽지 못했다(모름)" in r.stdout


def test_s11_config_restart_waits_for_the_daemonset_by_node_count_too(rig):
    # 설정 재시작(rollout restart 셋)도 에이전트가 모든 노드를 다시 굴린다 — 본 대기와 같은 계산.
    w = installed_world(ds_status={"ds/dms-agent": {"desired": "6", "max_unavailable": "1"}})
    w["annotations"] = {k: "cm=4,secret=10" for k in w["annotations"]}
    rig.world(w)
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r.returncode == 0, r.all
    assert rig.world()["restarts"] == ["deploy/dms-api", "deploy/dms-controller", "ds/dms-agent"]
    assert _rollout_timeouts(rig, "ds/dms-agent") == [900, 900], r.all
    assert _rollout_timeouts(rig, "deploy/dms-api") == [180, 180] and _rollout_timeouts(rig, "deploy/dms-controller") == [180, 180]


@pytest.mark.parametrize("desired, why, hint", [
    ("6", "대기 상한 900초: 노드 6대 ÷ 동시 1 → 6차례 × 150초", "ROLLOUT_TIMEOUT_PER_NODE=300"),     # 노드 비례가 이겼다 → 노드당 시간을 올린다
    ("1", "대기 상한 180초: 노드 1대 ÷ 동시 1 → 1차례 × 150초 = 150초 < 하한 ROLLOUT_TIMEOUT", "ROLLOUT_TIMEOUT=360"),   # 하한이 이겼다 → 하한을
    ("", "대기 상한 180초: 노드 수를 읽지 못했다(모름) — 하한 ROLLOUT_TIMEOUT", "ROLLOUT_TIMEOUT=360"),
])
def test_s11_daemonset_timeout_says_how_to_wait_longer(rig, desired, why, hint):
    rig.world(installed_world(ds_status={"ds/dms-agent": {"desired": desired, "max_unavailable": "1"}},
                              fail={"rollout status ds/dms-agent": [1, "error: timed out waiting for the condition"]}))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r.returncode == 1 and stages(r) == [("S11", "FAIL")], r.all
    assert f"ds/dms-agent rollout 시간 초과({why} — kubectl --context known -n dms describe ds/dms-agent" in r.all, r.all
    assert f"{hint} sh deploy/install.sh --context known --site testbed-k8s --only S11" in r.all, r.all


@pytest.mark.parametrize("target", ["ds/dms-agent", "deploy/dms-api"])
def test_s11_no_time_limit_failure_is_not_called_a_timeout(rig, target):
    # ROLLOUT_TIMEOUT=0(끝날 때까지)인데 rollout status 가 실패했다면 시간 초과가 아니다(apiserver 연결 등) — 「시간 초과 … 더 기다리게 다시:
    # ROLLOUT_TIMEOUT=0 …」은 같은 명령을 「더 기다리게」 권하는 모순이었다(리뷰 2026-11-17). 시간 초과라 부르지 않고 다시 돌 명령도 싣지 않는다.
    rig.world(installed_world(ds_status={"ds/dms-agent": {"desired": "6", "max_unavailable": "1"}},
                              fail={f"rollout status {target}": [1, "error: unable to connect to the server"]}))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11", ROLLOUT_TIMEOUT="0")
    assert r.returncode == 1 and stages(r) == [("S11", "FAIL")], r.all
    assert _rollout_timeouts(rig, target) == [0], r.all
    assert f"{target} rollout 대기 실패(ROLLOUT_TIMEOUT=0 — 시간 제한 없이 기다렸는데 실패: 시간 초과가 아니라" in r.all, r.all
    assert f"kubectl --context known -n dms describe {target}" in r.all, r.all
    assert "시간 초과(" not in r.all and "더 기다리게 다시" not in r.all, r.all


@pytest.mark.parametrize("first", [
    # 새 이미지(파드 템플릿 바뀜) + 설정 변경 — 재시작은 필요 없고, 본 대기(에이전트 롤링)에서 시간 초과.
    {"app_bumps": True, "app_changes_config": True, "fail": {"rollout status ds/dms-agent": [1, "error: timed out waiting for the condition"]}},
    # 템플릿 그대로 + 설정 변경 — 셋 다 rollout restart 하고, 재시작 뒤 대기(에이전트)에서 시간 초과.
    {"app_changes_config": True, "fail_rollout_after_restart": ["ds/dms-agent"]},
], ids=["timeout-in-main-wait", "timeout-in-restart-wait"])
def test_s11_rerun_after_rollout_timeout_does_not_restart_again(rig, first):
    # 리뷰 2026-11-17(must): 설정 표지를 모든 대기가 끝난 뒤에만 쓰면, 대기에서 멈춘 실행이 옛 rev 를 남겨 시간 초과 줄의 안내대로 다시 돈
    # --only S11 이 셋 다 한 번 더 재시작했다(6노드면 에이전트 롤링을 통째로 한 번 더 — 에이전트 대기도 두 번). 표지는 대기 전에 쓴다: 새 템플릿·
    # 처음 만듦은 apply 직후, 재시작한 워크로드는 rollout restart 성공 직후.
    rig.world(installed_world(ds_status={"ds/dms-agent": {"desired": "6", "max_unavailable": "1"}}, **first))
    r1 = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r1.returncode == 1 and stages(r1) == [("S11", "FAIL")], r1.all
    assert "시간 초과(대기 상한 900초: 노드 6대" in r1.all, r1.all
    w = rig.world()
    assert set(w["annotations"].values()) == {"cm=6,secret=10"}, w["annotations"]      # 멈추기 전에 새 rev — 파드는 새 설정으로 뜬다(뜨는 중)
    restarts_before = list(w.get("restarts") or [])
    if "fail_rollout_after_restart" in first:
        assert restarts_before == ["deploy/dms-api", "deploy/dms-controller", "ds/dms-agent"]
        assert _rollout_timeouts(rig, "ds/dms-agent") == [900, 900]                     # 본 대기 통과 → 재시작 → 재시작 대기에서 멈춤
        assert "ds/dms-agent 재시작 rollout 시간 초과(" in r1.all
    else:
        assert restarts_before == [] and _rollout_timeouts(rig, "ds/dms-agent") == [900]
        assert "ds/dms-agent rollout 시간 초과(" in r1.all
    hint = re.search(r"더 기다리게 다시: (ROLLOUT_TIMEOUT_PER_NODE)=(\d+) sh deploy/install\.sh --context known --site testbed-k8s --only S11",
                     r1.all)
    assert hint and hint.group(2) == "300", r1.all
    # 같은 렌더로(새 이미지·설정 변화 없음) 안내대로 다시 — 그 사이 롤링은 클러스터에서 끝났다.
    for k in ("app_bumps", "app_changes_config", "fail", "fail_rollout_after_restart"):
        w.pop(k, None)
    rig.world(w)
    rig.reset_logs()
    r2 = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11", **{hint.group(1): hint.group(2)})
    assert r2.returncode == 0 and stages(r2) == [("S11", "PASS")], r2.all
    assert list(rig.world().get("restarts") or []) == restarts_before, r2.all             # 재시작을 되풀이하지 않는다
    assert not [c for c in mutations(rig) if "rollout restart" in c]
    assert _rollout_timeouts(rig, "ds/dms-agent") == [1800], r2.all                       # 에이전트 대기는 한 번(노드당 300초 × 6)
    assert "설정 변화 없음(또는 이미 새 파드) — 재시작하지 않는다" in r2.stdout
    assert set(rig.world()["annotations"].values()) == {"cm=6,secret=10"}


def test_s11_config_marker_waits_for_a_successful_restart(rig):
    # 템플릿이 그대로라 재시작이 필요한 워크로드의 표지는 rollout restart 가 성공한 뒤에만 쓴다 — 그 전(본 대기)에 멈추면 옛 rev 로 남아 다음
    # 실행이 필요한 재시작을 놓치지 않는다(표지를 apply 직후 일괄로 쓰는 「고침」을 막는 그물).
    rig.world(installed_world(app_changes_config=True, fail={"rollout status ds/dms-agent": [1, "error: timed out waiting for the condition"]}))
    r1 = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r1.returncode == 1 and not rig.world().get("restarts"), r1.all
    w = rig.world()
    assert set(w["annotations"].values()) == {"cm=5,secret=10"}, w["annotations"]      # 아직 재시작하지 않았다 — 옛 rev 그대로
    for k in ("fail", "app_changes_config"):
        w.pop(k)
    rig.world(w)
    r2 = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r2.returncode == 0, r2.all
    got = rig.world()
    assert got["restarts"] == ["deploy/dms-api", "deploy/dms-controller", "ds/dms-agent"], r2.all
    assert set(got["annotations"].values()) == {"cm=6,secret=10"}


@pytest.mark.parametrize("var, val", [("ROLLOUT_TIMEOUT_PER_NODE", "abc"), ("ROLLOUT_TIMEOUT_PER_NODE", "090"),
                                      ("ROLLOUT_TIMEOUT", "10m"), ("ROLLOUT_TIMEOUT", "-1")])
def test_rollout_timeout_knobs_must_be_integers_before_touching_the_cluster(rig, var, val):
    # S11 의 DaemonSet 대기 계산은 셸 산술이다 — 숫자가 아니면 dash 가 셸을 끝내고, 앞자리 0 은 8진수다. 클러스터에 붙기 전에 사용법 오류.
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11", **{var: val})
    assert r.returncode == 2 and f"env {var}=" in r.stderr, r.all
    assert rig.kube() == [] and rig.helpers() == []


# --- 단계별 멈춤 조건(설계 8-1 판정 칸 — 2026-11-03 ⑦ 리뷰 1: 각 멈춤을 die→warn·judge 0 으로 바꿔도 통과하던 16건) ------------------------

_WEBHOOK = ('Error from server (InternalError): Internal error occurred: failed calling webhook "mcluster.cnpg.io": failed to call '
            'webhook: Post "https://cnpg-webhook-service.cnpg-system.svc:443/mutate-postgresql-cnpg-io-v1-cluster?timeout=10s": '
            'dial tcp 10.0.0.1:443: connect: connection refused')
_EVENTS = ("dms-registry-6d9f-abc   cp2      FailedMount        MountVolume.SetUp failed for volume \"registry\" : hostPath type "
           "check failed: /srv/shared/dms/registry is not a directory\n"
           "dms-registry-6d9f-xyz   <none>   FailedScheduling   0/3 nodes are available: 3 Insufficient cpu.\n"
           "other-pod-1             cp1      FailedMount        unrelated\n")

# 감지 traefik X 의 사유(install-detect.py 의 실제 문구 모양) — S1·S8 의 멈춤 줄이 그대로 싣는다(2026-11-16 설계 D6 「사유 그대로」).
_NO_TRAEFIK = ("IngressClass traefik 없음(있는 IngressClass: nginx(k8s.io/ingress-nginx)) — DMS 는 Traefik 을 설치하지 않는다. "
               "클러스터 운영자에게 요청하거나 values.env INGRESS_CLASS 를 Traefik 의 IngressClass 이름으로")

# (id, 시작 단계, 시나리오, 세계 덮어쓰기, env, rc, 그 단계 판정, 출력에 있어야 할 말, 적용되면 안 되는 층(렌더 디렉터리 기준))
STOPS = [
    ("S2-key-missing", "S2", {}, {"secret_data": "DMS_DATABASE_URL=x\nDMS_SHARED_TOKEN=x\nDMS_SESSION_SECRET=x\n"}, {}, 1, "FAIL",
     ["키가 없다: DMS_ADMIN_TOKEN"], []),
    ("S2-placeholder", "S2", {}, {"secret_data": "DMS_DATABASE_URL=x\nDMS_SHARED_TOKEN=CHANGE_ME\nDMS_ADMIN_TOKEN=x\n"
                                                 "DMS_SESSION_SECRET=x\n"}, {}, 1, "FAIL", ["자리표시자"], []),
    ("S2-unreadable", "S2", {}, {"fail": {"go-template": [1, 'Error from server (Forbidden): secrets "dms-secrets" is forbidden']}},
     {}, 4, "UNKNOWN", ["dms-secrets 를 읽지 못했다", "Forbidden"], []),
    ("S3-plan-fail", "S3", {"install-detect.py plan": {"rc": 1}}, {}, {}, 1, "FAIL", ["계획 FAIL"], ["platform/priorityclass"]),
    ("S4-rollout", "S4", {}, {"fail": {"rollout status deploy/dms-registry": [1, "error: timed out waiting for the condition"]},
                              "events": _EVENTS, "pod_nodes": "cp2 ", "logs": {"deploy/dms-registry": "FAIL: 센티널 없음"}}, {}, 1, "FAIL",
     ["마스터 cp2 에 공용 디렉터리 없음", "hostPath type check failed", "0/3 nodes are available", "init: FAIL: 센티널 없음",
      "ImagePullBackOff", "S0-5 반입"], []),
    ("S4-v2-not-200", "S4", {}, {}, {"FAKE_CURL_V2": "401"}, 1, "FAIL", ["/v2/ 가 200 이 아니다(HTTP 401)"], []),
    ("S6-pull-fail", "S6", {"pull-probe.py": {"rc": 1}}, {}, {}, 1, "FAIL", ["pull 프로브"], []),
    # 2026-11-16(설계 D6): Traefik 이 없으면(감지 X — 감지 FAIL) DMS Ingress 를 적용하기 전에 멈추고 감지 사유를 그대로 싣는다
    ("S8-traefik-x", "S8", {"install-detect.py detect": {"rc": 1}, "detect": {"traefik": "X stop 0 FAIL"},
                            "detect_reason": {"traefik": _NO_TRAEFIK}}, {}, {}, 1, "FAIL",
     ["감지 FAIL — traefik(S8 X stop)", "traefik: IngressClass traefik 없음", "Traefik 을 설치하지 않는다"], ["platform/ingress"]),
    # 감지 rc 와 상관없이 traefik action 이 stop 이면 S8 이 SSA 전에 멈춘다(방어 — 사유 그대로)
    ("S8-traefik-stop", "S8", {"detect": {"traefik": "X stop 0 FAIL"}, "detect_reason": {"traefik": _NO_TRAEFIK}}, {}, {}, 1, "FAIL",
     ["Traefik 판정 X — IngressClass traefik 없음", "rke2-traefik", "--stage S8"], ["platform/ingress"]),
    # Ingress 를 적용한 뒤 Traefik 경유가 FAIL(404·기본 인증서·5xx)이면 멈춘다 — 고칠 곳(class·entrypoint·tls 시크릿)을 함께
    ("S8-probe-fail", "S8", {"ingress-probe.sh": {"rc": 1}}, {}, {}, 1, "FAIL",
     ["Traefik 경유 FAIL", "TRAEFIK DEFAULT CERT", "router.entrypoints", "NODE cp1 FAIL"], []),
    ("S9-webhook", "S9", {}, {"fail": {"--dry-run=server -k": [1, _WEBHOOK]}}, {"WEBHOOK_RETRIES": "2"}, 1, "FAIL",
     ["failed calling webhook", "9443"], []),
    ("S9-dry-run", "S9", {}, {"fail": {"--dry-run=server -k": [1, 'The Cluster "dms-pg" is invalid: spec.instances: Invalid value']}},
     {}, 1, "FAIL", ["Cluster CR server dry-run 실패(위 오류)", "spec.instances"], []),
    # DMS 소유 CNPG 를 적용하지 않는 재실행(D= none)도 오퍼레이터 Ready 를 읽기로 본다 — 앞선 실행이 rollout 에서 멈춘 경우(⑦ 리뷰 1)
    ("S9-cnpg-not-ready", "S9", {}, {"fail": {"rollout status deploy/cnpg-controller-manager": [1, "error: timed out"]}}, {}, 1, "FAIL",
     ["CNPG 오퍼레이터(DMS 설치)가 Ready 가 아니다", "--only S9 --upgrade-addon cnpg"], []),
    ("S9b-vcjob", "S9b", {"install-detect.py vcjob": {"rc": 1}}, {}, {}, 1, "FAIL", ["vcjob server dry-run"], []),
    ("S10-pv-check", "S10", {"pg-path-probe.py pv-check": {"rc": 1}}, {}, {}, 1, "FAIL", ["pv-check"],
     ["platform/db-volumes", "platform/db-cluster", "platform/db-backup"]),
    ("S10-precheck", "S10", {"pg-path-probe.py precheck": {"rc": 1}}, {}, {}, 1, "FAIL", ["precheck"],
     ["platform/db-cluster", "platform/db-backup"]),
    ("S10-contrast", "S10", {"pg-path-probe.py contrast": {"rc": 1}}, {}, {}, 1, "FAIL", ["경로 대조"], ["platform/db-backup"]),
    ("S11-migrate", "S11", {}, {"migrate_state": "Failed", "logs": {"job/dms-migrate": "psycopg.OperationalError: connection refused"}},
     {}, 1, "FAIL", ["migrate 실패", "psycopg.OperationalError"], []),
    ("S11-guard-context", "S11", {"guard-images.sh": {"rc": 4}}, {}, {}, 2, "FAIL", ["가드 거부(컨텍스트)"], ["app"]),
    ("S11-guard-hostpath", "S11", {"guard-images.sh": {"rc": 5}}, {}, {}, 1, "FAIL", ["ALLOW_HOSTPATH_CHANGE"], ["app"]),
    # 에이전트 DaemonSet 롤아웃이 노드 비례 대기(기본 2노드 × 150초 = 300초) 안에 끝나지 않으면 멈추고, 더 기다리게 다시 돌 명령을 싣는다(2026-11-17)
    ("S11-agent-rollout", "S11", {}, {"fail": {"rollout status ds/dms-agent": [1, "error: timed out waiting for the condition"]}}, {}, 1,
     "FAIL", ["ds/dms-agent rollout 시간 초과(대기 상한 300초: 노드 2대", "롤링은 클러스터에서 계속된다", "ROLLOUT_TIMEOUT_PER_NODE=300"], []),
]


@pytest.mark.parametrize("case", STOPS, ids=[c[0] for c in STOPS])
def test_each_stage_stops_on_its_failure_with_the_reason(rig, case):
    _id, start, scenario, over, env, rc, verdict, needles, not_applied = case
    rig.world(installed_world(**over))
    rig.scenario(scenario)
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--stage", start, **env)
    assert r.returncode == rc, r.all
    assert stages(r) == [(start, verdict)], r.all                                  # 다음 단계는 돌지 않는다
    assert r.stdout.strip().splitlines()[-1] == "RESULT: %s" % verdict
    for needle in needles:
        assert needle in r.all, (needle, r.all)
    applied = [p.split("/.rendered/testbed-k8s/")[-1] for p in rig.world().get("applied", [])]
    for layer in not_applied:
        assert layer not in applied, (layer, applied)
    if _id == "S9-webhook":
        assert len([c for c in cluster_calls(rig) if "--dry-run=server -k" in c]) == 2   # 웹훅 인증서가 늦을 수 있어 다시(WEBHOOK_RETRIES)
    if _id == "S9-dry-run":
        assert len([c for c in cluster_calls(rig) if "--dry-run=server -k" in c]) == 1   # 웹훅이 아닌 오류는 다시 하지 않는다
    if _id.startswith("S8-traefik"):
        assert rig.helper_calls("ingress-probe.sh") == []                         # 입구 확인까지 가지 않는다
    if _id == "S8-probe-fail":
        assert "platform/ingress" in [p.split("/.rendered/testbed-k8s/")[-1] for p in rig.world()["applied"]]   # 적용 뒤의 판정
    if _id == "S10-contrast":
        assert rig.world().get("created_jobs") is None                             # 첫 덤프도 없다
    if _id.startswith("S2-"):
        assert "check" not in [a[-1] for a in rig.helper_calls("pg-secrets.py")]   # URL 대조까지 가지 않는다
        assert "4키·자리표시자 없음" not in r.stdout


def test_migrate_job_is_deleted_before_the_app_apply(rig):
    rig.world(installed_world(jobs={"dms-migrate": "Complete"}))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r.returncode == 0, r.all
    calls = cluster_calls(rig)
    i_del = next(i for i, c in enumerate(calls) if "delete job dms-migrate" in c)
    i_app = next(i for i, c in enumerate(calls) if c.endswith("/app") and " apply " in f" {c} ")
    assert i_del < i_app                                                            # Job spec 은 바꿀 수 없다 — 지우고 다시 만든다


def test_s10_prechecks_run_before_the_layers_they_guard(rig):
    # 설계 S10 세부: 사전 검사는 Cluster 를 만들기 **전에**(마운트 빠진 노드의 26:26·센티널을 PG 가 쓰기 전에), 값 대조(pv-check)는 db-volumes
    # SSA 전에(SSA 가 Bound PV 의 용량·SC 를 조용히 바꾼다), 경로 대조는 Cluster 뒤·db-backup 전에(2026-11-03 ⑦ 리뷰 1 — 변이 M02 가 살았다).
    rig.world(fresh_world(ns=["dms"], secrets={"dms/dms-pg-app": {}}))
    rig.scenario({"detect": dict(FRESH_DETECT)})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S10")
    assert r.returncode == 0, r.all
    seen = {}
    for h in rig.helpers():
        if h["name"] == "pg-path-probe.py":
            seen[h["argv"][h["argv"].index("--mode") + 1]] = [p.split("/.rendered/testbed-k8s/")[-1] for p in h["applied"]]
    assert list(seen) == ["pv-check", "precheck", "contrast"]
    assert "platform/db-volumes" not in seen["pv-check"]
    assert "platform/db-volumes" in seen["precheck"] and "platform/db-cluster" not in seen["precheck"]
    assert "platform/db-cluster" in seen["contrast"] and "platform/db-backup" not in seen["contrast"]
    assert "platform/db-backup" in [p.split("/.rendered/testbed-k8s/")[-1] for p in rig.world()["applied"]]


# --- 재개 안내 · 플래그 · env(2026-11-03 ⑦ 리뷰 1) --------------------------------------------------------------------------------

def test_pause_resume_command_keeps_the_upgrade_flags_and_env(rig):
    # 재개 명령에서 --upgrade-addon 이 빠지면 재개한 S9 가 업그레이드도 직전 덤프도 없이 RESULT WARN·rc 0 으로 끝났다.
    rig.world(fresh_world())
    rig.scenario({"detect": dict(FRESH_DETECT, cnpg="D< upgrade 1 PASS"), "images-lock.py compare-registry": {"rc": 1},
                  "pg-secrets.py init-secrets": {"add_secrets": ["dms/dms-secrets"]},
                  "pg-secrets.py ensure-app": {"add_secrets": ["dms/dms-pg-app"]}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--upgrade-addon", "cnpg", "--adopt", "registry",
                ADDON_INSTALL="never", SELINUX_PROBE_IMAGE="reg.example/cilium:v1")
    assert r.returncode == 10, r.all
    want = ("ADDON_INSTALL=never SELINUX_PROBE_IMAGE=reg.example/cilium:v1 sh deploy/install.sh --context known --site testbed-k8s "
            "--stage S5 --upgrade-addon cnpg --adopt registry")
    assert want in r.stdout, r.stdout


def test_unknown_resume_command_keeps_the_flags(rig):
    rig.world(installed_world())
    rig.scenario({"images-lock.py compare-registry": {"rc": 4}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5", "--upgrade-addon", "cnpg")
    assert r.returncode == 4
    assert "sh deploy/install.sh --context known --site testbed-k8s --stage S5 --upgrade-addon cnpg" in r.all, r.all


def test_env_dms_ns_never_reaches_the_helpers(rig):
    # 옛 install.sh 의 DMS_NS 가 셸에 남아 있으면 감지가 엉뚱한 ns 를 봤다(Cluster 없음 → A → major 업그레이드 차단을 건너뜀).
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S1,S3,S9b", DMS_NS="dms-old")
    assert r.returncode == 0, r.all
    assert "DMS_NS=dms-old 는 무시한다" in r.stderr
    det = rig.helper_calls("install-detect.py")
    assert len(det) == 3 and all(a[a.index("--namespace") + 1] == "dms" for a in det), det
    assert all(h["dms_ns"] is None for h in rig.helpers())


def test_cnpg_upgrade_without_a_cluster_opens_the_guard_but_skips_the_dump(rig):
    rig.world(installed_world(cluster=None))
    rig.scenario({"detect": {"cnpg": "D< upgrade 1 PASS"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S9", "--upgrade-addon", "cnpg")
    assert r.returncode == 0, r.all
    g = [a for a in rig.helper_calls("guard-images.sh") if a[0].endswith("addons/cnpg")]
    assert g and g[0][1:] == ["--context", "known", "--allow-image-change"], g
    assert rig.world().get("created_jobs") is None                                 # Cluster 가 없으면 직전 덤프 없음


@pytest.mark.parametrize("det, flags, guarded, allow, applied", [
    ("D< upgrade 1 PASS", ["--upgrade-addon", "registry"], True, True, True),   # 의도한 교체 — 이 층에서만 가드를 연다
    ("D< keep 0 WARN", [], False, False, False),                                # 적용하지 않을 층 때문에 멈추지 않는다
    ("D= reapply 1 PASS", [], True, False, True),
])
def test_s4_guards_the_registry_layer_only_when_it_applies_it(rig, det, flags, guarded, allow, applied):
    rig.world(installed_world())
    rig.scenario({"detect": {"registry": det}, "guard-images.sh": {"rc": 0 if guarded else 3}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S4", *flags)
    assert r.returncode == 0, r.all
    g = [a for a in rig.helper_calls("guard-images.sh") if a[0].endswith("platform/registry")]
    assert bool(g) is guarded, g
    if guarded:
        assert ("--allow-image-change" in g[0]) is allow
    assert bool([c for c in mutations(rig) if c.endswith("platform/registry")]) is applied
    if allow:
        assert "99-dms-pinned.conf" in r.stdout                                    # 업그레이드 순서(설계 7-6)를 같이 보인다


def test_adopt_db_dry_runs_the_cluster_cr_with_force_conflicts(rig):
    rig.world(installed_world())
    rig.scenario({"detect": {"db": "P adopt 1 WARN"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S9,S10", "--adopt", "db")
    assert r.returncode == 0, r.all
    dry = [c for c in cluster_calls(rig) if "--dry-run=server" in c and c.endswith("platform/db-cluster")]
    ssa = [c for c in mutations(rig) if c.endswith("platform/db-cluster")]
    assert dry and "--force-conflicts" in dry[0] and ssa and "--force-conflicts" in ssa[0], (dry, ssa)


# --- T9 고침(2026-11-03 — 라이브 테스트베드·일회용 k3s 실증에서 나온 것) -------------------------------------------------------------

_CONFLICT_1 = ('error: Apply failed with 1 conflict: conflict with "kubectl-edit" using networking.k8s.io/v1: .spec.rules\n'
               'Please review the fields above--they currently have other managers. Here\n'
               'are the ways you can resolve this warning:\n'
               '* If you intend to manage all of these fields, please re-run the apply\n'
               '  command with the `--force-conflicts` flag.')
_CONFLICT_2 = ('error: Apply failed with 2 conflicts: conflicts with "kubectl-patch" using networking.k8s.io/v1:\n'
               '- .spec.rules\nconflicts with "helm" using networking.k8s.io/v1:\n- .metadata.labels.team\n'
               'Please review the fields above--they currently have other managers.')


@pytest.mark.parametrize("stderr, managers", [(_CONFLICT_1, "kubectl-edit"), (_CONFLICT_2, "helm, kubectl-patch")])
def test_ssa_conflict_on_a_dms_owned_layer_names_the_managers_not_adopt(rig, stderr, managers):
    """T9: DMS 소유(D=) 층의 SSA 충돌에도 「채택은 --adopt 로만」이라 했다 — --adopt 는 감지 P 에만 듣는다(install-detect decide). 충돌한 field
    manager 이름과 「손 수정이면 되돌리거나 --force-conflicts 로 덮어쓴다」(그 층 경로·--context 를 단 명령)를 보인다."""
    rig.world(installed_world(fail={"--field-manager=dms-install -k": [1, stderr]}))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8")
    assert r.returncode == 1 and stages(r) == [("S8", "FAIL")], r.all
    line = next(ln for ln in r.stderr.splitlines() if "[FAIL] platform/ingress SSA 실패" in ln)
    assert f"field manager({managers})" in line and "감지 D= reapply" in line, line
    layer = rig.deploy / ".rendered" / "testbed-k8s" / "platform" / "ingress"
    assert f"kubectl --context known apply --server-side --field-manager=dms-install --force-conflicts -k {layer}" in line, line
    assert "--adopt 는 감지 P 에만" in line and "채택은 --adopt" not in line, line
    assert "다시: sh deploy/install.sh --context known --site testbed-k8s --stage S8" in line, line
    assert not [c for c in mutations(rig) if "--force-conflicts" in c]                # 덮어쓰기는 운영자가 고른다 — 설치기는 하지 않는다


def test_detection_warn_names_the_item_and_counts_in_the_stage_that_owns_it(rig):
    """T9: 감지는 처음 부른 단계에서 한 번 돈다 — `--only S9` 에서 S8 몫 항목의 U 가 「STAGE: S9 WARN」이었다(일회용 k3s C1b 실측 — 그때는
    envoy-gateway, 2026-11-16 부터는 traefik). 줄에 항목 이름을 싣고, 그 항목의 단계가 센다(뒤에 돌 단계면 그 단계에서, 이번 실행에 없는
    단계면 RESULT 에만)."""
    rig.world(installed_world())
    rig.scenario({"install-detect.py detect": {"rc": 3}, "detect": {"traefik": "U verify 0 WARN"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S9")
    assert r.returncode == 0 and stages(r) == [("S9", "PASS")], r.all
    assert r.stdout.strip().splitlines()[-1] == "RESULT: WARN"
    assert "[WARN] 감지 WARN — traefik(S8 U verify) — S8 는 이번 실행에 없다" in r.stdout, r.stdout

    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5,S8")
    assert r.returncode == 0 and stages(r) == [("S5", "PASS"), ("S8", "WARN")], r.all
    s5, s8 = r.stdout.split("== S8 ")
    assert "[INFO] 감지 WARN — traefik(S8 U verify) — S8 의 판정으로 센다" in s5 and "[WARN]" not in s5, s5
    assert "[WARN] 감지 WARN — traefik(S8 U verify)(감지는 S5 에서" in s8, s8
    assert rig.helper_calls("ingress-probe.sh")                                     # U 의 최종 판정은 S8 의 ingress-probe

    # 지금 단계의 항목이면 지금 단계가, S1(preflight·감지)이면 표 전체가 S1 의 판정이다
    rig.scenario({"install-detect.py detect": {"rc": 3}, "detect": {"cnpg": "D< keep 0 WARN", "traefik": "U verify 0 WARN"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S9")
    assert stages(r) == [("S9", "WARN")] and "[WARN] 감지 WARN — cnpg(S9 D< keep)(위 표" in r.stdout, r.all
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--plan")
    assert ("S1", "WARN") in stages(r), r.all
    s1 = r.stdout.split("== S2 ")[0]
    assert "감지 WARN — traefik(S8 U verify)" in s1 and "감지 WARN — cnpg(S9 D< keep)" in s1, s1


def test_detection_fail_line_names_the_items(rig):
    rig.world(installed_world())
    rig.scenario({"install-detect.py detect": {"rc": 1}, "detect": {"ingress": "P stop 0 FAIL", "priorityclass": "X stop 0 FAIL"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S1")
    assert r.returncode == 1 and stages(r) == [("S1", "FAIL")], r.all
    assert "[FAIL] 감지 FAIL — priorityclass(S4 X stop), ingress(S8 P stop) — 위 표의" in r.stderr, r.stderr
    assert "traefik:" not in r.stderr                                               # 사유를 싣는 것은 traefik 이 FAIL 일 때만


def test_detection_fail_for_a_missing_traefik_carries_the_reason_at_s1(rig):
    # 2026-11-16: DMS 는 Traefik 을 설치하지 않는다 — 표를 뒤지지 않아도 누구에게 갈지(운영자·INGRESS_CLASS) 알게 S1 줄에 사유를 싣는다.
    rig.world(installed_world())
    rig.scenario({"install-detect.py detect": {"rc": 1}, "detect": {"traefik": "X stop 0 FAIL"},
                  "detect_reason": {"traefik": _NO_TRAEFIK}})
    r = rig.run("--context", "known", "--site", "testbed-k8s")
    assert r.returncode == 1 and stages(r) == [("S1", "FAIL")], r.all
    assert "[FAIL] 감지 FAIL — traefik(S8 X stop) — 위 표의" in r.stderr and "traefik: " + _NO_TRAEFIK in r.stderr, r.stderr
    assert mutations(rig) == []


def test_plan_secret_read_failure_is_unknown_and_never_printed_ok(rig):
    rig.world(installed_world(fail={"go-template": [1, 'Error from server (Forbidden): secrets "dms-secrets" is forbidden']}))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--plan")
    assert r.returncode == 4 and ("S2", "UNKNOWN") in stages(r) and ("S3", "PASS") in stages(r), r.all
    assert "4키·자리표시자 없음" not in r.stdout and "키가 없다" not in r.all
    rig.world(installed_world(secret_data="DMS_DATABASE_URL=x\n"))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--plan")
    assert r.returncode == 1 and "키가 없다" in r.all and "4키·자리표시자 없음" not in r.stdout


def test_s2b_without_cilium_points_to_the_installer_env(rig):
    rig.world(installed_world())
    rig.scenario({"selinux-probe.py": {"rc": 2, "out": "selinux-probe: Cilium agent DS 가 없다 — 셸 포함 이미지를 --image 로 준다"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S2b")
    assert r.returncode == 2, r.all
    assert "SELINUX_PROBE_IMAGE=<ref> sh deploy/install.sh --context known --site testbed-k8s --stage S2b" in r.all


@pytest.mark.parametrize("images, want", [
    (APP, "REGISTRY=10.96.0.50:5000 TAG=d7 ./deploy/docker/build-and-push.sh"),
    (["10.96.0.50:5000/dms:d7", "10.96.0.50:5000/dms-agent:d8", "10.96.0.50:5000/dms-mpifileutils:d7"], "세 태그가 다르다"),
])
def test_s5_shows_the_real_bootstrap_tag(rig, images, want):
    rig.world(installed_world(app_images=images))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5", FAKE_CURL_404="dms:d7")
    assert r.returncode == 1 and want in r.stdout, r.stdout
    assert "TAG=<dN>" not in r.stdout


# --- S12 · S13 ----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("env, extra", [({}, []), ({"VERIFY_NO_PROBES": "1"}, ["--no-probes"])])
def test_s12_runs_verify_with_the_rendered_site(rig, env, extra):
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S12", **env)
    assert r.returncode == 0 and stages(r) == [("S12", "PASS")], r.all
    v = rig.helper_calls("verify.sh")
    assert len(v) == 1 and v[0][:3] == ["--context", "known", "--rendered"] and v[0][3].endswith("/.rendered/testbed-k8s")
    assert v[0][4:] == extra


def test_s12_failure_still_prints_the_s13_checklist(rig):
    rig.world(installed_world())
    rig.scenario({"verify.sh": {"rc": 1, "out": "  [FAIL] readyz 실패"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--stage", "S12")
    assert r.returncode == 1 and stages(r) == [("S12", "FAIL")], r.all
    assert "사후 체크리스트" in r.stdout and "Avi VS-443" in r.stdout and "--only S12" in r.all


def test_s13_checklist_bootstraps_the_first_admin_without_printing_the_token(rig):
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S13")
    assert r.returncode == 0, r.all
    out = r.stdout
    assert "port-forward svc/dms-api 18080:http" in out and "/api/admin/accounts" in out and "-H @\"$H\"" in out
    assert "jsonpath='{.data.DMS_ADMIN_TOKEN}' | base64 -d | sed 's/^/x-admin-token: /' > \"$H\"" in out   # 파일로만(출력·argv 없음)
    assert "<LOCAL_ADMIN>" in out and "read -r PW" in out
    assert not [c for c in cluster_calls(rig) if "secret" in c]                     # 체크리스트는 출력만 — 시크릿을 읽지 않는다


# --- 리뷰 2(2026-11-03 ⑦): --plan 의 다음 명령 · 도우미 WARN · 가드 안내 · S5 출력 · 0열 RESULT · --help ---------------------------------

def _no_stage_resume(r):
    # --plan 은 읽기만 한다 — 「확인한 뒤」·「다시」 줄이 S~S13 을 적용하는 `--stage` 를 권하면 안 된다(설치를 돌리게 된다).
    assert "--stage" not in r.all, r.all


@pytest.mark.parametrize("case", ["secret-unreadable", "detect-unknown", "volcano-A"])
def test_plan_never_points_to_a_mutating_stage_command(rig, case):
    if case == "secret-unreadable":
        rig.world(installed_world(fail={"go-template": [1, 'Error from server (Forbidden): secrets "dms-secrets" is forbidden']}))
        want_rc = 4
    elif case == "detect-unknown":
        rig.world(installed_world())
        rig.scenario({"install-detect.py detect": {"rc": 4}})
        want_rc = 4
    else:
        rig.world(installed_world())
        rig.scenario({"detect": {"volcano": "A install 1 PASS"}})
        want_rc = 1
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--plan", "--adopt", "cnpg", ADDON_INSTALL="never")
    assert r.returncode == want_rc, r.all
    _no_stage_resume(r)
    assert [s for s, _ in stages(r)] == ["S1", "S2", "S3"]                          # 계획은 끝까지 보인다
    assert ("S3", "PASS") in stages(r)                                              # dry-run 이 PASS 면 S3 는 PASS
    again = "ADDON_INSTALL=never sh deploy/install.sh --context known --site testbed-k8s --plan --adopt cnpg"
    assert "위 FAIL·모름을 해소한 뒤 계획부터 다시: " + again in r.stdout, r.stdout
    assert "실제 설치:" not in r.stdout
    if case == "volcano-A":
        assert r.all.count("렌더에 addons/volcano 층이 없다") == 1                   # S1 이 본 게이트를 S3 가 다시 부르지 않는다
    assert mutations(rig) == []


def test_plan_end_line_keeps_the_flags_and_env_of_the_plan(rig):
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--plan", "--adopt", "cnpg", ADDON_INSTALL="never",
                VALUES_ENV="/srv/site/values.env")
    assert r.returncode == 0, r.all
    want = ("실제 설치: ADDON_INSTALL=never VALUES_ENV=/srv/site/values.env sh deploy/install.sh --context known --site testbed-k8s "
            "--adopt cnpg")
    assert want in r.stdout, r.stdout


def test_volcano_layer_gate_still_stops_s3_alone(rig):
    rig.world(installed_world())
    rig.scenario({"detect": {"volcano": "A install 1 PASS"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S3")
    assert r.returncode == 1 and stages(r) == [("S3", "FAIL")] and "addons/volcano" in r.all, r.all


_PF_WARN = ("== 5. 공용 디렉터리 · 레지스트리 값 (render.env) ==\n"
            "  [WARN] REGISTRY_CLUSTER_IP 10.96.5.0 가 ServiceCIDR 10.96.0.0/12 안이지만 하단 정적 대역 밖\n"
            "    WARN 들여 쓴 하위 줄은 세지 않는다\n"
            "== 요약 ==\n  PASS 10 · WARN 1 · FAIL 0\n  => 배포 가능하나 WARN 항목을 확인/조정 권장")


def test_preflight_warn_makes_s1_and_the_result_warn(rig):
    rig.world(installed_world())
    rig.scenario({"preflight-cluster.sh": {"rc": 0, "out": _PF_WARN}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S1")
    assert r.returncode == 0 and stages(r) == [("S1", "WARN")], r.all
    assert r.stdout.strip().splitlines()[-1] == "RESULT: WARN"
    assert "preflight WARN 1건" in r.stdout
    assert "      [WARN] REGISTRY_CLUSTER_IP 10.96.5.0" in r.stdout                  # 도우미 줄은 4칸 들여 쓴다
    rig.scenario({})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S1")
    assert r.returncode == 0 and stages(r) == [("S1", "PASS")], r.all


def test_preflight_warn_makes_the_plan_result_warn(rig):
    # dmsk8s --plan 실측: preflight 「WARN 1」(control-plane 1대)인데 RESULT PASS 였다.
    rig.world(installed_world())
    rig.scenario({"preflight-cluster.sh": {"rc": 0, "out": "  [WARN] control-plane 노드 1대 — prod 는 3대"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--plan")
    assert r.returncode == 0 and ("S1", "WARN") in stages(r), r.all
    assert r.stdout.strip().splitlines()[-1] == "RESULT: WARN"


def test_verify_warn_makes_s12_and_the_result_warn(rig):
    rig.world(installed_world())
    rig.scenario({"verify.sh": {"rc": 0, "out": "  [PASS] readyz(서비스 프록시) 200\n"
                                                "  [WARN] VIP 경유 readyz 응답 없음(000) — Avi VS-443 미개통일 수 있다\n"
                                                "  [WARN] Available 여분 PV 0개\n"
                                                "\n== 요약 ==  PASS=12  WARN=2  FAIL=0"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S12")
    assert r.returncode == 0 and stages(r) == [("S12", "WARN")], r.all
    assert "verify WARN 2건" in r.stdout and r.stdout.strip().splitlines()[-1] == "RESULT: WARN"


def test_s12_resume_line_keeps_the_verify_env(rig):
    # 재개 줄에서 CACERT 가 빠지면 VIP readyz 가 TLS 실패(000)로 WARN — 입구 문제를 「Avi 미개통」으로 읽게 했다.
    rig.world(installed_world())
    rig.scenario({"verify.sh": {"rc": 1, "out": "  [FAIL] Ingress dms/dms-portal-traefik 없음(S8)"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S12", CACERT="/etc/pki/corp-ca.pem",
                PORTAL_DOMAIN="dms.corp.example", PORTAL_VIP="10.0.0.9", VERIFY_NO_PROBES="1")
    assert r.returncode == 1, r.all
    want = ("고친 뒤: CACERT=/etc/pki/corp-ca.pem PORTAL_DOMAIN=dms.corp.example PORTAL_VIP=10.0.0.9 VERIFY_NO_PROBES=1 "
            "sh deploy/install.sh --context known --site testbed-k8s --only S12")
    assert want in r.all, r.all
    assert "CACERT=<사내CA>" not in r.stdout                                      # S13 의 VIP 검증 줄도 준 CACERT 를 그대로(자리표시자와 겹치지 않게)


def test_addon_guard_refusal_points_to_the_layer_flag_not_the_global_switch(rig):
    # 전역 ALLOW_IMAGE_CHANGE=1 은 _envp 로 이후 재개 줄에 실려 S11 의 앱 가드(포탈 릴리스 되돌림 방지)까지 연다.
    rig.world(installed_world())
    rig.scenario({"detect": {"cnpg": "D= reapply 1 PASS"}, "guard-images.sh": {"rc": 3}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S9", "--adopt", "db")
    assert r.returncode == 1 and stages(r) == [("S9", "FAIL")], r.all
    assert "--only S9 --adopt db --upgrade-addon cnpg" in r.all, r.all
    assert "S11 의 앱 가드까지" in r.all and "ALLOW_IMAGE_CHANGE=1 로 다시" not in r.all
    assert not [c for c in mutations(rig) if "addons/cnpg" in c]


def test_app_guard_refusal_keeps_the_app_advice(rig):
    rig.world(installed_world())
    rig.scenario({"guard-images.sh": {"rc": 3}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11")
    assert r.returncode == 1 and "DMS_TAG·DMS_AGENT_TAG·MFU_TAG" in r.all and "'live'" in r.all, r.all
    assert "--upgrade-addon" not in r.all and "다시 릴리스한" not in r.all


@pytest.mark.parametrize("stage, item, layer, det_key", [
    ("S9", "cnpg", "addons/cnpg", "cnpg"),
    ("S4", "registry", "platform/registry", "registry"),
])
def test_upgrade_addon_reapply_opens_only_that_layer_guard(rig, stage, item, layer, det_key):
    # 같은 버전에서 lock digest 만 바뀐 D= 를 --upgrade-addon 으로 다시 적용하면 감지 action 은 reapply 다 — 그것도 의도한 교체다.
    rig.world(installed_world())
    rig.scenario({"detect": {det_key: "D= reapply 1 PASS"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", stage, "--upgrade-addon", item)
    assert r.returncode == 0, r.all
    g = [a for a in rig.helper_calls("guard-images.sh") if a[0].endswith(layer)]
    assert g and "--allow-image-change" in g[0], g
    # 플래그 없이 reapply 인 층(레지스트리 — 매번 reapply)은 가드를 열지 않는다
    rig.reset_logs()
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", stage)
    g = [a for a in rig.helper_calls("guard-images.sh") if a[0].endswith(layer)]
    assert all("--allow-image-change" not in a for a in g), g


def test_s5_with_the_lock_in_place_shows_only_the_dms_images(rig):
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5", FAKE_CURL_404="dms-agent:d7")
    assert r.returncode == 1, r.all
    assert rig.helper_calls("push-images.sh") == [] and "skopeo copy --preserve-digests docker://src" not in r.stdout
    assert "lock 이미지는 모두 10.96.0.50:5000 에 lock digest 로 있다" in r.stdout
    assert "같은 커밋의 DMS 저장소 루트에서" in r.stdout and "dms-agent:d7(HTTP 404)" in r.all


def test_external_tls_registry_push_and_compare_use_tls(rig):
    ext = ["reg.example:5000/dms:d7", "reg.example:5000/dms-agent:d7", "reg.example:5000/dms-mpifileutils:d7"]
    w = installed_world(app_images=ext, api_image=ext[0])
    rig.world(w)
    rig.scenario({"detect": {"registry": "- skip 0 INFO"}, "images-lock.py compare-registry": {"rc": 1}})
    env = {"FAKE_RMODE": "external", "FAKE_RCIP": "", "FAKE_REGISTRY": "reg.example:5000", "FAKE_ADDON_REGISTRY": "reg.example:5000",
           "FAKE_TLS": "true"}
    r = rig.run("--context", "known", "--only", "S5", FAKE_CURL_404="dms:d7", **env)
    assert r.returncode == 1, r.all
    cr = rig.helper_calls("images-lock.py")[0]
    assert cr[:3] == ["compare-registry", "--registry-url", "https://reg.example:5000"]
    push = rig.helper_calls("push-images.sh")[0]
    assert push[:2] == ["--registry", "reg.example:5000"] and push[push.index("--dest-tls-verify") + 1] == "true", push
    assert "--dest-tls-verify=true docker://<옛 레지스트리>" in r.stdout
    # 평문(기본)·클러스터 내 레지스트리는 --dest-tls-verify 를 싣지 않는다(push-images.sh 기본 false)
    rig.reset_logs()
    r = rig.run("--context", "known", "--only", "S5", **dict(env, FAKE_TLS="false"))
    assert "--dest-tls-verify" not in rig.helper_calls("push-images.sh")[0]
    assert rig.helper_calls("images-lock.py")[0][2] == "http://reg.example:5000"


def test_only_the_installer_writes_result_at_column_0(rig):
    rig.world(installed_world())
    loud = {"out": "== 도우미 ==\nRESULT: WARN\nPASS: 도우미 줄"}
    rig.scenario({n: dict(loud) for n in ("images-lock.py", "pull-probe.py", "shared-storage-probe.py", "pg-path-probe.py",
                                          "selinux-probe.py", "pg-secrets.py")})
    r = rig.run("--context", "known", "--site", "testbed-k8s")
    assert r.returncode == 0, r.all
    col0 = [ln for ln in r.stdout.splitlines() if ln.startswith(("RESULT:", "DETECT:", "PLAN:", "PASS:", "== 도우미"))]
    assert col0 == ["RESULT: PASS"], col0
    assert "    RESULT: WARN" in r.stdout                                                # 도우미 줄은 들여 써서 그대로 보인다


def test_help_shows_the_header_and_exits_0(rig):
    r = rig.run("--help")
    assert r.returncode == 0, r.all
    for needle in ("--upgrade-addon", "ADDON_INSTALL", "SELINUX_PROBE_IMAGE", "VERIFY_NO_PROBES", "10 PAUSE", "S9b", "ROLLOUT_TIMEOUT_PER_NODE"):
        assert needle in r.stdout, needle
    assert not r.stdout.startswith("#!") and "\n# " not in r.stdout                  # 주석 기호를 떼어 보인다
    assert rig.kube() == [] and rig.helpers() == []
    r = rig.run("--context", "known", "--bogus")
    assert r.returncode == 2 and "sh deploy/install.sh --help" in r.stderr


# --- 정적 ------------------------------------------------------------------------------------------------------------------------

def _code(path):
    return "\n".join(ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))


def test_installer_is_posix_sh():
    dash = shutil.which("dash") or "sh"
    for name in ("install.sh", "preflight-cluster.sh", "verify.sh", "ingress-probe.sh", "push-images.sh"):
        r = subprocess.run([dash, "-n", str(DEPLOY / name)], capture_output=True, text=True)
        assert r.returncode == 0, (name, r.stderr)


def test_old_ingress_gates_and_host_push_are_gone():
    # 원래 뜻(2026-11-03 ⑦): MetalLB·ingress-nginx 를 설치기의 게이트로 다시 넣지 않는다. 2026-11-16(설계 D7)에 입구가 클러스터의 Traefik
    # (IngressClass traefik)이 되어 「ingressclass」 낱말 자체는 정당하다 — 그 낱말 대신 nginx 클래스·MetalLB 를 막는다. 옛 Envoy 입구
    # (Gateway API·EG·host-net-probe·리스너 포트·hostPort 게이트)도 남기지 않는다.
    code = _code(DEPLOY / "install.sh").lower()
    for gone in ("metallb", "ingress-nginx", "ingressclass nginx", "class nginx", "podman", "docker push", "--dry-run\" ]",
                 "envoy-gateway-system", "gateway.networking.k8s.io", "host-net-probe", "gateway_listen_port", "hostport_gate",
                 "addons/envoy-gateway", "addons/gateway-api", "platform/gateway"):
        assert gone not in code, gone
    assert "PORTAL_TLS_SECRET" in _code(DEPLOY / "install.sh")                  # TLS 게이트는 render.env 의 이름으로
    assert not (DEPLOY / "host-net-probe.sh").exists()


# --- 실제 렌더러와 이어서(옛 install.sh in-cluster 게이트 테스트 — 2026-11-03 ④ 리뷰 2 — 를 S5·S11 로 옮김) ------------------------------

def _prod_values(tmp_path):
    text = (DEPLOY / "overlays" / "prod" / "values.env.example").read_text()
    text = re.sub(r"\bREPLACE_([A-Z_]+)", lambda m: "v-" + m.group(1).lower().replace("_", "-"), text)
    text = re.sub(r"(?m)^SHARED_DIR=\S+", "SHARED_DIR=/v-shared-dir", text)
    text = re.sub(r"(?m)^REGISTRY_CLUSTER_IP=\S+", "REGISTRY_CLUSTER_IP=10.96.0.50", text)
    text = re.sub(r"(?m)^PORTAL_DOMAIN=\S*", "PORTAL_DOMAIN=portal.example", text)      # 호스트 이름 문법 검사(2026-11-16 — 필수)
    path = tmp_path / "prod.values.env"
    path.write_text(text)
    return str(path)


PROD_APP = ["10.96.0.50:5000/dms:v-dms-tag", "10.96.0.50:5000/dms-agent:v-dms-agent-tag",
            "10.96.0.50:5000/dms-mpifileutils:v-mfu-tag"]


def test_real_prod_render_s5_passes_when_every_app_tag_is_in_the_registry(tmp_path):
    rig = Rig(tmp_path, real_render=True)
    rig.world(installed_world(app_images=PROD_APP, api_image=PROD_APP[0]))
    r = rig.run("--context", "known", "--only", "S5", VALUES_ENV=_prod_values(tmp_path))
    assert r.returncode == 0, r.all
    for img in PROD_APP:
        assert "레지스트리에 %s 있음" % img.split("/", 1)[1] in r.stdout
    assert [c for c in cluster_calls(rig) if "port-forward" in c] == ["--context known -n dms port-forward svc/dms-registry :5000"]
    curls = rig.logs["curl"].read_text().splitlines()
    assert len(curls) == 3 and all(" -I " in f" {c} " and "application/vnd.oci.image.manifest.v1+json" in c for c in curls), curls
    cr = rig.helper_calls("images-lock.py")[0]
    assert cr[:3] == ["compare-registry", "--registry-url", "http://127.0.0.1:41234"]
    det = rig.helper_calls("install-detect.py")[0]
    assert det[det.index("--rendered") + 1].endswith("/.rendered/prod")            # 렌더 디렉터리(… /app 이 아니라 사이트)


def test_real_prod_render_stops_before_apply_when_s5_is_missing(tmp_path):
    rig = Rig(tmp_path, real_render=True)
    rig.world(installed_world(app_images=PROD_APP, api_image=PROD_APP[0]))
    r = rig.run("--context", "known", "--only", "S11", VALUES_ENV=_prod_values(tmp_path), FAKE_CURL_404="dms-agent:v-dms-agent-tag")
    assert r.returncode == 1 and "S5 미완" in r.all and "dms-agent:v-dms-agent-tag(HTTP 404)" in r.all, r.all
    assert not [c for c in mutations(rig) if " apply " in f" {c} "]


def test_real_testbed_render_is_pinned_to_dmsk8s(tmp_path):
    rig = Rig(tmp_path, real_render=True)
    rig.world(installed_world(contexts=["known", "dmsk8s"]))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S1")
    assert r.returncode == 2 and "dmsk8s" in r.all                                # 오버레이 kube-context 고정과 다르다
    rig.reset_logs()
    r = rig.run("--context", "dmsk8s", "--site", "testbed-k8s", "--only", "S1")
    assert r.returncode == 0, r.all
    pf = rig.helper_calls("preflight-cluster.sh")[0]
    assert pf[:2] == ["--context", "dmsk8s"] and pf[pf.index("--render-env") + 1].endswith("/.rendered/testbed-k8s/render.env")
    assert_context(rig, "dmsk8s")


# --- S11 digest 고정 유지(2026-12-12) --------------------------------------------------------------------------------------------
# 포탈 릴리스는 이미지를 <태그>@sha256:… 로 고정한다. 렌더는 태그만 알므로 그대로 적용하면 설정만 바꾼 S11 이 고정을 조용히 푼다(뜻하지 않은
# 롤아웃 + 옛 같은 태그를 캐시한 노드는 옛 이미지) — 설치기가 라이브 digest 를 얹는 래퍼(app-pinned)로 적용한다.

DIG_A, DIG_B, DIG_C = ("sha256:" + c * 64 for c in "abc")
S11 = ("--context", "known", "--site", "testbed-k8s", "--only", "S11")


def pinned_world(api=DIG_A, controller=DIG_A, agent=None, **over):
    live = {"dms-api": APP[0], "dms-controller": APP[0], "dms-agent": APP[1]}
    for name, dig in (("dms-api", api), ("dms-controller", controller), ("dms-agent", agent)):
        if dig:
            live[name] += "@" + dig
    return installed_world(**{"live_images": live, "api_image": live["dms-api"], **over})


def wrapper(rig, site="testbed-k8s"):
    return rig.deploy / ".rendered" / site / "app-pinned"


def wrapper_pins(rig):
    """app-pinned 의 patch 를 {(kind, 이름, containers|initContainers, 컨테이너): 이미지} 로."""
    got, kind, name, sec, ctr = {}, None, None, None, None
    for ln in (wrapper(rig) / "kustomization.yaml").read_text().splitlines():
        s = ln.strip()
        if s.startswith("- patch:"):
            kind = name = sec = ctr = None
        elif s.startswith("kind: ") and ln.startswith("      "):
            kind = s[6:]
        elif s.startswith("name: ") and name is None:
            name = s[6:]
        elif s in ("containers:", "initContainers:"):
            sec = s[:-1]
        elif s.startswith("- name: "):
            ctr = s[8:]
        elif s.startswith("image: "):
            got[(kind, name, sec, ctr)] = s[7:].strip('"')
    return got


def test_s11_without_pins_applies_the_plain_render_and_asks_no_digest(rig):
    rig.world(pinned_world(api=None, controller=None))
    r = rig.run(*S11)
    assert r.returncode == 0 and "app-pinned" not in r.all and "digest" not in r.all, r.all
    assert not wrapper(rig).exists()
    assert "sha256:" not in rig.logs["curl"].read_text()
    assert len(rig.logs["curl"].read_text().splitlines()) == 3                     # check_app_images 의 태그 셋뿐 — 종전과 같다


def test_s11_keeps_each_workloads_live_digest(rig):
    # api 와 controller 가 다른 digest(한쪽만 재배포)여도 워크로드마다 자기 라이브 값을 쓴다. migrate Job 은 dms-api 의 digest.
    rig.world(pinned_world(api=DIG_A, controller=DIG_B, agent=DIG_C))
    r = rig.run(*S11, FAKE_DIGESTS=f"dms:d7={DIG_B} dms-agent:d7={DIG_C}")
    assert r.returncode == 0, r.all
    assert wrapper_pins(rig) == {
        ("Deployment", "dms-api", "containers", "api"): f"{APP[0]}@{DIG_A}",
        ("Deployment", "dms-api", "initContainers", "migrate"): f"{APP[0]}@{DIG_A}",
        ("Job", "dms-migrate", "containers", "migrate"): f"{APP[0]}@{DIG_A}",
        ("Deployment", "dms-controller", "containers", "controller"): f"{APP[0]}@{DIG_B}",
        ("Deployment", "dms-controller", "initContainers", "migrate"): f"{APP[0]}@{DIG_B}",
        ("DaemonSet", "dms-agent", "containers", "agent"): f"{APP[1]}@{DIG_C}",
    }
    applies = [c for c in mutations(rig) if " apply " in f" {c} "]
    assert len(applies) == 1 and applies[0].endswith("/app-pinned"), applies
    guard = rig.helper_calls("guard-images.sh")
    assert guard and guard[0][0].endswith("/app-pinned") and guard[0][1:] == ["--context", "known"]
    assert "앱 apply -k" in r.stdout and "app-pinned(client-side)" in r.stdout
    info = [ln for ln in r.stdout.splitlines() if "고정 유지" in ln]
    assert len(info) == 3, r.stdout
    assert "새 빌드를 쓰려면 포탈에서 재배포" in info[0] and info[0].lstrip().startswith("[INFO] dms-api: d7")   # 태그가 다른 digest 로 다시 빌드됨
    assert "재배포" not in info[1] and "재배포" not in info[2], info                  # 레지스트리의 태그 = 고정 digest
    assert rig.world()["jobs"]["dms-migrate"] == "Complete"
    assert_context(rig)
    pids = [int(x) for x in Path(str(rig.world_path) + ".pf-pids").read_text().split()]
    assert pids and not any(Path(f"/proc/{p}").exists() for p in pids)             # port-forward 를 남기지 않는다


def test_s11_pins_only_the_workloads_whose_tag_still_matches(rig):
    # api·controller 의 태그를 올리면서(d7 → d8, ALLOW_IMAGE_CHANGE) 에이전트는 그대로 — 올린 쪽은 렌더 태그로, 에이전트는 고정 유지.
    w = pinned_world(agent=DIG_C)
    w["live_images"].update({"dms-api": f"{APP[0][:-1]}6@{DIG_A}", "dms-controller": f"{APP[0][:-1]}6@{DIG_A}"})
    rig.world(w)
    r = rig.run(*S11, ALLOW_IMAGE_CHANGE="1")
    assert r.returncode == 0, r.all
    assert wrapper_pins(rig) == {("DaemonSet", "dms-agent", "containers", "agent"): f"{APP[1]}@{DIG_C}"}


@pytest.mark.parametrize("workload", ["deploy dms-api", "deploy dms-controller", "ds dms-agent"])
def test_s11_stops_when_a_live_image_cannot_be_read(rig, workload):
    # 모름 ≠ 고정 없음: 순간 장애를 「고정 없음」으로 읽으면 이 apply 가 고정을 푼다.
    rig.world(pinned_world(fail={"get %s --ignore-not-found" % workload: [1, "Unable to connect to the server: i/o timeout"]}))
    r = rig.run(*S11)
    assert r.returncode == 4 and stages(r) == [("S11", "UNKNOWN")], r.all
    assert "라이브 %s 의 이미지를 읽지 못했다" % workload.split()[1] in r.all and "i/o timeout" in r.all
    assert mutations(rig) == []


def test_s11_stops_when_a_pinned_digest_is_gone_and_offers_the_way_out(rig):
    rig.world(pinned_world(agent=DIG_C))
    r = rig.run(*S11, FAKE_CURL_404=f"dms:{DIG_A} dms-agent:{DIG_C}")
    assert r.returncode == 1 and stages(r) == [("S11", "FAIL")], r.all
    for needle in ("dms-api(dms@sha256:aaaaaaaaaaaa…)", "dms-controller(dms@sha256:aaaaaaaaaaaa…)", "dms-agent(dms-agent@sha256:cccccccccccc…)",
                   "같은 태그를 재배포", "ALLOW_UNPIN=1 sh deploy/install.sh --context known --site testbed-k8s --stage S11"):
        assert needle in r.all, (needle, r.all)
    assert mutations(rig) == []
    r = rig.run(*S11, FAKE_CURL_404=f"dms:{DIG_A}", ALLOW_UNPIN="1")             # 탈출구: 고정을 풀고 태그로
    assert r.returncode == 0 and "ALLOW_UNPIN=1 — " in r.stdout and not wrapper(rig).exists(), r.all
    assert [c for c in mutations(rig) if c.endswith("/app") and " apply " in f" {c} "]


@pytest.mark.parametrize("env", [{"FAKE_CURL_000": f"dms:{DIG_A}"}, {"FAKE_CURL_404": f"dms:{DIG_A}", "FAKE_CURL_NOT_V2": "1"}])
def test_s11_warns_and_keeps_the_pin_when_the_registry_gives_no_answer(rig, env):
    # 연결 실패, 또는 레지스트리가 아닌 서버의 404 — 「없다」가 아니라 모름이다. 고정은 유지한다(풀 근거가 아니다).
    rig.world(pinned_world())
    r = rig.run(*S11, **env)
    assert r.returncode == 0 and "RESULT: WARN" in r.stdout, r.all
    assert r.stdout.count("가 레지스트리에 있는지 모른다") == 2, r.all
    assert wrapper_pins(rig)[("Deployment", "dms-api", "containers", "api")] == f"{APP[0]}@{DIG_A}"


def test_s11_says_it_does_not_know_the_tags_current_digest(rig):
    rig.world(pinned_world())
    r = rig.run(*S11, FAKE_DIGESTS="dms:d7=not-a-digest")
    assert r.returncode == 0 and "d7 가 지금 가리키는 digest 는 모름" in r.stdout and "재배포" not in r.stdout, r.all


@pytest.mark.parametrize("bad", ["sha256:" + "a" * 63, "sha256:" + "A" * 64, "sha256:" + "a" * 65, "sha512:" + "a" * 64, "",
                                 "sha256:" + "a" * 63 + '"', "sha256:" + "a" * 60 + "$(x)"])
def test_s11_refuses_a_malformed_live_digest_instead_of_writing_it(rig, bad):
    # 라이브 이미지 글자는 외부 값이다 — sha256:<64 hex> 가 아니면 YAML·URL 에 넣지 않고 멈춘다(고정이 있다는 것은 아니까 풀지도 않는다).
    w = pinned_world()
    w["live_images"]["dms-api"] = APP[0] + "@" + bad
    rig.world(w)
    r = rig.run(*S11)
    assert r.returncode == 1 and "digest 고정이 sha256:<64 hex> 모양이 아니다" in r.all, r.all
    assert mutations(rig) == [] and not wrapper(rig).exists()


def test_s11_live_image_text_is_never_run_by_the_shell(rig, tmp_path):
    mark = tmp_path / "pwned"
    w = pinned_world()
    w["live_images"]["dms-api"] = f"x$(touch {mark})`touch {mark}`;touch {mark}@{DIG_A}"
    rig.world(w)
    r = rig.run(*S11)
    assert r.returncode == 0 and not mark.exists(), r.all                          # repo:tag 가 달라 고정 대상이 아니다 — 가드(가짜)가 가른다
    assert ("Deployment", "dms-api", "containers", "api") not in wrapper_pins(rig)


def test_s11_first_install_reads_not_found_as_no_pin(rig):
    rig.world(installed_world(live_images={"dms-api": "", "dms-controller": "", "dms-agent": ""}, gen={}, tmpl={}, annotations={}))
    r = rig.run(*S11)
    assert r.returncode == 0 and not wrapper(rig).exists(), r.all
    assert [c for c in cluster_calls(rig) if "get deploy dms-api --ignore-not-found" in c]


def test_s11_removes_a_stale_wrapper_before_deciding(rig):
    stale = wrapper(rig)
    stale.mkdir(parents=True)
    (stale / "kustomization.yaml").write_text("resources: [../app]\n# 낡은 고정\n")     # 가짜 render.sh 는 $OUT 을 지우지 않는다(진짜는 통째로 바꾼다)
    rig.world(pinned_world(api=None, controller=None))
    r = rig.run(*S11)
    assert r.returncode == 0 and not stale.exists(), r.all
    assert [c for c in mutations(rig) if " apply " in f" {c} "][0].endswith("/app")


def test_s11_wrapper_carries_the_context_pin_of_the_overlay(rig):
    rig.world(pinned_world())
    r = rig.run(*S11, FAKE_PIN="known")
    assert r.returncode == 0 and (wrapper(rig) / "kube-context").read_text().strip() == "known", r.all


def test_s11_guard_refusal_on_the_wrapper_keeps_the_app_advice(rig):
    rig.world(pinned_world())
    rig.scenario({"guard-images.sh": {"rc": 3}})                                  # 고정을 읽은 뒤 포탈이 다른 digest 로 릴리스했다(경합)
    r = rig.run(*S11)
    assert r.returncode == 1 and "DMS_TAG·DMS_AGENT_TAG·MFU_TAG" in r.all and "--upgrade-addon" not in r.all, r.all
    assert "방금 포탈이 다시 릴리스한 것이다 — 그대로 다시: sh deploy/install.sh" in r.all, r.all


def test_s11_stops_when_the_render_has_no_image_for_a_pinned_workload(rig):
    w = pinned_world(api=None, controller=None, agent=DIG_C)
    w["app_images"] = [APP[0], APP[2]]                                            # 렌더를 읽지 못한 것과 같다 — 고정을 조용히 버리지 않는다
    rig.world(w)
    r = rig.run(*S11)
    assert r.returncode == 1 and "앱 렌더에서 dms-agent 의 이미지를 찾지 못했다" in r.all and mutations(rig) == [], r.all


def test_allow_unpin_is_carried_into_the_resume_command(rig):
    rig.world(pinned_world(fail={"apply -k": [1, "boom"]}))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S5,S11", ALLOW_UNPIN="1", FAKE_CURL_404="dms:d7")
    assert "ALLOW_UNPIN=1 sh deploy/install.sh" in r.all, r.all


def test_external_registry_pins_are_checked_at_the_site_registry(rig):
    ext = ["reg.example:5000/dms:d7", "reg.example:5000/dms-agent:d7", "reg.example:5000/dms-mpifileutils:d7"]
    w = installed_world(app_images=ext, live_images={"dms-api": f"{ext[0]}@{DIG_A}", "dms-controller": ext[0], "dms-agent": ext[1]},
                        api_image=ext[0])
    del w["secrets"]["dms/dms-registry-http"]
    rig.world(w)
    env = {"FAKE_RMODE": "external", "FAKE_RCIP": "", "FAKE_REGISTRY": "reg.example:5000", "FAKE_ADDON_REGISTRY": "reg.example:5000"}
    r = rig.run(*S11, FAKE_TLS="true", **env)
    assert r.returncode == 0, r.all
    assert f"https://reg.example:5000/v2/dms/manifests/{DIG_A}" in rig.logs["curl"].read_text()
    assert not [c for c in cluster_calls(rig) if "port-forward" in c]
    assert set(k[1] for k in wrapper_pins(rig)) == {"dms-api", "dms-migrate"}


@needs_kubectl
@pytest.mark.parametrize("site", ["testbed-k8s", "prod"])
def test_real_render_the_pinned_wrapper_changes_only_the_image_lines(tmp_path, site):
    # 진짜 렌더러 + 진짜 kustomize + 진짜 가드: app 과 app-pinned 의 차이가 워크로드 이미지 줄뿐이고(strategic merge 가 컨테이너를 덮지
    # 않는다), 그 렌더가 라이브와 같다고 가드가 통과시킨다. 고정을 유지하지 않는 app 은 같은 가드가 거부한다.
    rig = Rig(tmp_path, real_render=True)
    shutil.copy(DEPLOY / "overlays" / "guard-images.sh", rig.deploy / "overlays" / "guard-images.sh")
    ctx = "dmsk8s" if site == "testbed-k8s" else "known"
    env = {"FAKE_REAL_KUBECTL": KUBECTL}
    if site == "prod":
        env["VALUES_ENV"] = _prod_values(tmp_path)
    args = ("--context", ctx, "--site", site, "--only", "S11")
    rendered_app = rig.deploy / ".rendered" / site / "app"

    def kustomize(path):
        r = subprocess.run([KUBECTL, "kustomize", str(path)], capture_output=True, text=True, timeout=120,
                           env={**os.environ, "KUBECONFIG": os.devnull})
        assert r.returncode == 0, r.stderr
        return r.stdout

    rig.world(installed_world(contexts=["known", "dmsk8s"], live_images={"dms-api": "", "dms-controller": "", "dms-agent": ""}))
    r = rig.run(*args, **env)                                                      # 첫 설치 — 렌더만 얻는다
    assert r.returncode == 0, r.all
    plain = kustomize(rendered_app)
    dms = re.search(r"image: (\S+/dms:\S+)", plain).group(1)
    agent = re.search(r"image: (\S+/dms-agent:\S+)", plain).group(1)
    hp = re.search(r"- hostPath:\n +path: (\S+)", plain).group(1) + "\n"
    live = {"dms-api": f"{dms}@{DIG_A}", "dms-controller": f"{dms}@{DIG_B}", "dms-agent": f"{agent}@{DIG_C}"}
    rig.world(installed_world(contexts=["known", "dmsk8s"], live_images=live, live_hostpaths={"dms-api": hp, "dms-controller": hp}))
    r = rig.run(*args, **env)
    assert r.returncode == 0 and "이미지·hostPath 변경 없음" in r.stdout and "가드 통과: app-pinned" in r.stdout, r.all
    assert kustomize(rendered_app) == plain                                        # 앱 렌더 자체는 건드리지 않는다
    pinned = kustomize(rendered_app.parent / "app-pinned")
    a, b = plain.splitlines(), pinned.splitlines()
    assert len(a) == len(b)
    diff = [(x, y) for x, y in zip(a, b) if x != y]
    assert [x.strip() for x, _ in diff] == [f"image: {dms}"] * 2 + [f"image: {dms}"] * 2 + [f"image: {agent}"] + [f"image: {dms}"], diff
    assert [y.split("image: ")[1] for _, y in diff] == [
        live["dms-api"], live["dms-api"], live["dms-controller"], live["dms-controller"], live["dms-agent"], live["dms-api"]], diff
    for name, want in live.items():
        kind = "DaemonSet" if name == "dms-agent" else "Deployment"
        assert set(images(doc(pinned, kind, name))) == {want}, name
    assert images(doc(pinned, "Job", "dms-migrate")) == [live["dms-api"]]
    # 같은 라이브에 고정 없는 app 을 대면 진짜 가드가 거부한다 — 손 apply 의 자리.
    g = subprocess.run(["sh", str(rig.deploy / "overlays" / "guard-images.sh"), str(rendered_app), "--context", ctx],
                       capture_output=True, text=True, timeout=60,
                       env={"PATH": f"{rig.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}", "HOME": str(rig.tmp), "ALLOW_IMAGE_CHANGE": "1",
                            "FAKE_WORLD": str(rig.world_path), "FAKE_KUBE_LOG": str(rig.logs["kube"]), **env})
    assert g.returncode == 3 and f"--context {ctx} --site {site} --only S11" in g.stderr, (g.stdout, g.stderr)


# --- preflight-cluster.sh(S1) — 새 점검 항목 ---------------------------------------------------------------------------------------

_PREFLIGHT_KUBECTL = r'''#!/bin/sh
printf "%s\n" "$*" >> "$FAKE_KUBE_LOG"
[ "$1" = config ] && { [ "$3" = known ] && exit 0; exit 1; }
shift 2
case "$*" in
  "version -o json") printf '{"serverVersion": {"gitVersion": "%s"}}' "$FAKE_VER"; exit 0 ;;
  version) exit 0 ;;
  "get nodes -l node-role.kubernetes.io/control-plane --no-headers") printf 'cp1 Ready\ncp2 Ready\ncp3 Ready\n'; exit 0 ;;
  "get nodes -l node-role.kubernetes.io/control-plane -o jsonpath={range .items[*]}{.metadata.name}{\",\"}{end}") printf 'cp1,cp2,cp3,'; exit 0 ;;
  "get nodes -l node-role.kubernetes.io/control-plane -o jsonpath="*) printf 'cp1:node-role.kubernetes.io/control-plane=NoSchedule, '; exit 0 ;;
  "get pods -A -o jsonpath="*) printf '%b' "${FAKE_PODS:-}"; exit 0 ;;
  "get ingressclass "*)
    nf="Error from server (NotFound): ingressclasses.networking.k8s.io \"$3\" not found"
    [ "$3" = "${FAKE_IC_NAME:-traefik}" ] || { echo "$nf" >&2; exit 1; }
    case "${FAKE_IC:-traefik.io/ingress-controller}" in
      missing) echo "$nf" >&2; exit 1 ;;
      forbidden) echo 'Error from server (Forbidden): ingressclasses.networking.k8s.io is forbidden' >&2; exit 1 ;;
      *) printf '%s' "${FAKE_IC:-traefik.io/ingress-controller}"; exit 0 ;;
    esac ;;
  "get crd jobs.batch.volcano.sh -o jsonpath="*) printf 'v1alpha1'; exit 0 ;;
  "get crd jobs.batch.volcano.sh"|"get crd queues.scheduling.volcano.sh") [ -z "${FAKE_NO_VOLCANO:-}" ]; exit $? ;;
  "get ns dms") [ -n "${FAKE_NS_ENFORCE+x}" ]; exit $? ;;
  "get ns dms -o jsonpath="*) printf '%s' "${FAKE_NS_ENFORCE:-}"; exit 0 ;;
  "get deploy -A -l app=volcano-scheduler -o jsonpath="*) printf 'docker.io/volcanosh/vc-scheduler:v1.15.0'; exit 0 ;;
  "get servicecidr -o jsonpath="*) printf '%s' "$FAKE_CIDRS"; exit 0 ;;
  "get ipaddresses.networking.k8s.io "*) [ -n "$FAKE_PARENT" ] || exit 1; printf '%s' "$FAKE_PARENT"; exit 0 ;;
  "get svc -A -o jsonpath="*) printf '%s' "${FAKE_SVCS:-}"; exit 0 ;;
esac
exit 1
'''


# `kubectl get pods -A -o jsonpath=…` 의 줄 모양(preflight 2절): 노드 \t phase \t 컨테이너 ready들 \t 이미지들 — RKE2 Traefik DaemonSet 파드 둘 +
# 다른 파드 하나(이미지 이름이 traefik 이 아니면 세지 않는다). printf %b 가 펼친다.
_PF_PODS = ("cp1\\tRunning\\ttrue \\tdocker.io/rancher/hardened-traefik:v3.7.4-build20260608 \\n"
            "w1\\tRunning\\ttrue \\tdocker.io/rancher/hardened-traefik:v3.7.4-build20260608 \\n"
            "cp1\\tRunning\\ttrue \\t10.96.0.50:5000/dms:d7 \\n")


def _preflight(tmp_path, ver="v1.34.6", cidrs="10.96.0.0/12 ", parent="", rcip="10.96.0.50", shared="/srv/shared", svcs="",
               mode="in-cluster", registry="", tls="false", render_extra="", **env_over):
    b = tmp_path / "bin"
    b.mkdir(exist_ok=True)
    (b / "kubectl").write_text(_PREFLIGHT_KUBECTL)
    (b / "kubectl").chmod(0o755)
    renv = tmp_path / "render.env"
    renv.write_text(f"REGISTRY_MODE={mode}\nREGISTRY_CLUSTER_IP={rcip}\nREGISTRY_PORT=5000\nSHARED_DIR={shared}\n"
                    f"REGISTRY={registry or (rcip + ':5000' if rcip else '')}\nREGISTRY_TLS_VERIFY={tls}\n{render_extra}")
    log = tmp_path / "kube.log"
    if log.exists():
        log.unlink()
    env = {"PATH": f"{b}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}", "HOME": str(tmp_path), "FAKE_KUBE_LOG": str(log),
           "FAKE_VER": ver, "FAKE_CIDRS": cidrs, "FAKE_PARENT": parent, "FAKE_SVCS": svcs, "PREFLIGHT_SKIP_DETECT": "1",
           "FAKE_PODS": _PF_PODS, **env_over}
    r = subprocess.run(["sh", str(DEPLOY / "preflight-cluster.sh"), "--context", "known", "--render-env", str(renv)],
                       env=env, capture_output=True, text=True, timeout=60)
    return r, log.read_text().splitlines()


def test_preflight_passes_a_good_cluster_and_prints_the_node_checklist(tmp_path):
    r, calls = _preflight(tmp_path)
    assert r.returncode == 0, r.stdout
    assert "[PASS] K8s minor 1.34~1.36 안(v1.34.6)" in r.stdout
    assert "하단 정적 대역(오프셋 50 < 256)" in r.stdout and "10.96.0.50 미사용" in r.stdout
    assert "SHARED_DIR=/srv/shared 형식" in r.stdout
    assert any("-l app=volcano-scheduler" in c for c in calls)                    # 상류 라벨(옛 app.kubernetes.io/name 은 늘 빈 결과)
    assert not any("app.kubernetes.io/name=volcano-scheduler" in c for c in calls)
    for needle in ("getenforce", "pinned_images", "crictl inspecti 10.96.0.50:5000/registry:", "NO_PROXY 에 10.96.0.50",
                   "findmnt -no TARGET,SOURCE,FSTYPE,OPTIONS -T /srv/shared", "signature_policy"):
        assert needle in r.stdout, needle
    assert "MetalLB 미설치" not in r.stdout and "IngressClass 'nginx' 없음" not in r.stdout
    # 2026-11-16(설계 D7): 입구 = 클러스터의 Traefik — IngressClass 대조 + Traefik 파드 Ready 수. 옛 Envoy 리스너 점검(마스터 :443·:19000~19003·
    # sysctl ip_unprivileged_port_start·hostPort 충돌)은 없다.
    assert "[PASS] IngressClass traefik(controller traefik.io/ingress-controller)" in r.stdout
    assert "[INFO] Traefik 파드 Ready 2/2 (노드: cp1,w1)" in r.stdout
    for gone in ("ip_unprivileged_port_start", "19000", "hostPort 443 를 쓰는", "Envoy", "envoy-gateway-system", "cluster.local"):
        assert gone not in r.stdout, gone
    assert [c for c in calls if not (c.startswith("--context known ") or c.startswith("config get-contexts"))] == []


@pytest.mark.parametrize("env, rc, needle", [
    ({"FAKE_IC": "missing"}, 1, "[FAIL] IngressClass traefik 없음 — DMS 는 Traefik 을 설치하지 않는다"),
    ({"FAKE_IC": "k8s.io/ingress-nginx"}, 1, "[FAIL] IngressClass traefik 의 controller 가 k8s.io/ingress-nginx"),
    ({"FAKE_IC": "forbidden"}, 0, "[WARN] IngressClass traefik 를 읽지 못했다"),                # 모름 ≠ 실패
    ({"FAKE_PODS": ""}, 0, "[WARN] Traefik 파드(이미지 이름에 traefik)를 찾지 못했다"),
    ({"FAKE_PODS": "cp1\\tRunning\\ttrue \\tdocker.io/rancher/hardened-traefik:v3.7.4 \\n"
                   "w1\\tRunning\\tfalse \\tdocker.io/rancher/hardened-traefik:v3.7.4 \\n"}, 0, "[INFO] Traefik 파드 Ready 1/2 (노드: cp1)"),
])
def test_preflight_checks_the_traefik_ingress_class_and_pods(tmp_path, env, rc, needle):
    """2026-11-16(설계 D7): DMS 는 Traefik 을 설치하지 않는다 — IngressClass 가 없거나 Traefik 이 아니면 S1 에서 멈춘다(운영자에게 — RKE2 는
    rke2-traefik). 읽기 실패는 WARN(감지의 traefik 항목이 다시 본다), Traefik 파드 Ready 수는 INFO."""
    r, calls = _preflight(tmp_path, **env)
    assert r.returncode == rc and needle in r.stdout, r.stdout
    assert any(c == "--context known get ingressclass traefik -o jsonpath={.spec.controller}" for c in calls), calls


def test_preflight_reads_the_ingress_class_from_the_render(tmp_path):
    r, calls = _preflight(tmp_path, render_extra="INGRESS_CLASS=edge\n", FAKE_IC_NAME="edge")
    assert r.returncode == 0 and "[PASS] IngressClass edge(controller traefik.io/ingress-controller)" in r.stdout, r.stdout


@pytest.mark.parametrize("kw, needle", [
    ({"ver": "v1.33.2"}, "[FAIL] K8s v1.33.2 — 1.34~1.36 밖"),
    ({"ver": "v1.37.0"}, "[FAIL] K8s v1.37.0 — 1.34~1.36 밖"),
    ({"rcip": "10.200.0.50"}, "[FAIL] REGISTRY_CLUSTER_IP 10.200.0.50 가 ServiceCIDR"),
    ({"parent": "kube-system/kube-dns"}, "[FAIL] REGISTRY_CLUSTER_IP 10.96.0.50 를 kube-system/kube-dns 가 쓴다"),
    ({"svcs": "10.96.0.50 team/other\n"}, "[FAIL] REGISTRY_CLUSTER_IP 10.96.0.50 를 Service team/other 가 쓴다"),
    ({"shared": "/srv//x"}, "[FAIL] SHARED_DIR='/srv//x'"),
    # 2026-11-03 ⑦ 리뷰 1: Volcano 층이 아직 없어 이 줄이 A 사이트를 S1 에서 멈추는 preflight 근거다(P01), PSA 비특권 ns(P02)
    ({"FAKE_NO_VOLCANO": "1"}, "[FAIL] Volcano 미설치"),
    ({"FAKE_NS_ENFORCE": "baseline"}, "[FAIL] ns 'dms' enforce=baseline"),
    ({"FAKE_NS_ENFORCE": "restricted"}, "[FAIL] ns 'dms' enforce=restricted"),
])
def test_preflight_fails_on_the_s1_items(tmp_path, kw, needle):
    r, _ = _preflight(tmp_path, **kw)
    assert r.returncode == 1 and needle in r.stdout, r.stdout


@pytest.mark.parametrize("enforce, needle", [("privileged", "[PASS] ns 'dms' enforce=privileged"),
                                             ("", "[WARN] ns 'dms' 존재하나 PSA enforce 라벨 없음")])
def test_preflight_psa_of_an_existing_dms_namespace(tmp_path, enforce, needle):
    r, _ = _preflight(tmp_path, FAKE_NS_ENFORCE=enforce)
    assert r.returncode == 0 and needle in r.stdout, r.stdout


def test_preflight_checks_the_registry_ip_from_env_alone(tmp_path):
    # prod README §0: 레지스트리 주소는 S0-4·S0-5(전 노드 drop-in·마스터 반입 이름)에 박히기 전에 고른다 — 렌더 없이 env 만으로 §5 를 잰다.
    b = tmp_path / "bin"
    b.mkdir()
    (b / "kubectl").write_text(_PREFLIGHT_KUBECTL)
    (b / "kubectl").chmod(0o755)
    log = tmp_path / "kube.log"
    env = {"PATH": f"{b}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}", "HOME": str(tmp_path), "FAKE_KUBE_LOG": str(log),
           "FAKE_VER": "v1.34.6", "FAKE_CIDRS": "10.96.0.0/12 ", "FAKE_PARENT": "kube-system/kube-dns", "FAKE_SVCS": "",
           "PREFLIGHT_SKIP_DETECT": "1", "REGISTRY_MODE": "in-cluster", "REGISTRY_CLUSTER_IP": "10.96.0.10"}
    r = subprocess.run(["sh", str(DEPLOY / "preflight-cluster.sh"), "--context", "known"], env=env, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 1 and "[FAIL] REGISTRY_CLUSTER_IP 10.96.0.10 를 kube-system/kube-dns 가 쓴다" in r.stdout, r.stdout


def test_preflight_warns_outside_the_static_band_and_accepts_its_own_registry(tmp_path):
    r, _ = _preflight(tmp_path, rcip="10.96.5.0")
    assert r.returncode == 0 and "하단 정적 대역 밖" in r.stdout
    r, _ = _preflight(tmp_path, parent="dms/dms-registry")
    assert r.returncode == 0 and "DMS 레지스트리 — 재실행" in r.stdout


@pytest.mark.parametrize("tls, trust", [("false", 'location="registry.corp.example:5000" insecure=true'),
                                        ("true", "/etc/containers/certs.d/registry.corp.example:5000/ca.crt")])
def test_preflight_external_site_checklist_names_the_site_registry(tmp_path, tls, trust):
    # 2026-11-03 ⑦ 리뷰 2: external 사이트에 클러스터 내 레지스트리 전용 확인(자리표시자 <REGISTRY_CLUSTER_IP>·pinned_images·crictl inspecti)을
    # 보였다 — 만족시킬 수 없는 줄이고, 정작 사이트 REGISTRY 신뢰·NO_PROXY 확인은 없었다.
    r, _ = _preflight(tmp_path, rcip="", mode="external", registry="registry.corp.example:5000", tls=tls)
    assert r.returncode == 0, r.stdout
    out = r.stdout
    assert "<REGISTRY_CLUSTER_IP>" not in out and "pinned_images" not in out and "crictl inspecti" not in out, out
    assert trust in out, out
    assert "NO_PROXY 에 registry.corp.example(" in out and "reject 기본이면 registry.corp.example:5000 허용" in out


def test_preflight_in_cluster_checklist_is_unchanged_without_a_render_env(tmp_path):
    # 값을 모르는 손 실행(렌더 없이·env 없이)은 in-cluster 자리표시자 틀을 그대로 보인다(기본 모드).
    b = tmp_path / "bin"
    b.mkdir()
    (b / "kubectl").write_text(_PREFLIGHT_KUBECTL)
    (b / "kubectl").chmod(0o755)
    env = {"PATH": f"{b}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}", "HOME": str(tmp_path), "FAKE_KUBE_LOG": str(tmp_path / "k.log"),
           "FAKE_VER": "v1.34.6", "FAKE_CIDRS": "10.96.0.0/12 ", "FAKE_PARENT": "", "FAKE_SVCS": "", "PREFLIGHT_SKIP_DETECT": "1"}
    r = subprocess.run(["sh", str(DEPLOY / "preflight-cluster.sh"), "--context", "known"], env=env, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0 and "crictl inspecti <REGISTRY_CLUSTER_IP>:5000/registry:" in r.stdout, r.stdout


# --- S8 입구(Traefik — 2026-11-16 설계 D6) ---------------------------------------------------------------------------------------------

def test_s8_applies_the_ingress_layer_then_probes_the_traefik_nodes(rig):
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8", CACERT="/etc/pki/corp-ca.pem")
    assert r.returncode == 0 and stages(r) == [("S8", "PASS")], r.all
    probes = [h for h in rig.helpers() if h["name"] == "ingress-probe.sh"]
    assert len(probes) == 1 and probes[0]["argv"] == ["--context", "known", "--domain", "portal.example", "--cacert",
                                                      "/etc/pki/corp-ca.pem"], probes
    assert any(p.endswith("platform/ingress") for p in probes[0]["applied"])        # SSA 뒤에 잰다
    assert "    NODE cp1 PASS" in r.stdout and "Traefik 경유 PASS" in r.stdout and "readyz 200" in r.stdout
    ssa = [c for c in mutations(rig) if "--server-side" in c]
    assert [c.split("/.rendered/testbed-k8s/")[-1] for c in ssa] == ["platform/ingress"], ssa
    assert all("--field-manager=dms-install" in c for c in ssa)
    assert not [c for c in cluster_calls(rig) if "traefik" in c.lower() and "get" not in c.split()], cluster_calls(rig)  # Traefik 은 읽지도 바꾸지도
    assert_context(rig)


def test_s8_before_the_app_exists_checks_only_the_certificate(rig):
    # 첫 설치: dms-api 가 아직 없으면(앱은 S11) Traefik 이 라우터를 만들지 않아 readyz 가 404 다 — 인증서만 본다(--tls-only).
    rig.world(installed_world(api_eps=""))
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8")
    assert r.returncode == 0 and stages(r) == [("S8", "PASS")], r.all
    argv = rig.helper_calls("ingress-probe.sh")[0]
    assert argv[-1] == "--tls-only" and "--cacert" not in argv, argv
    assert "인증서만 본다" in r.stdout and "readyz 200" not in r.stdout


def test_s8_probe_unknown_warns_and_the_install_goes_on(rig):
    # 설치 호스트 → 노드 :443 이 방화벽으로 막힌 사이트(LB SE 만 허용) — 모름 ≠ 실패: WARN 하고 다음 단계로(S12 가 VIP 로 다시 본다).
    rig.world(installed_world())
    rig.scenario({"ingress-probe.sh": {"rc": 4}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--stage", "S8")
    assert r.returncode == 0 and ("S8", "WARN") in stages(r) and ("S9", "PASS") in stages(r), r.all
    assert "Traefik 경유 모름" in r.stdout and "방화벽" in r.stdout and r.stdout.strip().splitlines()[-1] == "RESULT: WARN"


def test_s8_probe_usage_error_is_an_environment_failure(rig):
    rig.world(installed_world())
    rig.scenario({"ingress-probe.sh": {"rc": 2}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8")
    assert r.returncode == 2 and stages(r) == [("S8", "FAIL")], r.all


def test_s8_without_a_portal_domain_warns_and_skips_the_probe(rig):
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8", FAKE_DOMAIN="")
    assert r.returncode == 0 and stages(r) == [("S8", "WARN")], r.all
    assert rig.helper_calls("ingress-probe.sh") == [] and "PORTAL_DOMAIN 을 모른다" in r.stdout
    assert [c for c in mutations(rig) if c.endswith("platform/ingress")]            # 입구 층은 그래도 적용한다
    # env PORTAL_DOMAIN 이 render.env 보다 이긴다(S12 와 같은 규칙)
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8", FAKE_DOMAIN="", PORTAL_DOMAIN="dms.corp.example")
    assert rig.helper_calls("ingress-probe.sh")[-1][:4] == ["--context", "known", "--domain", "dms.corp.example"]


def test_s8_traefik_u_still_applies_and_lets_the_probe_decide(rig):
    # 감지 traefik U(워크로드·Ready 를 못 봄) — 최종 판정은 ingress-probe 다(Ingress dry-run 은 Traefik 을 부르지 않는다).
    rig.world(installed_world())
    rig.scenario({"install-detect.py detect": {"rc": 3}, "detect": {"traefik": "U verify 0 WARN"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8")
    assert r.returncode == 0 and stages(r) == [("S8", "WARN")], r.all
    assert [c for c in mutations(rig) if c.endswith("platform/ingress")] and rig.helper_calls("ingress-probe.sh")


def test_s8_ingress_p_is_adopted_only_with_the_flag(rig):
    rig.world(installed_world())
    rig.scenario({"detect": {"ingress": "P adopt 1 WARN"}})
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8", "--adopt", "ingress")
    assert r.returncode == 0, r.all
    det = rig.helper_calls("install-detect.py")[0]
    assert det[det.index("--adopt") + 1] == "ingress"
    ing = [c for c in mutations(rig) if c.endswith("platform/ingress")]
    assert ing and "--force-conflicts" in ing[0], ing


@pytest.mark.parametrize("flag, name, needle", [
    ("--upgrade-addon", "envoy-gateway", "2026-11-16 에 없앴다"),
    ("--adopt", "gateway", "2026-11-16 에 없앴다"),
    ("--upgrade-addon", "cnpg,gateway-api", "2026-11-16 에 없앴다"),
    ("--adopt", "bogus", "모르는 항목 'bogus'"),
])
def test_retired_and_unknown_item_names_are_usage_errors_before_the_cluster(rig, flag, name, needle):
    # 감지가 돌지 않는 --only(S11 등)에서도 틀린 이름이 조용히 무시되지 않게 클러스터에 붙기 전에 거른다.
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S11", flag, name)
    assert r.returncode == 2 and needle in r.stderr, r.all
    assert cluster_calls(rig) == [] and rig.helpers() == []
    if "없앴다" in needle:
        assert "traefik" in r.stderr and "ingress" in r.stderr


def test_traefik_and_ingress_are_known_item_names(rig):
    rig.world(installed_world())
    r = rig.run("--context", "known", "--site", "testbed-k8s", "--only", "S8", "--upgrade-addon", "traefik", "--adopt", "ingress")
    assert r.returncode == 0, r.all
    det = rig.helper_calls("install-detect.py")[0]
    assert det[det.index("--upgrade-addon") + 1] == "traefik" and det[det.index("--adopt") + 1] == "ingress"
