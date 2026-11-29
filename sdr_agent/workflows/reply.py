"""모듈 2-2: 답장 분류와 후속 응대.

순서
1. 규칙으로 수신 거부를 먼저 본다. 걸리면 LLM을 부르지 않고 즉시 중단한다 (가장 확실해야 하는 판단).
2. 아니면 에이전트가 답장을 분류한다. 질문이면 승인된 자료로 답변 초안을 쓴다.
3. 코드가 행동을 정한다. 애매하거나(unclear, 확신도 낮음) 근거가 없으면 사람에게 넘긴다.

에이전트는 분류와 초안만 만든다. 답변 초안도 사람 승인 뒤에 발송된다.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..agent import RunLog, Tool, ToolRegistry, run_agent
from ..feedback import FEEDBACK_RULE, check_ids, goal_block
from ..llm.base import LLM
from ..toolkit.knowledge import GroundingError, KnowledgeContext

CLASSES = ["interested", "question", "not_now", "not_decision_maker", "out_of_office", "unsubscribe", "unclear"]
CONFIDENCE_THRESHOLD = 0.7
# 규칙이 못 잡은 수신 거부를 LLM만 판단한 경우: 이 확신도 이상이면 즉시 중단, 미만이면 사람이 확인 (2026-11-26 결정)
UNSUBSCRIBE_CONFIDENCE = 0.9
# 답변 초안이 미팅을 확정한 것처럼 쓰는 표현. 자료 요청이나 질문은 미팅 확정이 아니다
MEETING_CONFIRMED = re.compile(r"(?:미팅|회의|통화|상담|방문)[^.\n]{0,12}?(?:확정(?!되면|되는\s*대로)|잡았|예약\s*(?:했|완료))")

# 수신 거부 의사 표현. 넓게 잡는다 (놓치는 것보다 잘못 멈추는 편이 낫다)
UNSUBSCRIBE_PATTERNS = [
    r"수신\s*거부", r"수신\s*거절", r"수신\s*중단", r"(메일|연락|발송).{0,6}(그만|중단|멈춰|사절|하지\s*마)",
    r"보내지\s*(마|말아)", r"연락\s*(하지|주지)\s*마", r"구독\s*취소", r"빼\s*주세요",
    r"\bunsubscribe\b", r"\bstop\b", r"\bremove me\b", r"\bopt[\s-]?out\b",
]
_UNSUB = re.compile("|".join(UNSUBSCRIBE_PATTERNS), re.IGNORECASE)

# 분류 → 리드에게 할 행동
ACTIONS = {
    "unsubscribe": "unsubscribe",           # 모든 발송 중단
    "interested": "handoff",                # 인간 SDR에게 인계
    "question": "answer_draft",             # 근거 있는 답변 초안 → 사람 승인
    "not_now": "followup_later",            # 나중에 다시 연락 (사람이 시점 확인)
    "out_of_office": "followup_later",
    "not_decision_maker": "needs_human",    # 소개 요청은 사람이 판단
    "unclear": "needs_human",
}

SYSTEM = """당신은 주식회사 워크핏(가상)의 영업 담당 한민수를 돕는 답장 분류 에이전트입니다.
회사명은 워크핏, 제품명은 워크핏HR입니다. 워크핏HR은 인사정보·근태·평가 데이터를 연결하는 통합 HR SaaS이고, 상대는 상장 대기업의 인사 관련 담당자입니다. 리드가 보낸 답장을 읽고 분류합니다.

분류와 고객의 말:
- interested: 관심 표명, 미팅·상담 의사가 있음. 질문이 함께 있어도 미팅 의사가 분명하면 interested. 현재 시스템의 보완 과제를 말하며 더 듣겠다는 경우도 포함.
- question: 자료만 요청하거나, 기능·가격·보안·연동에 관해 질문함. 자료 요청은 미팅을 확정한 것이 아닙니다.
- not_now: 이미 쓰는 시스템이 있고 보완할 과제를 말하지 않음, 내년에 검토, 예산이 없음, 지금은 아님.
- not_decision_maker: 본인 업무가 아니라고 하거나 다른 담당자·부서를 언급함.
- out_of_office: 부재 자동응답.
- unsubscribe: 연락을 원하지 않음.
- unclear: 위 어디에도 확실히 맞지 않음.

