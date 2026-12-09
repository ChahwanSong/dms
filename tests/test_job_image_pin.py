"""잡 이미지(dms-mpifileutils)의 mpifileutils 포크 고정값 시험 -- 결함 있는 옛 커밋으로 되돌리면 빨개진다(2026-12-09, dms-k8s
4df7afc6 의 거부 목록 손 이식. 이름이 비슷한 tests/test_job_image.py 는 잡 이미지 DB 오버라이드 시험이다).

왜: 포크(chahwansong/mpifileutils)에는 태그가 없어 커밋 SHA 로 고정하고, 포탈 빌드는 MPIFILEUTILS_REF 를 넘기지 않으므로 늘
deploy/docker/Dockerfile.mpifileutils 의 ARG 기본값이 잡 이미지의 nsync·dsync·drm·dscan 이 된다(CHANGELOG d187). 러너의 사유
판정(summary v2 의 Completed actions·「Remove failed」, destination_full 의 fsync·close 표본)과 sync·rm 의 안전 전제(트리 안 목적지
링크 미추종·비어 있지 않은 디렉터리 보존)가 모두 그 고정값 이후의 포크 동작을 가정한다. 이 시험이 생기기 전에는 고정값을 옛 커밋으로
되돌려도 아무것도 빨개지지 않았다.

dms-ssc 고정값 이력(Dockerfile 이력 주석·git log 와 같은 순서 -- 각 단계가 막은 결함은 아래 집합 주석에 적는다):
  faefdaf(2026-08-03 첫 고정) → 1b93d54(2026-08-14, dscan 신버전 정합 -- 결함 수정 단계가 아니다) → 5958e4e(d187, nsync 목적지 심링크
  미추종) → ae781bd(d188, 메타데이터 TOCTOU·새 목적지 루트·--chown setid·dscan 요약 키) → c4dbf20(d189, C8 비어 있지 않은 디렉터리
  교체 금지 외) → 461bb73(d190, --open-noatime 실효) → 7a3189c(d192, 부분 실패 rc≠0·nsync Completed actions) → c9fa2d9(2026-12-09,
  dsync 지연 쓰기 오류).
8cd72f3·2a10a18·3c041e0·4c4e419 는 dms-ssc 가 고정한 적은 없지만 결함 사이의 포크 커밋이라 거부 목록에 든다(dms-k8s 와 같은 집합 --
공용 포크라 두 라인의 거부 사슬을 같게 둔다).

SHA 는 전부 40자 전체값이다. 포크는 로컬에 클론이 없으므로 SHA 를 지어내지 않고, 이 저장소의 Dockerfile 이력(git log)과 dms-k8s
tests/test_k8s_submit.py 에 적힌 전체값만 쓴다. 고정값은 전체값으로만 대조한다 -- 짧은 값(앞 7자)은 거부 집합 자기 점검에서 Dockerfile
이력 주석과 맞춰 보는 데만 쓴다(그 주석이 dms-ssc 가 고정한 적 없는 포크 커밋의 유일한 독립 출처다).
"""
import re
from pathlib import Path

_DOCKERFILE = Path(__file__).resolve().parent.parent / "deploy" / "docker" / "Dockerfile.mpifileutils"
_FULL_SHA = re.compile(r"[0-9a-f]{40}")

