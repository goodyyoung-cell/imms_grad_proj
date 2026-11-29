import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { useQuery } from "../../api/hooks";
import { Badge, ErrorBox, Loading, Score } from "../../components/ui";
import { dueLabel, relative } from "../../lib/format";
import { LEAD_STATUS, PIPELINE, WORKFLOW } from "../../lib/labels";
import type { Lead, LeadStatus } from "../../types";

const STAGE_NAME: Record<string, string> = {
  new: "신규 유입", researched: "조사 완료", awaiting_approval: "승인 대기", contacted: "메일 발송", replied: "답장 받음",
  needs_human: "사람 확인", handed_off: "인계 완료",
};
const STAGE_NOTE: Record<string, string> = {
  new: "에이전트가 조사합니다", researched: "에이전트가 초안을 씁니다", awaiting_approval: "사람이 승인합니다", contacted: "1시간 뒤 전화",
  replied: "에이전트가 분류합니다", needs_human: "사람이 판단합니다", handed_off: "영업 담당자에게 전달",
};
const MAX_CARDS = 8;

function LeadCard({ lead }: { lead: Lead }) {
  const cta = lead.status === "awaiting_approval" ? "승인하기" : lead.status === "needs_human" ? "확인하기" : null;
  return (
    <Link to={`/a/leads/${lead.id}`} className={`ctl-card ${cta ? "action" : ""}`}>
      <div className="ctl-card-top"><strong>{lead.company_name}</strong><Score value={lead.score} showTags={false} /></div>
      <div className="ctl-card-mid">{lead.name} · {lead.title}</div>
      <div className="ctl-card-tags">{lead.tags?.slice(0, 2).map((t) => <span key={t} className="tag">{t}</span>)}</div>
      <div className="ctl-card-foot"><span className="muted small">{relative(lead.updated_at)}</span>{cta && <span className="ctl-cta">{cta} →</span>}</div>
    </Link>
  );
}

function Board() {
  const [term, setTerm] = useState("");
  const [focus, setFocus] = useState<LeadStatus | null>(null);
  const summary = useQuery(() => api.summary(), [], { refreshMs: 30000 });
  const leads = useQuery(() => api.leads({ limit: 200 }), [], { refreshMs: 30000 });
  const calls = useQuery(() => api.calls(true), [], { refreshMs: 30000 });

  const grouped = useMemo(() => {
    const g = new Map<LeadStatus, Lead[]>();
    (leads.data?.leads ?? []).filter((l) => !term.trim() || l.company_name.includes(term.trim())).forEach((l) => {
      g.set(l.status, [...(g.get(l.status) ?? []), l]);
    });
    g.forEach((v) => v.sort((a, b) => (b.score ?? 0) - (a.score ?? 0)));
    return g;
  }, [leads.data, term]);

  const counts = summary.data?.lead_status_counts ?? {};
  return (
    <div className="ctl-main">
      <section className="ctl-flow" aria-label="파이프라인">
        {PIPELINE.map(({ status, actor }, i) => (
          <button key={status} className={`ctl-stage ${actor} ${focus === status ? "on" : ""}`} onClick={() => setFocus(focus === status ? null : status)}>
            <span className="ctl-stage-n">{counts[status] ?? 0}</span>
            <span className="ctl-stage-name">{STAGE_NAME[status]}</span>
            <span className="ctl-stage-note">{STAGE_NOTE[status]}</span>
            {i < PIPELINE.length - 1 && <span className="ctl-arrow" aria-hidden>›</span>}
          </button>
        ))}
        <div className="ctl-legend"><span className="actor agent inline" /> 에이전트 <span className="actor human inline" /> 사람</div>
      </section>

      <section className="ctl-calls">
        <h2>지금 걸 전화 <span className="count">{calls.data?.length ?? 0}</span></h2>
        {calls.loading && !calls.data ? <Loading /> : (calls.data?.length ?? 0) === 0
          ? <p className="muted">지금 걸 전화가 없습니다. 메일을 승인하면 1시간 뒤 과제가 생깁니다.</p>
          : <div className="ctl-call-row">{calls.data!.map((c) => (
              <Link key={c.id} to={`/a/calls/${c.id}`} className="ctl-call">
                <strong>{c.lead?.company_name}</strong>
                <span>{c.lead?.name} {c.lead?.title}</span>
                <span className="due over">{dueLabel(c.due_at).text}</span>
                {c.script.notices?.length > 0 && <Badge tone="red">확인 필요</Badge>}
              </Link>))}</div>}
      </section>

      <div className="ctl-boardhead">
        <h2>고객 파이프라인</h2>
        <input className="search" placeholder="회사명 검색" value={term} onChange={(e) => setTerm(e.target.value)} aria-label="회사명 검색" />
      </div>
      {leads.error && <ErrorBox message={leads.error} onRetry={leads.reload} />}
      {leads.loading && !leads.data ? <Loading /> : (
        <div className="ctl-board">
          {PIPELINE.filter(({ status }) => !focus || status === focus).map(({ status, actor }) => {
            const list = grouped.get(status) ?? [];
            const shown = focus ? list : list.slice(0, MAX_CARDS);
            return (
              <div key={status} className={`ctl-col ${actor}`}>
                <h3><span className={`actor ${actor}`} />{LEAD_STATUS[status].label}<span className="count">{counts[status] ?? list.length}</span></h3>
                <div className="ctl-col-body">
                  {shown.map((l) => <LeadCard key={l.id} lead={l} />)}
                  {list.length === 0 && <p className="muted small">없음</p>}
                  {!focus && list.length > MAX_CARDS && <button className="link" onClick={() => setFocus(status)}>나머지 {list.length - MAX_CARDS}건 더 보기</button>}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function Feed() {
  const s = useQuery(() => api.summary(), [], { refreshMs: 30000 });
  return (
    <aside className="ctl-feed" aria-label="에이전트 활동">
      <h2>에이전트 활동</h2>
      {s.loading && !s.data ? <Loading /> : s.error ? <ErrorBox message={s.error} onRetry={s.reload} /> : (
        <ul>
          {s.data!.recent_runs.map((r) => (
            <li key={r.id}>
              <Link to={r.lead_id ? `/a/leads/${r.lead_id}` : "/a/activity"}>
                <span className="ctl-feed-meta"><Badge tone="blue">{WORKFLOW[r.workflow] ?? r.workflow}</Badge><span className="muted small">{relative(r.started_at)}</span></span>
                <strong>{r.lead?.company_name ?? "-"}</strong>
                <span className="ctl-feed-text">{r.final_text}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      <Link to="/a/activity" className="ctl-feed-more">전체 기록 보기</Link>
    </aside>
  );
}

/** 관제: 파이프라인 전체와 에이전트 활동을 한눈에 보고, 필요한 고객만 열어 처리한다. */
export function ControlPage() {
  return (
    <div className="page wide">
      <header className="page-head">
        <h1>관제</h1>
        <p className="muted">신규 유입부터 영업 담당자 인계까지 고객이 어느 단계에 있는지, 에이전트가 방금 무엇을 했는지 봅니다.</p>
      </header>
      <div className="ctl-layout"><Board /><Feed /></div>
    </div>
  );
}
