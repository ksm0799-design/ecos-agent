"""
report_data.py 단위 테스트 (계산 계층)
ECOS를 부르지 않도록 fetch_values / latest_month 자리에 가짜 함수를 끼워 넣어 시험합니다.
"""

import pytest

from mcp_server import report_data
from mcp_server.indicators import INDICATORS


# ─────────────────────────────────────────────
# 연월 계산
# ─────────────────────────────────────────────
# parametrize: 같은 테스트를 여러 입력값으로 반복 실행
@pytest.mark.parametrize(
    "yyyymm, months, expected",
    [
        ("202609", -1, "202608"),   # 전월
        ("202601", -1, "202512"),   # 해가 바뀌는 전월
        ("202609", -12, "202509"),  # 전년 동월
        ("202612", 1, "202701"),    # 해가 바뀌는 다음 달
    ],
)
def test_shift_month(yyyymm, months, expected):
    assert report_data.shift_month(yyyymm, months) == expected


@pytest.mark.parametrize("valid", ["202609", "199901", "202612"])
def test_validate_month_accepts_valid(valid):
    report_data.validate_month(valid)   # 예외가 안 나면 통과


@pytest.mark.parametrize("invalid", ["2026-09", "20269", "202613", "202600", "abcdef", ""])
def test_validate_month_rejects_invalid(invalid):
    # pytest.raises: 이 안에서 ValueError가 나야 통과
    with pytest.raises(ValueError):
        report_data.validate_month(invalid)


# ─────────────────────────────────────────────
# 변화 계산 (_change)
# ─────────────────────────────────────────────
def test_change_rate_indicator_uses_percent_point():
    # 비율 지표(기준금리): %p 차이만 있고 증감률은 없어야 함
    result = report_data._change(INDICATORS["base_rate"], 3.25, 3.0, "202608")
    assert result["diff"] == 0.25
    assert result["diff_unit"] == "%p"
    assert "change_rate_pct" not in result


def test_change_amount_indicator_has_rate():
    # 금액 지표(총대출금): 금액 차이와 증감률이 함께 있어야 함 (3일차에 검산한 값)
    result = report_data._change(
        INDICATORS["loan_balance_total"], 2599783.5, 2586899.8, "202608"
    )
    assert result["diff"] == 12883.7
    assert result["change_rate_pct"] == 0.5


def test_change_returns_none_without_previous():
    # 비교할 과거 값이 없으면 None
    assert report_data._change(INDICATORS["base_rate"], 3.0, None, "202509") is None


def test_change_rounds_float_error():
    # 0.7 - 0.8 = -0.10000000000000009 같은 소수점 오차가 정리되는지
    result = report_data._change(INDICATORS["delinquency_corp"], 0.7, 0.8, "202608")
    assert result["diff"] == -0.1


# ─────────────────────────────────────────────
# 스냅샷 / 기준월 (ECOS 대신 가짜 데이터 사용)
# ─────────────────────────────────────────────
def test_get_snapshot_with_fake_data(monkeypatch):
    # report_data 안의 fetch_values를 가짜 함수로 바꿔치기 (테스트가 끝나면 자동 원상복구)
    def fake_fetch_values(stat_code, item_codes, cycle, start, end):
        return [
            {"time": "202509", "value": 2.5},
            {"time": "202608", "value": 3.0},
            {"time": "202609", "value": 3.0},
        ]
    monkeypatch.setattr(report_data, "fetch_values", fake_fetch_values)

    snap = report_data.get_snapshot("base_rate", "202609")
    assert snap["value"] == 3.0
    assert snap["mom"]["diff"] == 0.0      # 전월 대비 동결
    assert snap["yoy"]["diff"] == 0.5      # 전년 동월 대비 0.5%p 상승


def test_get_snapshot_missing_month_sets_error(monkeypatch):
    # 기준월 데이터가 없으면 value는 None, error 메시지가 있어야 함
    monkeypatch.setattr(report_data, "fetch_values", lambda *args: [])
    snap = report_data.get_snapshot("base_rate", "202609")
    assert snap["value"] is None
    assert "error" in snap


def test_get_snapshot_unknown_indicator():
    with pytest.raises(ValueError):
        report_data.get_snapshot("not_exist", "202609")


def test_find_common_base_month_picks_earliest(monkeypatch):
    # 지표별 최신 월이 다를 때 가장 이른 달을 기준월로 골라야 함
    latest = {ind_id: "202611" for ind_id in INDICATORS}
    latest["delinquency_corp"] = "202609"
    monkeypatch.setattr(report_data, "latest_month", lambda ind_id, lookback_months=24: latest[ind_id])

    result = report_data.find_common_base_month()
    assert result["base_month"] == "202609"


def test_find_common_base_month_reports_missing(monkeypatch):
    # 최근 데이터가 아예 없는 지표가 있으면 error를 돌려줘야 함
    monkeypatch.setattr(report_data, "latest_month", lambda ind_id, lookback_months=24: None)
    result = report_data.find_common_base_month()
    assert "error" in result