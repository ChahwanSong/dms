"""deploy/overlays/pin-images.sh — 라이브의 digest 고정을 유지하는 적용 디렉터리(2026-12-12, 포탈 릴리스의 digest 고정).

렌더는 진짜 `kubectl kustomize`(로컬, KUBECONFIG=/dev/null)이고 클러스터 조회와 레지스트리 HEAD 만 가짜다 — 이 호스트의 kubectl 은 실
테스트베드를 가리키므로 조회가 새어 나가지 않게 PATH 앞의 심이 전부 받는다. 설치기(deploy/install.sh·overlays/ssc/install.sh)는 사본에서
처음부터 끝까지 돌려 「포탈 릴리스 뒤 설정만 바꾼 재설치가 고정을 풀지 않는다」를 본다."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from overlay_render import KUBECTL, REPO_ROOT, doc, needs_kubectl

pytestmark = needs_kubectl

A, B, C = ("sha256:" + x * 32 for x in ("a1", "b2", "c3"))
REG = "pkg-01:5000"

# 조회: FAKE_LIVE_<이름(-→_)> = 라이브 이미지, FAKE_GET_FAIL=1 = 연결 실패. kustomize 는 진짜로 넘긴다. 나머지(설치기의 게이트·apply)는 성공.
KUBECTL_SHIM = r"""#!/bin/sh
printf '%s\n' "$*" >> "$FAKE_LOG"
case " $* " in *" kustomize "*) KUBECONFIG=/dev/null exec "$REAL_KUBECTL" "$@" ;; esac
[ "$1" != --context ] || shift 2
case "$*" in
  "config current-context") echo dms; exit 0 ;;
  "config get-contexts dms") exit 0 ;;
  "config get-contexts "*) exit 1 ;;
  *" get secret dms-secrets -o "*) for k in DMS_DATABASE_URL DMS_SHARED_TOKEN DMS_ADMIN_TOKEN DMS_SESSION_SECRET DMS_LDAP_BIND_PW; do echo "$k=x"; done; exit 0 ;;
  # ssc 설치기의 엣지 게이트(웹 노드 라벨·hostNetwork ingress-nginx)
  "get node "*web-node*|*" get pod "*hostNetwork*) echo true; exit 0 ;;
  *" get pod "*nodeName*) echo v-web-node; exit 0 ;;
  *" get pods "*component=controller*) echo ctrl-0; exit 0 ;;
