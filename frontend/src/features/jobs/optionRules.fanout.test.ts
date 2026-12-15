// 노드·노드당 프로세스의 정책 기본값·배치 지정 상한(2026-12-15) -- 캡션 전문(fanoutPolicyText)과 상한 초과 예고(fanoutClampNote)의
// 갈래. 화면 시험(BatchCreate·BatchDetail·SubmitJob)이 대표 문장을 고정하고, 여기는 갈래 전부를 함수 단위로 고정한다.
import { describe, expect, test } from "vitest";
import { BATCH_FANOUT_MAX, fanoutClampNote, fanoutPolicyText, HELP_SUMMARY } from "./optionRules";

const row = (tool: string, max_nodes: number, procs_per_node: number, over: Record<string, unknown> = {}) =>
  [tool, { max_nodes, procs_per_node, enabled: 1, ...over }] as const;
const byTool = (...rows: ReturnType<typeof row>[]) => new Map(rows.map(([t, p]) => [t, p as never]));

describe("fanoutClampNote", () => {
  const scan = byTool(row("scan", 4, 8, { override_max_nodes: null, override_max_procs_per_node: 16 }));
  test("단일 도구: 상한을 넘을 때만 「N 는 정책 상한 L 까지만 적용됩니다」", () => {
    expect(fanoutClampNote(scan, "scan", "procs_per_node", "32")).toBe("32 는 정책 상한 16 까지만 적용됩니다");
    expect(fanoutClampNote(scan, "scan", "procs_per_node", "16")).toBeNull();
    expect(fanoutClampNote(scan, "scan", "procs_per_node", " 17 ")).toBe("17 은 정책 상한 16 까지만 적용됩니다");
    // 노드 override null = 기본값 4
    expect(fanoutClampNote(scan, "scan", "node_count", 5)).toBe("5 는 정책 상한 4 까지만 적용됩니다");
  });
  test("칸 검사·요청 본문과 같은 읽기(Number(trim)) — 검사를 통과해 정수로 실리는 입력은 경고도 낸다(2026-12-15 재검토)", () => {
    expect(fanoutClampNote(scan, "scan", "procs_per_node", "1e2")).toBe("100 은 정책 상한 16 까지만 적용됩니다");
    expect(fanoutClampNote(scan, "scan", "procs_per_node", "+32")).toBe("32 는 정책 상한 16 까지만 적용됩니다");
    expect(fanoutClampNote(scan, "scan", "procs_per_node", "32.0")).toBe("32 는 정책 상한 16 까지만 적용됩니다");
    // 정수가 아니거나 빈칸이면 말하지 않는다(칸 오류가 따로 말한다)
    for (const raw of ["", "  ", "8e", "1.5", "abc"]) expect(fanoutClampNote(scan, "scan", "procs_per_node", raw)).toBeNull();
  });
  test("sync: 둘 다 같은 상한 초과 → 하나로, 둘 다 다른 상한 → 도구별, 한쪽만 → 넘는 도구만", () => {
    const same = byTool(row("dsync", 8, 8, { override_max_procs_per_node: 16 }), row("nsync", 8, 8, { override_max_procs_per_node: 16 }));
    expect(fanoutClampNote(same, "sync", "procs_per_node", "32")).toBe("32 는 정책 상한 16 까지만 적용됩니다(dsync·nsync)");
    const diff = byTool(row("dsync", 8, 8, { override_max_procs_per_node: 16 }), row("nsync", 8, 8));
    expect(fanoutClampNote(diff, "sync", "procs_per_node", "32"))
      .toBe("32 는 dsync 로 돌면 16, nsync 로 돌면 8 까지만 적용됩니다(정책 상한)");
    expect(fanoutClampNote(diff, "sync", "procs_per_node", "12")).toBe("12 는 nsync 로 돌면 8 까지만 적용됩니다(정책 상한)");
    // 행이 하나뿐인 sync 는 그 도구로 말한다(「dsync·nsync」로 줄이지 않는다)
    const onlyD = byTool(row("dsync", 8, 8));
    expect(fanoutClampNote(onlyD, "sync", "node_count", "9")).toBe("9 는 dsync 로 돌면 8 까지만 적용됩니다(정책 상한)");
  });
  test("lead 는 문장 머리를 바꾼다(배치 상세 「지금 정책으로는 」)", () => {
    expect(fanoutClampNote(scan, "scan", "procs_per_node", 32, { lead: "지금 정책으로는 " }))
      .toBe("지금 정책으로는 정책 상한 16 까지만 적용됩니다");
  });
  test("모르면 null -- 미조회·행 부재·변조된 상한·정수 아님·빈 값", () => {
    expect(fanoutClampNote(undefined, "scan", "procs_per_node", "32")).toBeNull();
    expect(fanoutClampNote(byTool(), "scan", "procs_per_node", "32")).toBeNull();
    expect(fanoutClampNote(byTool(row("scan", 4, 8, { override_max_procs_per_node: 0 })), "scan", "procs_per_node", "32")).toBeNull();
    // sync 에서 한쪽 상한이 변조면 판정 전체를 접는다(반쪽 진실 금지)
    expect(fanoutClampNote(byTool(row("dsync", 8, 8), row("nsync", 8, 8, { override_max_procs_per_node: "x" })),
                           "sync", "procs_per_node", "32")).toBeNull();
    for (const raw of ["", "8e", "1.5", "-3", null, undefined])
      expect(fanoutClampNote(scan, "scan", "procs_per_node", raw)).toBeNull();
  });
});

