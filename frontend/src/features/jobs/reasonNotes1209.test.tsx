// 2026-12-09 배치 사유 분석(dms-k8s 6149d550 이식) -- 실행 결과 카드의 새 표시를 고정한다:
//  · 중단 원인(summary.abort -- 러너 parse_dsync_abort): 공간 부족 쓰기면 전용 문장, 아니면 일반 문장 + 레코드가 말한 연산·이유·자리
//  · dsync 속성 적용 실패 줄 수(metadata_errors -- 항목 수가 아니다)
//  · errno 없는 표본(short-read·대체 copy)의 이유
//  · 새 사유 코드 두 개의 문구와 destination_full 문구 수정
//  · 지연 쓰기 실패(fsync·close) 표본의 라벨·이유·비우기 판정(dms-k8s f1b32219·e43cf72b·0572cf01·4874f230 포탈 이식)
// dms-ssc 는 결과 파일 만료가 없어 sampleReasonText 의 outputExpired=true 단언 둘(copy·close)은 옮기지 않았다(호출부는 늘 false).
// 속성 경고 줄의 끝 문장은 dms-ssc 결정이다: 비 root(LDAP) 잡은 실행 계정이 소유하지 않은 기존 목적지 항목의 utime·chmod 가 EPERM
// 으로 실패할 수 있고, 같은 계정으로 다시 실행해도 풀리지 않는다 -- k8s 의 「원인(공간·권한 등)을 해결한 뒤 다시 실행하면 다시
// 맞춥니다」는 그 경우 거짓이라 쓰지 않는다.
import { render, screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { reasonText } from "../../lib/api";
import { abortedForSpace, failureCounts, opLabel, readSummary, sampleReasonText, writeBackState } from "../../lib/toolSummary";
import { ExecutionResult, abortedNote, rawNotes, resultNotes, writeBackUnsettled } from "./StageResults";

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

// 지연 쓰기 실패(포크 c9fa2d9 가 목적지 fd 의 fsync·close 실패를 그 파일의 복사 실패로 센다 -- 러너 op fsync·close, dms-k8s f1b32219·
// e43cf72b·0572cf01·4874f230 포탈 이식). 「0 바이트로 비웠다」는 러너의 줄 카운터(write_back_failed·write_back_truncated)가 말할 때만이다
// (표본 창 밖의 비우기 실패). dms-ssc 는 결과 파일 만료가 없어 outputExpired=true 단언은 옮기지 않았다 -- 4인자 호출은 k8s 와 같은 자리에
// 남긴다(세 번째 인자 false 가 ssc 호출부의 값이다).
describe("지연 쓰기 실패(fsync·close) 표본", () => {
  type Sample = { op: string; path: string; errno: number | null };
  const writeBack = (samples: Sample[], copyFailed = 1, counts: { failed?: number; truncated?: number } = {}) => ({
    ...base, returncode: 1, reason: "destination_full", copy_failed: copyFailed, create_failed: 0, metadata_errors: 0,
    tool_errors: copyFailed + samples.length, failure_samples: samples,
    ...(counts.failed !== undefined ? { write_back_failed: counts.failed } : {}),
    ...(counts.truncated !== undefined ? { write_back_truncated: counts.truncated } : {}),
  });
  const EMPTIED = "데이터가 스토리지에 다 쓰이지 않았습니다 — 이 파일을 0 바이트로 비웠으니 다시 실행하면 다시 복사합니다";
  const HEDGE = "데이터가 스토리지에 다 쓰이지 않았습니다 — 이 파일을 0 바이트로 비웠는지(그래야 다시 실행할 때 다시 복사합니다)";

  test("라벨과 이유 -- 비우기 상태 셋, errno 이유는 끝에", () => {
    expect(opLabel("fsync")).toBe("쓰기 마무리(fsync)");
    expect(opLabel("close")).toBe("파일 닫기");
    expect(sampleReasonText("fsync", 28, false, "emptied")).toBe(`${EMPTIED} · 공간 부족`);
    // 기본은 단정하지 않는다(옛 호출·카운터 없음) -- 확인할 곳(stdout.log)을 가리킨다. dms-ssc 는 그 파일이 늘 있다(만료 없음).
    expect(sampleReasonText("close", 122)).toBe(`${HEDGE}는 stdout.log 에 있습니다 · 쿼터 초과`);
    expect(sampleReasonText("close", 122, false, "unknown")).toBe(`${HEDGE}는 stdout.log 에 있습니다 · 쿼터 초과`);
    // 비우기 실패는 「0 바이트」·「다시 복사합니다」를 말하지 않고, 다시 실행해도 다시 복사하지 않을 수 있다는 단서가 이 갈래의 요점이다
    // (2026-12-09 리뷰 M36 -- 일부 글자만 보면 그 단서가 빠져도 초록이었다). 문장 전체를 고정한다.
    expect(sampleReasonText("close", 5, false, "truncate_failed")).toBe(
      "데이터가 스토리지에 다 쓰이지 않았고 파일 비우기도 실패했습니다(다시 실행해도 다시 복사하지 않을 수 있습니다) · 입출력 오류");
    // 다른 연산은 그대로(비우기 상태는 지연 쓰기 표본만 본다).
    expect(sampleReasonText("open", 28, false, "emptied")).toBe("공간 부족");
  });

  test("비웠다는 말은 비운 줄 수 ≥ 실패 줄 수일 때만 -- 모르거나 모자라면 단정하지 않는다", () => {
    const one: Sample[] = [{ op: "fsync", path: "/t/d/f1", errno: 28 }];
    const state = (samples: Sample[], counts: { failed?: number; truncated?: number }, i = 0) =>
      writeBackState(readSummary(writeBack(samples, 1, counts)), i);
    expect(state(one, { failed: 1, truncated: 1 })).toBe("emptied");
    expect(state(one, {})).toBe("unknown");                                   // 카운터 없는 summary(옛 러너)
    expect(state(one, { failed: 1, truncated: 0 })).toBe("unknown");          // 비우기 실패·중단
    expect(state(one, { failed: 1, truncated: -1 })).toBe("unknown");         // 이상한 값은 모름
    expect(state(one, { failed: 0, truncated: 1 })).toBe("unknown");          // 실패 줄 0 인데 표본 -- 모순은 단정하지 않는다
    // 표본이 실패 줄을 다 담지 못해도(실패 줄 3 > 지연 쓰기 표본 1 -- 표본은 앞 10개뿐이고 다른 실패가 창을 채울 수 있다) 비운 줄 ≥
    // 실패 줄이면 카운터만으로 비웠다(판정 ② 의 첫 갈래 -- 2026-12-09 리뷰 M13·M14: 둘째 갈래가 같은 답을 내는 시험만 있어 첫 갈래가
    // 빠져도 초록이었다). 한 줄 모자라면 단정하지 않는다.
    expect(state(one, { failed: 3, truncated: 3 })).toBe("emptied");
    expect(state(one, { failed: 3, truncated: 2 })).toBe("unknown");
    // 여러 rank 가 한 파일로 실패 줄을 여럿 냈다(포크는 파일당 한 번 비운다 -- k8s d58 실증: 큰 파일 하나에 실패 줄 2·비운 줄 1). 표본이
    // 실패 줄을 전부 담으면 서로 다른 파일 수(1)로 비교한다 -- 비웠다.
    const twice: Sample[] = [{ op: "fsync", path: "/t/d/big", errno: 5 }, { op: "fsync", path: "/t/d/big", errno: 5 }];
    expect([state(twice, { failed: 2, truncated: 1 }, 0), state(twice, { failed: 2, truncated: 1 }, 1)])
      .toEqual(["emptied", "emptied"]);
    // 표본이 실패 줄을 다 담지 못했으면(실패 줄 3 > 표본 2) 파일 수를 모른다 -- 단정하지 않는다.
    expect(state(twice, { failed: 3, truncated: 1 })).toBe("unknown");
    // 서로 다른 파일 둘인데 비운 줄 1 -- 어느 쪽인지 모른다.
    const two: Sample[] = [{ op: "fsync", path: "/t/d/a", errno: 28 }, { op: "close", path: "/t/d/b", errno: 28 }];
    expect(state(two, { failed: 2, truncated: 1 })).toBe("unknown");
    expect(state(two, { failed: 2, truncated: 2 })).toBe("emptied");
    // 256자(러너 상한 parsers._FAILURE_PATH_MAX)에 닿은 경로는 잘렸을 수 있어 같은 글자라도 같은 파일로 세지 않는다.
    const long = `/t/${"x".repeat(253)}`;
    expect(long.length).toBe(256);
    const longTwice: Sample[] = [{ op: "fsync", path: long, errno: 28 }, { op: "fsync", path: long, errno: 28 }];
    expect(state(longTwice, { failed: 2, truncated: 1 })).toBe("unknown");
    // 이 표본 뒤의 같은 경로 truncate = 비우기 실패(수가 맞아도 -- 이름에 심은 WARN 줄로 늘린 수보다 보이는 실패를 믿는다).
    expect(state([...one, { op: "truncate", path: "/t/d/f1", errno: 5 }], { failed: 1, truncated: 1 })).toBe("truncate_failed");
    // 뒤의 truncate 라도 다른 파일 것이면 이 파일의 비우기 판정과 무관하다 -- 경로가 같아야 한다(2026-12-09 리뷰 M10: 경로를 안 봐도
    // 초록이었다 -- 그러면 남의 크기 맞춤 실패 하나로 비운 파일까지 「비우기도 실패」로 보인다).
    expect(state([...one, { op: "truncate", path: "/t/d/other", errno: 5 }], { failed: 1, truncated: 1 })).toBe("emptied");
    // 앞의 같은 경로 truncate 는 마지막 청크의 크기 맞춤 실패(비우기보다 먼저 찍힌다) -- 비우기 판정과 무관하다.
    expect(state([{ op: "truncate", path: "/t/d/f1", errno: 5 }, ...one], { failed: 1, truncated: 1 }, 1)).toBe("emptied");
    expect(state([{ op: "open", path: "/t/d/x", errno: 13 }], { failed: 1, truncated: 1 })).toBe("unknown");   // 지연 쓰기 표본 아님
  });

  test("리뷰 재현: 표본 창(앞 10개)이 비우기 실패 줄을 놓쳐도 「비웠다」고 하지 않는다", () => {
    // 포크는 비우기 실패 줄을 배리어 뒤(실패 줄보다 늦게) 찍는다 -- 앞의 다른 실패 9개 + fsync 가 창을 채우면 그 줄이 표본에 없다.
    const samples: Sample[] = [
      ...Array.from({ length: 9 }, (_, i) => ({ op: "open", path: `/t/d/x${i}`, errno: 13 })),
      { op: "fsync", path: "/t/d/B", errno: 5 },
    ];
    render(<ExecutionResult summary={writeBack(samples, 10, { failed: 1, truncated: 0 })} job={SYNC} />);
    const items = within(screen.getByRole("list", { name: "실패 항목 예시" })).getAllByRole("listitem");
    expect(items).toHaveLength(10);
    expect(items[9]).toHaveTextContent(`쓰기 마무리(fsync) · ${HEDGE}는 stdout.log 에 있습니다 · 입출력 오류 (errno 5)/t/d/B`);
    expect(items[9]).not.toHaveTextContent("비웠으니");
  });

  test("지연 쓰기 실패가 표본 창(앞 10개)보다 많아도 비운 줄 ≥ 실패 줄이면 표본마다 비웠다고 하고 복사 실패 문구에 단서를 달지 않는다", () => {
    // 흔한 공간 부족 모양: fsync 실패 12개를 모두 비웠다(write_back_failed 12·write_back_truncated 12). readSummary 가 표본을 앞 10개로
    // 잘라 「표본이 실패 줄을 전부 담는」 갈래는 쓸 수 없다 -- 카운터 갈래(비운 줄 ≥ 실패 줄)만이 「비웠다」를 말한다.
    const samples: Sample[] = Array.from({ length: 12 }, (_, i) => ({ op: "fsync", path: `/t/d/f${i}`, errno: 28 }));
    render(<ExecutionResult summary={writeBack(samples, 12, { failed: 12, truncated: 12 })} job={SYNC} />);
    const items = within(screen.getByRole("list", { name: "실패 항목 예시" })).getAllByRole("listitem");
    expect(items).toHaveLength(10);
    for (const it of items) expect(it).toHaveTextContent(`쓰기 마무리(fsync) · ${EMPTIED} · 공간 부족 (errno 28)`);
    expect(screen.getByText(/복사에 실패한 파일 12개는/)).not.toHaveTextContent("0 바이트로 비우지 못했으면");
  });

  test("실패 항목 예시 한 줄 -- errno 번호가 errno 이유 바로 뒤에 온다, 복사 실패 수가 표본을 덮는다", () => {
    const summary = writeBack([{ op: "fsync", path: "/t/d/f1", errno: 28 }], 1, { failed: 1, truncated: 1 });
    expect(failureCounts(readSummary(summary), "dsync")).toEqual({ total: 1, byOp: [["복사", 1]] });
    render(<ExecutionResult summary={summary} job={SYNC} />);
    const box = screen.getByRole("region", { name: "실패 항목" });
    expect(within(box).getByRole("heading", { name: "실패 항목 1개" })).toBeInTheDocument();
    const items = within(within(box).getByRole("list", { name: "실패 항목 예시" })).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent(`쓰기 마무리(fsync) · ${EMPTIED} · 공간 부족 (errno 28)/t/d/f1`);
  });

  test("dms-ssc 비 root(LDAP) 잡의 쿼터 초과 close 도 같은 판정 -- 비웠으면 다시 복사를 말한다", () => {
    // 비 root 잡은 실행 계정의 쿼터(EDQUOT 122)에 먼저 닿는다 -- 지연 쓰기 판정은 errno 와 무관하게 줄 카운터만 본다.
    render(<ExecutionResult summary={writeBack([{ op: "close", path: "/d/u/f1", errno: 122 }], 1, { failed: 1, truncated: 1 })}
      job={SYNC} />);
    const items = within(screen.getByRole("list", { name: "실패 항목 예시" })).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent(`파일 닫기 · ${EMPTIED} · 쿼터 초과 (errno 122)/d/u/f1`);
  });

  test("비우기까지 실패한 파일은 다시 복사를 장담하지 않고, 수가 모자라면 다른 파일도 단정하지 않는다", () => {
    // f2 는 비우기 실패, f3 은 비웠다 -- 비운 줄 1 < 실패 줄 2 라 f3 도 어느 파일이 비워졌는지 단정하지 않는다.
    render(<ExecutionResult summary={writeBack([{ op: "close", path: "/t/d/f2", errno: 5 },
      { op: "truncate", path: "/t/d/f2", errno: 5 }, { op: "fsync", path: "/t/d/f3", errno: 5 }], 2,
    { failed: 2, truncated: 1 })} job={SYNC} />);
    const items = within(screen.getByRole("list", { name: "실패 항목 예시" })).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("파일 닫기 · 데이터가 스토리지에 다 쓰이지 않았고 파일 비우기도 실패했습니다");
    expect(items[0]).not.toHaveTextContent("0 바이트");
    expect(items[1]).toHaveTextContent("크기 맞춤 · 입출력 오류 (errno 5)");
    expect(items[2]).toHaveTextContent(`${HEDGE}는 stdout.log 에 있습니다`);
    expect(items[2]).not.toHaveTextContent("비웠으니");
  });

  test("복사 실패 일반 문구는 비우기가 확인되지 않은 지연 쓰기 실패가 있을 때만 「다시 복사하지 않을 수 있다」를 덧붙인다", () => {
    const rs = (counts: { failed?: number; truncated?: number }) =>
      readSummary(writeBack([{ op: "close", path: "/t/d/f1", errno: 28 }], 1, counts));
    expect(writeBackUnsettled(rs({ failed: 1, truncated: 1 }))).toBe(false);   // 비웠다 -- 크기가 달라 다시 복사한다
    expect(writeBackUnsettled(rs({ failed: 0, truncated: 0 }))).toBe(false);   // 지연 쓰기 실패 없음
    expect(writeBackUnsettled(rs({}))).toBe(false);                            // 옛 summary(카운터 없음) -- 실패 줄을 모른다
    expect(writeBackUnsettled(rs({ failed: 1, truncated: 0 }))).toBe(true);    // 비우기 실패·비우기 전 중단
    expect(writeBackUnsettled(rs({ failed: 1 }))).toBe(true);                  // 비운 줄 모름
    // 표본 창이 실패 줄을 다 담지 못해도 비운 줄 ≥ 실패 줄이면 비웠다(카운터만으로 -- 단서 없음).
    expect(writeBackUnsettled(rs({ failed: 12, truncated: 12 }))).toBe(false);
    // k8s d58 실증 모양: 큰 파일 하나를 rank 둘이 써 fsync 실패 줄 2·비운 줄 1 -- 표본이 둘 다 담아 파일 1개를 비웠다(단서 없음).
    const d58 = readSummary(writeBack([{ op: "fsync", path: "/k/dst/big.bin", errno: 28 },
      { op: "fsync", path: "/k/dst/big.bin", errno: 28 }], 1, { failed: 2, truncated: 1 }));
    expect(writeBackUnsettled(d58)).toBe(false);
    expect(writeBackState(d58, 0)).toBe("emptied");
    const CAVEAT = "쓰기 마무리(fsync·닫기)에 실패한 파일을 0 바이트로 비우지 못했으면";
    const { unmount } = render(<ExecutionResult summary={writeBack([{ op: "close", path: "/t/d/f1", errno: 28 }], 1,
      { failed: 1, truncated: 0 })} job={SYNC} />);
    expect(screen.getByText(/복사에 실패한 파일 1개는/)).toHaveTextContent(CAVEAT);
    unmount();
    render(<ExecutionResult summary={writeBack([{ op: "close", path: "/t/d/f1", errno: 28 }], 1,
      { failed: 1, truncated: 1 })} job={SYNC} />);
    expect(screen.getByText(/복사에 실패한 파일 1개는/)).not.toHaveTextContent(CAVEAT);
  });

  test("이름의 줄바꿈은 경로에 \\n 두 글자로 보인다(러너가 쪼개진 레코드를 이은 표본)", () => {
    render(<ExecutionResult summary={writeBack([{ op: "fsync", path: "/t/d/a\\nb", errno: 28 }])} job={SYNC} />);
    expect(screen.getByText("/t/d/a\\nb")).toBeInTheDocument();
  });
});
