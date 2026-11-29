"""사용법: python scripts/eval_reply_triage.py <결과.json> [반복 횟수]  (gcloud 로그인과 Secret Manager 읽기 권한 필요)
평가: 모의 답장 24건(data/sample/replies.json)을 운영과 같은 LLM(Gemini)으로 분류해 정확도, 안정성, 답변 초안의 근거 일치를 잰다.
DB와 Slack에는 아무것도 쓰지 않는다 (메모리 실행 기록, 가짜 리드).
"""
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = Path(sys.argv[1])
RUNS = int(sys.argv[2]) if len(sys.argv) > 2 else 3

GCLOUD = os.environ.get("GCLOUD", "gcloud")


def secret(name):
    return subprocess.run([GCLOUD, "secrets", "versions", "access", "latest", "--secret", name], capture_output=True, text=True, shell=(os.name == "nt")).stdout.strip()


for k in ("SLACK_BOT_TOKEN", "SLACK_SIGNING_SECRET", "SLACK_CHANNEL", "SLACK_APPROVERS", "SUPABASE_URL", "SUPABASE_SECRET_KEY"):
    os.environ[k] = ""
os.environ["GEMINI_API_KEY"] = secret("gemini-api-key")
os.environ["GEMINI_MODEL"] = "gemini-3.8-flash"
os.environ["GEMINI_THINKING_LEVEL"] = "low"
os.environ["DEFAULT_LLM"] = "gemini"

from sdr_agent.agent import MemoryRunLog  # noqa: E402
from sdr_agent.config import load_settings  # noqa: E402
from sdr_agent.kb import default_kb  # noqa: E402
from sdr_agent.llm import get_llm  # noqa: E402
from sdr_agent.workflows.reply import ACTIONS, detect_unsubscribe, run_reply_triage  # noqa: E402

settings = load_settings()
llm = get_llm("gemini", settings)
kb = default_kb()
cases = json.loads((ROOT / "data/sample/replies.json").read_text(encoding="utf-8"))
LEAD = {"id": "EVAL", "name": "평가용", "company_name": "예시전자", "title": "인사팀장"}
LAST = {"body": "안녕하세요. 워크핏 영업 담당 한민수입니다. 평가와 근태 운영 현황을 여쭙고 싶어 연락드렸습니다."}
UNIT = r"(?:원|%|명|개|건|일|배|억|만|개월|년|분|시간)"
norm = lambda s: re.sub(r"[\s,]", "", s)  # noqa: E731


def expected_actions(exp):
    if exp == "unsubscribe":
        return {"unsubscribe", "confirm_unsubscribe"}
    return {ACTIONS[exp]} | ({"needs_human"} if exp in ("question", "unclear") else set())


results = []
for c in cases:
    runs = []
    for i in range(RUNS):
        t0 = time.time()
        log = MemoryRunLog()
        try:
            o = run_reply_triage(LEAD, c["body"], llm, log, last_message=LAST, trigger="eval")
        except Exception as exc:  # noqa: BLE001
            runs.append({"run": i + 1, "error": f"{type(exc).__name__}: {exc}", "seconds": round(time.time() - t0, 1)})
            continue
        sec = round(time.time() - t0, 1)
        ans = o.get("answer")
        unsupported = []
        if ans:
            hay = norm("\n".join(f"{ch.heading} {ch.text}" for cid in [x["id"] for x in ans["citations"] if x["type"] == "kb"] if (ch := kb.get(cid))))
            unsupported = [x for x in re.findall(r"\d[\d,.]*\s?" + UNIT, ans["body"]) if norm(x) not in hay]
        runs.append({"run": i + 1, "classification": o["classification"], "confidence": o["confidence"], "action": o["action"], "by": o["by"],
                     "seconds": sec, "has_answer": bool(ans), "answer_unsupported_numbers": unsupported,
                     "answer_body": ans["body"] if ans else None, "reason": o["reason"]})
    classes = [r.get("classification") for r in runs]
    results.append({"id": c["id"], "expected": c["expected"], "body": c["body"], "rule_unsubscribe": detect_unsubscribe(c["body"]),
                    "runs": runs, "classes": dict(Counter(classes))})
    print(c["id"], c["expected"], classes, [r.get("action") for r in runs], flush=True)

OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
print("saved", OUT)
