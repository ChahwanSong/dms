"""점검 스크립트의 --context(2026-10-26 사용자 지시 「점검 스크립트에 context 옵션 추가해」 → 2026-11-03 ⑦ 필수 — 없으면 exit 2): deploy/preflight-cluster.sh·
deploy/verify.sh·deploy/overlays/prod/render.sh(live 태그 해석)가 guard-images.sh 와 같은 문법(--context <ctx> / --context=<ctx>
/ KUBE_CONTEXT, 플래그가 이긴다)으로 대상 클러스터를 고른다 — 두 테스트베드가 같은 네임스페이스라 current-context 에 기대지 않게.

실제 sh(dash)로 돌리고, PATH 앞의 kubectl 심이 받은 인자를 줄마다 기록한다(이 호스트의 진짜 kubectl 은 실 테스트베드를 가리키므로
절대 부르지 않는다). 심은 `config get-contexts known` 만 있는 컨텍스트로 답한다.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DEPLOY = REPO_ROOT / "deploy"

_SHIM = """#!/bin/sh
printf '%s\\n' "$*" >> '{log}'
if [ "$1" = "config" ] && [ "$2" = "get-contexts" ]; then [ "$3" = "known" ] && exit 0; exit 1; fi
if [ "$1" = "config" ] && [ "$2" = "current-context" ]; then echo current-ctx; exit 0; fi
case " $* " in *" kustomize "*) [ -z "${{FAKE_RENDER:-}}" ] || cat "${{FAKE_RENDER}}"; exit 0;; esac
case "$*" in *DMS_JOB_IMAGE*) printf '%s' "${{FAKE_JOB_IMAGE:-reg/dms-mpifileutils:d7}}"; exit 0;; esac
case "$*" in *"get deploy dms-api"*|*"get ds dms-agent"*) printf 'reg/dms:d7'; exit 0;; esac
exit 0
"""


def _env(tmp_path, **extra):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    log = tmp_path / "kubectl.log"
    shim = bindir / "kubectl"
    shim.write_text(_SHIM.format(log=log))
    shim.chmod(0o755)
    env = {"PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}", "HOME": str(tmp_path), **extra}
    return env, log


def _calls(log):
    return log.read_text().splitlines() if log.exists() else []


def _cluster_calls(log):
    """config get-contexts(존재 확인) 밖의 호출 -- 클러스터에 붙는 호출이다."""
    return [c for c in _calls(log) if not c.startswith("config get-contexts")]


@pytest.mark.parametrize("script", ["preflight-cluster.sh", "verify.sh"])
@pytest.mark.parametrize("how", [["--context", "known"], ["--context=known"], "env"])
def test_every_kubectl_call_goes_to_the_named_context(tmp_path, script, how):
    env, log = _env(tmp_path, **({"KUBE_CONTEXT": "known"} if how == "env" else {}))
    args = [] if how == "env" else how
    subprocess.run(["sh", str(DEPLOY / script), *args], env=env, capture_output=True, text=True, timeout=120)
    calls = _cluster_calls(log)
    assert calls, "kubectl 을 한 번도 부르지 않았다"
    assert all(c.startswith("--context known ") for c in calls), [c for c in calls if not c.startswith("--context known")]


@pytest.mark.parametrize("script", ["preflight-cluster.sh", "verify.sh"])
def test_unknown_context_stops_before_touching_a_cluster(tmp_path, script):
    env, log = _env(tmp_path)
    r = subprocess.run(["sh", str(DEPLOY / script), "--context", "nope"], env=env, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 2 and "nope" in r.stderr
    assert _cluster_calls(log) == []


@pytest.mark.parametrize("script", ["preflight-cluster.sh", "verify.sh"])
def test_flag_beats_env_and_bad_usage_is_rejected(tmp_path, script):
    env, log = _env(tmp_path, KUBE_CONTEXT="nope")
    subprocess.run(["sh", str(DEPLOY / script), "--context", "known"], env=env, capture_output=True, text=True,
                   timeout=120)
    assert all(c.startswith("--context known ") for c in _cluster_calls(log))
    for bad in (["--context"], ["--context="], ["--bogus"]):
        r = subprocess.run(["sh", str(DEPLOY / script), *bad], env=env,
                           capture_output=True, text=True, timeout=60)
        assert r.returncode == 2 and "usage" in r.stderr, bad


@pytest.mark.parametrize("script", ["preflight-cluster.sh", "verify.sh"])
def test_without_context_scripts_refuse_before_touching_a_cluster(tmp_path, script):
    # 2026-11-03 ⑦: --context 필수 — 예전에는 current-context 로 돌았다(두 테스트베드가 같은 ns 라 엉뚱한 클러스터를 점검할 수 있었다).
    env, log = _env(tmp_path)
    r = subprocess.run(["sh", str(DEPLOY / script)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "--context" in r.stderr, (r.stdout, r.stderr)
    assert _calls(log) == []


def test_ingress_probe_sends_every_call_to_the_named_context(tmp_path):
    # 2026-11-16(설계 D6): 옛 host-net-probe.sh(마스터 프로브 파드) 자리 — ingress-probe.sh 는 Traefik 파드·노드를 읽기만 한다(get).
    env, log = _env(tmp_path)
    r = subprocess.run(["sh", str(DEPLOY / "ingress-probe.sh"), "--context", "known", "--domain", "portal.example", "--timeout", "0"],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 4 and r.stdout.strip().endswith("RESULT: UNKNOWN"), (r.stdout, r.stderr)   # 심은 파드·노드를 주지 않는다 — 모름
    calls = _cluster_calls(log)
    assert calls and all(c.startswith("--context known ") for c in calls), calls
    assert any(" get pods -A " in f" {c} " for c in calls) and any(" get nodes " in f" {c} " for c in calls), calls
    assert not [c for c in calls if re.search(r" (create|apply|delete|patch|label|annotate|run) ", f" {c} ")], calls
    for bad in ([], ["--context", "known"], ["--context", "known", "--domain", 'a"b'], ["--domain", "portal.example"]):
        r = subprocess.run(["sh", str(DEPLOY / "ingress-probe.sh"), *bad], env=env, capture_output=True, text=True, timeout=30)
        assert r.returncode == 2, bad


# 정적(2026-11-03 ⑦ 설계 8-1 「모든 kubectl 에 --context C」): 설치기·입구 프로브는 kubectl 을 함수로 감싸지 않고 kc·kcn 또는
# `command kubectl --context` 로만 부른다 — 명령 자리의 kubectl 다음 낱말은 --context(또는 컨텍스트 존재 확인 config get-contexts)뿐이다.
# (preflight·verify 는 kubectl() 함수가 --context 를 붙이는 방식이라 위 실행 테스트가 본다.)
_CMD_KUBECTL = re.compile(r"(?:^|[;&|({]\s*|\bcommand\s+|\bexec\s+|\bthen\s+|\bdo\s+|\belse\s+)kubectl\s+(\S+)")


@pytest.mark.parametrize("script", ["install.sh", "ingress-probe.sh"])
def test_every_kubectl_command_in_the_installer_names_the_context(script):
    bad = []
    for n, line in enumerate((DEPLOY / script).read_text(encoding="utf-8").splitlines(), 1):
        code = line.split(" #", 1)[0]
        if code.lstrip().startswith("#"):
            continue
        for m in _CMD_KUBECTL.finditer(code):
            if m.group(1) not in ("--context", "config"):
                bad.append((n, line.strip()))
    assert bad == [], bad
    text = (DEPLOY / script).read_text(encoding="utf-8")
    assert re.search(r'(?m)^kc\(\) \{ command kubectl --context "\$CTX" "\$@"; \}', text)
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    assert "config current-context" not in code and "use-context" not in code      # 현재 컨텍스트를 읽지도 바꾸지도 않는다


_GUARD_RENDER = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: dms-api
  namespace: dms
spec:
  template:
    spec:
      containers:
      - image: reg/dms:d7
        name: api
"""


