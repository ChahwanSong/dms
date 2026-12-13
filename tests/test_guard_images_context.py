"""deploy/overlays/guard-images.sh 의 컨텍스트 대조(2026-10-21 — 테스트베드가 둘이 되며).

두 클러스터(ssc = 컨텍스트 dms, k8s = 컨텍스트 dmsk8s)가 같은 네임스페이스 이름(dms)을 쓰므로 "엉뚱한 클러스터에
apply" 가 새 사고 유형이다. 오버레이 디렉터리의 `kube-context` 파일이 그 오버레이 전용 컨텍스트를 고정하고, 가드는
겨눈 컨텍스트(--context > KUBE_CONTEXT > 현재 컨텍스트)가 다르면 exit 4 로 거부한다. 파일이 없는 오버레이(prod·ssc
사이트)는 종전 동작 그대로다(install.sh 는 컨텍스트 없이 부른다).

실 kubectl 은 이 호스트에서 실 테스트베드를 가리킨다 -- PATH 앞에 가짜 kubectl 을 두고 실 kubectl 이 불리지 않는지
(가짜가 모든 호출을 기록한다) 함께 본다. 이 호스트 /bin/sh = dash 로 실제 스크립트를 돌린다.
"""
import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
GUARD = REPO_ROOT / "deploy" / "overlays" / "guard-images.sh"

RENDERED = """\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: dms-api
  namespace: dms
spec:
  template:
    spec:
      containers:
      - image: reg/dms:k1
        name: api
---
apiVersion: apps/v1
kind: DaemonSet
metadata:
  name: dms-agent
  namespace: dms
spec:
  template:
    spec:
      containers:
      - args:
        - agent
        command:
        - dms
        image: reg/dms-agent:k1
        name: agent
"""

# 가짜 kubectl: 모든 호출을 FAKE_LOG 에 한 줄씩 남긴다. get 은 워크로드 이름별 FAKE_LIVE_<이름(-→_)> 를 라이브
# 이미지로 돌려주고, 없으면 NotFound(= 첫 설치 — --ignore-not-found 면 진짜처럼 성공 + 빈 값). initContainer 조회는 FAKE_INIT_<이름>
# (없으면 본 컨테이너와 같은 이미지), FAKE_GET_FAIL=1 이면 모든 get 이 연결 실패다.
FAKE_KUBECTL = r"""#!/bin/sh
printf '%s\n' "$*" >> "$FAKE_LOG"
if [ "$1" = "kustomize" ]; then cat "$FAKE_RENDER"; exit 0; fi
if [ "$1" = "config" ]; then
  case "$2" in
    current-context)
      if [ -n "${FAKE_CURRENT:-}" ]; then echo "$FAKE_CURRENT"; exit 0; fi
      echo "error: current-context is not set" >&2; exit 1 ;;
    get-contexts)
      for c in ${FAKE_CONTEXTS:-}; do [ "$c" = "$3" ] && { echo "$c"; exit 0; }; done
      echo "error: context $3 not found" >&2; exit 1 ;;
  esac
  exit 1
fi
if [ -n "${FAKE_GET_FAIL:-}" ]; then echo 'Unable to connect to the server: dial tcp: i/o timeout' >&2; exit 1; fi
name=$(printf '%s\n' "$*" | sed -n 's/.* get [a-z]* \([a-z-]*\) .*/\1/p' | tr '-' '_')
eval "live=\${FAKE_LIVE_$name:-}"
case "$*" in *initContainers*) eval "live=\${FAKE_INIT_$name-$live}" ;; esac
if [ -n "$live" ]; then printf '%s' "$live"; exit 0; fi
case "$*" in *--ignore-not-found*) exit 0 ;; esac
echo 'Error from server (NotFound)' >&2; exit 1
"""

LIVE_SAME = {"FAKE_LIVE_dms_api": "reg/dms:k1", "FAKE_LIVE_dms_agent": "reg/dms-agent:k1"}


def _overlay(tmp_path, context_file=None, name="ovl"):
    d = tmp_path / name
    d.mkdir()
    (d / "kustomization.yaml").write_text("resources: []\n")   # 가짜 kubectl 은 읽지 않는다
    if context_file is not None:
        (d / "kube-context").write_text(context_file)
    return d


