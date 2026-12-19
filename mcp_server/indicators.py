"""
indicators.py
보고서에 사용하는 ECOS 지표 정의 (설정 계층)

- 통계표 코드, 항목 코드, 단위를 코드 곳곳에 흩어 쓰지 않고 이 파일 한곳에서 관리합니다.
- 지표를 추가하거나 바꾸고 싶으면 이 파일의 목록만 고치면 됩니다.
- 단위와 항목 구조는 list_items.py, check_delinquency.py 실행 결과로 확인한 값입니다.
"""

from dataclasses import dataclass


# frozen=True: 한 번 만든 지표 정의는 실행 중에 실수로 바뀌지 않도록 고정합니다
@dataclass(frozen=True)
class Indicator:
    id: str                     # 코드 안에서 부르는 영문 이름 (MCP 도구 입력값으로도 사용)
    name: str                   # 보고서에 표시할 한글 이름
    group: str                  # 보고서 안에서 묶는 단위 (기준금리 / 대출금리 / 대출잔액 / 연체율)
    stat_code: str              # ECOS 통계표 코드
    item_codes: tuple[str, ...] # ECOS 항목 코드 묶음 (표가 2차원이면 2개)
    unit: str                   # 단위
    kind: str                   # "rate"   = 비율 지표 → 변화는 %p(차이)로 표현
                                # "amount" = 금액 지표 → 변화는 %(증감률)로 표현


# 보고서에 쓰는 지표 목록 (4개 통계표, 7개 항목)
# 주의: 항목이 1개여도 튜플이 되도록 ("코드",) 처럼 쉼표를 꼭 붙입니다
_INDICATOR_LIST = [
    # 1. 기준금리
    Indicator("base_rate", "한국은행 기준금리", "기준금리",
              "722Y001", ("0101000",), "연%", "rate"),

    # 2. 예금은행 대출금리 (신규취급액 기준)
    Indicator("loan_rate_avg", "대출금리(평균)", "대출금리",
              "121Y006", ("BECBLA01",), "연%", "rate"),
    Indicator("loan_rate_corp", "대출금리(기업)", "대출금리",
              "121Y006", ("BECBLA02",), "연%", "rate"),
    Indicator("loan_rate_household", "대출금리(가계)", "대출금리",
              "121Y006", ("BECBLA03",), "연%", "rate"),

    # 3. 예금은행 대출금 (말잔)
    Indicator("loan_balance_total", "예금은행 총대출금", "대출잔액",
              "104Y016", ("BDCA1",), "십억원", "amount"),

    # 4. 은행대출금 연체율 (1개월 이상)
    #    이 표는 '대출 종류(항목1) × 은행 종류(항목2)' 2차원 구조입니다.
    #    은행 종류는 AB(은행전체)로 고정하고, 대출 종류만 기업/가계로 나눕니다.
    Indicator("delinquency_corp", "연체율(기업)", "연체율",
              "901Y124", ("MO3AA", "AB"), "%", "rate"),
    Indicator("delinquency_household", "연체율(가계)", "연체율",
              "901Y124", ("MO3AB", "AB"), "%", "rate"),
]

# id로 바로 찾을 수 있게 딕셔너리로도 만들어 둡니다
# 예) INDICATORS["base_rate"] → 기준금리 Indicator
INDICATORS: dict[str, Indicator] = {ind.id: ind for ind in _INDICATOR_LIST}


# ─────────────────────────────────────────────
# 테스트: 7개 지표를 모두 조회해서 정상인지, 최신 시점이 언제인지 확인
# ─────────────────────────────────────────────
if __name__ == "__main__":
    from mcp_server.ecos_client import fetch_values

    for ind in INDICATORS.values():
        values = fetch_values(ind.stat_code, ind.item_codes, "M", "202601", "202611")

        if values:
            latest = values[-1]  # 정렬돼 있으니 마지막이 가장 최신
            print(f"{ind.id:<24} {len(values):>2}개월 | 최신 {latest['time']} = {latest['value']} {ind.unit}")
        else:
            print(f"{ind.id:<24} 데이터 없음")