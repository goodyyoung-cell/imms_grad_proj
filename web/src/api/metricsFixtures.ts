// 모의 서버의 평가 지표 자료. 수작업 기준은 가상 추정 표본이고 에이전트 시간은 배포 서버 기록의 중앙값 수준이다.
import { VIRTUAL_PREFIX, fmtHours, fmtPct, fmtSpan, savedOf } from "../lib/timeSaving";
import type { Baseline, BaselineSource, CompareRow, Metrics, PerLead } from "../types";

export const BASELINE_TASKS: Record<string, string> = {
  research: "기업 리서치", prioritize: "우선순위 선별", draft: "메일 초안 작성", handoff: "인계 요약", reply_triage: "답장 분류",
};

export interface Timing { task: string; seconds: number; label: string | null; recorded_by: string }

const VIRTUAL_MINUTES: Record<string, number[]> = {
  research: [18, 22, 25, 30, 38], prioritize: [4, 5, 6, 8, 10], draft: [10, 12, 15, 18, 24],
  handoff: [8, 10, 12, 15, 18], reply_triage: [2.5, 3, 4, 5, 7],
};

// 에이전트 실행 중앙값(초)과 초안 첫 메일의 사람 검토 중앙값(초). 선별은 리서치 실행에 포함된다
const AGENT_S: Record<string, number> = { research: 25.7, draft: 15.2 };
const REVIEW_S = 49;

export function seedTimings(): Timing[] {
  return Object.entries(VIRTUAL_MINUTES).flatMap(([task, mins]) => mins.map((m, i) => (
    { task, seconds: Math.round(m * 60), label: `${VIRTUAL_PREFIX} S${i + 1} (리드 규모·난이도 가정)`, recorded_by: "평가준비" })));
}

const median = (xs: number[]): number | null => {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b), h = s.length >> 1;
  return s.length % 2 ? s[h] : (s[h - 1] + s[h]) / 2;
};

export function baselineOf(timings: Timing[]): Baseline {
  const stats: Baseline["stats"] = {};
  for (const task of Object.keys(BASELINE_TASKS)) {
    const xs = timings.filter((t) => t.task === task).map((t) => t.seconds);
    stats[task] = { n: xs.length, median: median(xs), mean: xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null };
  }
  return { tasks: BASELINE_TASKS, timings, stats };
}

function sourceOf(timings: Timing[]): BaselineSource | null {
  const virtual = timings.filter((t) => (t.label ?? "").trim().startsWith(VIRTUAL_PREFIX)).length;
  if (!timings.length) return null;
  return virtual === timings.length ? "virtual" : virtual === 0 ? "measured" : "mixed";
}

/** 기존 행에 덧붙일 시간 절감 지표와 구조화된 비교 값 */
export function metricsOf(timings: Timing[]): Metrics {
  const stats = baselineOf(timings).stats;
  const compare: CompareRow[] = Object.entries(BASELINE_TASKS).map(([task, label]) => {
    const manual = stats[task].median;
    const agent = AGENT_S[task] ?? null;
    const review = task === "draft" ? REVIEW_S : null;
    const ai = agent != null ? agent + (review ?? 0) : null;
    const s = savedOf(manual, ai);
    return {
      task, label, manual_n: stats[task].n, manual_median_s: manual, agent_median_s: agent, review_median_s: review, ai_assisted_s: ai,
      speedup: manual && ai ? manual / ai : null, saved_s: s.savedS, saved_pct: s.savedPct,
    };
  });

  const by = Object.fromEntries(compare.map((c) => [c.task, c]));
  let per_lead: PerLead | null = null;
  const manualTotal = ["research", "prioritize", "draft"].every((t) => by[t].manual_median_s)
    ? by.research.manual_median_s! + by.prioritize.manual_median_s! + by.draft.manual_median_s! : null;
  if (manualTotal != null) {
    const aiTotal = by.research.ai_assisted_s! + by.draft.ai_assisted_s!;
    const s = savedOf(manualTotal, aiTotal);
    per_lead = {
      manual_s: manualTotal, ai_s: aiTotal, manual_per_hour: 3600 / manualTotal, ai_per_hour: 3600 / aiTotal,
      saved_s: s.savedS, saved_pct: s.savedPct, hours_saved_per_100_leads: s.savedS != null ? (s.savedS * 100) / 3600 : null,
    };
  }

  const rows: string[][] = [];
  if (per_lead) {
    rows.push(["처리 속도", "리드 1건 수작업", fmtSpan(per_lead.manual_s)], ["처리 속도", "리드 1건 AI 보조", fmtSpan(per_lead.ai_s)],
      ["처리 속도", "리드 1건 절감률", fmtPct(per_lead.saved_pct)], ["처리 속도", "리드 100건당 절감 시간", fmtHours(per_lead.hours_saved_per_100_leads)]);
  }
  const source = sourceOf(timings);
  rows.push(["수작업 기준", "출처", source === "virtual" ? "가상 추정(실측 아님)" : source === "mixed" ? "가상 추정과 실측 혼합" : source === "measured" ? "실측" : "-"],
    ["수작업 기준", "기록 수", String(timings.length)]);
  return { rows, compare, per_lead, baseline: { source, n: timings.length } };
}