def _run(tmp_path, overlay, *args, current="dms", contexts="dms dmsk8s", live=None, extra_env=None, rendered=RENDERED):
    bindir = tmp_path / "bin"
    if not bindir.exists():
        bindir.mkdir()
        shim = bindir / "kubectl"
        shim.write_text(FAKE_KUBECTL)
        shim.chmod(0o755)
    (tmp_path / "rendered.yaml").write_text(rendered)
    log = tmp_path / "kubectl.log"
    log.write_text("")
    env = {"PATH": f"{bindir}{os.pathsep}/usr/bin:/bin",
           "FAKE_LOG": str(log), "FAKE_RENDER": str(tmp_path / "rendered.yaml"),
           "FAKE_CURRENT": current or "", "FAKE_CONTEXTS": contexts}
    env.update(live or {})
    env.update(extra_env or {})
    r = subprocess.run(["sh", str(GUARD), str(overlay), *args], env=env, capture_output=True, text=True,
                       timeout=30)
    calls = [ln for ln in log.read_text().splitlines() if ln]
    return r, calls


def _gets(calls):
    return [c for c in calls if " get " in f" {c} "]


# --- 고정된 오버레이(kube-context 있음) ----------------------------------------------

def test_k8s_overlay_against_the_ssc_context_is_refused_before_reading_live(tmp_path):
    ovl = _overlay(tmp_path, "# k8s\ndmsk8s\n")
    r, calls = _run(tmp_path, ovl, "--context", "dms", live=LIVE_SAME)
    assert r.returncode == 4, (r.stdout, r.stderr)
    assert "dmsk8s" in r.stderr and "dms" in r.stderr
    assert _gets(calls) == [] and not any(c.startswith("kustomize") for c in calls), calls


def test_ssc_overlay_against_the_k8s_context_is_refused(tmp_path):
    ovl = _overlay(tmp_path, "dms\n")
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", live=LIVE_SAME)
    assert r.returncode == 4, (r.stdout, r.stderr)


def test_matching_explicit_context_passes_and_pins_every_kubectl_read(tmp_path):
    ovl = _overlay(tmp_path, "dmsk8s\n")
    r, calls = _run(tmp_path, ovl, "--context", "dmsk8s", current="dms", live=LIVE_SAME)
    assert r.returncode == 0, (r.stdout, r.stderr)
    gets = _gets(calls)
    assert len(gets) == 2 and all(g.startswith("--context dmsk8s -n dms get ") for g in gets), gets
    assert f"kubectl --context dmsk8s apply -k {ovl}" in r.stdout


def test_context_equals_form_and_flag_order_are_accepted(tmp_path):
    ovl = _overlay(tmp_path, "dmsk8s\n")
    r, _ = _run(tmp_path, ovl, "--context=dmsk8s", "--allow-image-change", live=LIVE_SAME)
    assert r.returncode == 0, (r.stdout, r.stderr)


def test_without_explicit_context_the_current_context_must_match(tmp_path):
    # 종전 README 흐름(`sh guard-images.sh deploy/overlays/testbed`, 현재 컨텍스트 dms)은 그대로 통과하고,
    # 현재 컨텍스트가 다른 클러스터면 거부한다.
    ssc = _overlay(tmp_path, "dms\n", name="ssc")
    r, calls = _run(tmp_path, ssc, current="dms", live=LIVE_SAME)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert all(g.startswith("--context dms ") for g in _gets(calls)), calls
    k8s = _overlay(tmp_path, "dmsk8s\n", name="k8s")
    r, _ = _run(tmp_path, k8s, current="dms", live=LIVE_SAME)
    assert r.returncode == 4, (r.stdout, r.stderr)
    assert "현재 컨텍스트" in r.stderr


def test_no_current_context_with_a_pinned_overlay_is_refused(tmp_path):
    ovl = _overlay(tmp_path, "dmsk8s\n")
    r, _ = _run(tmp_path, ovl, current=None, live=LIVE_SAME)
    assert r.returncode == 4, (r.stdout, r.stderr)


def test_kube_context_env_is_used_and_the_argument_wins(tmp_path):
    ovl = _overlay(tmp_path, "dmsk8s\n")
    r, _ = _run(tmp_path, ovl, extra_env={"KUBE_CONTEXT": "dms"}, live=LIVE_SAME)
    assert r.returncode == 4 and "KUBE_CONTEXT" in r.stderr, (r.stdout, r.stderr)
    r, _ = _run(tmp_path, ovl, extra_env={"KUBE_CONTEXT": "dmsk8s"}, live=LIVE_SAME)
    assert r.returncode == 0, (r.stdout, r.stderr)
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", extra_env={"KUBE_CONTEXT": "dms"}, live=LIVE_SAME)
    assert r.returncode == 0, (r.stdout, r.stderr)