# 목적지 링크를 따라가던 nsync 의 고정값(dms-ssc 의 첫 두 고정값 -- 5958e4e 가 고침, d187). 타입이 바뀐 항목(심링크 → 디렉터리)의
# 지우기·만들기·자식 복사가 다른 rank·배치로 갈려 순서 없이 돌 때 남은 심링크를 타고 목적지 밖에 썼다(포크 실측 --batch-files 1 에서
# 200 중 130). 트리 안 항목의 링크는 DMS 가 아니라 포크의 목적지 걷기(루트 dirfd + 성분마다 O_NOFOLLOW)가 막는다.
_NSYNC_FOLLOWS_DST_LINKS = {"faefdaf05b8da9386671c2cee00db75efc0e9cd7", "1b93d5404d078c55b46194cdd02732417ed856dc"}
# 링크는 따라가지 않지만 없는 목적지 루트를 못 만들어 새 목적지로의 nsync 가 전부 실패하던 고정값(d187 라이브 실측 「Cannot open
# destination root … ENOENT」 -- 2a10a18 이 고침, d188). 5958e4e 는 메타데이터(chown/chmod/utimes)의 마지막 성분 링크 추종(TOCTOU,
# 8cd72f3 이 고침)까지 남아 있다.
_NSYNC_BREAKS_NEW_DESTINATIONS = {"8cd72f30a7bfb075795b2128f4a3dbb74c8b31f8", "5958e4eeeadce52cb6498cb0051ed967110930bd"}
# --chown 뒤 권한 복사가 setuid/setgid 를 되살리던 고정값(d187 실측: chown 0:0 sync 가 uid 4242 의 4755 파일을 4755 root:root --
# setuid-root -- 로 복사. 3c041e0 이 고침, d188).
_CHOWN_KEEPS_SETID = {"2a10a18269f1879d91f750106a4406218853bb6f"} | _NSYNC_BREAKS_NEW_DESTINATIONS | _NSYNC_FOLLOWS_DST_LINKS
# dscan 요약에 total_bytes·invalid_name_entries 가 없던 고정값(ae781bd 가 더함, d188). dms-ssc 는 요약의 숫자 키를 통과시킬 뿐이라
# (Dockerfile ae781bd 문단) 이 단계만으로는 안전 결함이 아니다 -- 공용 포크의 거부 사슬을 dms-k8s 와 같게 두려고 둔다(3c041e0 은
# C8 이전이라 아래 집합에도 어차피 든다).
_DSCAN_LACKS_TOTAL_BYTES = {"3c041e059e32593b1fdf7fffdc29212dd2ae560e"} | _CHOWN_KEEPS_SETID
# nsync 가 디렉터리 → 비디렉터리 교체에서 --delete 없이 비어 있지 않은 목적지 디렉터리를 재귀 삭제하던 고정값(C8, d188 실증 --
# 목적지 전용 7항목 삭제, 계획은 「skipped-dst-only=7」. c4dbf20 이 고침, d189). 일반 잡은 LDAP 신원(비 root)이라 그 uid 가 지울 수
# 있는 범위로 줄지만, 특권 관리자의 root 잡(run_as_root)과 자격 있는 요청자의 배치 자식(identity.PRIVILEGE_IF_ELIGIBLE -- 자동
# 확인·미리보기 생략·스케줄 배치면 사람 손을 거치지 않고 돈다)은 권한이 막아 주지 않는다 -- 목적지에만 있던 데이터가 그대로 사라진다.
_NSYNC_REPLACES_NONEMPTY_DIRS = {"ae781bdbeb9f26a34a0cc5e6a072bfc7d4d7e89d"} | _DSCAN_LACKS_TOTAL_BYTES
# nsync --open-noatime 이 무동작이던 고정값(빌드에 _GNU_SOURCE 가 없어 O_NOATIME 이 0 -- db1e33c 가 고침, 461bb73 에 포함, d190).
# 포탈이 sync 옵션 open_noatime 을 기본으로 켜는데 소스 atime 이 읽힐 때마다 갱신돼 데이터 온도 통계가 오염된다. 같은 단계의
# 43ba468 이전에는 비 root(LDAP 신원) dsync 가 남의 파일에서 O_NOATIME EPERM 으로 「Failed to open input file」 이었다.
_NSYNC_NOATIME_IS_NOOP = {"c4dbf20f509be2e0d86e22e0ba338672355dba79"} | _NSYNC_REPLACES_NONEMPTY_DIRS
# drm·dsync --delete 가 지우지 못한 항목이 남아도 rc 0(「Removed N items」 는 시도 수)이고 nsync 가 「Completed actions:」 를 내지
# 않던 고정값(998608b·6172405 가 고침, 7a3189c 에 포함, d192) -- 부분 실패가 Succeeded 로 보이고 summary v2 가 반영 수를 알 수 없다.
_PARTIAL_FAILURE_EXITS_ZERO = {"461bb734d40d42287dcc350f6e1bfba84ec50889"} | _NSYNC_NOATIME_IS_NOOP
# dsync 가 지연 쓰기 오류(fsync·close 의 ENOSPC·EDQUOT·EIO)를 버리던 고정값(2026-12-09 -- 포크 4c4e419·c9fa2d9 가 고침). 모든 write()
# 가 성공한 뒤 NFS 등이 close 에서야 알리는 공간 부족을 rc 0 으로 끝내고, 메타데이터 단계가 소스 mtime 을 입혀 다음 sync 도 같은
# 파일로 보고 건너뛰었다 -- 목적지에 구멍 난 파일이 Succeeded 로 영구히 남는다(dms-k8s d57 라이브 재현. dms-ssc 테스트베드의 데이터
# 스토리지는 CephFS 커널 클라이언트라 close 에서 알리지 않아 이 경로로 재현되지 않는다).
_WRITE_BACK_ERRORS_DROPPED = {"7a3189cba75c93b4e66da722235f370790a2f88a",
                              "4c4e41920f5ff95e379ad1ef72815b9467d8efe3"} | _PARTIAL_FAILURE_EXITS_ZERO

