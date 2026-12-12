"""이미지 글자 파서(dms.image_ref, 2026-12-12) -- digest 로 고정된 참조에서 태그를 hex 로 읽던 곳들의 공용 규칙."""
import pytest

from dms.image_ref import is_digest, same_repo_tag, split_image_ref
from dms.manifest_tags import is_placeholder_image, site_image

D = "sha256:" + "ab" * 32


@pytest.mark.parametrize("image,parts", [
    ("reg.example:5000/dms:d60", ("reg.example:5000/dms", "d60", None)),
    (f"reg.example:5000/dms:d60@{D}", ("reg.example:5000/dms", "d60", D)),
    (f"reg.example:5000/dms@{D}", ("reg.example:5000/dms", None, D)),       # digest 만 -- 태그는 없다
    ("reg.example:5000/dms", ("reg.example:5000/dms", None, None)),          # 포트 콜론은 태그가 아니다
    ("reg.example:5000/a/b:t", ("reg.example:5000/a/b", "t", None)),
    ("python:3.11-slim", ("python", "3.11-slim", None)),
    ("dms", ("dms", None, None)),
    ("dms:", ("dms", None, None)),
    ("reg/dms:d60@sha256:abc", ("reg/dms", "d60", None)),                   # digest 문법이 아니면 digest 만 모름
    ("", (None, None, None)),
    (None, (None, None, None)),
    (7, (None, None, None)),
])
def test_split_image_ref(image, parts):
    assert split_image_ref(image) == parts


def test_is_digest_requires_a_full_match():
    assert is_digest(D)
    for bad in (None, "", "sha256:", D[:-1], D + "0", D + "\n", D.upper(), "sha512:" + "ab" * 64):
        assert not is_digest(bad), bad


def test_same_repo_tag_ignores_only_the_digest():
    assert same_repo_tag("r:5000/dms:d60", f"r:5000/dms:d60@{D}")
    assert not same_repo_tag("r:5000/dms:d60", "r:5000/dms:d61")
    assert not same_repo_tag("r:5000/dms:d60", "other:5000/dms:d60")        # 레지스트리 주소가 다르면 다른 참조다
    assert not same_repo_tag(f"r:5000/dms@{D}", f"r:5000/dms@{D}")          # 태그를 모르면 같다고 하지 않는다
    assert not same_repo_tag(None, None)


def test_manifest_filters_read_pinned_images():
    assert site_image(f"r.example:5000/dms:d60@{D}", "r.example:5000") == f"r.example:5000/dms:d60@{D}"
    assert is_placeholder_image(f"r.example:5000/dms:set-by-overlay@{D}")
    assert not is_placeholder_image(f"r.example:5000/dms:d60@{D}")
