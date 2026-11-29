import type { BaselineSource, Metrics } from "../types";

/** 초를 읽기 쉬운 단위로. 90초 미만은 초, 90분 미만은 분, 그 이상은 시간 */
export function fmtSpan(sec: number | null | undefined): string {
  if (sec == null || Number.isNaN(sec)) return "-";
  const s = Math.round(Math.abs(sec));
  const sign = sec < 0 ? "-" : "";
  if (s < 90) return `${sign}${s}초`;
  if (s < 5400) return `${sign}${(s / 60).toFixed(1)}분`;
  return `${sign}${(s / 3600).toFixed(1)}시간`;
}

/** 0.97은 "97%". AI 보조가 더 느려 음수이면 "-12%" 그대로 보여 준다 */
export function fmtPct(x: number | null | undefined): string {
  return x == null || Number.isNaN(x) ? "-" : `${Math.round(x * 100)}%`;
}

export function fmtHours(h: number | null | undefined): string {
  return h == null || Number.isNaN(h) ? "-" : `${h.toFixed(1)}시간`;
}

export function fmtCount(x: number | null | undefined): string {
  return x == null || Number.isNaN(x) ? "-" : `${x.toFixed(1)}건`;
}

/** 평가 지표 행의 값. 백엔드는 숫자를 그대로 주므로 긴 소수는 두 자리로 줄인다 */
export function fmtCell(v: unknown): string {
  if (v == null || v === "") return "-";
  return typeof v === "number" ? String(Number(v.toFixed(2))) : String(v);
}

/**
 * 수작업 대비 절감 (초, 비율). 백엔드가 준 값을 우선하고 없으면(옛 응답) 수작업과 AI 보조 시간으로 계산한다.
 * 수작업이 없거나 0 이하이거나 AI 보조 시간이 없으면 둘 다 null.
 */
export function savedOf(manual: number | null | undefined, ai: number | null | undefined,
  given?: { saved_s?: number | null; saved_pct?: number | null }): { savedS: number | null; savedPct: number | null } {
  if (given?.saved_s != null && given.saved_pct != null) return { savedS: given.saved_s, savedPct: given.saved_pct };
  if (manual == null || ai == null || manual <= 0) return { savedS: null, savedPct: null };
  return { savedS: manual - ai, savedPct: 1 - ai / manual };
}

export const VIRTUAL_PREFIX = "가상 추정";
export const VIRTUAL_NOTICE = "사람 수작업 시간은 가상 추정입니다. 실측으로 교체 예정입니다.";
export const MIXED_NOTICE = "사람 수작업 시간에 가상 추정이 섞여 있습니다. 나머지도 실측으로 교체 예정입니다.";

/** 수작업 기준이 실측이 아닐 때 화면에 띄울 안내. 실측이거나 출처를 모르면 null */
export function baselineNotice(source: BaselineSource | null | undefined): string | null {
  if (source === "virtual") return VIRTUAL_NOTICE;
  if (source === "mixed") return MIXED_NOTICE;
  return null;
}

/** 수작업 열 머리말. 가정한 값이 들어 있으면 그렇게 밝힌다 */
export function manualHeader(source: BaselineSource | null | undefined): string {
  if (source === "virtual") return "사람 수작업 (가상 추정)";
  if (source === "mixed") return "사람 수작업 (가상 추정 혼합)";
  if (source === "measured") return "사람 수작업 (측정)";
  return "사람 수작업";
}

export interface SavingHero {
  manualS: number; aiS: number; savedS: number | null; savedPct: number | null;
  hoursPer100: number | null; manualPerHour: number; aiPerHour: number | null;
}
export interface SavingRow {
  task: string; label: string; manualN: number; manualS: number | null; aiS: number | null;
  savedS: number | null; savedPct: number | null; speedup: number | null;
}
export interface TimeSaving {
  hero: SavingHero | null; rows: SavingRow[]; source: BaselineSource | null; notice: string | null;
}

/** 평가 지표 응답에서 시간 절감 화면에 쓸 값을 뽑는다. 비교할 자료가 아예 없으면 null (옛 백엔드) */
export function timeSaving(m: Metrics | undefined | null): TimeSaving | null {
  if (!m || (!m.compare && !m.per_lead)) return null;
  const p = m.per_lead;
  let hero: SavingHero | null = null;
  if (p) {
    const { savedS, savedPct } = savedOf(p.manual_s, p.ai_s, p);
    hero = {
      manualS: p.manual_s, aiS: p.ai_s, savedS, savedPct,
      hoursPer100: p.hours_saved_per_100_leads ?? (savedS != null ? (savedS * 100) / 3600 : null),
      manualPerHour: p.manual_per_hour, aiPerHour: p.ai_per_hour,
    };
  }
  const rows: SavingRow[] = (m.compare ?? []).map((c) => ({
    task: c.task, label: c.label, manualN: c.manual_n, manualS: c.manual_median_s, aiS: c.ai_assisted_s,
    ...savedOf(c.manual_median_s, c.ai_assisted_s, c), speedup: c.speedup,
  }));
  const source = m.baseline?.source ?? null;
  return { hero, rows, source, notice: baselineNotice(source) };
}
