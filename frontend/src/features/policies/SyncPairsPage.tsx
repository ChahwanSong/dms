import { PolicyHeader } from "./PolicyTabs";
import { SyncPairsPanel } from "./SyncPairsPanel";

/** 정책 → 「사용자 Sync 허용 쌍」(2026-12-22 -- 도구 정책 넷 아래에 붙어 있던 편집기를 자기 화면으로). */
export function SyncPairsPage() {
  return (
    <section className="space-y-4">
      <PolicyHeader />
      <SyncPairsPanel />
    </section>
  );
}
