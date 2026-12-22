// 잡 카드 헤더의 실행 도구 라벨(JobCard.ToolLabel) -- 줄어든 단계는 머리 아래 break-keep 줄(2026-12-15 정책 기본값·배치 지정 상한).
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { ToolLabel } from "./JobCard";
import type { DataJob } from "../../lib/types";

const job = (worker_pool: DataJob["worker_pool"]) => ({ job_id: "j1", request_id: "r1", operation: "sync", state: "Succeeded",
  tool: "nsync", worker_pool } as unknown as DataJob);

test("머리 + 줄마다(노드·프로세스) -- 줄은 block·break-keep, 머리 글자는 그대로", () => {
  render(<ToolLabel job={job({ source_count: 1, destination_count: 4, node_count: 5, procs_per_node: 8,
    procs_per_node_requested: 8, fanout_limits: { policy: "nsync", nodes: { asked: 8, limit: 4, kind: "batch", per_side: true },
                                                  procs_per_node: { asked: 32, limit: 8, kind: "cpu_unknown" } } })} />);
  const head = screen.getByText("nsync · 소스 1 + 목적지 4 노드 × 8 프로세스");
  const nodes = screen.getByText("노드(소스·목적지 각각): 지정 8 → 정책 상한 4 → 쓸 수 있는 노드 소스 1 · 목적지 4");
  const procs = screen.getByText("프로세스: 지정 32 → 정책 기본값 8(노드 CPU 상한 모름)");
  for (const line of [nodes, procs]) {
    expect(line).toHaveClass("block", "break-keep");
    expect(head).toContainElement(line);
  }
});

test("줄어든 단계가 없으면 머리 한 줄뿐 · 계획 전(도구 없음)은 아무것도 그리지 않는다", () => {
  const { container, rerender } = render(<ToolLabel job={job({ node_count: 2, procs_per_node: 8, procs_per_node_requested: 8 })} />);
  expect(container.textContent).toBe("nsync · 2 노드 × 8 프로세스");
  expect(container.querySelectorAll("span span")).toHaveLength(0);
  rerender(<ToolLabel job={{ ...job(null), tool: null } as unknown as DataJob} />);
  expect(container.textContent).toBe("");
});

test("nsync Site 쌍 한도 단계(2026-12-22)도 같은 줄에 -- 띄어쓰기 없는 긴 Site 이름은 칸 안에서 접힌다", () => {
  const src = "a".repeat(64);
  render(<ToolLabel job={job({ source_count: 2, destination_count: 2, node_count: 4, procs_per_node: 4,
    procs_per_node_requested: 4, fanout_limits: { policy: "nsync", nodes: { asked: null, limit: 8, kind: "default", per_side: true },
                                                  procs_per_node: { asked: 32, limit: 16, kind: "batch" },
                                                  site_pair: { source_site: src, destination_site: "DC2", max_nodes: 2, procs_per_node: 4 } } })} />);
  for (const text of [`노드(소스·목적지 각각): 정책 기본값 8 → Site 쌍 한도 2(${src}→DC2)`,
                      `프로세스: 지정 32 → 정책 상한 16 → Site 쌍 한도 4(${src}→DC2)`])
    expect(screen.getByText(text)).toHaveClass("block", "break-keep", "[overflow-wrap:anywhere]");
});
