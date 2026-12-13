#!/bin/sh
# 오버레이 apply 가드(2026-09-14): 렌더된 워크로드 이미지가 **라이브와 다르면 거부**한다.
# 명시 플래그(ALLOW_IMAGE_CHANGE=1 또는 --allow-image-change)가 있을 때만 통과.
#
# 왜: 포탈 릴리스는 라이브 워크로드만 바꾸고 오버레이 파일(newTag / values.env DMS_TAG)은
# 그대로다. 그 뒤 설정 변경 등으로 `kubectl apply -k` 를 다시 돌리면 오버레이의 옛 태그가
# 라이브를 **조용히 되돌린다**(테스트베드 d130→d129 실증, 프로덕션 실사고의 잔여 형태).
# 이 가드는 "apply -k 는 이미지를 암묵적으로 바꾸지 않는다"를 강제한다 -- 이미지를 바꾸려는
# apply 는 운영자가 플래그로 의도를 밝혀야 한다. 첫 설치(라이브 워크로드 없음)는 통과.
#
# 컨텍스트(2026-10-21, 테스트베드가 둘이 되며): 두 클러스터가 같은 네임스페이스(dms)를 쓰므로 엉뚱한 클러스터에
# apply 하는 것이 새 사고 유형이다. 오버레이 디렉터리에 `kube-context` 파일(첫 비주석 줄 = 컨텍스트 이름)이 있으면
# 그 오버레이는 그 컨텍스트 전용이다 -- 겨눈 컨텍스트(--context / KUBE_CONTEXT, 없으면 현재 컨텍스트)가 다르면
# 거부(exit 4). 예: dmsk8s 전용 오버레이를 dms 에, dms 전용을 dmsk8s 에. 파일이 없는 오버레이(prod·ssc 사이트)는
# 종전 그대로다(--context 를 주면 그 컨텍스트로 라이브를 읽을 뿐; 환경변수 KUBE_CONTEXT 만 있고 현재 컨텍스트와 다르면
# 부르는 install.sh 의 apply 대상과 어긋나므로 거부). 가드는 뒤따르는 apply 명령을 통제하지 못한다 --
# 통과 메시지가 출력하는 `kubectl --context <ctx> apply -k <dir>` 을 그대로 쓴다.
#
# digest 고정(2026-12-12): 포탈 릴리스는 이미지를 <reg>/<repo>:<tag>@sha256:… 로 고정한다(같은 태그를 다시 빌드해 재배포할 수 있게). 오버레이·
# values.env 는 태그만 알아서 그대로 apply 하면 그 고정을 푼다 -- 태그가 같으니 되돌림이 아닌 것처럼 보이지만, 옛 같은 태그를 캐시한 노드
# (imagePullPolicy IfNotPresent)가 옛 이미지로 돌아간다. 그래서 「repo:tag 는 같고 라이브만 고정」도 exit 3 이고, 안내는 고정을 유지하는 래퍼를
# 만드는 pin-images.sh 다(prod·ssc 설치기는 스스로 부른다). ALLOW_IMAGE_CHANGE=1 로는 열리지 않는다(태그를 바꾸는 뜻이지 고정을 푸는 뜻이
# 아니다) -- 일부러 풀 때만 env ALLOW_UNPIN=1. 본 컨테이너뿐 아니라 initContainers(api·controller 의 migrate)도 이름으로 견준다 -- 포탈은 둘을
# 함께 바꾸므로 하나만 다르면 어긋난 것이다.
#
# 사용: sh deploy/overlays/guard-images.sh <오버레이 디렉터리> [--allow-image-change] [--context <ctx>]
#       KUBE_CONTEXT=<ctx> 환경변수도 같다(인자가 이긴다).
#       (install.sh 가 apply 직전에 부른다; 테스트베드는 deploy/README.md 의 테스트베드 적용 절차 — 브랜치마다
#        싣는 테스트베드 오버레이가 다르다: main·dms-ssc = testbed(dms), dms-k8s = testbed-k8s(dmsk8s))
# 종료: 0 통과 / 2 사용법·렌더 실패·없는 컨텍스트·라이브 읽기 실패(2026-12-12 -- 「없음」(첫 설치)이 아니라 모름이다)
#       / 3 이미지 변경(digest 고정 풀기 포함) 거부 / 4 컨텍스트 불일치 거부
set -eu
usage() { echo "usage: $0 <overlay-dir> [--allow-image-change] [--context <ctx>]" >&2; exit 2; }
DIR="${1:-}"; [ -n "$DIR" ] || usage
case "$DIR" in -*) usage;; esac
shift
ALLOW="${ALLOW_IMAGE_CHANGE:-0}"
ALLOW_UP="${ALLOW_UNPIN:-0}"
CTX="${KUBE_CONTEXT:-}"; CTX_FROM="KUBE_CONTEXT"; [ -n "$CTX" ] || CTX_FROM=""
while [ $# -gt 0 ]; do
  case "$1" in
    --allow-image-change) ALLOW=1 ;;
    --context) [ $# -ge 2 ] && [ -n "$2" ] || usage; CTX="$2"; CTX_FROM="--context"; shift ;;
    --context=*) CTX="${1#--context=}"; [ -n "$CTX" ] || usage; CTX_FROM="--context" ;;
    *) usage ;;
  esac
  shift