describe("fanoutPolicyText", () => {
  const rows = byTool(row("dsync", 6, 4, { override_max_nodes: 12, override_max_procs_per_node: 16 }), row("nsync", 2, 2),
                      row("rm", 3, 2, { enabled: 0 }));
  test("단건(batch:false)은 정책 기본값만 -- 배치 지정 상한을 싣지 않는다", () => {
    expect(fanoutPolicyText(rows, "sync", { batch: false }))
      .toBe("정책 기본값(dsync): 최대 6노드 · 노드당 4프로세스 — 공존 노드가 없으면 nsync 정책(최대 2노드 · 노드당 2프로세스)이 적용됩니다");
    expect(fanoutPolicyText(rows, "rm", { batch: false })).toBe("정책 기본값: 최대 3노드 · 노드당 2프로세스 · 비활성(잡 배치 거부)");
  });
  test("배치(batch:true)는 정책마다 배치 지정 상한 -- NULL 이면 「= 기본값」, 한 칸만 있으면 다른 칸은 기본값", () => {
    expect(fanoutPolicyText(rows, "sync", { batch: true }))
      .toBe("정책 기본값(dsync): 최대 6노드 · 노드당 4프로세스 · 배치 지정 상한 12노드 · 노드당 16프로세스 — 공존 노드가 없으면 "
        + "nsync 정책(최대 2노드 · 노드당 2프로세스 · 배치 지정 상한 = 기본값)이 적용됩니다");
    expect(fanoutPolicyText(byTool(row("scan", 4, 8, { override_max_procs_per_node: 32 })), "scan", { batch: true }))
      .toBe("정책 기본값: 최대 4노드 · 노드당 8프로세스 · 배치 지정 상한 4노드 · 노드당 32프로세스");
    expect(fanoutPolicyText(byTool(row("scan", 4, 8, { override_max_procs_per_node: 4096 })), "scan", { batch: true }))
      .toBe("정책 기본값: 최대 4노드 · 노드당 8프로세스 · 배치 지정 상한 값이 올바르지 않음(지정한 배치는 계획 때 거부)");
  });
  test("조회 중·실패·행 부재는 그 사실을 말한다", () => {
    expect(fanoutPolicyText(rows, "sync", { batch: true, loading: true })).toBe("정책 조회 중…");
    expect(fanoutPolicyText(undefined, "scan", { batch: true })).toBe("정책 미조회 — 정책 목록을 불러오지 못했습니다");
    expect(fanoutPolicyText(rows, "scan", { batch: true })).toBe("정책 미조회 — scan 정책 행이 없습니다");
    expect(fanoutPolicyText(byTool(), "sync", { batch: false })).toBe("정책 미조회 — dsync/nsync 정책 행이 없습니다");
  });
});

test("요약 문장과 폼 상한", () => {
  expect(HELP_SUMMARY.controlsPolicy).toBe("비우면 정책 기본값, 지정한 값은 정책 상한까지만 적용됩니다.");
  expect(HELP_SUMMARY.policy).not.toContain("정책 기본 ");
  expect(BATCH_FANOUT_MAX).toBe(1024);
});
