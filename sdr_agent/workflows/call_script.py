"""메일 발송 1시간 뒤 전화 팔로업 콜 스크립트.

통화 목적
1. 메일을 잘 받으셨는지 확인한다.
2. 미팅을 언제쯤 원하시는지 묻는다.
3. 고객사가 왜 지금 검토하는지(Compelling Reason)를 찾는다. 현재 시스템, 반복 업무, 검토 범위, 일정과 참여 담당자를 묻는다.

전화는 사람이 직접 건다 (인터넷·유선 전화와 연동하지 않음). 에이전트는 준비 자료만 만든다 (내부 작업이라 자율).

근거 규칙은 메일 초안과 같다.
- 회사 이야기는 저장된 리서치 사실(fact id)만, 제품·가격·정책은 search_kb로 받은 자료 id만.
- 가격·할인·체험 조건을 말하면 가격 자료가 있어야 한다.
- 통화 허락, 녹음 동의, 수신 거부 시 즉시 종료 같은 필수 문구는 코드가 넣는다.
LLM이 없거나 실패하면 기본 질문과 반대 의견 대응 자료로 기본 스크립트를 만든다.
"""

from __future__ import annotations

import json
from typing import Any

from ..agent import RunLog, Tool, ToolRegistry, run_agent
from ..config import COMPANY_NAME, PRODUCT_NAME, SALES_REP_NAME
from ..feedback import FEEDBACK_RULE, check_ids, goal_block
from ..intake import is_inbound
from ..kb import default_kb
from ..llm.base import LLM
from ..toolkit.knowledge import GroundingError, KnowledgeContext

# 코드가 넣는 필수 문구
COMPLIANCE = {
    "permission": "지금 2~3분 통화 괜찮으실까요? (어렵다고 하면 편한 시간을 여쭙고 바로 마무리)",
    "recording": "통화를 녹음하거나 기록할 경우, 시작 전에 반드시 동의를 구합니다.",
    "stop": "연락을 원하지 않는다고 하면 사과하고 즉시 통화를 마친 뒤, 결과를 '연락 거부'로 기록합니다.",
    "no_promises": "자료에 없는 할인·일정·기능은 약속하지 않고 \"확인해서 메일로 드리겠습니다\"라고 답합니다.",
}
OBJECTIONS_DOC = "04_objections"
MIN_CR_QUESTIONS = 3

# 초기 통화 질문 (docs/product-scenario.md 7절). 고객사가 왜 지금 검토하는지와 검토 범위를 듣는다
DEFAULT_CR_QUESTIONS = [
    {"angle": "현재 시스템", "question": "현재 인사정보·근태·평가는 어떤 시스템으로 운영하시나요?",
     "listen_for": "사용 중인 제품(자체 시스템, SAP 등), 시스템별 담당 부서, 만족하는 부분과 불편한 부분"},
    {"angle": "반복 업무", "question": "반복 취합이나 수작업이 가장 많은 업무는 무엇인가요?",
     "listen_for": "월말 근태 취합, 평가 시즌 현황 관리, 입퇴사 처리, 경영진 인력 보고처럼 시간이 드는 구간과 주기"},
    {"angle": "검토 범위", "question": "검토 대상은 전사, 특정 법인·사업부, 특정 기능 중 어디인가요?",
     "listen_for": "대상 법인·사업장, 대상 인원, 먼저 보려는 기능(구성원·조직, 근태·계약, 목표·성과, 인력·인건비, 워크플로우)"},
    {"angle": "일정·참여자", "question": "검토 일정과 함께 참여해야 할 인사·IT 담당자는 누구인가요?",
     "listen_for": "검토 시점, 예산 편성 시기, HR 개선 프로젝트 일정, 인사·IT·보안 참여 담당자"},
]
RECORD_FIELDS = ["메일 수신 여부", "희망 미팅 시기", "Compelling Reason", "통화 결과"]
CR_ANGLES = ["현재 시스템", "반복 업무", "검토 범위", "일정·참여자", "계기", "미해결 비용"]

