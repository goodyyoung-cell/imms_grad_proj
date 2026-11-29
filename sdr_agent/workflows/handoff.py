"""모듈 4: 인간 SDR 인계 요약 (모듈 3은 '스크리닝에서 확인할 질문'으로 축소해 여기에 포함).

사실 부분(리서치, 접촉 이력, 선별 근거)은 코드가 DB 기록에서 그대로 옮긴다. LLM이 바꿀 수 없다.
LLM은 해석 부분(관심사, 권장 후속 조치, 고객 맞춤 스크리닝 질문)만 쓴다.
LLM이 실패해도 기본 질문과 사실 부분만으로 인계 자료를 만든다.
"""

from __future__ import annotations

import json
from typing import Any

from ..agent import RunLog, Tool, ToolRegistry, run_agent
from ..llm.base import LLM

# 스크리닝 콜에서 확인할 네 가지 (계획서 모듈 3)
SCREENING_TOPICS = {
    "purpose": "도입 목적",
    "environment": "사용 환경",
    "decision": "의사결정 구조",
    "timing": "도입 시점",
}
DEFAULT_QUESTIONS = {
    "purpose": "이번 검토에서 가장 해결하고 싶은 인사 업무는 무엇인가요? (인사정보 취합, 근태·계약, 평가 운영, 인력·인건비 보고 등)",
    "environment": "현재 인사정보·근태·평가는 어떤 시스템으로 운영하시고, 검토 대상은 전사, 특정 법인·사업부, 특정 기능 중 어디인가요?",
    "decision": "검토에 참여해야 할 인사·IT·보안 담당자는 누구이고, 최종 결정은 누가 하시나요?",
    "timing": "검토 일정이나 예산 편성 시점이 정해져 있나요?",
}

SYSTEM = """당신은 주식회사 워크핏(가상)의 영업 AI 에이전트를 돕는 인계 담당 에이전트입니다.
AI가 처리한 리드를 인간 SDR에게 넘기며, 담당자가 바로 상담을 준비할 수 있도록 해석을 덧붙입니다. 회사명은 워크핏, 제품명은 워크핏HR이며 워크핏HR은 통합 HR SaaS이고 상대는 상장 대기업의 인사 관련 담당자입니다.

규칙:
- 주어진 기록(리서치 사실, 메일, 답장)에 있는 내용만 근거로 씁니다. 추측은 "추정"이라고 표시하고, 확인되지 않은 항목은 "미확인"이라고 적어 확인된 정보와 구분합니다.
- interests: 고객이 관심을 보인 주제와 모듈 (답장·문의 메모 근거). 현재 쓰는 시스템과 보완하려는 업무가 답장에 있으면 포함. 없으면 빈 목록.
- recommended_actions: 담당자가 다음에 할 일 2~4개, 구체적으로.
- call_insights(전화 팔로업 기록)가 있으면 희망 미팅 시기와 Compelling Reason을 관심사·권장 조치에 반영합니다.
- screening_questions: purpose(도입 목적), environment(사용 환경), decision(의사결정 구조), timing(도입 시점) 네 가지 각각에 대해
  이 고객 상황에 맞춘 질문 하나씩. 이미 답장에서 확인된 항목은 그 내용을 확인하는 질문으로 씁니다. 예산이 확인되지 않았다는 이유만으로 탈락시키지 않습니다.
- 마지막에 submit_handoff를 호출합니다."""


CALL_OUTCOME_LABELS = {"interested": "관심", "not_now": "나중에", "needs_info": "자료 요청", "no_answer": "부재",
                       "voicemail": "음성 메시지 남김", "wrong_contact": "담당자 아님", "unsubscribe": "연락 거부"}


def contact_history(messages: list[dict], replies: list[dict], calls: list[dict] | None = None) -> list[dict]:
    events = [{"at": m.get("sent_at") or m.get("created_at"), "type": f"메일({m.get('kind')})",
               "status": m.get("status"), "subject": m.get("subject")} for m in messages]
    events += [{"at": r.get("received_at"), "type": "답장", "classification": r.get("classification"),
                "excerpt": (r.get("body") or "")[:200]} for r in replies]
    events += [{"at": c.get("called_at"), "type": "전화", "outcome": CALL_OUTCOME_LABELS.get(c.get("outcome"), c.get("outcome")),
                "excerpt": (c.get("outcome_notes") or "")[:200]} for c in calls or [] if c.get("status") == "done"]
    return sorted(events, key=lambda e: str(e.get("at") or ""))


def call_insights(calls: list[dict] | None) -> list[dict]:
    """전화 팔로업에서 SDR이 들은 내용 (메일 수신, 희망 미팅 시기, Compelling Reason)."""
    out = []
    for c in calls or []:
        if c.get("status") != "done":
            continue
        item = {k: c.get(k) for k in ("called_at", "called_by", "email_received", "meeting_preference", "compelling_reason")}
        item["outcome"] = CALL_OUTCOME_LABELS.get(c.get("outcome"), c.get("outcome"))
        out.append(item)
    return out


