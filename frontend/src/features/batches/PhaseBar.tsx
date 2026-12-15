// 단계별 시간의 얇은 누적 막대(2026-12-15 -- 항목 하나의 시간은 겹치지 않고 이어지므로 쌓을 수 있다). 조각 사이 2px 틈, 조각마다 마우스
// 툴팁(맞히기 상자는 막대보다 높다 -- BatchReasonSummary 분할 막대와 같은 규칙). 0초 단계는 그리지 않는다(목록이 「0초」로 말한다).
import { HoverTip, useHoverAnchor } from "../../components/ui/HoverTip";
import { PHASE_INFO, secText, type PhaseKey } from "./timingModel";

const UNSPLIT_HELP = "도는 것을 보기 전에 끝나 클러스터에 자리가 나기를 기다린 시간(Volcano 대기)과 실제로 돈 시간을 가르지 못했습니다.";

// unsplit: 대기와 실행을 가르지 못한 실행(timingModel) -- 목록·읽기 이름과 같은 이름·설명을 툴팁에도 쓴다.
export interface BarPart { phase: PhaseKey; sec: number; live?: boolean; unsplit?: boolean }

export function PhaseBar({ parts, label, widthPct = 100, size = "md" }: {
  parts: readonly BarPart[]; label: string; widthPct?: number; size?: "sm" | "md";
}) {
  const tip = useHoverAnchor<PhaseKey>();
  const shown = parts.filter((p) => p.sec > 0);
  const active = shown.find((p) => p.phase === tip.active?.key);
  return (
    <span role="img" aria-label={label} className={`flex items-center gap-0.5 ${size === "sm" ? "h-4" : "h-6"}`}
          style={{ width: `${Math.min(100, Math.max(2, widthPct))}%` }}>
      {shown.map((p) => (
        <span key={p.phase} {...tip.bind(p.phase)} className="flex h-full min-w-[3px] items-center" style={{ flexGrow: p.sec, flexBasis: 0 }}>
          <span className={`block w-full rounded ${size === "sm" ? "h-2" : "h-3"} ${PHASE_INFO[p.phase].fill} ${
            p.live ? "motion-safe:animate-pulse" : ""}`} />
        </span>
      ))}
      {tip.active && active && (
        <HoverTip anchor={tip.active.rect} onClose={tip.close}>
          <span className="block font-semibold">{`${PHASE_INFO[active.phase].label}${active.unsplit ? "(Volcano 대기 포함)" : ""} ${
            secText(active.sec)}${active.live ? "째" : ""}`}</span>
          <span className="block max-w-xs break-keep text-muted">{active.unsplit ? UNSPLIT_HELP : PHASE_INFO[active.phase].help}</span>
        </HoverTip>
      )}
    </span>
  );
}