def test_empty_kube_context_file_is_a_configuration_error_not_unpinned(tmp_path):
    ovl = _overlay(tmp_path, "# 주석만\n\n")
    r, _ = _run(tmp_path, ovl, "--context", "dms", live=LIVE_SAME)
    assert r.returncode == 2, (r.stdout, r.stderr)


def test_image_change_is_still_refused_on_the_right_context(tmp_path):
    ovl = _overlay(tmp_path, "dmsk8s\n")
    live = {"FAKE_LIVE_dms_api": "reg/dms:k0", "FAKE_LIVE_dms_agent": "reg/dms-agent:k1"}
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", live=live)
    assert r.returncode == 3, (r.stdout, r.stderr)
    assert "Deployment/dms-api: live=reg/dms:k0 -> overlay=reg/dms:k1" in r.stderr
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", live=live, extra_env={"ALLOW_IMAGE_CHANGE": "1"})
    assert r.returncode == 0, (r.stdout, r.stderr)


# --- 고정 없는 오버레이(prod·ssc 사이트) — 종전 동작 ---------------------------------

def test_unpinned_overlay_without_context_keeps_the_old_behaviour(tmp_path):
    ovl = _overlay(tmp_path)
    live = {"FAKE_LIVE_dms_api": "reg/dms:k0", "FAKE_LIVE_dms_agent": "reg/dms-agent:k1"}
    r, calls = _run(tmp_path, ovl, current="dmsk8s", live=live)
    assert r.returncode == 3, (r.stdout, r.stderr)
    assert not any(c.startswith("config") for c in calls), calls          # 현재 컨텍스트를 묻지도 않는다
    assert _gets(calls) and all(g.startswith("-n dms get ") for g in _gets(calls)), calls
    r, _ = _run(tmp_path, ovl, "--allow-image-change", live=live)
    assert r.returncode == 0, (r.stdout, r.stderr)
    r, _ = _run(tmp_path, ovl)                                             # 첫 설치(라이브 없음)
    assert r.returncode == 0, (r.stdout, r.stderr)


def test_unpinned_overlay_with_context_reads_live_through_that_context(tmp_path):
    ovl = _overlay(tmp_path)
    r, calls = _run(tmp_path, ovl, "--context", "dmsk8s", live=LIVE_SAME)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert all(g.startswith("--context dmsk8s ") for g in _gets(calls)), calls


def test_unpinned_overlay_refuses_an_env_context_that_differs_from_the_current_one(tmp_path):
    # install.sh(prod·ssc)는 가드를 컨텍스트 없이 부르고 현재 컨텍스트로 apply 한다 -- 셸에 남은 KUBE_CONTEXT 가 다른
    # 클러스터를 가리키면 가드가 엉뚱한 라이브를 보고 통과시킨다. 모호하면 거부, 같으면 통과, 명시 --context 는 존중.
    ovl = _overlay(tmp_path)
    r, calls = _run(tmp_path, ovl, current="dms", extra_env={"KUBE_CONTEXT": "dmsk8s"}, live=LIVE_SAME)
    assert r.returncode == 4 and "KUBE_CONTEXT" in r.stderr, (r.stdout, r.stderr)
    assert _gets(calls) == [], calls
    r, _ = _run(tmp_path, ovl, current="dms", extra_env={"KUBE_CONTEXT": "dms"}, live=LIVE_SAME)
    assert r.returncode == 0, (r.stdout, r.stderr)
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", current="dms", extra_env={"KUBE_CONTEXT": "dmsk8s"},
                live=LIVE_SAME)
    assert r.returncode == 0, (r.stdout, r.stderr)


def test_unknown_context_fails_instead_of_looking_like_a_first_install(tmp_path):
    # 오타 컨텍스트면 라이브 조회가 전부 실패해 "첫 설치" 로 통과할 뻔한다 -- kubeconfig 에서 먼저 거른다.
    ovl = _overlay(tmp_path)
    r, calls = _run(tmp_path, ovl, "--context", "dmsk8z", live=LIVE_SAME)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert _gets(calls) == [], calls


@pytest.mark.parametrize("args", [[], ["--context"], ["--context", ""], ["--bogus"], ["--context="]])
def test_usage_errors_exit_2(tmp_path, args):
    ovl = _overlay(tmp_path)
    if args == []:
        r = subprocess.run(["sh", str(GUARD)], capture_output=True, text=True, timeout=30,
                           env={"PATH": "/usr/bin:/bin"})
    else:
        r, _ = _run(tmp_path, ovl, *args)
    assert r.returncode == 2, (args, r.stdout, r.stderr)


