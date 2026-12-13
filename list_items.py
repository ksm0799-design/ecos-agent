"""
list_items.py
선택한 통계표 안에 어떤 '항목(ITEM)'들이 있는지 출력합니다.
- 통계표 하나에 여러 항목이 들어 있습니다 (예: 대출금리 표 안에 가계대출 금리, 기업대출 금리 등)
- 데이터를 조회하려면 통계표 코드 + 항목 코드가 함께 필요해서, 항목 코드를 고르기 위해 실행합니다
"""

import os

import httpx
from dotenv import load_dotenv

load_dotenv()
api_key = os.getenv("ECOS_API_KEY")
if not api_key:
    raise SystemExit("ECOS_API_KEY를 찾지 못했습니다. .env 파일을 확인하세요.")

# 보고서에 쓰기로 한 통계표 4개
TABLES = {
    "722Y001": "한국은행 기준금리 및 여수신금리",
    "121Y006": "예금은행 대출금리(신규취급액 기준)",
    "104Y016": "예금은행 대출금(말잔)",
    "901Y124": "은행대출금 연체율(1개월 이상)",
}

for stat_code, stat_name in TABLES.items():
    # 통계 세부항목 목록(StatisticItemList) API
    # 형식: /api/StatisticItemList/인증키/json/kr/시작번호/끝번호/통계표코드
    url = (
        f"https://ecos.bok.or.kr/api/StatisticItemList/"
        f"{api_key}/json/kr/1/1000/{stat_code}"
    )
    data = httpx.get(url, timeout=30).json()

    print(f"===== {stat_code} | {stat_name} =====")

    # 성공 형식이 아니면 응답을 그대로 보여주고 다음 표로 넘어감
    if "StatisticItemList" not in data:
        print("  응답이 예상과 다릅니다:", data, "\n")
        continue

    rows = data["StatisticItemList"]["row"]

    # 첫 번째 항목은 원본 그대로 출력해서, 어떤 정보(컬럼)가 들어 있는지 눈으로 확인합니다
    print("  [원본 구조 예시]", rows[0])

    # 나머지는 보기 쉽게 필요한 값만 출력
    # .get()을 쓴 이유: 혹시 어떤 컬럼이 없어도 오류 없이 None으로 표시되게 하려고
    for r in rows:
        print(
            f"  {r.get('ITEM_CODE')} | {r.get('CYCLE')} | "
            f"{r.get('ITEM_NAME')} | {r.get('START_TIME')}~{r.get('END_TIME')}"
        )
    print()