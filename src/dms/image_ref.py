"""이미지 참조 글자를 읽는 한 곳(2026-12-12).

포탈 릴리스가 이미지를 `<reg>/<repo>:<tag>@sha256:<64hex>` 로 고정하면서, 「마지막 콜론 뒤 = 태그」로 읽던 곳들이 digest 의
hex 를 태그로 읽게 됐다. 글자를 쪼개는 규칙을 여기 하나로 둔다 -- 프런트 쌍은 frontend/src/lib/imageRef.ts.
"""
import re

# 이미지 참조에 그대로 박히는 값이라 전체 일치만 digest 로 인정한다(레지스트리 응답 헤더도 이 검사를 거친다 --
# registry.manifest_digest_lookup). 빌드(buildah)와 레지스트리가 내는 것은 sha256 뿐이다.
_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")


def is_digest(value) -> bool:
    return isinstance(value, str) and _DIGEST_RE.fullmatch(value) is not None


def split_image_ref(image) -> "tuple[str | None, str | None, str | None]":
    """이미지 글자 -> (레지스트리를 포함한 리포, 태그, digest). 없거나 못 읽는 조각은 None.

    콜론은 마지막 `/` 뒤에 있을 때만 태그다(`host:5000/dms` 의 콜론은 포트). digest 만 있는 참조는 태그가 None 이고,
    `@` 뒤가 digest 문법이 아니면 digest 만 None 이다(리포·태그는 그대로 읽는다)."""
    if not isinstance(image, str):
        return None, None, None
    name, _, digest = image.partition("@")
    repo, colon, tag = name.rpartition(":")
    if not colon or "/" in tag:
        repo, tag = name, ""
    return repo or None, tag or None, digest if is_digest(digest) else None


def same_repo_tag(a, b) -> bool:
    """두 글자가 digest 를 뗀 `<reg>/<repo>:<tag>` 로 같은가. 어느 한쪽이라도 리포·태그를 못 읽으면 False(같다고
    확인되지 않음) -- 「모름」을 따로 다뤄야 하는 호출자는 split_image_ref 로 먼저 가른다."""
    repo, tag, _ = split_image_ref(a)
    return repo is not None and tag is not None and (repo, tag) == split_image_ref(b)[:2]