SYSTEM = """당신은 주식회사 워크핏(가상)의 영업 담당 한민수가 보낸 메일을 한민수가 전화로 팔로업하도록 준비를 돕는 에이전트입니다.
회사명은 워크핏, 제품명은 워크핏HR입니다. 워크핏HR은 인사정보·근태·평가 데이터를 연결하는 통합 HR SaaS이고, 상대는 상장 대기업의 인사 관련 담당자입니다.
고객에게 메일을 보냈고, 담당자가 곧 전화합니다 (메일을 언제 보냈는지는 목표에 적힌 표현을 그대로 쓰세요). 담당자가 전화로
1) 메일을 잘 받으셨는지 확인하고, 2) 20분 탐색 미팅을 언제쯤 원하시는지 묻고,
3) 고객사가 왜 지금 검토하는지(Compelling Reason)를 찾도록 콜 스크립트를 씁니다.

규칙:
- 말로 하는 문장입니다. 짧고 자연스러운 존댓말, 한 문장에 하나의 내용. 캐묻는 느낌이 들지 않게.
- 리드 회사에 관한 내용은 주어진 리서치 사실만 씁니다. 없으면 담당 업무나 문의 메모(있을 때만)를 소재로 씁니다. 조사 대상 목록의 리드는 문의한 고객이 아니므로 문의했다고 말하지 않습니다.
- 제품·가격·정책 내용은 search_kb로 찾은 자료만 씁니다. 반대 의견 대응은 반대 의견 대응 자료를 찾아 근거로 씁니다.
- email_summary: 보낸 메일의 핵심을 30초 안에 말할 수 있게 2~3문장.
- meeting_ask: 미팅 희망 시기를 묻는 한두 문장 (20분 탐색 미팅 제안, 현재 운영 방식을 듣고 적용 가능한 범위를 안내).
- compelling_questions: 이 고객에게 맞춘 질문 3~5개. 기본 네 가지는 현재 인사정보·근태·평가 시스템, 반복 취합이 많은 업무, 검토 대상 범위(전사, 법인·사업부, 기능), 검토 일정과 참여 담당자입니다. 각각 angle(현재 시스템, 반복 업무, 검토 범위, 일정·참여자, 계기, 미해결 비용 중),
  question, listen_for(답에서 들어야 할 신호). 리서치 사실을 활용했으면 fact_ids를 답니다. 예산이 확인되지 않았다는 이유만으로 미팅을 접지 않습니다.
- objections: 이 고객에게 나올 법한 반대 의견 2~3개와 대응. 현재 시스템을 이미 쓴다, 인사정보를 외부 SaaS에 두기 어렵다, 인사제도가 복잡하다, 직원들이 새 시스템을 배워야 한다, 지금은 예산이 없다 같은 HR 구매 상황에서 고릅니다. 대응마다 근거 kb_ids. 인증 취득, 모든 제품과의 연동, 할인을 약속하지 않습니다.
- voicemail: 부재 시 남길 20초 이내 음성 메시지. 메일을 보냈다는 사실과 회신 방법만.
- 통화 허락·녹음 동의·수신 거부 처리 문구는 시스템이 붙이니 쓰지 마세요.
- 다 쓰면 submit_call_script를 호출합니다."""


def sent_phrase(sent_at, call_at) -> str:
    """통화 시점에서 본 메일 발송 시점 표현: 같은 날 '조금 전에', 다음 날 '어제', 그 밖은 'M월 D일에'."""
    if not sent_at or not call_at:
        return "조금 전에"
    from datetime import timedelta, timezone
    kst = timezone(timedelta(hours=9))
    s, c = sent_at.astimezone(kst).date(), call_at.astimezone(kst).date()
    if s == c:
        return "조금 전에"
    if (c - s).days == 1:
        return "어제"
    return f"{s.month}월 {s.day}일에"


def build_goal(lead: dict, facts: list[dict], score: dict | None, sent: dict, when_sent: str = "조금 전에",
               feedback: list[dict] | None = None) -> str:
    card = {k: lead.get(k) for k in ("name", "company_name", "title", "source", "notes")}
    card["inbound"] = is_inbound(lead.get("source"))
    fact_card = [{"fact_id": f["id"], "field": f["field"], "value": f["value"]} for f in facts]
    return (
        "다음 리드에게 보낸 메일을 전화로 팔로업할 콜 스크립트를 쓰세요.\n"
        f"리드: {json.dumps(card, ensure_ascii=False, default=str)}\n"
        f"리서치 사실: {json.dumps(fact_card, ensure_ascii=False)}\n"
        f"선별 근거 태그: {json.dumps((score or {}).get('tags', []), ensure_ascii=False)}\n"
        f"메일을 보낸 때 (통화 시점 기준, 이 표현을 그대로 쓰세요): {when_sent}\n"
        f"보낸 메일 제목: {sent.get('subject')}\n보낸 메일 본문:\n\"\"\"\n{(sent.get('body') or '')[:3000]}\n\"\"\""
    ) + goal_block(feedback or [])


def default_objections(limit: int = 3) -> list[dict]:
    chunks = [c for c in default_kb().chunks if c.id.startswith(OBJECTIONS_DOC)][:limit]
    return [{"objection": c.heading, "response": c.text, "kb_ids": [c.id]} for c in chunks]


