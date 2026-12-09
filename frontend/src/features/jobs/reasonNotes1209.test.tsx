// 2026-12-09 배치 사유 분석(dms-k8s 6149d550 이식) -- 실행 결과 카드의 새 표시를 고정한다:
//  · 중단 원인(summary.abort -- 러너 parse_dsync_abort): 공간 부족 쓰기면 전용 문장, 아니면 일반 문장 + 레코드가 말한 연산·이유·자리
//  · dsync 속성 적용 실패 줄 수(metadata_errors -- 항목 수가 아니다)
//  · errno 없는 표본(short-read·대체 copy)의 이유
//  · 새 사유 코드 두 개의 문구와 destination_full 문구 수정
// dms-ssc 는 결과 파일 만료가 없어 sampleReasonText 의 outputExpired=true 단언 둘은 옮기지 않았다(호출부는 늘 false).
// 속성 경고 줄의 끝 문장은 dms-ssc 결정이다: 비 root(LDAP) 잡은 실행 계정이 소유하지 않은 기존 목적지 항목의 utime·chmod 가 EPERM
// 으로 실패할 수 있고, 같은 계정으로 다시 실행해도 풀리지 않는다 -- k8s 의 「원인(공간·권한 등)을 해결한 뒤 다시 실행하면 다시
// 맞춥니다」는 그 경우 거짓이라 쓰지 않는다.
import { render, screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { reasonText } from "../../lib/api";
import { abortedForSpace, readSummary, sampleReasonText } from "../../lib/toolSummary";
import { ExecutionResult, abortedNote, rawNotes, resultNotes } from "./StageResults";

const SYNC = { operation: "sync", tool: "dsync" } as const;
const base = { detail_version: 2, tool: "dsync", dryrun: false, files: null, bytes: null };

describe("중단 원인", () => {
  test("공간 부족 쓰기 중단은 전용 문장 -- 덜 쓴 파일·다시 복사", () => {
    const s = readSummary({ ...base, returncode: 255, aborted: true, reason: "destination_full",
      abort: { op: "write", errnos: [28], site: "mfu_io.c:1055" } });
    expect(abortedForSpace(s)).toBe(true);
    expect(abortedNote(s)).toMatch(/^목적지 공간 또는 쿼터가 가득 차 파일을 쓰는 도중 도구가 멈췄습니다/);
    expect(abortedNote(s)).toContain("크기가 다른 파일을 다시 복사합니다");
    // 판정은 러너의 사유를 따른다 -- abort 상세만으로 공간 부족이라 하지 않는다.
    expect(abortedForSpace(readSummary({ ...base, returncode: 255, aborted: true, abort: { op: "write", errnos: [122] } })))
      .toBe(false);
    // 리뷰 재현: 쓰기 ENOSPC 레코드 + 다른 꼬리 레코드 -- 러너 tool_aborted 면 일반 문장(마지막 site 만 보고 공간이라 하지 않는다).
    const mixedTail = readSummary({ ...base, returncode: 255, aborted: true, reason: "tool_aborted",
      abort: { op: "write", errnos: [28], site: "dsync.c:1760" } });
    expect(abortedForSpace(mixedTail)).toBe(false);
    expect(abortedNote(mixedTail)).toMatch(/^도구가 비정상 종료했습니다\(MPI 중단\)/);
    // 중단이 아닌 destination_full(nsync ENOSPC 실패 항목·dsync mkdir ENOSPC 생성 실패 -- 흔한 ssc 실행 결과)은 「도구가 멈췄다」가
    // 아니다 -- aborted 가 같이 참이어야 한다(요청 결과 배너도 이 판정을 그대로 쓴다).
    expect(abortedForSpace(readSummary({ ...base, returncode: 1, reason: "destination_full" }))).toBe(false);
  });

  test("다른 원인은 일반 문장 + 레코드 요약, 레코드가 없으면 일반 문장만", () => {
    const eio = readSummary({ ...base, returncode: 255, aborted: true, reason: "tool_aborted",
      abort: { op: "read", errnos: [5], site: "mfu_io.c:1013" } });
    expect(abortedForSpace(eio)).toBe(false);
    expect(abortedNote(eio)).toMatch(/^도구가 비정상 종료했습니다\(MPI 중단\)/);
    expect(abortedNote(eio)).toContain("중단 레코드: 읽기 실패 · 입출력 오류(errno 5) · mfu_io.c:1013");
    // dms-ssc 비 root(LDAP) 잡의 권한 errno(EACCES) 중단은 공간 부족이 아니다(러너 tool_aborted, abort.errnos [13]) -- 레코드의
    // errno 를 그대로 말한다(공간 문장으로 바꾸지 않는다).
    const eacces = readSummary({ ...base, returncode: 255, aborted: true, reason: "tool_aborted",
      abort: { op: "write", errnos: [13], site: "mfu_io.c:1055" } });
    expect(abortedForSpace(eacces)).toBe(false);
    expect(abortedNote(eacces)).toContain("중단 레코드: 쓰기 실패 · 권한 없음(errno 13) · mfu_io.c:1055");
    const mixed = readSummary({ ...base, returncode: 255, aborted: true, abort: { op: "write", errnos: [5, 28] } });
    expect(abortedForSpace(mixed)).toBe(false);
    const banner = readSummary({ ...base, returncode: 255, aborted: true, abort: { op: "other", errnos: [], site: null } });
    expect(abortedNote(banner)).not.toContain("중단 레코드");
    const old = readSummary({ ...base, returncode: 255, aborted: true });
    expect(old.abort).toBeNull();
    expect(abortedNote(old)).not.toContain("중단 레코드");
  });

  test("레코드의 한쪽만 있어도 그 쪽을 말한다 -- op other 는 연산 이름을 붙이지 않는다", () => {
    // 러너 parse_dsync_abort 는 stderr 에 「Failed to write/read file」 문구가 둘 다 있거나 없으면 op other, 꼬리가 깨지면 site null,
    // 「 @ 파일:줄」만 있고 「errno=N」이 없으면 errnos [] 를 낸다 -- 세 모양 모두 포탈까지 온다.
    const errnosOnly = readSummary({ ...base, returncode: 255, aborted: true, reason: "tool_aborted",
      abort: { op: "other", errnos: [5, 28], site: null } });
    expect(abortedNote(errnosOnly)).toMatch(/— 중단 레코드: 입출력 오류\(errno 5\), 공간 부족\(errno 28\)$/);
    const siteOnly = readSummary({ ...base, returncode: 255, aborted: true, reason: "tool_aborted",
      abort: { op: "other", errnos: [], site: "dsync.c:1760" } });
    expect(abortedNote(siteOnly)).toMatch(/— 중단 레코드: dsync\.c:1760$/);
  });

  test("scan 원 키 결과(rawNotes)도 같은 중단 판정을 쓴다", () => {
    const s = readSummary({ ...base, returncode: 255, aborted: true, reason: "tool_aborted",
      abort: { op: "read", errnos: [5], site: "mfu_io.c:1013" } });
    expect(rawNotes(s)[0].text).toContain("중단 레코드: 읽기 실패 · 입출력 오류(errno 5) · mfu_io.c:1013");
  });

  test("이상한 abort 모양은 지어내지 않는다(신뢰 경계 밖)", () => {
    const s = readSummary({ ...base, returncode: 255, aborted: true,
      abort: { op: "rm -rf", errnos: [28, "x", -1, 1.5], site: "/etc/passwd:1" } });
    expect(s.abort).toEqual({ op: "other", errnos: [28], site: null });
    expect(readSummary({ ...base, returncode: 255, aborted: true, abort: [1] }).abort).toBeNull();
    // errno 는 앞 8개만(러너 _ABORT_ERRNOS_MAX 와 같다) -- DB 에서 고친 값이 화면을 늘리지 않게.
    expect(readSummary({ ...base, returncode: 255, aborted: true,
      abort: { op: "write", errnos: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] } }).abort?.errnos).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
    // 중단이 아니면 abort 키가 있어도 읽지 않는다.
    expect(readSummary({ ...base, returncode: 1, abort: { op: "write", errnos: [28] } }).abort).toBeNull();
  });

  test("실행 결과 카드에 공간 부족 중단 문장이 한 번 보인다", () => {
    render(<ExecutionResult summary={{ ...base, returncode: 255, aborted: true, reason: "destination_full",
      abort: { op: "write", errnos: [28], site: "mfu_io.c:1055" } }} job={SYNC} />);
    expect(screen.getAllByText(/파일을 쓰는 도중 도구가 멈췄습니다/)).toHaveLength(1);
    expect(screen.queryByText(/stderr\.log 의 ABORT 줄에 있습니다/)).toBeNull();
  });
});