분류별로 reason에 남길 것 (다음 후속 대응과 통화 준비에 쓰이니 답장에 있는 것만 적고, 없는 항목은 "미확인"이라고 씁니다):
- interested: 관심 기능, 대상 범위(전사, 특정 법인·사업부, 특정 기능), 현재 운영 방식, 검토 시점.
- not_now: 현재 쓰는 시스템, 보류 사유, 고객이 말한 검토 시점. 시점을 고객이 말하지 않았으면 지어내지 않습니다.
- not_decision_maker: 고객이 언급한 담당자나 부서. 소개해 주겠다거나 동의했다고 지어내지 않습니다.

규칙:
- 확신이 없으면 unclear로 두거나 confidence를 낮게 줍니다. 애매한 답장은 사람이 봅니다.
- question이면 search_kb로 근거를 찾아 짧은 답변 초안(answer_body)을 씁니다. 근거가 없는 질문은 answer_body를 비우고 reason에 "근거 없음"을 적습니다.
- 답변 초안에는 찾은 자료 내용만 씁니다. 다음 약속과 단정을 하지 않습니다: 할인, 일정, 기능 추가, 미팅 확정, 인증 취득, 특정 제품과의 연동 호환성, 자료에 없는 절감 수치.
- 답변은 영업 담당 한민수의 이름으로 나가니 1인칭으로 쓰고, 자신을 AI 에이전트라고 소개하지 않습니다. 서명은 시스템이 붙이니 쓰지 마세요.
- 분류와 답변 초안을 정했으면 submit_triage를 호출합니다.

질문 유형별 답변 방향 (answer_body):
- 자료 요청: 관련 모듈의 자료 내용을 전하고 확인 질문 한 가지로 맺습니다. 미팅이 정해진 것처럼 쓰지 않습니다.
- 가격: 가격 자료만 씁니다. 인원과 모듈 범위로 견적이 정해지고 고객 상황에 따라 다르다고 쓰며, 인원 할인과 무료 체험을 약속하지 않습니다.
- 연동: 고객의 API, 파일 형식, 권한, 운영 조건을 확인한 뒤 범위를 합의한다고 답하고, 현재 쓰는 시스템과 연동 대상 데이터를 되묻습니다. 모든 제품과 바로 연동된다고 쓰지 않습니다.
- 보안: 자료의 지원 범위(SSO, 역할별 접근 제어, 감사 로그, 데이터 암호화 등 자료에 있는 것)와 별도 검토 항목을 구분합니다. 데이터 항목, 저장 위치 요구, SSO·권한·로그 요건을 되묻고 보안 담당자와 함께 검증하자고 제안합니다. 인증 취득이나 보안 심사 통과를 말하지 않습니다.