def assemble(lead: dict, sent: dict, parts: dict, booking_url: str | None, when_sent: str = "조금 전에") -> dict[str, Any]:
    """LLM 결과(또는 기본값)에 필수 문구와 고정 항목을 붙여 최종 스크립트로."""
    who = lead.get("name") or "담당자"
    title = f" {lead['title']}" if lead.get("title") else ""
    opening = (f"안녕하세요, {who}{title}님. {COMPANY_NAME} 영업 담당 {SALES_REP_NAME}입니다. "
               f"{when_sent} '{sent.get('subject')}' 제목으로 메일을 드렸는데, 잘 받아 보셨을까요?")
    if parts.get("opening_hook"):
        opening += " " + parts["opening_hook"].strip()
    meeting_ask = parts.get("meeting_ask") or ("20분 정도 현재 운영 방식을 듣고 적용 가능한 범위를 안내드리고 싶은데, 탐색 미팅은 언제쯤이 편하실까요? "
                                               "이번 주나 다음 주 중 원하시는 요일과 시간대를 말씀해 주시면 맞추겠습니다.")
    if booking_url:
        meeting_ask += f" (통화 뒤 예약 링크 다시 보내기: {booking_url})"
    return {
        "phone": lead.get("phone"),
        "compliance": COMPLIANCE,
        "opening": opening,
        "if_not_received": "메일함(스팸함 포함)을 한번 봐 주실 수 있을지 여쭙고, 핵심만 짧게 말씀드린 뒤 통화 끝나고 다시 보내 드립니다.",
        "email_summary": parts.get("email_summary") or f"메일에서는 '{sent.get('subject')}'에 대해 안내드렸습니다.",
        "talking_points": parts.get("talking_points") or [],
        "meeting_ask": meeting_ask,
        "compelling_questions": parts.get("compelling_questions") or DEFAULT_CR_QUESTIONS,
        "objections": parts.get("objections") or default_objections(),
        "voicemail": parts.get("voicemail") or (f"안녕하세요, {COMPANY_NAME} 영업 담당 {SALES_REP_NAME}입니다. {who}님께 {when_sent} {PRODUCT_NAME} 관련 메일을 "
                                                  "드려서 확인차 연락드렸습니다. 메일로 편한 시간을 알려 주시면 다시 연락드리겠습니다. 감사합니다."),
        "record_fields": RECORD_FIELDS,
        "citations": parts.get("citations", []),
        "outcomes": ["interested", "not_now", "needs_info", "no_answer", "voicemail", "wrong_contact", "unsubscribe"],
        "notices": [],  # 통화 전에 SDR이 알아야 할 일 (예: 고객이 그새 답장함). 시스템이 덧붙인다
    }


