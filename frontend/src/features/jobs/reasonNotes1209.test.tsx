// 2026-12-09 배치 사유 분석 -- 실행 결과 카드의 새 표시를 고정한다:
//  · 중단 원인(summary.abort -- 러너 parse_dsync_abort): 공간 부족 쓰기면 전용 문장, 아니면 일반 문장 + 레코드가 말한 연산·이유·자리
//  · dsync 속성 적용 실패 줄 수(metadata_errors -- 항목 수가 아니다)
//  · errno 없는 표본(short-read·대체 copy)의 이유
//  · 새 사유 코드 두 개의 문구와 destination_full 문구 수정
import { render, screen, within } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import { reasonText } from "../../lib/api";
import { abortedForSpace, failureCounts, opLabel, readSummary, sampleReasonText, writeBackState } from "../../lib/toolSummary";
import { ExecutionResult, abortedNote, resultNotes, writeBackUnsettled } from "./StageResults";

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
  });

  test("다른 원인은 일반 문장 + 레코드 요약, 레코드가 없으면 일반 문장만", () => {
    const eio = readSummary({ ...base, returncode: 255, aborted: true, reason: "tool_aborted",
      abort: { op: "read", errnos: [5], site: "mfu_io.c:1013" } });
    expect(abortedForSpace(eio)).toBe(false);
    expect(abortedNote(eio)).toMatch(/^도구가 비정상 종료했습니다\(MPI 중단\)/);
    expect(abortedNote(eio)).toContain("중단 레코드: 읽기 실패 · 입출력 오류(errno 5) · mfu_io.c:1013");
    const mixed = readSummary({ ...base, returncode: 255, aborted: true, abort: { op: "write", errnos: [5, 28] } });
    expect(abortedForSpace(mixed)).toBe(false);
    const banner = readSummary({ ...base, returncode: 255, aborted: true, abort: { op: "other", errnos: [], site: null } });
    expect(abortedNote(banner)).not.toContain("중단 레코드");
    const old = readSummary({ ...base, returncode: 255, aborted: true });
    expect(old.abort).toBeNull();
    expect(abortedNote(old)).not.toContain("중단 레코드");
  });

  test("이상한 abort 모양은 지어내지 않는다(신뢰 경계 밖)", () => {
    const s = readSummary({ ...base, returncode: 255, aborted: true,
      abort: { op: "rm -rf", errnos: [28, "x", -1, 1.5], site: "/etc/passwd:1" } });
    expect(s.abort).toEqual({ op: "other", errnos: [28], site: null });
    expect(readSummary({ ...base, returncode: 255, aborted: true, abort: [1] }).abort).toBeNull();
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
    expect(line).toContain("원인(공간·권한 등)을 해결한 뒤");
    for (const n of [0, null]) {
      const z = readSummary({ ...base, returncode: 0, metadata_errors: n, tool_errors: 0 });
      expect(resultNotes(z, "dsync", false).some((x) => x.text.includes("적용에 실패한 줄"))).toBe(false);
    }
    // nsync 의 metadata_failed(항목 수) 문장과 섞이지 않는다.
    const ns = readSummary({ ...base, tool: "nsync", returncode: 1, metadata_errors: 3 });
    expect(resultNotes(ns, "nsync", false).some((x) => x.text.includes("적용에 실패한 줄"))).toBe(false);
  });
});

