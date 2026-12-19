"""
ecos_client.py 단위 테스트 (통신 계층, 오류 처리)
httpx.get을 가짜 함수로 바꿔서 네트워크 장애·키 오류 상황을 흉내 냅니다.
(실제 ECOS를 부르지 않으므로 인터넷 없이도, 비용 없이 돌아갑니다)
"""

import httpx
import pytest

from mcp_server import ecos_client

FAKE_KEY = "SECRETKEY123"
FAKE_URL = f"https://ecos.bok.or.kr/api/StatisticSearch/{FAKE_KEY}/json/kr/1/10"


def _response(status: int, body: dict | None = None) -> httpx.Response:
    """가짜 HTTP 응답을 만듭니다. (raise_for_status가 동작하려면 request 정보가 필요)"""
    return httpx.Response(status, json=body or {}, request=httpx.Request("GET", FAKE_URL))


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    """모든 테스트 공통 준비 (autouse=True: 각 테스트 전에 자동 실행)
    - 가짜 키를 환경변수로 설정
    - 재시도 대기(time.sleep)를 건너뛰어 테스트가 바로 끝나게 함
    """
    monkeypatch.setenv("ECOS_API_KEY", FAKE_KEY)
    monkeypatch.setattr(ecos_client.time, "sleep", lambda seconds: None)


def test_retry_then_success(monkeypatch):
    # 처음 두 번은 연결 실패, 세 번째에 성공 → 재시도 끝에 결과를 받아야 함
    calls = {"count": 0}

    def fake_get(url, timeout):
        calls["count"] += 1
        if calls["count"] < 3:
            raise httpx.ConnectError(f"connection failed: {url}")
        return _response(200, {"StatisticSearch": {"row": [{"TIME": "202609", "DATA_VALUE": "3.0"}]}})

    monkeypatch.setattr(ecos_client.httpx, "get", fake_get)
    rows = ecos_client.fetch_series("722Y001", ("0101000",), "M", "202609", "202609")
    assert calls["count"] == 3
    assert rows[0]["DATA_VALUE"] == "3.0"


def test_all_retries_fail_and_key_is_masked(monkeypatch):
    # 계속 실패하면 최대 횟수만큼만 시도하고, 오류 메시지에 키가 노출되지 않아야 함
    calls = {"count": 0}

    def fake_get(url, timeout):
        calls["count"] += 1
        raise httpx.ConnectError(f"connection failed: {url}")   # 메시지에 키가 담긴 URL이 들어감

    monkeypatch.setattr(ecos_client.httpx, "get", fake_get)
    with pytest.raises(RuntimeError) as exc_info:
        ecos_client.fetch_series("722Y001", ("0101000",), "M", "202609", "202609")

    message = str(exc_info.value)
    assert calls["count"] == ecos_client.MAX_ATTEMPTS
    assert FAKE_KEY not in message   # 키는 노출되면 안 되고
    assert "***" in message          # 가림 표시가 있어야 함


def test_client_error_is_not_retried(monkeypatch):
    # 4xx는 다시 보내도 결과가 같으므로 한 번만 시도하고 바로 EcosApiError
    calls = {"count": 0}

    def fake_get(url, timeout):
        calls["count"] += 1
        return _response(400)

    monkeypatch.setattr(ecos_client.httpx, "get", fake_get)
    with pytest.raises(ecos_client.EcosApiError):
        ecos_client.fetch_series("722Y001", ("0101000",), "M", "202609", "202609")
    assert calls["count"] == 1


def test_no_data_returns_empty_list(monkeypatch):
    # INFO-200(데이터 없음)은 오류가 아니라 빈 결과
    monkeypatch.setattr(
        ecos_client.httpx, "get",
        lambda url, timeout: _response(200, {"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}}),
    )
    assert ecos_client.fetch_series("722Y001", ("0101000",), "M", "203001", "203001") == []


def test_invalid_key_raises_without_retry(monkeypatch):
    # INFO-100(인증키 오류, 실제 응답에서 확인한 코드)은 재시도 없이 EcosApiError
    calls = {"count": 0}

    def fake_get(url, timeout):
        calls["count"] += 1
        return _response(200, {"RESULT": {"CODE": "INFO-100", "MESSAGE": "인증키가 유효하지 않습니다."}})

    monkeypatch.setattr(ecos_client.httpx, "get", fake_get)
    with pytest.raises(ecos_client.EcosApiError):
        ecos_client.fetch_series("722Y001", ("0101000",), "M", "202609", "202609")
    assert calls["count"] == 1


def test_fetch_values_converts_and_sorts(monkeypatch):
    # 문자열 값을 숫자로 바꾸고, 빈 값은 빼고, 시점 순으로 정렬하는지
    rows = [
        {"TIME": "202609", "DATA_VALUE": "3.0"},
        {"TIME": "202607", "DATA_VALUE": "2.75"},
        {"TIME": "202608", "DATA_VALUE": ""},       # 빈 값 → 제외
    ]
    monkeypatch.setattr(ecos_client, "fetch_series", lambda *args: rows)
    assert ecos_client.fetch_values("722Y001", ("0101000",), "M", "202607", "202609") == [
        {"time": "202607", "value": 2.75},
        {"time": "202609", "value": 3.0},
    ]