def run_call_script(
    lead: dict[str, Any],
    facts: list[dict],
    score: dict | None,
    sent: dict,
    llm: LLM | None,
    log: RunLog | None,
    *,
    knowledge: KnowledgeContext | None = None,
    booking_url: str | None = None,
    trigger: str = "email_sent",
    max_steps: int = 8,
    when_sent: str = "조금 전에",
    feedback: list[dict] | None = None,
) -> dict[str, Any]:
    if llm is None or log is None:
        return {"run_id": None, "by": "rule", "script": assemble(lead, sent, {}, booking_url, when_sent)}

    kctx = knowledge or KnowledgeContext()
    feedback = feedback or []
    fact_ids = {f["id"] for f in facts}

    def check_facts(items: list[dict]) -> list[str]:
        used: list[str] = []
        for it in items:
            bad = [i for i in it.get("fact_ids", []) if i not in fact_ids]
            if bad:
                raise GroundingError(f"주어진 리서치 사실에 없는 fact_id입니다: {bad}")
            used += it.get("fact_ids", [])
        return used

    def submit_call_script(email_summary: str, meeting_ask: str, compelling_questions: list[dict],
                           objections: list[dict], voicemail: str, opening_hook: str = "",
                           talking_points: list[dict] | None = None,
                           feedback_ids: list[str] | None = None) -> dict:
        talking_points = talking_points or []
        fb = check_ids(feedback_ids, feedback)
        if len(compelling_questions) < MIN_CR_QUESTIONS:
            raise GroundingError(f"compelling_questions를 {MIN_CR_QUESTIONS}개 이상 쓰세요.")
        if any(not (q.get("question") and q.get("listen_for")) for q in compelling_questions):
            raise GroundingError("compelling_questions마다 question과 listen_for가 필요합니다.")
        used_facts = check_facts(talking_points) + check_facts(compelling_questions)
        kb_ids: list[str] = []
        for ob in objections:
            if not ob.get("kb_ids"):
                raise GroundingError(f"반대 의견 '{ob.get('objection')}'의 대응에 근거(kb_ids)가 없습니다. search_kb로 찾아 넣으세요.")
            kb_ids += ob["kb_ids"]
        kb_ids += [i for tp in talking_points for i in tp.get("kb_ids", [])]
        spoken = "\n".join([email_summary, opening_hook, meeting_ask, voicemail,
                            *(tp.get("text", "") for tp in talking_points),
                            *(q.get("question", "") for q in compelling_questions),
                            *(f"{o.get('objection', '')} {o.get('response', '')}" for o in objections)])
        kb_ids = kctx.check(spoken, list(dict.fromkeys(kb_ids)))
        return {"opening_hook": opening_hook, "email_summary": email_summary, "meeting_ask": meeting_ask,
                "talking_points": talking_points, "compelling_questions": compelling_questions,
                "objections": objections, "voicemail": voicemail,
                "citations": [{"type": "fact", "id": i} for i in dict.fromkeys(used_facts)]
                + [{"type": "kb", "id": i} for i in kb_ids] + [{"type": "feedback", "id": i} for i in fb]}

    ids = {"type": "array", "items": {"type": "string"}}
    item_tp = {"type": "object", "properties": {"text": {"type": "string"}, "fact_ids": ids, "kb_ids": ids},
               "required": ["text"]}
    item_cr = {"type": "object", "properties": {
        "angle": {"type": "string", "enum": CR_ANGLES},
        "question": {"type": "string"}, "listen_for": {"type": "string"}, "fact_ids": ids},
        "required": ["angle", "question", "listen_for"]}
    item_ob = {"type": "object", "properties": {"objection": {"type": "string"}, "response": {"type": "string"},
                                                "kb_ids": ids}, "required": ["objection", "response", "kb_ids"]}
    registry = ToolRegistry([
        kctx.tool(),
        Tool("submit_call_script", "콜 스크립트를 제출한다. 근거 규칙을 어기면 오류가 돌아오니 고쳐서 다시 제출한다.",
             {"type": "object", "properties": {
                 "opening_hook": {"type": "string", "description": "수신 확인 뒤 관심을 끌 한 문장 (리서치 사실이나 문의 메모 기반)"},
                 "email_summary": {"type": "string"},
                 "meeting_ask": {"type": "string"},
                 "talking_points": {"type": "array", "items": item_tp},
                 "compelling_questions": {"type": "array", "items": item_cr},
                 "objections": {"type": "array", "items": item_ob},
                 "voicemail": {"type": "string"},
                 "feedback_ids": {"type": "array", "items": {"type": "string"}},
             }, "required": ["email_summary", "meeting_ask", "compelling_questions", "objections", "voicemail"]},
             submit_call_script, terminal=True),
    ])
    result = run_agent(llm, SYSTEM + (FEEDBACK_RULE if feedback else ""),
                       build_goal(lead, facts, score, sent, when_sent, feedback), registry, log,
                       workflow="call_script", trigger=trigger, lead_id=lead.get("id"), max_steps=max_steps)
    parts = result.terminal_output or {}
    return {"run_id": log.run_id, "by": "agent" if parts else "rule",
            "stop_reason": result.stop_reason, "script": assemble(lead, sent, parts, booking_url, when_sent)}


def render_text(script: dict, lead: dict, due_at: str | None = None) -> str:
    """SDR이 통화하면서 보는 한 장짜리 텍스트."""
    c = script["compliance"]
    lines = [f"[콜 팔로업] {lead.get('company_name')} · {lead.get('name') or '담당자'} ({lead.get('title') or '직급 미상'})",
             f"전화: {script.get('phone') or '번호 없음 (대표번호 경유 또는 메일 회신 유도)'}" + (f" · 예정: {due_at}" if due_at else "")]
    if script.get("notices"):
        lines += ["", "■ 통화 전 확인"] + [f"- {n['text']}" for n in script["notices"]]
    lines += ["", "■ 시작 전", f"- {c['permission']}", f"- {c['recording']}",
              "", "■ 1. 메일 수신 확인", script["opening"], f"- 못 받았다면: {script['if_not_received']}",
              "", "■ 메일 핵심 (30초)", script["email_summary"]]
    if script["talking_points"]:
        lines += ["", "■ 대화 소재"] + [f"- {t['text']}" for t in script["talking_points"]]
    lines += ["", "■ 2. 미팅 희망 시기", script["meeting_ask"],
              "", "■ 3. Compelling Reason 찾기"]
    lines += [f"- [{q.get('angle', '')}] {q['question']}\n    들을 신호: {q['listen_for']}"
              for q in script["compelling_questions"]]
    lines += ["", "■ 예상 반대 의견"] + [f"- {o['objection']} → {o['response']}" for o in script["objections"]]
    lines += ["", "■ 부재 시 음성 메시지", script["voicemail"],
              "", "■ 지킬 것", f"- {c['stop']}", f"- {c['no_promises']}",
              "", "■ 기록할 것: " + " / ".join(script["record_fields"]),
              "결과: " + " / ".join(script["outcomes"])]
    return "\n".join(lines)
