"""Slack 승인 채널을 DB·LLM 키 없이 시험하는 로컬 샌드박스.

가짜 DB(메모리)에 가상 리드와 승인 대기 메일 3건을 넣고 서버를 띄운 뒤, 채널에 승인 요청을 올린다.
버튼을 누르면 실제 승인 코드(jobs.decide_message)가 그대로 돈다. 발송은 샌드박스라 고객에게 나가지 않는다.
서버를 끄면 데이터가 사라진다.

필요한 것 (모두 .env 또는 환경변수):
  SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET, SLACK_CHANNEL   (docs/admin-slack.md 4절)
  버튼이 동작하려면 Slack이 이 서버에 닿아야 한다: 터널 주소를 앱의 Interactivity 요청 주소에
  https://<터널 주소>/webhooks/slack/interactions 로 넣는다.

실행:  pip install -e ".[dev]"  후  python scripts/slack_sandbox.py [--port 8000] [--no-notify]
확인:  http://localhost:8000/sandbox/state  (메일과 리드의 현재 상태)
"""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SAMPLES = [
    ("S1", "알테오젠", "오지민", "인사 총괄 상무", "데모 요청", 90.0, ["데모 요청", "대표·임원급", "최근 공시"],
     "[워크핏] 인사 반복 업무를 줄이도록 도와드립니다",
     "안녕하세요, 오지민 상무님. 워크핏 영업 담당 한민수입니다.\n데모를 요청해 주셔서 감사합니다.\n워크핏HR은 흩어진 인사정보, 근태, 평가 데이터를 연결해 인사팀의 반복 업무를 줄이도록 도와드립니다.\n데모에서 먼저 보고 싶으신 업무가 있으신가요? 괜찮으시다면 20분 정도 현재 운영 방식을 듣고 적용 가능한 범위를 안내드리고 싶습니다."),
    ("S2", "삼양식품", "정하은", "HR 운영 담당", "웹 문의", 72.0, ["웹 문의", "14일 경과"],
     "[워크핏] 문의하신 가격을 안내해 도와드립니다",
     "안녕하세요, 정하은 님.\n문의하신 가격을 안내드립니다. 시연용 가상 가격이며 VAT 별도, 연간 계약 기준입니다.\nCore HR은 관리 대상 구성원 1인당 월 6,000원(최소 월 60만 원)이고, 목표·성과 관리는 적용 대상 구성원 1인당 월 3,000원이 추가됩니다.\n실제 견적은 적용 인원, 모듈 범위, 도입·연동 조건에 따라 달라집니다. 검토 중인 대상과 모듈을 알려 주시면 견적 범위를 정리해 안내드리겠습니다."),
    ("S3", "나노신소재", "송소율", "급여·근태 담당", "웨비나 참석", 58.0, ["세미나 참석"],
     "근태 취합의 반복 작업을 줄이도록 도와드립니다",
     "안녕하세요, 송소율 님.\nHR 웨비나에 참석해 주셔서 감사합니다.\n워크핏HR은 근태·휴가 신청과 승인, 급여 산정에 필요한 기초자료 취합을 연결해 월말 취합과 누락 확인에 드는 반복 작업을 줄이도록 도와드립니다.\n괜찮으시다면 20분 정도 현재 월말 취합 방식을 듣고 적용 가능한 범위를 안내드리고 싶습니다."),
]


def build_repo():
    from sdr_agent.workflows.draft import FOOTER
    from tests.test_email_loop import NOW, FakeRepo

    leads = [{"id": sid, "name": name, "email": f"{sid.lower()}@sandbox.example", "company_name": company, "title": title,
              "source": "demo_request", "inbound_at": NOW, "notes": "", "status": "awaiting_approval", "unsubscribed_at": None,
              "phone": "010-0000-0000"} for sid, company, name, title, *_ in SAMPLES]
    repo = FakeRepo(leads)
    repo.facts, repo.scores = {}, {}
    ids = []
    for sid, company, _name, _title, _src, score, tags, subject, body in SAMPLES:
        repo.facts[sid] = [{"id": f"F-{sid}", "field": "summary", "value": f"{company} (가상 시연용 기업 개요)", "source_url": "https://opendart.fss.or.kr/"}]
        repo.scores[sid] = {"score": score, "tags": tags, "breakdown": {}}
        msg = repo.insert_message(sid, None, "initial", {"subject": subject, "body": body + FOOTER})
        ids.append(msg["id"])
    return repo, ids


def post_approvals(repo, ids):
    from sdr_agent import jobs
    from sdr_agent.notify import notify

    for mid in ids:
        msg = repo.get_message(mid)
        lead = repo.get_lead(msg["lead_id"])
        notify("approval", f"메일 승인 요청: {lead['company_name']} ({mid})", f"제목: {msg['subject']}\n\n{msg['body']}",
               message_id=mid, lead_id=lead["id"], data=jobs._approval_data(lead, msg, repo.latest_score(lead["id"])))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-notify", action="store_true", help="시작할 때 승인 요청을 올리지 않는다")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO)
    os.environ.setdefault("JOB_TOKEN", secrets.token_urlsafe(24))

    import uvicorn

    from sdr_agent.app import app, get_repo
    from sdr_agent.config import load_settings

    s = load_settings()
    missing = [n for n, v in (("SLACK_BOT_TOKEN", s.slack_bot_token), ("SLACK_SIGNING_SECRET", s.slack_signing_secret),
                              ("SLACK_CHANNEL", s.slack_channel)) if not v]
    if missing:
        print(f"[경고] 설정이 없어 Slack에는 올라가지 않습니다: {', '.join(missing)} (docs/admin-slack.md 4절)")

    repo, ids = build_repo()
    app.dependency_overrides[get_repo] = lambda: repo

    @app.get("/sandbox/state")
    def sandbox_state() -> dict:
        return {"messages": [{"id": m["id"], "company": repo.leads[m["lead_id"]]["company_name"], "status": m["status"]} for m in repo.messages.values()],
                "leads": {i: l["status"] for i, l in repo.leads.items()}, "approvals": repo.approvals, "call_tasks": list(repo.calls.values())}

    if not args.no_notify:
        post_approvals(repo, ids)
        print(f"승인 요청 {len(ids)}건을 올렸습니다 (Slack 설정이 있을 때).")
    print(f"샌드박스 서버: http://localhost:{args.port}  상태: /sandbox/state  Interactivity 주소: /webhooks/slack/interactions")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