def base_summary(lead: dict, facts: list[dict], score: dict | None,
                 messages: list[dict], replies: list[dict], reason: str, calls: list[dict] | None = None) -> dict[str, Any]:
    return {
        "lead": {k: lead.get(k) for k in ("id", "name", "company_name", "title", "email", "source", "inbound_at")},
        "handoff_reason": reason,
        "research": [{"field": f["field"], "value": f["value"], "source_url": f["source_url"]} for f in facts],
        "selection": {"score": (score or {}).get("score"), "tags": (score or {}).get("tags", []),
                      "breakdown": (score or {}).get("breakdown", {}),
                      "note": "점수는 규칙 기반이며, 영업기회 등록 여부는 담당자가 결정합니다."},
        "contact_history": contact_history(messages, replies, calls),
        "call_insights": call_insights(calls),
        "interests": [],
        "recommended_actions": ["답장 내용을 확인하고 스크리닝 미팅 일정을 잡는다."],
    }


def _questions(given: dict | None) -> list[dict]:
    given = given or {}
    return [{"topic": key, "label": label, "question": (given.get(key) or DEFAULT_QUESTIONS[key]).strip()}
            for key, label in SCREENING_TOPICS.items()]


def run_handoff(
    lead: dict[str, Any],
    facts: list[dict],
    score: dict | None,
    messages: list[dict],
    replies: list[dict],
    llm: LLM | None,
    log: RunLog | None,
    *,
    reason: str = "고객 관심 표명",
    trigger: str = "manual",
    max_steps: int = 3,
    calls: list[dict] | None = None,
) -> dict[str, Any]:
    summary = base_summary(lead, facts, score, messages, replies, reason, calls)
    if llm is None or log is None:
        return {"run_id": None, "summary": summary, "screening_questions": _questions(None), "by": "rule"}

    def submit_handoff(interests: list[str], recommended_actions: list[str], screening_questions: dict) -> dict:
        return {"interests": interests, "recommended_actions": recommended_actions,
                "screening_questions": screening_questions}

    registry = ToolRegistry([Tool(
        "submit_handoff", "인계 요약의 해석 부분을 제출한다.",
        {"type": "object", "properties": {
            "interests": {"type": "array", "items": {"type": "string"}},
            "recommended_actions": {"type": "array", "items": {"type": "string"}},
            "screening_questions": {"type": "object", "properties": {
                k: {"type": "string", "description": v} for k, v in SCREENING_TOPICS.items()},
                "required": list(SCREENING_TOPICS)},
        }, "required": ["interests", "recommended_actions", "screening_questions"]},
        submit_handoff, terminal=True)])
    record = {k: summary[k] for k in ("lead", "handoff_reason", "research", "selection", "contact_history", "call_insights")}
    record["lead_notes"] = lead.get("notes")
    goal = f"다음 리드를 인간 SDR에게 인계합니다. 기록:\n{json.dumps(record, ensure_ascii=False, default=str)}"
    result = run_agent(llm, SYSTEM, goal, registry, log, workflow="handoff", trigger=trigger,
                       lead_id=lead.get("id"), max_steps=max_steps)
    out = result.terminal_output or {}
    if out.get("interests"):
        summary["interests"] = out["interests"]
    if out.get("recommended_actions"):
        summary["recommended_actions"] = out["recommended_actions"]
    return {"run_id": log.run_id, "summary": summary,
            "screening_questions": _questions(out.get("screening_questions")), "by": "agent" if out else "rule"}


def render_text(summary: dict, questions: list[dict]) -> str:
    """메일·메신저로 보낼 한 장짜리 텍스트."""
    lead, sel = summary["lead"], summary["selection"]
    lines = [f"[인계] {lead.get('company_name')} · {lead.get('name') or '이름 미상'} ({lead.get('title') or '직급 미상'})",
             f"인계 사유: {summary['handoff_reason']}",
             f"선별 점수: {sel.get('score')}점 · {', '.join(sel.get('tags', []))}",
             "", "■ 리서치"]
    lines += [f"- {f['field']}: {f['value']} ({f['source_url']})" for f in summary["research"]] or ["- (출처 있는 사실 없음)"]
    lines += ["", "■ 접촉 이력"]
    lines += [f"- {e.get('at')} {e['type']} {e.get('subject') or e.get('classification') or e.get('outcome') or ''}".rstrip()
              for e in summary["contact_history"]] or ["- (없음)"]
    for ci in summary.get("call_insights", []):
        received = {True: "받음", False: "못 받음"}.get(ci.get("email_received"), "확인 안 함")
        lines += ["", f"■ 전화 팔로업 ({ci.get('called_at') or ''} · {ci.get('outcome')})",
                  f"- 메일 수신: {received}", f"- 희망 미팅 시기: {ci.get('meeting_preference') or '-'}",
                  f"- Compelling Reason: {ci.get('compelling_reason') or '-'}"]
    lines += ["", "■ 관심사"] + ([f"- {i}" for i in summary["interests"]] or ["- (확인된 관심사 없음)"])
    lines += ["", "■ 권장 후속 조치"] + [f"- {a}" for a in summary["recommended_actions"]]
    lines += ["", "■ 스크리닝에서 확인할 질문"] + [f"- {q['label']}: {q['question']}" for q in questions]
    lines += ["", sel["note"]]
    return "\n".join(lines)
