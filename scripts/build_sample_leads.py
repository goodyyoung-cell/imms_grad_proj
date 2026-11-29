"""평가용 샘플 리드 만들기: KOSPI·KOSDAQ 시가총액 상위 100개사 중 각 50개사 (워크핏 영업 시연용).

1. 네이버 증권에서 시장별 시가총액 순위를 받는다. 보통주만 남긴다 (우선주·ETF·스팩 제외).
2. 상위 100개사마다 WiseReport 기업개요에서 업종(WICS)과 홈페이지를 받는다.
3. 업종이 고르게 섞이도록, 업종을 돌아가며 시가총액이 큰 회사부터 하나씩 뽑아 50개사를 고른다.
4. 담당자 이름·이메일·연락처는 고정 시드로 무작위 생성한다 (가상).
   이메일은 .example 예약 도메인, 전화는 010-0000-xxxx로 실제로 연결될 수 없게 만든다.
5. 담당자 역할·유입 경로·경과일·메모는 정해진 개수로 배정한다 (가상).
   - 유입 경로: 80%는 조사 대상 목록(target_list, 아웃바운드), 20%는 인바운드와 기타.
     인바운드 메모는 리드가 남긴 문의 내용이며 그 회사의 실제 상황이 아니다.
   - 역할: 85%는 인사 관련 역할, 15%는 인사와 무관하거나 불명확한 역할 (역할 적합성 판단 시연용).
   - 시연에서 채용·사업장·조직 소식이 잘 잡히는 대기업은 인사 관련 역할의 조사 대상 목록 리드로 둔다.
     소식은 리서치가 찾는 것이므로 메모에 쓰지 않는다.
6. 중복 병합 검증용으로 같은 회사 다른 담당자 4건, 같은 사람 다른 표기 2건을 덧붙인다.

결과
  data/sample/market_cap_top100.csv   순위 원자료 스냅샷 (선정 여부 포함)
  data/sample/leads.json              cli seed가 넣는 리드

  python scripts/build_sample_leads.py                  순위·업종을 새로 받아 전부 만든다
  python scripts/build_sample_leads.py --from-snapshot  순위 스냅샷(csv)으로 회사를 정하고, 현재 leads.json의
                                                        담당자 이름·이메일·전화를 그대로 쓴다. 네트워크가 필요 없고
                                                        같은 입력이면 같은 결과가 나온다
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import random
import re
import sys
import time
from datetime import date
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parent.parent / "data" / "sample"
SEED = 20261125
PER_MARKET = 50
TOP_N = 100
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/130 Safari/537.36"}
http = httpx.Client(headers=HEADERS, timeout=20, follow_redirects=True)
FIELDS = ("key", "company_name", "company_domain", "name", "email", "phone", "title", "source", "days_ago", "notes",
          "merged_into_key")


def top_common_stocks(market: str) -> list[dict]:
    out: list[dict] = []
    page = 1
    while len(out) < TOP_N:
        data = http.get(f"https://m.stock.naver.com/api/stocks/marketValue/{market}",
                        params={"page": page, "pageSize": 100}).json()
        for s in data["stocks"]:
            code, name = s["itemCode"], s["stockName"]
            if s.get("stockEndType") != "stock" or not code.endswith("0") or "스팩" in name:
                continue  # 우선주(코드 끝이 0이 아님)·ETF·스팩 제외
            out.append({"market": market, "rank": len(out) + 1, "code": code, "name": name,
                        "market_cap_100m_krw": int(s["marketValue"].replace(",", ""))})
            if len(out) == TOP_N:
                break
        page += 1
    return out


def company_profile(code: str) -> dict:
    t = http.get("https://navercomp.wisereport.co.kr/v2/company/c1020001.aspx", params={"cmp_cd": code}).text
    sector = re.search(r"WICS\s*:\s*([^<&]+)", t)
    home = re.search(r'<th[^>]*>홈페이지</th>\s*<td[^>]*>\s*<a href="([^"]+)"', t)
    return {"sector": sector.group(1).strip() if sector else "기타", "homepage": home.group(1).strip() if home else ""}


def pick_diverse(companies: list[dict], n: int) -> list[dict]:
    """업종을 돌아가며 각 업종에서 시가총액이 큰 회사부터 하나씩."""
    by_sector: dict[str, list[dict]] = {}
    for c in companies:  # 이미 시가총액 순
        by_sector.setdefault(c["sector"], []).append(c)
    sectors = sorted(by_sector, key=lambda s: by_sector[s][0]["rank"])  # 대표 회사가 큰 업종부터
    picked: list[dict] = []
    while len(picked) < n:
        for s in sectors:
            if by_sector[s] and len(picked) < n:
                picked.append(by_sector[s].pop(0))
    return sorted(picked, key=lambda c: c["rank"])


def domain(url: str) -> str | None:
    d = re.sub(r"^[a-z]+://", "", url.strip().lower()).strip().split("/")[0].removeprefix("www.")
    return d if "." in d else None


# --- 가상 담당자 ---

SURNAMES = [("김", "kim"), ("이", "lee"), ("박", "park"), ("최", "choi"), ("정", "jung"), ("강", "kang"), ("조", "cho"),
            ("윤", "yoon"), ("장", "jang"), ("임", "lim"), ("한", "han"), ("오", "oh"), ("서", "seo"), ("신", "shin"),
            ("권", "kwon"), ("황", "hwang"), ("송", "song"), ("류", "ryu"), ("홍", "hong"), ("문", "moon")]
GIVEN = [("민준", "minjun"), ("서연", "seoyeon"), ("도윤", "doyun"), ("지우", "jiwoo"), ("하준", "hajun"), ("서윤", "seoyun"),
         ("시우", "siwoo"), ("하은", "haeun"), ("지호", "jiho"), ("수아", "sua"), ("예준", "yejun"), ("지민", "jimin"),
         ("현우", "hyunwoo"), ("유진", "yujin"), ("준서", "junseo"), ("다은", "daeun"), ("건우", "gunwoo"), ("채원", "chaewon"),
         ("우진", "woojin"), ("소율", "soyul"), ("선우", "sunwoo"), ("예린", "yerin"), ("태윤", "taeyun"), ("나연", "nayeon")]
TITLES_HR_CORE = [("인사팀장", 11), ("인사기획 파트장", 9), ("인사팀 차장", 4), ("인사팀 과장", 3), ("HR 운영 담당", 10),
                  ("HR 운영 책임", 3), ("HRBP", 8), ("구성원경험(EX) 담당", 7), ("급여·근태 담당", 7), ("급여·근태 선임", 2),
                  ("조직문화 담당", 6), ("HRIS 담당(IT기획)", 6), ("인사 총괄 상무", 3), ("인사 총괄 전무", 2)]
TITLES_HR_ADJACENT = [("경영지원 담당", 4)]
TITLES_OFF_ROLE = [("경영기획 팀장", 3), ("재무 담당", 2), ("총무 담당", 3), ("사업기획 담당", 2), ("매니저", 3), ("프로", 2)]
CORE_TITLES = {t for t, _ in TITLES_HR_CORE}

# 시연에서 채용·사업장·조직 소식이 잘 잡히는 대기업. 소식은 리서치가 찾으므로 메모에는 쓰지 않는다.
HR_NEWS_COMPANIES = {"삼성전자", "SK하이닉스", "현대차", "한화에어로스페이스", "삼성바이오로직스", "HD현대중공업",
                     "LG에너지솔루션"}

# 대표 100건 중 인바운드·기타 20건의 구성. 나머지 80건은 조사 대상 목록이다
INBOUND_MIX = ["demo_request"] * 6 + ["web_inquiry"] * 6 + ["seminar"] * 4 + ["business_card"] * 2 + ["other"] * 2
DUP_OTHER_SOURCES = ["business_card", "seminar", "seminar", "web_inquiry"]
DUP_OTHER_TITLES = ["HRBP", "급여·근태 담당", "HRIS 담당(IT기획)", "구성원경험(EX) 담당"]
DUP_SAME_PERSON_NOTE = "HR 웨비나에 참석했습니다. 같은 사람이 다른 경로로 다시 들어왔습니다."
TARGET_LIST_NOTE = "조사 대상 목록에 편입했습니다. HR 신호는 확인하지 않았습니다."
NOTES = {
    "target_list": ["", "", "", TARGET_LIST_NOTE],
    "demo_request": ["데모 요청 메모: 평가 운영 단계별 진행 현황을 확인하는 화면을 보고 싶습니다.",
                     "데모 요청 메모: 월말 근태 취합 기능을 보고 싶습니다.",
                     "데모 요청 메모: 조직 개편 때 발령과 평가 대상을 반영하는 방법을 보고 싶습니다.",
                     "데모 요청 메모: HRIS 연동 방식을 확인하고 싶습니다.",
                     "데모 요청 메모: 입사·이동·퇴사 워크플로우를 보고 싶습니다.",
                     "데모 요청 메모: 인력·인건비 현황 집계 화면을 보고 싶습니다.",
                     "데모 요청 메모: 목표 설정과 원온원 기록 기능을 보고 싶습니다.", ""],
    "web_inquiry": ["웹 문의: 가격이 궁금합니다.", "웹 문의: 지금 쓰는 시스템과 함께 쓸 수 있는지 궁금합니다.",
                    "웹 문의: 근태 관리 모듈만 먼저 도입할 수 있는지 문의합니다.",
                    "웹 문의: 법인별로 나누어 도입할 수 있는지 문의합니다.",
                    "웹 문의: 보안 정책과 데이터 저장 위치 자료를 받고 싶습니다.",
                    "웹 문의: 도입 기간이 얼마나 걸리는지 문의합니다.",
                    "웹 문의: 평가 제도 설정 범위를 알고 싶습니다.", "웹 문의: 그룹웨어와 연동할 수 있는지 문의합니다."],
    "seminar": ["HR 웨비나에 참석했습니다. 질문은 없었습니다.", "인사 세미나에 참석했습니다. 평가 운영 세션을 들었습니다.",
                "HR 웨비나에 참석했습니다. 평가 운영 사례에 대해 질문했습니다.",
                "인사 세미나에 참석했습니다. 시스템 연동 방식을 질문했습니다.",
                "HR 웨비나에 참석했습니다. 근태·휴가 관리 세션을 들었습니다.", "인사 세미나에 참석했습니다. 메모는 없습니다."],
    "business_card": ["HR 전시회에서 명함을 교환했습니다. 메모는 없습니다.",
                      "HR 전시회 부스를 방문했습니다. 간단한 소개만 들었습니다.",
                      "인사 박람회에서 명함을 받았습니다. 요청 사항은 없었습니다."],
    "other": ["지인 소개로 연락처를 받았습니다. 구체적인 요청은 없습니다.",
              "파트너사에서 소개받았습니다. 구체적인 요청은 없습니다.", "소개받은 연락처입니다. 문의 내용은 없습니다."],
}


def make_contact(rng: random.Random, company: dict, used: set[str]) -> dict:
    while True:
        (s_ko, s_en), (g_ko, g_en) = rng.choice(SURNAMES), rng.choice(GIVEN)
        email = f"{g_en}.{s_en}@k{company['code']}.example"  # 회사별 가상 도메인, 발송 불가
        if email not in used:
            used.add(email)
            break
    return {"name": s_ko + g_ko, "email": email, "phone": f"010-0000-{rng.randint(0, 9999):04d}"}


def new_roster(rng: random.Random, picked: list[dict]) -> tuple[list[dict], list[dict]]:
    """담당자 연락처만 채운 대표 리드 100건과, 중복 병합 검증용 6건 (같은 회사 다른 담당자 4, 같은 사람 2)."""
    used: set[str] = set()
    base = [{"key": f"L{i:03d}", "company_name": c["name"], "company_domain": domain(c["homepage"]),
             **make_contact(rng, c, used)} for i, c in enumerate(picked, start=1)]
    dups: list[dict] = []
    for b in rng.sample(base, 4):
        c = next(p for p in picked if p["name"] == b["company_name"])
        dups.append({"key": f"D{len(dups) + 1:02d}", "company_name": b["company_name"],
                     "company_domain": b["company_domain"], **make_contact(rng, c, used), "merged_into_key": b["key"]})
    for b in rng.sample([l for l in base if l["key"] not in {d["merged_into_key"] for d in dups}], 2):
        dups.append({**b, "key": f"D{len(dups) + 1:02d}", "email": b["email"].upper(),
                     "company_name": f"{b['company_name']}(주)", "merged_into_key": b["key"]})
    return base, dups


def pinned_roster(picked: list[dict]) -> tuple[list[dict], list[dict]] | None:
    """현재 leads.json에서 key·담당자 이름·이메일·전화와 중복 구조를 그대로 읽는다. 파일이 없으면 None."""
    path = OUT / "leads.json"
    if not path.exists():
        return None
    keep = ("key", "company_name", "company_domain", "name", "email", "phone", "merged_into_key")
    rows = [{k: r[k] for k in keep if k in r} for r in json.loads(path.read_text(encoding="utf-8"))]
    base = [r for r in rows if "merged_into_key" not in r]
    dups = [r for r in rows if "merged_into_key" in r]
    if len(base) != len(picked) or any(not b["email"].lower().endswith(f"@k{c['code']}.example")
                                       for b, c in zip(base, picked)):
        raise SystemExit("leads.json의 회사 순서가 순위 스냅샷과 다릅니다. --from-snapshot 없이 새로 만드세요.")
    for b, c in zip(base, picked):
        b["company_name"], b["company_domain"] = c["name"], domain(c["homepage"])
    return base, dups


def assign_profiles(rng: random.Random, base: list[dict], dups: list[dict]) -> None:
    """역할·유입 경로·경과일·메모를 채운다. 비율은 무작위가 아니라 정해진 개수로 맞춘다."""
    titles = [t for t, n in TITLES_HR_CORE + TITLES_HR_ADJACENT + TITLES_OFF_ROLE for _ in range(n)]
    rng.shuffle(titles)
    focus = [i for i, lead in enumerate(base) if lead["company_name"] in HR_NEWS_COMPANIES]
    chosen = {i: titles.pop(next(k for k, t in enumerate(titles) if t in CORE_TITLES)) for i in focus}
    rest = iter(titles)
    inbound_at = set(rng.sample([i for i in range(len(base)) if i not in focus], len(INBOUND_MIX)))
    mix = rng.sample(INBOUND_MIX, len(INBOUND_MIX))
    decks = {source: itertools.cycle(rng.sample(notes, len(notes))) for source, notes in NOTES.items()}

    for i, lead in enumerate(base):
        source = mix.pop() if i in inbound_at else "target_list"
        lead.update(title=chosen.get(i) or next(rest), source=source, days_ago=rng.randint(0, 14),
                    notes=next(decks[source]))

    by_key = {lead["key"]: lead for lead in base}
    other_sources, other_titles = iter(DUP_OTHER_SOURCES), iter(DUP_OTHER_TITLES)
    for d in dups:
        b = by_key[d["merged_into_key"]]
        if d["email"].lower() == b["email"].lower():  # 같은 사람이 다른 경로로 다시 들어옴
            d.update(title=b["title"], source="seminar", days_ago=max(0, b["days_ago"] - 1), notes=DUP_SAME_PERSON_NOTE)
        else:
            source = next(other_sources)
            d.update(title=next(other_titles), source=source, days_ago=rng.randint(0, 14), notes=next(decks[source]))


def snapshot_companies() -> list[dict]:
    with (OUT / "market_cap_top100.csv").open(encoding="utf-8", newline="") as f:
        return [{"market": r["market"], "rank": int(r["rank"]), "code": r["code"], "name": r["name"],
                 "sector": r["sector"], "homepage": r["homepage"]} for r in csv.DictReader(f) if r["selected"] == "True"]


def fetch_companies() -> tuple[list[dict], list[dict]]:
    today = date.today().isoformat()
    snapshot, picked = [], []
    for market in ("KOSPI", "KOSDAQ"):
        companies = top_common_stocks(market)
        for c in companies:
            c.update(company_profile(c["code"]))
            time.sleep(0.25)
            print(f"{market} {c['rank']:>3} {c['name']} · {c['sector']} · {c['homepage']}", file=sys.stderr)
        chosen = pick_diverse(companies, PER_MARKET)
        chosen_codes = {c["code"] for c in chosen}
        for c in companies:
            snapshot.append({**c, "selected": c["code"] in chosen_codes, "as_of": today})
        picked += chosen
    return picked, snapshot


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--from-snapshot", action="store_true",
                    help="순위 스냅샷(market_cap_top100.csv)으로 회사를 정하고 현재 leads.json의 담당자 연락처를 그대로 쓴다")
    args = ap.parse_args()

    if args.from_snapshot:
        picked, snapshot = snapshot_companies(), None
    else:
        picked, snapshot = fetch_companies()
    roster = pinned_roster(picked) if args.from_snapshot else None
    base, dups = roster or new_roster(random.Random(SEED), picked)
    assign_profiles(random.Random(f"{SEED}:profile"), base, dups)

    leads = [{k: l[k] for k in FIELDS if k in l} for l in base + dups]
    (OUT / "leads.json").write_text(
        "[\n" + ",\n".join("  " + json.dumps(l, ensure_ascii=False) for l in leads) + "\n]\n", encoding="utf-8")
    if snapshot:
        with (OUT / "market_cap_top100.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["as_of", "market", "rank", "code", "name", "market_cap_100m_krw",
                                              "sector", "homepage", "selected"])
            w.writeheader()
            w.writerows(snapshot)
    sectors = {m: len({c["sector"] for c in picked if c["market"] == m}) for m in ("KOSPI", "KOSDAQ")}
    sources = {s: sum(1 for l in leads if l["source"] == s) for s in NOTES}
    print(f"리드 {len(base)}건 + 중복 {len(dups)}건, 업종 수 {sectors}, 유입 경로 {sources}", file=sys.stderr)


if __name__ == "__main__":
    main()