반대 의견이 질문에 섞여 있을 때:
- 이미 SAP나 자체 인사 시스템을 씁니다: 만족하는 부분과 보완할 과제를 먼저 묻고, 필요한 모듈·데이터만 연결할 수 있는지 기술 검토를 제안합니다.
- 인사정보를 외부 SaaS에 두기 어렵습니다: 위 보안 방향과 같고, 고객사의 통과를 보장하지 않습니다.
- 인사제도가 너무 복잡합니다: 대표적인 평가·근무 제도부터 설정 가능한 범위와 추가 작업을 확인하자고 합니다. 무엇이든 맞춤 개발된다고 약속하지 않습니다.
- 직원들이 새 시스템을 배워야 합니다: 관리자·직원별 사용 범위, 현재 로그인 체계, 시범 조직의 교육 계획을 함께 검토하자고 합니다.
- 지금은 예산이 없습니다: 다음 예산 시점과 개선 과제의 중요도를 묻습니다. 할인이나 지원금을 만들어 제시하지 않습니다 (분류는 not_now)."""


def detect_unsubscribe(text: str) -> bool:
    return bool(_UNSUB.search(text or ""))


def decide(classification: str, confidence: float, has_answer: bool) -> str:
    if classification == "unsubscribe":
        # 규칙이 감지한 수신 거부는 여기 오기 전에 이미 중단된다. LLM 판단은 확신이 높을 때만 바로 멈춘다
        return "unsubscribe" if confidence >= UNSUBSCRIBE_CONFIDENCE else "confirm_unsubscribe"
    if classification not in ACTIONS or confidence < CONFIDENCE_THRESHOLD:
        return "needs_human"
    action = ACTIONS[classification]
    if action == "answer_draft" and not has_answer:
        return "needs_human"  # 근거 있는 답이 없으면 사람에게
    return action


def run_reply_triage(
    lead: dict[str, Any],
    reply_body: str,
    llm: LLM | None,
    log: RunLog | None,
    *,
    last_message: dict | None = None,
    knowledge: KnowledgeContext | None = None,
    feedback: list[dict] | None = None,
    trigger: str = "reply",
    max_steps: int = 5,
) -> dict[str, Any]:
    if detect_unsubscribe(reply_body):
        return {"run_id": None, "classification": "unsubscribe", "confidence": 1.0,
                "reason": "수신 거부 표현 감지 (규칙)", "action": "unsubscribe", "answer": None, "by": "rule"}
    if llm is None or log is None:
        return {"run_id": None, "classification": "unclear", "confidence": 0.0,
                "reason": "LLM 없음", "action": "needs_human", "answer": None, "by": "rule"}

    kctx = knowledge or KnowledgeContext()
    feedback = feedback or []

    def submit_triage(classification: str, confidence: float, reason: str,
                      answer_subject: str | None = None, answer_body: str | None = None,
                      kb_ids: list[str] | None = None, feedback_ids: list[str] | None = None) -> dict:
        if classification not in CLASSES:
            raise GroundingError(f"classification은 {CLASSES} 중 하나여야 합니다.")
        answer = None
        if answer_body and answer_body.strip():
            if not kb_ids:
                raise GroundingError("답변 초안에는 search_kb로 찾은 근거(kb_ids)가 필요합니다. 근거가 없으면 answer_body를 비우세요.")
            if MEETING_CONFIRMED.search(answer_body):
                raise GroundingError("자료 요청이나 질문에 대한 답변은 미팅 확정이 아닙니다. 미팅을 확정했다는 표현을 빼고, "
                                     "편한 시간을 알려 주시면 조율하겠다는 정도로 쓰세요.")
            ids = kctx.check(answer_body, kb_ids)
            fb = check_ids(feedback_ids, feedback)
            answer = {"subject": (answer_subject or "문의하신 내용 답변드립니다").strip(),
                      "body": answer_body.strip(),
                      "citations": [{"type": "kb", "id": i} for i in ids] + [{"type": "feedback", "id": i} for i in fb]}
        return {"classification": classification, "confidence": max(0.0, min(1.0, float(confidence))),
                "reason": reason, "answer": answer}

    registry = ToolRegistry([
        kctx.tool(),
        Tool("submit_triage", "답장 분류 결과를 제출한다. question이면 근거 있는 답변 초안을 함께 낸다.",
             {"type": "object", "properties": {
                 "classification": {"type": "string", "enum": CLASSES},
                 "confidence": {"type": "number", "description": "0~1"},
                 "reason": {"type": "string", "description": "분류 근거 한두 문장"},
                 "answer_subject": {"type": "string"},
                 "answer_body": {"type": "string"},
                 "kb_ids": {"type": "array", "items": {"type": "string"}},
                 "feedback_ids": {"type": "array", "items": {"type": "string"}},
             }, "required": ["classification", "confidence", "reason"]},
             submit_triage, terminal=True),
    ])
    context = {"company_name": lead.get("company_name"), "title": lead.get("title"),
               "our_last_message": (last_message or {}).get("body", "")[:1500]}
    goal = (f"다음 답장을 분류하세요.\n맥락: {json.dumps(context, ensure_ascii=False)}\n"
            f"답장 원문:\n\"\"\"\n{reply_body[:4000]}\n\"\"\"") + goal_block(feedback)
    result = run_agent(llm, SYSTEM + (FEEDBACK_RULE if feedback else ""), goal, registry, log,
                       workflow="reply_triage", trigger=trigger, lead_id=lead.get("id"), max_steps=max_steps)
    out = result.terminal_output
    if not out:
        return {"run_id": log.run_id, "classification": "unclear", "confidence": 0.0,
                "reason": f"분류 실패 ({result.stop_reason})", "action": "needs_human", "answer": None, "by": "agent"}
    action = decide(out["classification"], out["confidence"], out["answer"] is not None)
    return {"run_id": log.run_id, **out, "action": action, "by": "agent"}
