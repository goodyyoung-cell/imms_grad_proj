"""실제 Supabase로 루프 전체를 한 바퀴 돌려 보는 점검 (LLM 키 불필요).

LLM만 각본대로 답하는 가짜로 바꾸고, DB·트리거·실행 로그·지식베이스·샌드박스 발송은 실제 코드를 쓴다.
임시 리드 2건을 만들고 끝나면 관련 기록을 모두 지운다 (평가용 샘플 리드는 건드리지 않음).

  python scripts/smoke_supabase.py

시나리오
  A. 웹 폼 유입 → 리서치(사실·점수 저장) → 초안 → 승인·발송 → 질문 답장 → 답변 초안 승인·발송
     → 관심 답장 → 인계 요약
  B. 초안 대기 중 수신 거부 답장 → 대기 메시지 자동 취소(DB 트리거)
     → 미승인 메시지 발송 시도, 수신 거부 리드에 발송 시도 모두 DB가 거부
  C. 첫 메일 발송 → 1시간 뒤 전화 과제 → 통화 결과(수신 여부·희망 미팅·Compelling Reason) 기록
     → 수신 거부 시 남은 전화 과제 자동 취소(DB 트리거)

임시 리드는 @smoke- 이메일을 쓰고, 끝나면 이전 실행이 남긴 것까지 지운다.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sdr_agent import jobs  # noqa: E402
from sdr_agent.agent import SupabaseRunLog  # noqa: E402
from sdr_agent.db import Repo, get_client  # noqa: E402
from sdr_agent.kb import default_kb  # noqa: E402
from sdr_agent.llm.base import LLMResponse, ToolCall  # noqa: E402
from sdr_agent.outbox import SandboxSender  # noqa: E402


class Scripted:
    provider, model = "fake", "smoke-script"

    def __init__(self, *responses):
        self.responses = list(responses)

    def chat(self, system, messages, tools, max_tokens=2048):
        if not self.responses:
            raise RuntimeError("각본이 끝났는데 LLM이 또 불렸습니다")
        return self.responses.pop(0)


def call(name, **args):
    return ToolCall(f"smoke-{name}-{uuid.uuid4().hex[:6]}", name, args)


def kb_id(query: str) -> str:
    """search_kb 각본과 kb_ids가 같은 검색 결과를 가리키도록, 지식베이스에서 질의에 가장 맞는 조각의 id를 찾는다."""
    hits = default_kb().search(query, k=1)
    assert hits, f"지식베이스에서 '{query}'에 맞는 자료를 찾지 못했습니다"
    return hits[0]["id"]


OBJECTION_QUERY = "이미 SAP나 자체 인사 시스템을 쓰고 있다"
INTEGRATION_QUERY = "기존 ERP 그룹웨어 연동 범위"
VALUE_QUERY = "인사정보 근태 데이터를 연결해 반복 취합 줄이기"


def call_script_llm() -> Scripted:
    """콜 스크립트용 각본: 반대 의견 자료를 찾고, 근거를 달아 제출한다."""
    return Scripted(
        LLMResponse("", [call("search_kb", query=OBJECTION_QUERY)]),
        LLMResponse("", [call("submit_call_script", email_summary="평가 운영의 수작업을 줄이는 방법을 안내드렸습니다.",
                              meeting_ask="20분 미팅은 언제쯤 편하실까요?", voicemail="메일 드려 연락드렸습니다.",
                              compelling_questions=[
                                  {"angle": "계기", "question": "인사정보나 평가 운영을 살펴보시게 된 계기가 있으셨나요?",
                                   "listen_for": "조직 개편, 제도 개편 같은 계기"},
                                  {"angle": "기한", "question": "언제까지 정리되면 좋을까요?", "listen_for": "기한과 이유"},
                                  {"angle": "미해결 비용", "question": "지금 방식을 그대로 두면 어떤 업무가 가장 부담되세요?",
                                   "listen_for": "반복 작업, 누락, 보고 지연"}],
                              objections=[{"objection": "이미 인사 시스템을 쓰고 있다",
                                           "response": "만족하는 부분과 보완하려는 업무부터 여쭙겠습니다.",
                                           "kb_ids": [kb_id(OBJECTION_QUERY)]}])]),
    )


results: list[tuple[bool, str]] = []


def check(ok: bool, label: str, detail: object = "") -> None:
    results.append((bool(ok), label))
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  ({detail})" if detail not in ("", None) and not ok else ""))


def cleanup(client, run_ids: list[str]) -> None:
    """점검 리드(@smoke- 이메일)와 실행 기록을 지운다. 이전 실행이 남긴 것도 함께.
    병합된 리드가 대표 리드를 참조하므로 병합 리드부터 지운다. 평가용 샘플 리드는 건드리지 않는다."""
    smoke = client.table("leads").select("id,merged_into").like("email", "%@smoke-%").execute().data
    ids = [r["id"] for r in smoke]
    if ids:
        lead_runs = client.table("agent_runs").select("id").in_("lead_id", ids).execute().data
        run_ids = list({*run_ids, *(r["id"] for r in lead_runs)})
        merged = [r["id"] for r in smoke if r.get("merged_into")]
        if merged:
            client.table("leads").delete().in_("id", merged).execute()
        client.table("leads").delete().in_("id", [i for i in ids if i not in merged]).execute()
    if run_ids:
        client.table("agent_runs").delete().in_("id", run_ids).execute()
    left = client.table("leads").select("id", count="exact").like("email", "%@smoke-%").execute().count
    print(f"\n정리: 점검 리드 {len(ids)}건, 실행 기록 {len(run_ids)}건 삭제 (남은 점검 리드 {left}건)")


def main() -> int:
    client = get_client()
    repo = Repo(client)
    tag = uuid.uuid4().hex[:8]
    run_ids: list[str] = []
    lead_ids: list[str] = []

    def new_log():
        log = SupabaseRunLog(client)
        orig = log.start

        def start(*a, **kw):
            rid = orig(*a, **kw)
            run_ids.append(rid)
            return rid

        log.start = start
        return log

    cleanup(client, [])  # 이전 실행이 남긴 점검 데이터가 중복 판정에 끼어들지 않게 먼저 지운다
    sender = SandboxSender()
    try:
        # ---------- A ----------
        r = jobs.intake_leads([{"company_name": f"점검회사A-{tag}", "name": "점검A", "email": f"a@smoke-a-{tag}.example",
                                "company_domain": "example.com", "title": "인사팀장", "source": "demo_request",
                                "notes": "스모크 테스트"}],
                              channel="web_form", consent_at=datetime.now(timezone.utc).isoformat(), repo=repo)
        check(r["created"] == 1, "A1 웹 폼 유입 저장", r)
        a = r["details"]["created"][0]["lead_id"]
        lead_ids.append(a)
        row = client.table("leads").select("intake_channel,consent_at,status").eq("id", a).execute().data[0]
        check(row["intake_channel"] == "web_form" and row["consent_at"] and row["status"] == "new",
              "A2 유입 경로·동의 시각 기록", row)

        llm = Scripted(
            LLMResponse("홈페이지부터", [call("fetch_company_homepage")]),
            LLMResponse("", [call("compute_score")]),
            LLMResponse("제출", [call("submit_findings", facts=[
                {"field": "summary", "value": "예시 도메인 안내 페이지", "source_type": "homepage", "source_url": "https://example.com"},
                {"field": "revenue", "value": "지어낸 매출", "source_type": "news", "source_url": "https://made-up.example"},
            ])]),
        )
        [res] = jobs.research_leads([a], repo=repo, llm=llm, new_log=new_log)
        facts = repo.list_facts(a)
        check(res.get("status") == "succeeded" and len(facts) == 1 and res["rejected"] == 1,
              "A3 리서치: 확인한 출처 사실 1건 저장, 지어낸 출처 1건 폐기", res)
        check(repo.latest_score(a) is not None, "A4 규칙 점수 저장")
        steps = client.table("agent_steps").select("kind,tool_name").eq("run_id", res["run_id"]).execute().data
        check(len(steps) == 6, "A5 실행 로그 단계 기록 (LLM 3 + 도구 3)", len(steps))

        llm = Scripted(
            LLMResponse("", [call("search_kb", query=VALUE_QUERY)]),
            LLMResponse("", [call("submit_draft", subject="인사 반복 업무를 줄이도록 도와드립니다",
                                  body="점검A 팀장님, 데모를 요청해 주셔서 감사합니다. 인사정보와 근태 데이터를 연결해 반복 취합을 줄이는 방법을 함께 살펴보고 싶습니다. 20분 통화 가능하실까요?",
                                  fact_ids_used=[facts[0]["id"]], kb_ids=[kb_id(VALUE_QUERY)])]),
        )
        [d] = jobs.draft_emails([a], repo=repo, llm=llm, new_log=new_log)
        msg = repo.get_message(d.get("message_id", "")) if d.get("message_id") else {}
        check(d["status"] == "drafted" and msg.get("status") == "pending_approval" and len(msg.get("citations", [])) == 2,
              "A6 초안 저장: 승인 대기, 인용 2건", d)
        check("수신 거부" in msg.get("body", "") and "AI의 도움" not in msg.get("body", ""), "A7 수신 거부 안내 첨부, AI 고지 없음")
        check(repo.get_lead(a)["status"] == "awaiting_approval", "A8 리드 상태 awaiting_approval")

        out = jobs.decide_message(d["message_id"], "approved", "스모크 점검", channel="cli", repo=repo, sender=sender,
                                  llm=call_script_llm(), new_log=new_log)
        sent = repo.get_message(d["message_id"])
        check(out["status"] == "sent" and sent["status"] == "sent" and sent["sent_at"] and len(sender.sent) == 1,
              "A9 승인 → 샌드박스 발송, sent_at 기록", out)
        appr = client.table("approvals").select("decision,decided_by").eq("message_id", d["message_id"]).execute().data
        check(appr == [{"decision": "approved", "decided_by": "스모크 점검"}], "A10 승인 기록", appr)
        ct = out.get("call_task", {})
        tasks = repo.list_call_tasks(lead_id=a, status="pending")
        sent_at = datetime.fromisoformat(sent["sent_at"].replace("Z", "+00:00"))
        due = datetime.fromisoformat(tasks[0]["due_at"].replace("Z", "+00:00")) if tasks else sent_at
        sc = tasks[0]["script"] if tasks else {}
        check(ct.get("status") == "pending" and ct.get("by") == "agent" and len(tasks) == 1 and (due - sent_at).total_seconds() >= 3600
              and "잘 받아 보셨을까요" in sc.get("opening", "") and sc.get("meeting_ask") and len(sc.get("compelling_questions", [])) >= 3,
              "A10b 첫 메일 발송 → 1시간 이후 전화 과제, 스크립트(수신 확인·미팅 시기·Compelling Reason)", ct)

        llm = Scripted(
            LLMResponse("", [call("search_kb", query=INTEGRATION_QUERY)]),
            LLMResponse("", [call("submit_triage", classification="question", confidence=0.9, reason="연동 질문",
                                  answer_body="그룹웨어와의 연동은 고객사의 API, 파일 형식, 권한, 운영 조건을 확인한 뒤 범위를 합의합니다. 사용 중인 그룹웨어와 연동하려는 업무를 알려 주시면 확인해 안내드리겠습니다.",
                                  kb_ids=[kb_id(INTEGRATION_QUERY)])]),
        )
        q = jobs.handle_reply("그룹웨어 연동도 되나요?", from_email=f"A@SMOKE-A-{tag}.example", repo=repo, llm=llm, new_log=new_log)
        check(q["action"] == "answer_draft" and q.get("message_id"), "A11 질문 답장 → 근거 있는 답변 초안", q)
        pend = repo.list_call_tasks(lead_id=a, status="pending")
        check(q.get("calls_noticed") == 1 and len(pend) == 1 and pend[0]["script"]["notices"][0]["kind"] == "reply",
              "A11b 답장이 와도 전화는 유지, 통화 전 확인 알림 추가", q.get("calls_noticed"))
        out = jobs.decide_message(q["message_id"], "edited", "스모크 점검", edited_body="(수정) 연동 범위는 확인한 뒤 안내드리겠습니다.",
                                  repo=repo, sender=sender)
        edited = repo.get_message(q["message_id"])["body"]
        check(out["status"] == "sent" and edited.startswith("(수정) 연동 범위는 확인한 뒤 안내드리겠습니다.") and "수신 거부" in edited,
              "A12 수정 승인 → 수정본으로 발송, 고지·수신 거부 안내 유지", out)

        llm = Scripted(
            LLMResponse("", [call("submit_triage", classification="interested", confidence=0.92, reason="미팅 의사")]),
            LLMResponse("", [call("submit_handoff", interests=["그룹웨어 연동"], recommended_actions=["화요일 미팅 확정"],
                                  screening_questions={"purpose": "어떤 인사 업무의 반복 작업을 줄이고 싶으신가요?",
                                                       "environment": "인사정보·근태·평가는 현재 어떤 시스템으로 운영하시나요?",
                                                       "decision": "검토에 참여할 인사·IT 담당자와 최종 결정은 누가 하시나요?",
                                                       "timing": "검토 일정은 언제까지인가요?"})]),
        )
        h = jobs.handle_reply("다음 주 화요일 미팅 가능합니다", lead_id=a, repo=repo, llm=llm, new_log=new_log)
        ho = client.table("handoffs").select("summary,screening_questions").eq("lead_id", a).execute().data
        check(h["action"] == "handoff" and repo.get_lead(a)["status"] == "handed_off" and len(ho) == 1
              and len(ho[0]["screening_questions"]) == 4 and len(ho[0]["summary"]["contact_history"]) == 4,
              "A13 관심 답장 → 인계 요약 저장 (접촉 이력: 메일 2 + 답장 2)", h.get("action"))
        reps = client.table("replies").select("classification,handled_by").eq("lead_id", a).order("received_at").execute().data
        check([r["classification"] for r in reps] == ["question", "interested"], "A14 답장 분류 기록", reps)

        # ---------- B ----------
        r = jobs.intake_leads([{"company_name": f"점검회사B-{tag}", "email": f"b@smoke-b-{tag}.example", "source": "web_inquiry"}],
                              channel="sheet_upload", repo=repo)
        b = r["details"]["created"][0]["lead_id"]
        lead_ids.append(b)
        repo.set_status(b, "researched")
        llm = Scripted(LLMResponse("", [call("submit_draft", subject="인사 반복 업무를 줄이도록 도와드립니다", body="문의 감사합니다. 20분 통화 가능하실까요?")]))
        [d] = jobs.draft_emails([b], repo=repo, llm=llm, new_log=new_log)
        u = jobs.handle_reply("수신 거부합니다", from_email=f"b@smoke-b-{tag}.example", repo=repo)
        lead_b = repo.get_lead(b)
        check(u["action"] == "unsubscribe" and u["by"] == "rule" and lead_b["status"] == "unsubscribed"
              and lead_b["unsubscribed_at"], "B1 수신 거부 규칙 감지 → 리드 중단 (LLM 호출 없음)", u)
        check(repo.get_message(d["message_id"])["status"] == "cancelled", "B2 대기 중 메시지 자동 취소 (DB 트리거)")

        try:
            repo.update_message(d["message_id"], {"status": "sent"})
            check(False, "B3 미승인 메시지 발송을 DB가 거부")
        except Exception as exc:
            check("not approved" in str(exc), "B3 미승인 메시지 발송을 DB가 거부", exc)

        m2 = repo.insert_message(b, None, "followup", {"subject": "s", "body": "b"})
        repo.update_message(m2["id"], {"status": "approved"})  # 앱 버그로 승인 상태가 됐다고 가정
        try:
            repo.update_message(m2["id"], {"status": "sent"})
            check(False, "B4 수신 거부 리드에 발송을 DB가 거부")
        except Exception as exc:
            check("unsubscribed" in str(exc), "B4 수신 거부 리드에 발송을 DB가 거부", exc)
        out = jobs.send_message(m2["id"], repo=repo, sender=sender)
        check(out["status"] == "cancelled" and len(sender.sent) == 2, "B5 앱 단에서도 발송 대신 취소", out)

        # ---------- C: 전화 팔로업 ----------
        r = jobs.intake_leads([{"company_name": f"점검회사C-{tag}", "email": f"c@smoke-c-{tag}.example",
                                "phone": "010-0000-0000", "source": "demo_request"}], channel="web_form", repo=repo)
        c = r["details"]["created"][0]["lead_id"]
        lead_ids.append(c)
        repo.set_status(c, "researched")
        llm = Scripted(LLMResponse("", [call("submit_draft", subject="데모 요청 감사합니다. 인사 반복 업무를 도와드립니다", body="데모 요청 감사합니다. 20분 통화 가능하실까요?")]))
        [d] = jobs.draft_emails([c], repo=repo, llm=llm, new_log=new_log)
        out = jobs.decide_message(d["message_id"], "approved", "스모크 점검", repo=repo, sender=sender,
                                  llm=call_script_llm(), new_log=new_log)
        task_id = out["call_task"]["task_id"]
        res = jobs.record_call_outcome(task_id, "not_now", "스모크 점검", email_received=True,
                                       meeting_preference="1월 둘째 주", compelling_reason="1분기 평가 제도 개편 예정",
                                       repo=repo)
        t = repo.get_call_task(task_id)
        check(res["action"] == "replied" and t["status"] == "done" and t["called_at"] and t["email_received"] is True
              and t["meeting_preference"] == "1월 둘째 주" and t["compelling_reason"] == "1분기 평가 제도 개편 예정"
              and repo.get_lead(c)["status"] == "replied", "C1 통화 결과·수신 여부·희망 미팅·Compelling Reason 기록", res)
        again = jobs.create_call_task(d["message_id"], repo=repo, llm=call_script_llm(), new_log=new_log)
        res = jobs.confirm_unsubscribe(c, "스모크 점검", note="담당자 확인", repo=repo)
        check(res["status"] == "unsubscribed" and repo.get_call_task(again["task_id"])["status"] == "cancelled",
              "C2 담당자가 수신 거부 확정 → 대기 중인 전화도 자동 취소 (DB 트리거)", res)
        try:
            jobs.record_call_outcome(again["task_id"], "interested", "스모크 점검", repo=repo)
            check(False, "C3 취소된 전화에는 결과를 기록할 수 없음")
        except ValueError:
            check(True, "C3 취소된 전화에는 결과를 기록할 수 없음")
    except Exception as exc:
        check(False, "예상치 못한 오류", f"{type(exc).__name__}: {exc}")
    finally:
        cleanup(client, run_ids)

    failed = [label for ok, label in results if not ok]
    print(f"\n결과: {len(results) - len(failed)}/{len(results)} 통과")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