# --- digest 고정(2026-12-12 — 포탈 릴리스가 <태그>@sha256:… 로 고정한다) ------------------------------------------------

DIG_A, DIG_B = "sha256:" + "a1" * 32, "sha256:" + "b2" * 32

# api 만 — 본 컨테이너 + initContainer migrate(kustomize 출력 모양: 키 정렬, containers 다음 initContainers).
RENDERED_INIT = """\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: dms-api
  namespace: dms
spec:
  template:
    spec:
      containers:
      - env:
        - name: image
          value: "x"
        image: reg/dms:k1
        name: api
      initContainers:
      - args:
        - migrate
        image: reg/dms:k1
        name: migrate
      volumes: []
"""


def test_unpinning_the_same_tag_is_refused_even_with_allow_image_change(tmp_path):
    # 태그는 같아 되돌림처럼 보이지 않지만, 손 apply 는 포탈 릴리스의 digest 고정을 푼다 — 옛 같은 태그를 캐시한 노드가 옛 이미지로 돈다.
    ovl = _overlay(tmp_path, "dmsk8s\n", name="testbed-k8s")
    live = {**LIVE_SAME, "FAKE_LIVE_dms_api": f"reg/dms:k1@{DIG_A}"}
    for extra in (None, {"ALLOW_IMAGE_CHANGE": "1"}):
        r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", live=live, extra_env=extra)
        assert r.returncode == 3, (extra, r.stdout, r.stderr)
        assert f"Deployment/dms-api: live=reg/dms:k1@{DIG_A} -> overlay=reg/dms:k1" in r.stderr
        assert f"pin-images.sh {ovl} --context dmsk8s)" in r.stderr and "ALLOW_UNPIN=1" in r.stderr
        assert "포탈 릴리스를 되돌릴 수 있음" not in r.stderr                       # 태그 되돌림 안내와 섞지 않는다
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", live=live, extra_env={"ALLOW_UNPIN": "1"})
    assert r.returncode == 0 and "digest 고정 풀기 허용" in r.stdout and "변경 없음" not in r.stdout, (r.stdout, r.stderr)


def test_unpin_advice_on_a_stale_wrapper_points_back_to_the_source_dir(tmp_path):
    # pin-images.sh 뒤에 포탈이 다른 워크로드를 새로 고정한 경합 — 래퍼에 래퍼를 씌우라고 하지 않고 원래 디렉터리에서 다시 만들라고 한다.
    d = tmp_path / ".pinned" / "prod-rendered"
    d.mkdir(parents=True)
    (d / "kustomization.yaml").write_text("resources:\n  - ../../.prod-rendered\npatches: []\n")
    r, _ = _run(tmp_path, d, live={**LIVE_SAME, "FAKE_LIVE_dms_agent": f"reg/dms-agent:k1@{DIG_A}"})
    assert r.returncode == 3 and f"pin-images.sh {tmp_path}/.prod-rendered)" in r.stderr, r.stderr


def test_a_different_tag_under_a_pin_is_an_image_change_not_an_unpin(tmp_path):
    ovl = _overlay(tmp_path, "dmsk8s\n")
    live = {**LIVE_SAME, "FAKE_LIVE_dms_api": f"reg/dms:k0@{DIG_A}"}
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", live=live, extra_env={"ALLOW_UNPIN": "1"})
    assert r.returncode == 3 and "ALLOW_IMAGE_CHANGE=1" in r.stderr, (r.stdout, r.stderr)
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", live=live, extra_env={"ALLOW_IMAGE_CHANGE": "1"})
    assert r.returncode == 0, (r.stdout, r.stderr)


def test_the_pinned_wrapper_render_matches_the_live_pin_and_another_digest_is_a_change(tmp_path):
    # pin-images.sh 가 만든 래퍼의 렌더: 이미지가 digest 까지 같으면 통과, 그 사이 포탈이 다른 digest 로 릴리스했으면(경합) 되돌림이라 거부.
    ovl = _overlay(tmp_path, "dmsk8s\n")
    rendered = RENDERED.replace("reg/dms:k1", f"reg/dms:k1@{DIG_A}")
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", rendered=rendered, live={**LIVE_SAME, "FAKE_LIVE_dms_api": f"reg/dms:k1@{DIG_A}"})
    assert r.returncode == 0 and "변경 없음" in r.stdout, (r.stdout, r.stderr)
    for now in (f"reg/dms:k1@{DIG_B}", "reg/dms:k1"):
        r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", rendered=rendered, live={**LIVE_SAME, "FAKE_LIVE_dms_api": now},
                    extra_env={"ALLOW_UNPIN": "1"})
        assert r.returncode == 3 and "ALLOW_IMAGE_CHANGE=1" in r.stderr, (now, r.stdout, r.stderr)


