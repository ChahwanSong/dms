import { expect, test } from "vitest";
import { sameRepoTag, shortDigest, splitImageRef, withoutDigest } from "./imageRef";

const D = `sha256:${"ab".repeat(32)}`;

test("splitImageRef — 포트 콜론은 태그가 아니고, digest 는 태그에서 떨어진다", () => {
  expect(splitImageRef("reg:5000/dms/dms-api:d61")).toEqual({ repo: "reg:5000/dms/dms-api", tag: "d61", digest: null });
  expect(splitImageRef(`reg:5000/dms/dms-api:d61@${D}`)).toEqual({ repo: "reg:5000/dms/dms-api", tag: "d61", digest: D });
  expect(splitImageRef("reg:5000/dms/dms-api")).toEqual({ repo: "reg:5000/dms/dms-api", tag: null, digest: null });
  // digest 만 있는 참조 -- digest 안의 콜론을 태그로 읽지 않는다
  expect(splitImageRef(`reg:5000/dms/dms-api@${D}`)).toEqual({ repo: "reg:5000/dms/dms-api", tag: null, digest: D });
  expect(splitImageRef("dms-api:d1")).toEqual({ repo: "dms-api", tag: "d1", digest: null });
  // 끝이 빈 태그·digest 는 없음이다(빈 문자열을 값으로 쓰지 않는다)
  expect(splitImageRef("reg/dms-api:")).toEqual({ repo: "reg/dms-api", tag: null, digest: null });
  expect(splitImageRef("")).toEqual({ repo: "", tag: null, digest: null });
});

test("sameRepoTag — digest 고정은 드리프트가 아니고, 태그·리포가 다르면 다르다", () => {
  expect(sameRepoTag(`reg/dms-api:d61@${D}`, "reg/dms-api:d61")).toBe(true);
  expect(sameRepoTag("reg/dms-api:d61", "reg/dms-api:d60")).toBe(false);
  expect(sameRepoTag("reg/dms-api:d61", "reg2/dms-api:d61")).toBe(false);
  // 태그를 모르면 같다고 하지 않는다 -- 글자 그대로 비교로 물러선다
  expect(sameRepoTag(`reg/dms-api@${D}`, "reg/dms-api")).toBe(false);
  expect(sameRepoTag("reg/dms-api", "reg/dms-api")).toBe(true);
});

test("withoutDigest — digest 만 떼고 나머지는 그대로", () => {
  expect(withoutDigest(`reg:5000/dms/dms-api:d61@${D}`)).toBe("reg:5000/dms/dms-api:d61");
  expect(withoutDigest("reg:5000/dms/dms-api:d61")).toBe("reg:5000/dms/dms-api:d61");
});

test("shortDigest — sha256 은 앞 12자, 모르는 모양은 원문", () => {
  expect(shortDigest(D)).toBe("sha256:abababababab");
  expect(shortDigest("weird")).toBe("weird");
});