done
NS="${DMS_NS:-dms}"

# 오버레이가 고정한 컨텍스트(kube-context 파일). 비어 있으면 설정 오류로 본다(조용히 "고정 없음"이 되지 않게).
EXPECT=""
if [ -f "$DIR/kube-context" ]; then
  EXPECT=$(sed -e 's/#.*$//' -e 's/[[:space:]]//g' "$DIR/kube-context" | grep -v '^$' | head -n 1 || true)
  [ -n "$EXPECT" ] || { echo "[guard] $DIR/kube-context 에 컨텍스트 이름이 없다" >&2; exit 2; }
  if [ -z "$CTX" ]; then
    CTX=$(kubectl config current-context 2>/dev/null || true)
    CTX_FROM="현재 컨텍스트"
    [ -n "$CTX" ] || { echo "[guard] 현재 컨텍스트가 없다 -- --context $EXPECT 로 다시" >&2; exit 4; }
  fi
  if [ "$CTX" != "$EXPECT" ]; then
    echo "[guard] 거부: $DIR 은 컨텍스트 '$EXPECT' 전용인데 '$CTX'($CTX_FROM) 를 겨눴다 -- 엉뚱한 클러스터에 apply 하게 된다." >&2
    echo "[guard] 맞는 짝: sh $0 $DIR --context $EXPECT && kubectl --context $EXPECT apply -k $DIR" >&2
    exit 4
  fi
elif [ "$CTX_FROM" = "KUBE_CONTEXT" ]; then
  # 고정 없는 오버레이 + 환경변수 컨텍스트: 부르는 스크립트(install.sh)는 현재 컨텍스트로 apply 하므로, 환경에 남은
  # KUBE_CONTEXT 가 다른 클러스터를 가리키면 가드가 엉뚱한 클러스터의 라이브를 보고 통과시킨다 -- 모호하면 거부한다.
  CUR=$(kubectl config current-context 2>/dev/null || true)
  if [ "$CTX" != "$CUR" ]; then
    echo "[guard] 거부: KUBE_CONTEXT='$CTX' 가 현재 컨텍스트 '${CUR:-없음}' 와 다르다 -- 고정(kube-context) 없는 오버레이라 apply 가 어느 클러스터로 갈지 모호하다." >&2
    echo "[guard] 의도한 것이면 --context $CTX 로 명시하고 apply 에도 같은 --context 를 쓴다." >&2
    exit 4
  fi
fi
if [ -n "$CTX" ]; then
  # 오타 컨텍스트로 라이브 조회가 전부 실패하면 "첫 설치" 로 보여 통과한다 -- kubeconfig 에서 먼저 확인한다.
  kubectl config get-contexts "$CTX" >/dev/null 2>&1 \
    || { echo "[guard] kubeconfig 에 컨텍스트 '$CTX' 가 없다" >&2; exit 2; }
  set -- --context "$CTX"
else
  set --
fi