def test_init_container_images_are_compared_by_name(tmp_path):
    ovl = _overlay(tmp_path, "dmsk8s\n")
    base = {"FAKE_LIVE_dms_api": "reg/dms:k1"}
    r, calls = _run(tmp_path, ovl, "--context", "dmsk8s", rendered=RENDERED_INIT, live=base)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert [c for c in _gets(calls) if "initContainers" in c] == [
        '--context dmsk8s -n dms get deploy dms-api --ignore-not-found -o jsonpath={.spec.template.spec.initContainers[?(@.name=="migrate")].image}']
    # 본 컨테이너는 같고 migrate 만 다르다 — 전에는 보지 않아 조용히 통과했다.
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", rendered=RENDERED_INIT, live={**base, "FAKE_INIT_dms_api": "reg/dms:k0"})
    assert r.returncode == 3 and "Deployment/dms-api(initContainer migrate): live=reg/dms:k0 -> overlay=reg/dms:k1" in r.stderr, r.stderr
    # 둘이 같은 이미지에서 같은 이미지로 바뀌면 줄 하나(보통의 태그 변경 — 출력은 종전 그대로).
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", rendered=RENDERED_INIT, live={"FAKE_LIVE_dms_api": "reg/dms:k0"})
    assert r.returncode == 3 and r.stderr.count("live=reg/dms:k0") == 1 and "initContainer" not in r.stderr, r.stderr
    # 라이브에 그 initContainer 가 없으면(옛 매니페스트) 비교할 것이 없다 — 이미지 되돌림이 아니다.
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", rendered=RENDERED_INIT, live={**base, "FAKE_INIT_dms_api": ""})
    assert r.returncode == 0, (r.stdout, r.stderr)


def test_a_failed_live_read_is_unknown_not_a_first_install(tmp_path):
    # 전에는 get 실패(권한·연결)를 모두 「첫 설치」로 읽어 통과시켰다 — 되돌림과 digest 고정 풀기가 순간 장애에 조용히 지나간다.
    ovl = _overlay(tmp_path, "dmsk8s\n")
    r, _ = _run(tmp_path, ovl, "--context", "dmsk8s", live=LIVE_SAME, extra_env={"FAKE_GET_FAIL": "1"})
    assert r.returncode == 2 and "읽지 못했다" in r.stderr and "apply -k" not in r.stdout, (r.stdout, r.stderr)


# --- 저장소의 실제 고정값 -------------------------------------------------------------

def _pinned(overlay_dir: Path):
    path = overlay_dir / "kube-context"
    if not path.is_file():
        return None
    r = subprocess.run(["sh", "-c", "sed -e 's/#.*$//' -e 's/[[:space:]]//g' \"$1\" | grep -v '^$' | head -n 1",
                        "sh", str(path)], capture_output=True, text=True, timeout=10)
    return r.stdout.strip()


# 오버레이 → 고정 컨텍스트(None = kube-context 없음). 브랜치마다 싣는 오버레이가 다르다(2026-10-22 브랜치 분리 —
# main·dms-ssc = testbed·prod(+ssc), dms-k8s = testbed-k8s·prod) — 이 표는 공용이고 검사는 **있는** 오버레이만 본다.
_PINS = {
    "testbed": "dms",          # ssc 테스트베드(dms-cp1) — main·dms-ssc
    "testbed-k8s": "dmsk8s",   # k8s 테스트베드(k8s-cp1), LDAP 없음 — dms-k8s
    "prod": None,              # 사이트 설치기(install.sh)는 컨텍스트 없이 부른다
    "ssc": None,               # SSC 사이트 설치기(dms-ssc) — 같은 이유
}


def test_repo_testbed_overlays_are_pinned_to_their_clusters():
    overlays = REPO_ROOT / "deploy" / "overlays"
    present = sorted(p.parent.name for p in overlays.glob("*/kustomization.yaml"))
    unknown = [o for o in present if o not in _PINS]
    assert unknown == [], f"새 오버레이 {unknown} — _PINS 에 고정 컨텍스트(또는 None)를 적어라"
    assert any(_PINS[o] for o in present), f"테스트베드 오버레이(kube-context 고정)가 하나도 없다: {present}"
    for o in present:
        assert _pinned(overlays / o) == _PINS[o], o
