"""
find_tables.py
ECOS 전체 통계표 목록을 받아서, 키워드가 들어간 '조회 가능한' 통계표만 찾아 출력합니다.
보고서에 쓸 지표의 통계표 코드를 고르기 위한 탐색용 스크립트입니다.
"""

import os
import sys

import httpx
from dotenv import load_dotenv

load_dotenv()
api_key = os.getenv("ECOS_API_KEY")
if not api_key:
    raise SystemExit("ECOS_API_KEY를 찾지 못했습니다. .env 파일을 확인하세요.")

# 한 번에 요청할 개수
# 목록이 몇 개인지 모르니, 1000개씩 나눠서 더 이상 안 나올 때까지 반복해서 받습니다
CHUNK = 1000


def fetch_all_tables() -> list[dict]:
    """ECOS 통계표 목록 전체를 1000개씩 나눠 받아서 하나의 리스트로 합칩니다."""
    all_rows = []
    start = 1
    while True:
        end = start + CHUNK - 1
        url = f"https://ecos.bok.or.kr/api/StatisticTableList/{api_key}/json/kr/{start}/{end}"
        data = httpx.get(url, timeout=30).json()

        # 'StatisticTableList'가 없으면 더 받을 데이터가 없거나 오류인 경우 → 반복 종료
        if "StatisticTableList" not in data:
            break

        rows = data["StatisticTableList"]["row"]
        all_rows.extend(rows)

        # 받은 개수가 요청한 개수보다 적으면 마지막 묶음이므로 종료
        if len(rows) < CHUNK:
            break
        start += CHUNK

    return all_rows


def search(rows: list[dict], keyword: str) -> list[dict]:
    """통계표 이름에 keyword가 들어 있고, 실제 조회가 가능한(SRCH_YN == 'Y') 표만 골라냅니다."""
    return [
        r for r in rows
        if keyword in (r.get("STAT_NAME") or "") and r.get("SRCH_YN") == "Y"
    ]


if __name__ == "__main__":
    # 실행할 때 키워드를 직접 넣을 수 있게 했습니다
    # 예) python find_tables.py 금리 대출 연체
    # 키워드를 안 넣으면 기본값으로 아래 세 개를 검색합니다
    keywords = sys.argv[1:] or ["금리", "대출", "연체"]

    rows = fetch_all_tables()
    print(f"전체 통계표 수: {len(rows)}개\n")

    for kw in keywords:
        found = search(rows, kw)
        print(f"===== '{kw}' 검색 결과: {len(found)}개 =====")
        for r in found:
            # 코드 / 주기 / 이름만 간단히 출력
            # 주기: D=일, M=월, Q=분기, A=연 (다른 값이 나오면 그대로 보여줍니다)
            print(f"  {r['STAT_CODE']} | {r['CYCLE']} | {r['STAT_NAME']}")
        print()