@pytest.mark.parametrize("how", [["--context", "known"], ["--context=known"]])
def test_guard_images_sends_every_call_to_the_named_context(tmp_path, how):
    # 2026-11-03 T9: guard-images.sh 의 로컬 렌더(`kubectl kustomize`)만 --context 가 없었다 — 클러스터를 보지 않는 호출이라도 「모든 kubectl 에
    # --context」(설계 8-1) 그물 안에 둔다. 라이브 조회(get)와 렌더가 둘 다 이름 붙은 컨텍스트로 간다.
    ovl = tmp_path / "ovl"
    ovl.mkdir()
    (ovl / "kustomization.yaml").write_text("resources: []\n")
    (tmp_path / "rendered.yaml").write_text(_GUARD_RENDER)
    env, log = _env(tmp_path, FAKE_RENDER=str(tmp_path / "rendered.yaml"))
    r = subprocess.run(["sh", str(DEPLOY / "overlays" / "guard-images.sh"), str(ovl), *how], env=env, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0 and "변경 없음" in r.stdout, (r.stdout, r.stderr)
    calls = _cluster_calls(log)
    assert [c for c in calls if " kustomize " in f" {c} "] == [f"--context known kustomize {ovl}"], calls
    assert any(" get deploy dms-api " in f" {c} " for c in calls), calls
    assert all(c.startswith("--context known ") for c in calls), calls


def test_preflight_shows_the_named_context_not_the_kubeconfig_current_one(tmp_path):
    env, _ = _env(tmp_path)
    r = subprocess.run(["sh", str(DEPLOY / "preflight-cluster.sh"), "--context", "known"], env=env,
                       capture_output=True, text=True, timeout=120)
    assert "context: known (--context)" in r.stdout and "current-ctx" not in r.stdout


# --- render.sh(live 태그) ------------------------------------------------------------------------------------------

def _values(tmp_path, mfu_tag):
    text = (DEPLOY / "overlays/prod/values.env.example").read_text()
    text = re.sub(r"\bREPLACE_([A-Z_]+)", lambda m: "v-" + m.group(1).lower().replace("_", "-"), text)
    text = re.sub(r"^MFU_TAG=.*$", f"MFU_TAG={mfu_tag}", text, flags=re.M)
    text = re.sub(r"^SHARED_DIR=\S+", "SHARED_DIR=/v-shared-dir", text, flags=re.M)   # 절대 경로(2026-11-03 ③ 형식 검사)
    text = re.sub(r"^REGISTRY_CLUSTER_IP=\S+", "REGISTRY_CLUSTER_IP=10.96.0.50", text, flags=re.M)   # IPv4(④)
    text = re.sub(r"^PORTAL_DOMAIN=\S*", "PORTAL_DOMAIN=portal.example", text, flags=re.M)   # 호스트 이름(2026-11-16 — Ingress host, 필수)
    vals = tmp_path / "values.env"
    vals.write_text(text)
    return vals


def _render(tmp_path, mfu_tag, *args, **extra_env):
    prod = tmp_path / "overlays" / "prod"
    shutil.copytree(DEPLOY / "overlays/prod", prod, ignore=shutil.ignore_patterns("values.env"))
    shutil.copytree(DEPLOY / "platform", tmp_path / "platform")      # 렌더러 본체(2026-11-03 ④)가 플랫폼 층도 낸다
    shutil.copytree(DEPLOY / "addons", tmp_path / "addons")          # ⑤ 애드온·DB 층(2026-11-03)
    for name in ("versions.env", "images.lock"):
        shutil.copy(DEPLOY / name, tmp_path / name)
    shutil.copy(DEPLOY / "render.sh", tmp_path / "render.sh")         # prod/render.sh(호환 진입점)가 ../../render.sh 로 넘긴다
    env, log = _env(tmp_path, VALUES_ENV=str(_values(tmp_path, mfu_tag)), **extra_env)
    r = subprocess.run(["sh", str(prod / "render.sh"), *args], env=env, capture_output=True, text=True, timeout=60)
    return r, log


def test_render_live_tag_reads_from_the_named_context(tmp_path):
    r, log = _render(tmp_path, "live", "--context", "known")
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "live: MFU_TAG=d7" in r.stderr
    assert [c for c in _cluster_calls(log)] == [
        "--context known -n dms get configmap dms-config -o jsonpath={.data.DMS_JOB_IMAGE}"]


@pytest.mark.parametrize("image, tag", [
    ("reg/dms-mpifileutils:d7@sha256:" + "a" * 64, "d7"),                          # 포탈 릴리스의 digest 고정(2026-12-12) — hex 가 아니라 태그
    ("10.96.0.50:5000/dms-mpifileutils:v1.2_x-3@sha256:" + "a" * 64, "v1.2_x-3"),
    ("10.96.0.50:5000/dms-mpifileutils:d7", "d7"),
])
def test_render_live_tag_drops_the_digest(tmp_path, image, tag):
    r, _ = _render(tmp_path, "live", "--context", "known", FAKE_JOB_IMAGE=image)
    assert r.returncode == 0 and f"live: MFU_TAG={tag}\n" in r.stderr, (r.stdout, r.stderr)


@pytest.mark.parametrize("image, why", [
    ("10.96.0.50:5000/dms-mpifileutils@sha256:" + "a" * 64, "태그(:) 가 없습니다"),   # 레지스트리 포트·hex 를 태그로 읽지 않는다
    ("10.96.0.50:5000/dms-mpifileutils", "태그(:) 가 없습니다"),
    ("reg/dms-mpifileutils:d7|x&y", "이미지 태그 문법"),                             # 렌더 sed 의 구분자·치환 특수 문자
    ("reg/dms-mpifileutils:", "이미지 태그 문법"),
])
def test_render_live_tag_refuses_an_image_without_a_usable_tag(tmp_path, image, why):
    r, _ = _render(tmp_path, "live", "--context", "known", FAKE_JOB_IMAGE=image)
    assert r.returncode == 2 and why in r.stderr, (r.stdout, r.stderr)


def test_render_with_explicit_tags_never_calls_kubectl_even_with_a_context(tmp_path):
    r, log = _render(tmp_path, "d42", "--context", "nope")
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _calls(log) == []


def test_render_live_tag_with_an_unknown_context_fails(tmp_path):
    r, log = _render(tmp_path, "live", KUBE_CONTEXT="nope")
    assert r.returncode == 2 and "컨텍스트 'nope'" in r.stderr
    assert _cluster_calls(log) == []


def test_render_live_tag_without_any_context_fails_instead_of_reading_the_current_one(tmp_path):
    # 2026-11-03 ⑦: 'live' 를 current-context 로 읽으면 엉뚱한 클러스터의 태그로 렌더된다 — 컨텍스트가 없으면 kubectl 을 부르지 않고 멈춘다.
    r, log = _render(tmp_path, "live")
    assert r.returncode == 2 and "--context" in r.stderr, (r.stdout, r.stderr)
    assert _calls(log) == []