describe("errno 없는 표본의 이유", () => {
  test("short-read·copy 는 연산이 말하는 이유, 나머지는 errnoText", () => {
    expect(sampleReasonText("short-read", null)).toBe("읽은 크기가 목록의 크기보다 짧았습니다(복사 중 소스가 바뀌었을 수 있습니다)");
    expect(sampleReasonText("copy", null)).toBe("원인 줄은 stdout.log 에 있습니다");
    expect(sampleReasonText("copy", null, true)).not.toContain("stdout.log");          // 결과 파일 만료면 지운 파일을 가리키지 않는다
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
});

describe("사유 문구", () => {
  test("새 코드 두 개와 destination_full 수정", () => {
    expect(reasonText("destination_full")).not.toContain("이미 반영된 항목은 다시 복사하지 않습니다");
    expect(reasonText("destination_full")).toContain("소스와 다른 항목만 다시 맞춥니다");
    expect(reasonText("destination_full_attributes")).toMatch(/^목적지 공간 또는 쿼터가 가득 차 일부 항목의 속성/);
    expect(reasonText("preview_source_link_unreadable")).toContain("사라졌거나 바뀌었을 수 있습니다");
    expect(reasonText("preview_source_link_unreadable")).toContain("데이터는 바뀌지 않았습니다");
  });
});

// 지연 쓰기 실패(포크가 목적지 fd 의 fsync·close 실패를 그 파일의 복사 실패로 센다 -- 러너 op fsync·close). 「0 바이트로 비웠다」는
// 러너의 줄 카운터(write_back_failed·write_back_truncated)가 말할 때만이다(2026-12-09 리뷰 -- 표본 창 밖의 비우기 실패).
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
    // 기본은 단정하지 않는다(옛 호출·카운터 없음) -- 확인할 곳을 가리킨다, 만료면 가리키지 않는다.
    expect(sampleReasonText("close", 122)).toBe(`${HEDGE}는 stdout.log 에 있습니다 · 쿼터 초과`);
    expect(sampleReasonText("close", 122, true)).toBe(`${HEDGE} 확인하지 못했습니다 · 쿼터 초과`);
    const notEmptied = sampleReasonText("close", 5, false, "truncate_failed");
    expect(notEmptied).not.toContain("0 바이트");
    expect(notEmptied).toContain("파일 비우기도 실패했습니다");
    expect(notEmptied.endsWith("· 입출력 오류")).toBe(true);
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
    // 여러 rank 가 한 파일로 실패 줄을 여럿 냈다(포크는 파일당 한 번 비운다 -- d58 실증: 큰 파일 하나에 실패 줄 2·비운 줄 1). 표본이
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
    // 256자(러너 상한)에 닿은 경로는 잘렸을 수 있어 같은 글자라도 같은 파일로 세지 않는다.
    const long = `/t/${"x".repeat(253)}`;
    expect(long.length).toBe(256);
    const longTwice: Sample[] = [{ op: "fsync", path: long, errno: 28 }, { op: "fsync", path: long, errno: 28 }];
    expect(state(longTwice, { failed: 2, truncated: 1 })).toBe("unknown");
    // 이 표본 뒤의 같은 경로 truncate = 비우기 실패(수가 맞아도 -- 이름에 심은 WARN 줄로 늘린 수보다 보이는 실패를 믿는다).
    expect(state([...one, { op: "truncate", path: "/t/d/f1", errno: 5 }], { failed: 1, truncated: 1 })).toBe("truncate_failed");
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

  test("실패 항목 예시 한 줄 -- errno 번호가 errno 이유 바로 뒤에 온다, 복사 실패 수가 표본을 덮는다", () => {
    const summary = writeBack([{ op: "fsync", path: "/t/d/f1", errno: 28 }], 1, { failed: 1, truncated: 1 });
    expect(failureCounts(readSummary(summary), "dsync")).toEqual({ total: 1, byOp: [["복사", 1]] });
    render(<ExecutionResult summary={summary} job={SYNC} />);
    const box = screen.getByRole("region", { name: "실패 항목" });
    expect(within(box).getByRole("heading", { name: "실패 항목 1개" })).toBeInTheDocument();
    const items = within(within(box).getByRole("list", { name: "실패 항목 예시" })).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent(`쓰기 마무리(fsync) · ${EMPTIED} · 공간 부족 (errno 28)/t/d/f1`);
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
    // d58 실증 모양: 큰 파일 하나를 rank 둘이 써 fsync 실패 줄 2·비운 줄 1 -- 표본이 둘 다 담아 파일 1개를 비웠다(단서 없음).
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