describe("속성 적용 실패 줄(dsync)", () => {
  test("줄 수로 말하고 다시 복사를 단정하지 않는다 -- 0·null 은 줄 없음", () => {
    const s = readSummary({ ...base, returncode: 1, reason: "destination_full_attributes", copy_failed: 0,
      create_failed: 0, metadata_errors: 6, tool_errors: 6 });
    const texts = resultNotes(s, "dsync", false).map((x) => x.text);
    const line = texts.find((t) => t.startsWith("속성(소유자·권한·시각) 적용에 실패한 줄 6개"));
    expect(line).toBeDefined();
    expect(line).toContain("항목 수가 아니라 줄 수입니다");
    expect(line).not.toContain("다시 복사");
    // dms-ssc 문구: 공간 부족이면 다시 실행해 맞춘다는 약속은 남기고, 실행 계정이 소유하지 않은 기존 항목의 권한 문제는 같은 계정으로
    // 다시 실행해도 풀리지 않는다고 말한다 -- k8s 의 「원인(공간·권한 등)을 해결한 뒤 다시 실행하면 다시 맞춥니다」는 쓰지 않는다.
    expect(line).toContain("공간 부족이 원인이면 공간을 확보하고 다시 실행할 때 다시 맞춥니다");
    expect(line).toContain("실행 계정이 소유하지 않은 기존 항목의 권한 문제라면 같은 계정으로 다시 실행해도 맞춰지지 않습니다");
    expect(line).not.toContain("원인(공간·권한 등)을 해결한 뒤");
    for (const n of [0, null]) {
      const z = readSummary({ ...base, returncode: 0, metadata_errors: n, tool_errors: 0 });
      expect(resultNotes(z, "dsync", false).some((x) => x.text.includes("적용에 실패한 줄"))).toBe(false);
    }
    // nsync 의 metadata_failed(항목 수) 문장과 섞이지 않는다.
    const ns = readSummary({ ...base, tool: "nsync", returncode: 1, metadata_errors: 3 });
    expect(resultNotes(ns, "nsync", false).some((x) => x.text.includes("적용에 실패한 줄"))).toBe(false);
  });

  test("dms-ssc LDAP 잡의 남의 소유 기존 항목 EPERM(사유 없음): 같은 경고 줄 + 표본은 「허용되지 않음」", () => {
    // 러너 실측(검토 때 패치한 ssc 러너): 갱신 단계 utime·chmod errno=1 만 있는 rc 1 실행은 reason None, metadata_errors 4 -- 잡은
    // execution_failed 로 접힌다(사유 없음, 지금 동작 유지). 결과 카드는 줄 수 경고와 실패 예시로 원인을 보인다.
    const summary = { ...base, returncode: 1, copy_failed: 0, create_failed: 0, metadata_errors: 4, tool_errors: 4,
      failure_samples: [{ op: "utime", path: "/d/shared/a", errno: 1 }, { op: "chmod", path: "/d/shared/a", errno: 1 }] };
    const s = readSummary(summary);
    expect(s.reason).toBeNull();
    const line = resultNotes(s, "dsync", false).map((x) => x.text).find((t) => t.includes("적용에 실패한 줄 4개"));
    expect(line).toContain("같은 계정으로 다시 실행해도 맞춰지지 않습니다");
    render(<ExecutionResult summary={summary} job={SYNC} />);
    const box = screen.getByRole("region", { name: "실패 항목" });
    const items = within(within(box).getByRole("list", { name: "실패 항목 예시" })).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("시각 변경 · 허용되지 않음(소유자만 가능한 변경) (errno 1)");
    expect(screen.getAllByText(/적용에 실패한 줄 4개/)).toHaveLength(1);
  });
});