# dms-ssc 가 실제로 고정했던 값(git log -p -- deploy/docker/Dockerfile.mpifileutils, 시간순) -- 거부 사슬과 독립된 출처라, 이 일곱
# 중 하나가 집합에서 빠지거나 이 튜플·집합 한쪽에만 오타가 나면 아래 자기 점검이 잡는다.
_SSC_PAST_PINS = (
    "faefdaf05b8da9386671c2cee00db75efc0e9cd7",
    "1b93d5404d078c55b46194cdd02732417ed856dc",
    "5958e4eeeadce52cb6498cb0051ed967110930bd",
    "ae781bdbeb9f26a34a0cc5e6a072bfc7d4d7e89d",
    "c4dbf20f509be2e0d86e22e0ba338672355dba79",
    "461bb734d40d42287dcc350f6e1bfba84ec50889",
    "7a3189cba75c93b4e66da722235f370790a2f88a",
)
# dms-ssc 가 고정한 적 없는 거부 목록 커밋(결함 사이의 포크 커밋). 전체값은 이 파일에만 있고 독립 출처는 Dockerfile 이력 주석의 짧은
# 값뿐이라 앞 7자까지만 맞춰 본다 -- 집합에서 빠지거나 앞 7자 안에 난 오타는 잡지만 뒤 33자의 오타는 이 시험 밖이다(그 오타는 그
# 커밋으로 되돌리는 것만 놓친다. 지금 고정값 판정에는 영향이 없다).
_FORK_ONLY_SHORT = ("8cd72f3", "2a10a18", "3c041e0", "4c4e419")


