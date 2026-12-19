"""
report_data.py
보고서용 수치를 계산하는 모듈 (계산 계층)

설계 원칙: "계산은 코드가, 글쓰기는 LLM이"
- LLM은 숫자 계산이나 비교에서 실수하기 쉽습니다.
- 그래서 전월 대비, 전년 동월 대비 같은 수치는 여기서 정확하게 계산하고,
  LLM에는 계산이 끝난 값만 넘겨 서술을 쓰게 합니다.
- 이렇게 하면 나중에 "서술 속 숫자가 이 모듈의 결과와 같은지"를 코드로 검증할 수 있습니다.
"""

from datetime import date

from mcp_server.ecos_client import fetch_values
from mcp_server.indicators import INDICATORS, Indicator


# ─────────────────────────────────────────────
# 날짜(연월) 계산 도우미
# ─────────────────────────────────────────────
def validate_month(yyyymm: str) -> None:
    """'YYYYMM' 형식(예: '202609')인지 확인합니다. 아니면 ValueError로 이유를 알려줍니다.

    LLM이 '2026-09', '9월' 같은 형식으로 넣을 수 있어서,
    잘못된 형식이 계산 단계까지 내려가 엉뚱한 오류를 내기 전에 입구에서 막습니다.
    """
    if not (isinstance(yyyymm, str) and len(yyyymm) == 6 and yyyymm.isdigit()
            and 1 <= int(yyyymm[4:]) <= 12):
        raise ValueError(f"월 형식이 잘못되었습니다: '{yyyymm}'. 'YYYYMM' 형식(예: '202609')으로 입력하세요.")


def shift_month(yyyymm: str, months: int) -> str:
    """'YYYYMM' 형식의 연월을 months만큼 앞뒤로 이동합니다.

    예) shift_month("202609", -1)  → "202608"  (전월)
        shift_month("202601", -1)  → "202512"  (해가 바뀌는 경우도 처리)
        shift_month("202609", -12) → "202509"  (전년 동월)
    """
    year = int(yyyymm[:4])
    month = int(yyyymm[4:])
    # 연월을 '0년 1월부터 몇 번째 달인지'로 바꿔서 더한 뒤, 다시 연월로 되돌립니다
    total = year * 12 + (month - 1) + months
    return f"{total // 12:04d}{total % 12 + 1:02d}"


def _current_month() -> str:
    """오늘 날짜 기준 'YYYYMM'을 돌려줍니다."""
    return date.today().strftime("%Y%m")


def get_indicator(indicator_id: str) -> Indicator:
    """id로 지표 정의를 찾습니다. 없는 id면 사용 가능한 목록을 알려주며 오류를 냅니다.
    (에이전트가 잘못된 id를 넣었을 때 스스로 고칠 수 있도록 목록을 함께 줍니다)
    """
    if indicator_id not in INDICATORS:
        raise ValueError(
            f"알 수 없는 지표 id: '{indicator_id}'. 사용 가능한 id: {list(INDICATORS)}"
        )
    return INDICATORS[indicator_id]


# ─────────────────────────────────────────────
# 기준월 찾기
# ─────────────────────────────────────────────
def latest_month(indicator_id: str, lookback_months: int = 24) -> str | None:
    """한 지표의 가장 최근 공표 월을 찾습니다.

    오늘부터 lookback_months개월 전까지 조회해서, 데이터가 있는 마지막 달을 돌려줍니다.
    그 기간에 데이터가 하나도 없으면 None.
    """
    ind = get_indicator(indicator_id)
    end = _current_month()
    start = shift_month(end, -lookback_months)
    values = fetch_values(ind.stat_code, ind.item_codes, "M", start, end)
    return values[-1]["time"] if values else None


def find_common_base_month() -> dict:
    """모든 지표가 공통으로 데이터를 가진 가장 최근 달(=보고서 기준월)을 찾습니다.

    방법: 지표별 최신 월을 구한 뒤 그중 가장 이른 달을 고릅니다.
    예) 기준금리 202611, 대출금리 202610, 연체율 202609 → 기준월 202609
    """
    latest = {ind_id: latest_month(ind_id) for ind_id in INDICATORS}

    # 최근 2년 안에 데이터가 아예 없는 지표가 있으면 기준월을 정할 수 없으므로 알려줍니다
    missing = [ind_id for ind_id, month in latest.items() if month is None]
    if missing:
        return {
            "error": f"최근 데이터가 없는 지표가 있습니다: {missing}",
            "latest_by_indicator": latest,
        }

    return {
        "base_month": min(latest.values()),  # 'YYYYMM' 문자열은 크기 비교가 날짜 순서와 같습니다
        "latest_by_indicator": latest,        # 판단 근거도 함께 돌려줍니다
    }


