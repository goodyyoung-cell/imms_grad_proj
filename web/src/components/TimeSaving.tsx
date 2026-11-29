import { fmtCount, fmtHours, fmtPct, fmtSpan, manualHeader, timeSaving } from "../lib/timeSaving";
import type { Metrics } from "../types";
import { Badge, Card } from "./ui";

/** 사람이 직접 했을 때와 비교한 AI 에이전트의 시간 절감. 수작업 기준에 가정한 값이 들어 있으면 그렇게 밝힌다. */
export function TimeSavingCard({ metrics }: { metrics: Metrics | undefined }) {
  const t = timeSaving(metrics);
  if (!t) return null;
  const h = t.hero;
  const virtual = t.source === "virtual" || t.source === "mixed";
  return (
    <Card className="saving" title="AI 에이전트의 시간 절감" aside={virtual ? <Badge tone="amber">수작업은 가상 추정</Badge> : undefined}>
      {t.notice && <p className="notice warn" role="note">{t.notice}</p>}
      {h ? (
        <div className="saving-grid">
          <div className="saving-stat main">
            <span className="saving-label">리드 1건 처리 시간 절감률</span>
            <strong className={`saving-value ${h.savedPct != null && h.savedPct < 0 ? "neg" : ""}`}>{fmtPct(h.savedPct)}</strong>
            <span className="saving-sub">수작업 {fmtSpan(h.manualS)}, AI 보조 {fmtSpan(h.aiS)}, {fmtSpan(h.savedS)} 절감</span>
          </div>
          <div className="saving-stat">
            <span className="saving-label">리드 100건당 절감 시간</span>
            <strong className="saving-value">{fmtHours(h.hoursPer100)}</strong>
            <span className="saving-sub">같은 100건을 사람이 하는 시간과의 차이</span>
          </div>
          <div className="saving-stat">
            <span className="saving-label">시간당 처리 리드 수</span>
            <strong className="saving-value">{fmtCount(h.aiPerHour)}</strong>
            <span className="saving-sub">사람 수작업 {fmtCount(h.manualPerHour)}</span>
          </div>
        </div>
      ) : (
        <p className="muted">리서치, 우선순위 선별, 초안의 수작업 기준 시간이 모두 기록되고 에이전트 실행 기록이 있으면 리드 1건 기준 절감 시간이 나타납니다.</p>
      )}
      {t.rows.length > 0 && (
        <table className="table saving-table">
          <thead><tr>
            <th>과제</th><th className="num">{manualHeader(t.source)}</th><th className="num">AI 보조</th>
            <th className="num">절감 시간</th><th className="num">절감률</th><th className="num">배율</th>
          </tr></thead>
          <tbody>{t.rows.map((r) => (
            <tr key={r.task}>
              <td>{r.label}{r.manualN > 0 && <span className="muted small"> (기록 {r.manualN}건)</span>}</td>
              <td className="num">{fmtSpan(r.manualS)}</td>
              <td className="num">{fmtSpan(r.aiS)}</td>
              <td className="num">{fmtSpan(r.savedS)}</td>
              <td className={`num ${r.savedPct != null && r.savedPct < 0 ? "neg" : ""}`}>{fmtPct(r.savedPct)}</td>
              <td className="num">{r.speedup != null ? `${r.speedup.toFixed(1)}배` : "-"}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
      <p className="muted small">
        AI 보조 시간은 에이전트 실행 시간에 사람이 검토한 시간을 더한 값이고, 수작업 시간은 과제별 중앙값입니다.
        우선순위 선별은 리서치 실행 안에서 함께 처리되어 따로 재지 않으므로 리드 1건 합계의 AI 시간에는 더하지 않습니다.
        발송 전 사람의 승인은 그대로 필요합니다.
      </p>
    </Card>
  );
}