rendered=$(kubectl kustomize "$DIR") || { echo "[guard] kustomize 실패: $DIR" >&2; exit 2; }
# 렌더 산출물에서 워크로드별 컨테이너 이미지(첫 컨테이너 = 본 컨테이너, 그다음 줄들 = initContainers)를 뽑는다. 줄마다
# "<종류>/<이름> <이미지> <- = 본 컨테이너 | initContainer 이름>". kustomize 출력은 키를 정렬해 컨테이너의 image 가 name 앞이다.
want=$(printf '%s\n' "$rendered" | awk '
  /^kind: / {kind=($2 == "Deployment" || $2 == "DaemonSet") ? $2 : ""; name=""; sec=""; img=""; next}
  kind=="" {next}
  /^  name: / && name=="" {name=$2}
  /^      (containers|initContainers):$/ {sec=$1; img=""; next}
  /^      [^ -]/ {sec=""}
  sec=="containers:" && /image: / {sub(/^.*image: */,""); print kind"/"name" "$0" -"; sec=""; next}
  sec=="initContainers:" && /^      (- |  )image: / {img=$NF}
  sec=="initContainers:" && /^      (- |  )name: / && img!="" {print kind"/"name" "img" "$NF; img=""}
')
[ -n "$want" ] || { echo "[guard] 렌더 산출물에 워크로드가 없다" >&2; exit 2; }

changes="" unpins="" main=""
while read -r ref img ctr; do
  kind=${ref%%/*}; name=${ref#*/}
  case "$kind" in Deployment) k=deploy;; DaemonSet) k=ds;; *) continue;; esac
  if [ "$ctr" = - ]; then what="$ref"; jp='{.spec.template.spec.containers[0].image}'
  else what="$ref(initContainer $ctr)"; jp="{.spec.template.spec.initContainers[?(@.name==\"$ctr\")].image}"; fi
  # 없음(첫 설치)은 --ignore-not-found 의 성공 + 빈 값이고, 읽기 실패(연결·권한)는 모름이다 -- 모름을 「첫 설치」로 읽으면 되돌림·고정 풀기가 조용히
  # 통과한다(2026-12-12).
  live=$(kubectl "$@" -n "$NS" get "$k" "$name" --ignore-not-found -o jsonpath="$jp" 2>/dev/null) || {
    echo "[guard] 라이브 $ref 를 읽지 못했다(연결·권한) -- 이미지가 바뀌는지 모르면 통과시키지 않는다. 확인: kubectl${CTX:+ --context $CTX} -n $NS get $k $name" >&2
    exit 2
  }
  # initContainer 가 본 컨테이너와 같은 이미지에서 같은 이미지로 바뀌면(보통 -- 한 이미지를 함께 쓴다) 본 컨테이너 줄 하나로 충분하다.
  [ "$ctr" = - ] && main="$live $img"
  [ "$ctr" != - ] && [ "$main" = "$live $img" ] && continue
  [ -z "$live" ] && continue                      # 첫 설치: 라이브 없음 -> 통과
  if [ "$live" != "$img" ]; then
    if [ "${live%%@*}" = "$img" ]; then unpins="$unpins
  $what: live=$live -> overlay=$img"
    else changes="$changes
  $what: live=$live -> overlay=$img"; fi
  fi
done <<EOF
$want
EOF

where=""; next="kubectl apply -k $DIR"
if [ -n "$CTX" ]; then where=" (context $CTX)"; next="kubectl --context $CTX apply -k $DIR"; fi
if [ -n "$changes" ]; then
  if [ "$ALLOW" != 1 ]; then
    echo "[guard] 거부: 이 apply 는 라이브 워크로드 이미지를 바꾼다(포탈 릴리스를 되돌릴 수 있음)$where:$changes" >&2
    echo "[guard] 의도한 변경이면 ALLOW_IMAGE_CHANGE=1 로 다시. 아니면 오버레이 태그(newTag / values.env DMS_TAG)를 라이브에 맞춰라." >&2
    exit 3
  fi
  echo "[guard] 이미지 변경 허용(ALLOW_IMAGE_CHANGE)$where:$changes"
fi
if [ -n "$unpins" ]; then
  if [ "$ALLOW_UP" != 1 ]; then
    # 래퍼를 겨눴는데도 풀린다 = pin-images.sh 뒤에 포탈이 다른 워크로드를 새로 고정했다 -- 원래 디렉터리에서 다시 만들라고 안내한다.
    _src="$DIR"; _b=$(dirname "$DIR")
    [ "$(basename "$_b")" != .pinned ] || _src="$(dirname "$_b")/$(sed -n 's|^  - \.\./\.\./||p' "$DIR/kustomization.yaml" | head -n 1)"
    echo "[guard] 거부: 태그는 같고 라이브만 digest 로 고정돼 있다 -- 이 apply 는 포탈 릴리스의 고정을 푼다$where:$unpins" >&2
    echo "[guard] 옛 같은 태그를 캐시한 노드가 옛 이미지로 돌아간다. 라이브 digest 를 유지하는 래퍼로 적용한다(prod·ssc 설치기는 스스로 한다):" >&2
    echo "[guard]   D=\$(sh $(dirname "$0")/pin-images.sh $_src${CTX:+ --context $CTX}) && sh $0 \"\$D\"${CTX:+ --context $CTX} && kubectl${CTX:+ --context $CTX} -n $NS delete job dms-migrate --ignore-not-found && kubectl${CTX:+ --context $CTX} apply -k \"\$D\"" >&2
    echo "[guard] ALLOW_IMAGE_CHANGE=1 로는 열리지 않는다. 일부러 고정을 풀 때만 ALLOW_UNPIN=1." >&2
    exit 3
  fi
  echo "[guard] digest 고정 풀기 허용(ALLOW_UNPIN)$where:$unpins"
fi
[ -n "$changes$unpins" ] || echo "[guard] 이미지 변경 없음 -- apply 안전$where"
echo "[guard] 다음: $next"
exit 0