# ─────────────────────────────────────────────
# 기준월 스냅샷 (보고서 한 줄에 들어갈 수치 세트)
# ─────────────────────────────────────────────
def _change(ind: Indicator, current: float | None, previous: float | None, compare_month: str) -> dict | None:
    """두 시점의 변화를 지표 종류에 맞게 계산합니다.

    - 비율 지표(rate, 예: 금리·연체율): 차이를 %p로 표현 → diff만 의미 있음
    - 금액 지표(amount, 예: 대출잔액): 차이(금액)와 증감률(%)을 함께 표현
    비교할 값이 없으면 None (예: 연체율은 2023년 12월부터라 그 이전 비교 불가)
    """
    if current is None or previous is None:
        return None

    # 소수점 계산 오차를 정리하기 위해 반올림 (예: 0.7 - 0.8 = -0.10000000000000009 → -0.1)
    diff = round(current - previous, 4)
    result = {"compare_month": compare_month, "previous": previous, "diff": diff}

    if ind.kind == "rate":
        result["diff_unit"] = "%p"
    else:
        result["diff_unit"] = ind.unit
        result["change_rate_pct"] = (
            round(diff / abs(previous) * 100, 2) if previous != 0 else None
        )
    return result


def get_snapshot(indicator_id: str, base_month: str) -> dict:
    """기준월의 값과 전월 대비, 전년 동월 대비 변화를 한 번에 계산합니다.

    API는 한 번만 호출합니다 (기준월 12개월 전 ~ 기준월 구간을 한꺼번에 받음).
    """
    validate_month(base_month)
    ind = get_indicator(indicator_id)
    values = fetch_values(
        ind.stat_code, ind.item_codes, "M", shift_month(base_month, -12), base_month
    )
    # 시점으로 바로 찾을 수 있게 딕셔너리로 변환: {"202609": 0.7, "202608": 0.8, ...}
    by_time = {v["time"]: v["value"] for v in values}

    current = by_time.get(base_month)
    prev_month = shift_month(base_month, -1)
    yoy_month = shift_month(base_month, -12)

    snapshot = {
        "indicator_id": ind.id,
        "name": ind.name,
        "group": ind.group,
        "unit": ind.unit,
        "kind": ind.kind,
        "base_month": base_month,
        "value": current,
        "mom": _change(ind, current, by_time.get(prev_month), prev_month),  # 전월 대비
        "yoy": _change(ind, current, by_time.get(yoy_month), yoy_month),    # 전년 동월 대비
    }
    if current is None:
        snapshot["error"] = f"{base_month}에 공표된 데이터가 없습니다."
    return snapshot


def get_series(indicator_id: str, start: str, end: str) -> dict:
    """한 지표의 월별 시계열을 돌려줍니다. (추세 설명용)"""
    validate_month(start)                 # ← 이 두 줄 추가
    validate_month(end)
    ind = get_indicator(indicator_id)
    values = fetch_values(ind.stat_code, ind.item_codes, "M", start, end)
    return {"indicator_id": ind.id, "name": ind.name, "unit": ind.unit, "values": values}


# ─────────────────────────────────────────────
# 테스트
# ─────────────────────────────────────────────
if __name__ == "__main__":
    import json

    # 1) 날짜 계산 확인 (해 넘김 포함)
    assert shift_month("202601", -1) == "202512"
    assert shift_month("202609", -12) == "202509"
    print("shift_month 테스트 통과")

    # 2) 공통 기준월 찾기
    base = find_common_base_month()
    print("\n[기준월]", json.dumps(base, ensure_ascii=False, indent=2))

    # 3) 기준월 스냅샷: 금리 지표 1개, 금액 지표 1개만 예시로 확인
    if "base_month" in base:
        for ind_id in ["base_rate", "loan_balance_total"]:
            snap = get_snapshot(ind_id, base["base_month"])
            print(f"\n[{ind_id}]", json.dumps(snap, ensure_ascii=False, indent=2))