esac
name=$(printf '%s\n' "$*" | sed -n 's/.* get \(deploy\|ds\)[ /]\([a-z-]*\) .*/\2/p' | tr '-' '_')
[ -n "$name" ] || exit 0
[ -z "${FAKE_GET_FAIL:-}" ] || { echo 'Unable to connect to the server' >&2; exit 1; }
eval "printf '%s' \"\${FAKE_LIVE_$name:-}\""
"""
# 레지스트리: FAKE_REG(줄마다 "<리포>/<태그|digest> <digest>") 에 있으면 200, 없으면 v2 404. FAKE_REG_DOWN=1 = 무응답.
CURL_SHIM = r"""#!/bin/sh
for u in "$@"; do case "$u" in http://*) url=$u ;; esac; done
[ -z "${FAKE_REG_DOWN:-}" ] || { printf 'http_code: 000\n'; exit 7; }
ref=$(printf '%s' "$url" | sed 's|^http://[^/]*/v2/||; s|/manifests/|/|')
d=$(printf '%s\n' "$FAKE_REG" | awk -v r="$ref" '$1 == r { print $2 }')
if [ -n "$d" ]; then printf 'HTTP/1.1 200 OK\r\nDocker-Content-Digest: %s\r\nDocker-Distribution-Api-Version: registry/2.0\r\nhttp_code: 200\n' "$d"
else printf 'HTTP/1.1 404 Not Found\r\nDocker-Distribution-Api-Version: registry/2.0\r\nhttp_code: 404\n'; fi
"""
# 컨테이너 런타임: 늘 실패하고 무엇을 시켰는지만 남긴다.
NO_RUNTIME_SHIM = """#!/bin/sh
printf 'runtime %s\\n' "$*" >> "$FAKE_LOG"
exit 1
"""


@pytest.fixture
def tree(tmp_path):
    """deploy 사본(오버레이 옆에 래퍼를 쓰므로 저장소 안에서 돌리지 않는다). 태그를 t1 으로 고정해 오버레이 bump 와 무관하게 한다."""
    root = tmp_path / "deploy"
    shutil.copytree(REPO_ROOT / "deploy", root, ignore=shutil.ignore_patterns("values.env", ".*rendered", ".pinned"))
    k = root / "overlays" / "testbed" / "kustomization.yaml"
    k.write_text(re.sub(r"newTag: \S+", "newTag: t1", k.read_text()))
    b = tmp_path / "bin"
    b.mkdir()
    # 설치기의 1b(이미지 push)가 이 호스트의 진짜 docker·podman 을 부르지 않게 막는다 -- 로컬에 같은 이름의 이미지가 있으면 시험이 실
    # 레지스트리에 push 했을 것이다(2026-12-13 이식 검토). push 실패는 설치기에서 WARN 이라 나머지 흐름은 그대로 돈다.
    for name, text in (("kubectl", KUBECTL_SHIM), ("curl", CURL_SHIM), ("docker", NO_RUNTIME_SHIM), ("podman", NO_RUNTIME_SHIM)):
        (b / name).write_text(text)
        (b / name).chmod(0o755)
    return root


def _env(tree, live, reg="", **extra):
    log = tree.parent / "kubectl.log"
    log.write_text("")
    return {"PATH": f"{tree.parent / 'bin'}{os.pathsep}/usr/bin:/bin", "REAL_KUBECTL": KUBECTL, "FAKE_LOG": str(log),
            "FAKE_REG": reg, **{f"FAKE_LIVE_{k}": v for k, v in live.items()}, **extra}


def _pin(tree, live, reg="", *, args=("--context", "dms"), target="testbed", **extra):
    return subprocess.run(["sh", str(tree / "overlays" / "pin-images.sh"), str(tree / "overlays" / target), *args],
                          env=_env(tree, live, reg, **extra), capture_output=True, text=True, timeout=60)


def _guard(tree, directory, live):
    return subprocess.run(["sh", str(tree / "overlays" / "guard-images.sh"), str(directory), "--context", "dms"],
                          env=_env(tree, live), capture_output=True, text=True, timeout=60)


def _images(directory) -> dict:
    out = subprocess.run([KUBECTL, "kustomize", str(directory)], env={**os.environ, "KUBECONFIG": os.devnull},
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return {f"{k}/{n}": re.findall(r"(?m)^ +(?:- )?image: (\S+)$", doc(out.stdout, k, n))
            for k, n in (("Deployment", "dms-api"), ("Deployment", "dms-controller"), ("DaemonSet", "dms-agent"), ("Job", "dms-migrate"))}


def test_wrapper_keeps_each_workloads_own_live_digest_and_passes_the_guard(tree):
    # 한쪽만 재배포해 api 와 controller 의 digest 가 다르다 — 이미지 이름 단위 변환으로는 못 나눈다.
    live = {"dms_api": f"{REG}/dms:t1@{A}", "dms_controller": f"{REG}/dms:t1@{B}", "dms_agent": f"{REG}/dms-agent:t1@{C}"}
    reg = f"dms/t1 {A}\ndms/{A} {A}\ndms/{B} {B}\ndms-agent/t1 {C}\ndms-agent/{C} {C}"
    r = _pin(tree, live, reg)
    out = Path(r.stdout.strip())
    assert r.returncode == 0 and r.stdout.count("\n") == 1 and out == tree / "overlays" / ".pinned" / "testbed", (r.stdout, r.stderr)
    assert _images(out) == {"Deployment/dms-api": [f"{REG}/dms:t1@{A}"] * 2, "Deployment/dms-controller": [f"{REG}/dms:t1@{B}"] * 2,
                            "DaemonSet/dms-agent": [f"{REG}/dms-agent:t1@{C}"], "Job/dms-migrate": [f"{REG}/dms:t1@{A}"]}
    assert "dms-controller: t1 을(를) 라이브 digest" in r.stderr and "다시 빌드됨" in r.stderr      # t1 은 지금 A — controller 는 옛 B
    assert (out / "kube-context").read_text() == (tree / "overlays" / "testbed" / "kube-context").read_text()
    g = _guard(tree, out, live)
    assert g.returncode == 0 and f"apply -k {out}" in g.stdout, (g.stdout, g.stderr)
    # 오버레이를 그대로 겨누면 가드가 막고 이 스크립트를 안내한다.
    g = _guard(tree, tree / "overlays" / "testbed", live)
    assert g.returncode == 3 and "pin-images.sh" in g.stderr, (g.stdout, g.stderr)


def test_wrapper_changes_nothing_but_images(tree):
    r = _pin(tree, {"dms_api": f"{REG}/dms:t1@{A}"}, f"dms/{A} {A}")
    assert r.returncode == 0, r.stderr
    renders = [subprocess.run([KUBECTL, "kustomize", str(d)], env={**os.environ, "KUBECONFIG": os.devnull}, capture_output=True,
                              text=True, timeout=60, check=True).stdout for d in (tree / "overlays" / "testbed", r.stdout.strip())]
    assert renders[0] == renders[1].replace(f"@{A}", "") and renders[0] != renders[1]


def test_no_pin_first_install_or_another_tag_returns_the_input_dir(tree):
    src = tree / "overlays" / "testbed"
    stale = tree / "overlays" / ".pinned" / "testbed"
    for live in ({}, {"dms_api": f"{REG}/dms:t1"}, {"dms_api": f"{REG}/dms:t0@{A}"}, {"dms_api": f"other:5000/dms:t1@{A}"}):
        stale.mkdir(parents=True)                              # 낡은 래퍼는 매번 지운다
        r = _pin(tree, live, f"dms/{A} {A}")
        assert r.returncode == 0 and r.stdout == f"{src}\n" and not stale.exists(), (live, r.stdout, r.stderr)


def test_unknown_is_not_no_pin(tree):
    live = {"dms_api": f"{REG}/dms:t1@{A}"}
    r = _pin(tree, live, FAKE_GET_FAIL="1")                    # 라이브를 못 읽음 → 멈춘다
    assert r.returncode == 2 and r.stdout == "" and "읽지 못했다" in r.stderr, (r.stdout, r.stderr)
    r = _pin(tree, {"dms_api": f"{REG}/dms:t1@sha256:zz"})     # 고정 모양이 이상함
    assert r.returncode == 2 and r.stdout == "", (r.stdout, r.stderr)
    r = _pin(tree, live, args=("--context", "typo"))
    assert r.returncode == 2 and "typo" in r.stderr, (r.stdout, r.stderr)
    r = _pin(tree, live, FAKE_REG_DOWN="1")                    # 레지스트리 무응답 → 경고하고 고정은 유지
    assert r.returncode == 0 and ".pinned" in r.stdout and "있는지 모른다" in r.stderr, (r.stdout, r.stderr)


def test_a_pinned_digest_the_registry_lost_stops_and_allow_unpin_is_the_way_out(tree):
    live = {"dms_api": f"{REG}/dms:t1@{A}"}
    r = _pin(tree, live, f"dms/t1 {B}")                        # 같은 태그 재빌드 뒤 GC — 옛 digest 가 없다
    assert r.returncode == 1 and r.stdout == "" and "재배포" in r.stderr, (r.stdout, r.stderr)
    r = _pin(tree, live, f"dms/t1 {B}", ALLOW_UNPIN="1")
    assert r.returncode == 0 and r.stdout == f"{tree / 'overlays' / 'testbed'}\n", (r.stdout, r.stderr)


def test_wrapping_a_wrapper_is_refused(tree):
    _pin(tree, {"dms_api": f"{REG}/dms:t1@{A}"}, f"dms/{A} {A}")
    r = _pin(tree, {}, target=".pinned/testbed")
    assert r.returncode == 2 and "래퍼" in r.stderr, (r.stdout, r.stderr)


def _values(tree, site):
    text = (tree / "overlays" / site / "values.env.example").read_text()
    text = re.sub(r"\bREPLACE_([A-Z_]+)", lambda m: "v-" + m.group(1).lower().replace("_", "-"), text)
    for k, v in (("REGISTRY", REG), ("DMS_TAG", "live"), ("DMS_AGENT_TAG", "live")):
        text = re.sub(rf"(?m)^{k}=.*$", f"{k}={v}", text)
    f = tree.parent / "values.env"
    f.write_text(text)
    return str(f)


@pytest.mark.parametrize("site,script", [("prod", "install.sh"), ("ssc", "overlays/ssc/install.sh")])
def test_site_installer_keeps_the_pin_with_live_tags(tree, site, script):
    # 포탈 릴리스 뒤 설정만 바꾼 재설치: live 는 digest 를 떼고 태그를 읽고(떼지 않으면 64자리 hex 가 태그로 렌더된다), 적용은 래퍼로 한다.
    live = {"dms_api": f"{REG}/dms:d213@{A}", "dms_controller": f"{REG}/dms:d213@{A}", "dms_agent": f"{REG}/dms-agent:d210"}
    reg = f"dms/d213 {A}\ndms/{A} {A}\ndms-agent/d210 {C}"
    env = _env(tree, live, reg, VALUES_ENV=_values(tree, site))
    r = subprocess.run(["sh", str(tree / script)], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, (r.stdout, r.stderr)
    out = tree / "overlays" / ".pinned" / f"{site}-rendered"
    assert "live: DMS_TAG=d213" in r.stderr and f"적용 대상: {out}" in r.stdout
    log = (tree.parent / "kubectl.log").read_text().splitlines()
    assert [c for c in log if c.startswith("apply ")] == [f"apply -k {out}"], log
    assert not [c for c in log if c.startswith("runtime push")], log      # 시험이 이미지를 밀지 않는다
    assert _images(out) == {"Deployment/dms-api": [f"{REG}/dms:d213@{A}"] * 2, "Deployment/dms-controller": [f"{REG}/dms:d213@{A}"] * 2,
                            "DaemonSet/dms-agent": [f"{REG}/dms-agent:d210"], "Job/dms-migrate": [f"{REG}/dms:d213@{A}"]}


def test_prod_verify_reports_a_pinned_digest_the_registry_lost(tree):
    live = {"dms_api": f"{REG}/dms:d213@{A}", "dms_controller": f"{REG}/dms:d213@{B}", "dms_agent": f"{REG}/dms-agent:d210"}

    def lines(**extra):
        r = subprocess.run(["sh", str(tree / "verify.sh")], env=_env(tree, live, f"dms/{A} {A}", **extra),
                           capture_output=True, text=True, timeout=120)
        return [ln for ln in r.stdout.splitlines() if "digest" in ln]
    got = lines()
    assert len(got) == 2 and "PASS" in got[0] and f"d213@{A[:19]}" in got[0] and "FAIL" in got[1] and B[:19] in got[1], got
    got = lines(FAKE_REG_DOWN="1")                             # 못 물어봤으면 모름 — 실패로 세지 않는다
    assert len(got) == 2 and all("INFO" in ln and "HTTP 000" in ln for ln in got), got