def _code_lines() -> list[str]:
    """Dockerfile 의 주석이 아닌 줄(앞뒤 공백 제거). 이력 주석에는 SHA 와 MPIFILEUTILS_REF 가 자주 나오므로 빌드에 쓰이는 줄만
    본다."""
    return [ln.strip() for ln in _DOCKERFILE.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def _pinned_ref() -> str:
    """Dockerfile 의 MPIFILEUTILS_REF 기본값 하나 -- 40자 전체 SHA 여야 한다. 짧은 SHA·브랜치·태그는 거부 목록과 대조할 수 없고
    (짧은 값은 빌드 시점에 다른 커밋으로 모호해질 수 있다) 브랜치는 빌드할 때마다 다른 커밋이 된다."""
    lines = re.findall(r"^ARG MPIFILEUTILS_REF=(.*)$", _DOCKERFILE.read_text(), flags=re.M)
    assert len(lines) == 1, lines
    ref = lines[0].strip()
    assert _FULL_SHA.fullmatch(ref), f"MPIFILEUTILS_REF 는 40자 전체 SHA 여야 한다: {ref!r}"
    return ref


def test_job_image_pins_an_nsync_that_does_not_follow_destination_links():
    """잡 이미지의 mpifileutils 고정값은 위 결함을 모두 고친 커밋 이후여야 한다 -- 옛 커밋으로 되돌리면 빨개진다. 새 커밋으로 올릴
    때는 그 커밋이 nsync 목적지 걷기(5958e4e·8cd72f3)·새 목적지 루트 만들기(2a10a18)·--chown 의 setuid/setgid 지우기(3c041e0)·dscan
    의 summary.total_bytes·invalid_name_entries(ae781bd)·nsync 타입 교체 안전화(c4dbf20 -- C8)·--open-noatime 실효(db1e33c)·
    drm/dsync 부분 실패 rc≠0 과 nsync Completed actions(998608b·6172405 -- 7a3189c)를 포함하고, dsync 의 지연 쓰기 오류(fsync·close)를
    실패로 세는지(4c4e419·c9fa2d9 -- 2026-12-09) 확인한다. 거부 목록은 각 결함을 가진 마지막 고정값까지 누적이다(뒤 집합이 앞 집합을
    품는다)."""
    ref = _pinned_ref()
    assert ref not in _NSYNC_FOLLOWS_DST_LINKS
    assert ref not in _NSYNC_BREAKS_NEW_DESTINATIONS
    assert ref not in _CHOWN_KEEPS_SETID
    assert ref not in _DSCAN_LACKS_TOTAL_BYTES
    assert ref not in _NSYNC_REPLACES_NONEMPTY_DIRS
    assert ref not in _NSYNC_NOATIME_IS_NOOP
    assert ref not in _PARTIAL_FAILURE_EXITS_ZERO
    assert ref not in _WRITE_BACK_ERRORS_DROPPED


def test_reject_sets_are_full_shas_and_cover_every_past_ssc_pin():
    """거부 집합 자체의 단단함 -- 오타 난 SHA(39자·대문자)는 어떤 고정값과도 같지 않아 조용히 거부를 놓치고, 누적이 끊기면 앞 결함을
    가진 고정값이 뒤 집합을 통과한다. 원소의 출처는 둘로 맞춰 본다: dms-ssc 가 고정했던 일곱은 전체값 그대로(_SSC_PAST_PINS), 나머지
    포크 커밋 넷은 Dockerfile 이력 주석의 앞 7자로(_FORK_ONLY_SHORT) -- 그래서 원소가 빠지는 것은 다 잡지만, 포크 전용 넷의 뒤 33자
    오타는 대조할 독립 출처가 없어 잡지 못한다."""
    chain = (_NSYNC_FOLLOWS_DST_LINKS, _NSYNC_BREAKS_NEW_DESTINATIONS, _CHOWN_KEEPS_SETID, _DSCAN_LACKS_TOTAL_BYTES,
             _NSYNC_REPLACES_NONEMPTY_DIRS, _NSYNC_NOATIME_IS_NOOP, _PARTIAL_FAILURE_EXITS_ZERO, _WRITE_BACK_ERRORS_DROPPED)
    for sha in _WRITE_BACK_ERRORS_DROPPED:
        assert _FULL_SHA.fullmatch(sha), sha
    # 앞 둘은 서로 겹치지 않는 출발 집합이라 셋째(_CHOWN_KEEPS_SETID)에서 합류하고, 그 뒤로는 한 줄 누적이다.
    assert _NSYNC_FOLLOWS_DST_LINKS | _NSYNC_BREAKS_NEW_DESTINATIONS <= _CHOWN_KEEPS_SETID
    for before, after in zip(chain[2:], chain[3:]):
        assert before <= after
    assert set(_SSC_PAST_PINS) <= _WRITE_BACK_ERRORS_DROPPED
    text = _DOCKERFILE.read_text()
    for short in _FORK_ONLY_SHORT:
        assert short in text, f"{short} 는 Dockerfile 이력 주석에 있어야 한다(전체값의 독립 출처)"
        assert sum(sha.startswith(short) for sha in _WRITE_BACK_ERRORS_DROPPED) == 1, short


def test_build_checks_out_exactly_the_pinned_ref():
    """ARG 기본값이 맞아도 빌드가 그 값을 꺼내지 않으면 고정은 무효다 -- 체크아웃 줄을 지우면 포크 기본 브랜치의 HEAD 가, 다른 변수나
    SHA 로 바꾸거나 같은 이름을 ENV·소문자 arg 로 다시 선언하면(RUN 에서는 ENV 가 같은 이름의 ARG 를 덮고, Dockerfile 명령은
    대소문자를 가리지 않는다) 위 시험이 보는 ARG 줄은 그대로인 채 옛 포크가 조용히 들어온다. 그래서 MPIFILEUTILS_REF 를 말하는 빌드
    줄은 정확히 ARG 선언과 그 뒤의 체크아웃 둘이고, 둘 사이에 FROM(단계 경계 -- ARG 는 단계마다 다시 선언해야 보인다)이 없으며,
    작업 트리를 옮기는 git 명령(checkout·switch·reset)은 그 체크아웃 하나뿐이어야 한다."""
    code = _code_lines()
    arg_line = f"ARG MPIFILEUTILS_REF={_pinned_ref()}"
    checkout_line = '&& git checkout "${MPIFILEUTILS_REF}" \\'
    assert [ln for ln in code if "MPIFILEUTILS_REF" in ln] == [arg_line, checkout_line]
    i, j = code.index(arg_line), code.index(checkout_line)
    assert i < j
    assert not [ln for ln in code[i + 1:j] if re.match(r"(?i)FROM\s", ln)]
    assert [ln for ln in code if re.search(r"\bgit\b.*\b(checkout|switch|reset)\b", ln)] == [checkout_line]


def test_build_scripts_do_not_override_the_pin():
    """모듈 docstring 의 전제(빌드는 MPIFILEUTILS_REF 를 넘기지 않아 ARG 기본값이 곧 잡 이미지의 포크다)를 지킨다. 포탈 빌드
    (src/dms/build_manifests.py)나 옛 deploy/docker/build-and-push.sh 가 --build-arg MPIFILEUTILS_REF=… 를 싣기 시작하면 Dockerfile
    고정값과 위 시험이 함께 무력해진다. 빌드 경로가 사는 src/·deploy/ 에서 그 이름은 Dockerfile 하나에만 있어야 한다(문서 .md 는
    뺀다)."""
    root = _DOCKERFILE.parents[2]
    hits = []
    for top in ("src", "deploy"):
        for p in sorted((root / top).rglob("*")):
            if not p.is_file() or p == _DOCKERFILE or p.suffix == ".md" or "__pycache__" in p.parts:
                continue
            if "MPIFILEUTILS_REF" in p.read_text(errors="ignore"):
                hits.append(str(p.relative_to(root)))
    assert hits == [], hits