describe("errno 없는 표본의 이유", () => {
  test("short-read·copy 는 연산이 말하는 이유, 나머지는 errnoText", () => {
    expect(sampleReasonText("short-read", null)).toBe("읽은 크기가 목록의 크기보다 짧았습니다(복사 중 소스가 바뀌었을 수 있습니다)");
    expect(sampleReasonText("copy", null)).toBe("원인 줄은 stdout.log 에 있습니다");
    expect(sampleReasonText("open", null)).toBe("이유 모름");
    expect(sampleReasonText("short-read", 2)).toBe("경로 없음");
  });

  test("실패 항목 예시에 short-read 라벨과 이유가 보인다", () => {
    render(<ExecutionResult summary={{ ...base, returncode: 1, reason: "sync_items_failed", copy_failed: 1,
      create_failed: 0, tool_errors: 2, failure_samples: [{ op: "short-read", path: "/s/d/f1", errno: null }] }} job={SYNC} />);
    const box = screen.getByRole("region", { name: "실패 항목" });
    const items = within(within(box).getByRole("list", { name: "실패 항목 예시" })).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("소스 읽기가 예상보다 짧음 · 읽은 크기가 목록의 크기보다 짧았습니다(복사 중 소스가 바뀌었을 수 있습니다)");
  });

  test("errno 없는 copy 표본은 stdout.log 를 가리킨다 -- dms-ssc 는 결과 파일 만료가 없어 호출부가 늘 outputExpired=false", () => {
    render(<ExecutionResult summary={{ ...base, returncode: 1, reason: "sync_items_failed", copy_failed: 1, create_failed: 0,
      tool_errors: 1, failure_samples: [{ op: "copy", path: "/s/f", errno: null }] }} job={SYNC} />);
    const box = screen.getByRole("region", { name: "실패 항목" });
    const items = within(within(box).getByRole("list", { name: "실패 항목 예시" })).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("복사 · 원인 줄은 stdout.log 에 있습니다");
  });
});

describe("사유 문구", () => {
  test("새 코드 두 개와 destination_full 수정", () => {
    expect(reasonText("destination_full")).not.toContain("이미 반영된 항목은 다시 복사하지 않습니다");
    expect(reasonText("destination_full")).toContain("소스와 다른 항목만 다시 맞춥니다");
    expect(reasonText("destination_full_attributes")).toMatch(/^목적지 공간 또는 쿼터가 가득 차 일부 항목의 속성/);
    // dms-ssc 문구: 러너 규칙 2a 는 공간 errno 가 하나라도 있으면 맞아, LDAP 잡에서는 실행 계정이 소유하지 않은 기존 항목의 EPERM 이
    // 섞일 수 있다 -- 다시 맞춘다는 약속은 공간 때문에 못 맞춘 속성으로 좁히고, 섞인 권한 오류는 다시 실행해도 안 풀린다고 말한다.
    expect(reasonText("destination_full_attributes")).toContain("공간을 확보한 뒤 다시 실행하면 공간 때문에 못 맞춘 속성을 다시 맞춥니다");
    expect(reasonText("destination_full_attributes"))
      .toContain("실행 계정이 소유하지 않은 기존 항목의 권한 오류(허용되지 않음)가 섞였다면 그 항목은 같은 계정으로 다시 실행해도 맞춰지지 않습니다");
    expect(reasonText("destination_full_attributes")).not.toMatch(/다시 실행하면 속성을 다시 맞춥니다$/);
    expect(reasonText("preview_source_link_unreadable")).toContain("사라졌거나 바뀌었을 수 있습니다");
    expect(reasonText("preview_source_link_unreadable")).toContain("데이터는 바뀌지 않았습니다");
    // dms-ssc 의 preview_scan_incomplete 는 LDAP 실행 계정 권한을 가리키는 문구 그대로다(k8s 의 root 전제 문구로 바꾸지 않는다).
    expect(reasonText("preview_scan_incomplete")).toContain("실행 계정이 읽을 수 있게 권한을 고치거나");
  });
});
