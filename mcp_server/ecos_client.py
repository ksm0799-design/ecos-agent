"""
ecos_client.py
한국은행 ECOS Open API 호출을 담당하는 모듈 (통신 계층)

역할을 나눈 이유:
- MCP 서버(server.py)는 "어떤 도구를 제공할지"에만 집중하고,
  "ECOS와 어떻게 통신하는지"는 이 파일이 전담합니다.
- 나중에 API 주소나 오류 처리 방식이 바뀌어도 이 파일만 고치면 됩니다.

오류 처리 원칙 (6일차 추가):
- 일시적 장애(네트워크, 타임아웃, 서버 5xx) → 간격을 늘려가며 자동 재시도
- 재시도해도 소용없는 오류(4xx, ECOS 오류 코드) → 바로 예외
- 오류 메시지에 API 키가 섞이지 않도록 가림 처리
- 출력은 print 대신 logging 사용
  (MCP 서버는 표준 출력으로 통신하므로, print가 섞이면 프로토콜이 깨질 수 있음)
"""

import logging
import os
import time

import httpx
from dotenv import load_dotenv

# .env 파일에서 ECOS_API_KEY를 읽어옵니다
load_dotenv()

# 이 모듈 전용 로거 (기본 설정이면 표준 오류(stderr)로 출력되어 MCP 통신과 섞이지 않습니다)
logger = logging.getLogger(__name__)

# ECOS API 기본 주소
BASE_URL = "https://ecos.bok.or.kr/api"

# ECOS가 "조회 결과가 없음"을 알릴 때 쓰는 코드
# (실제 응답에서 확인: {'RESULT': {'CODE': 'INFO-200', 'MESSAGE': '해당하는 데이터가 없습니다.'}})
NO_DATA_CODE = "INFO-200"

# 재시도 설정
MAX_ATTEMPTS = 3            # 최대 시도 횟수 (처음 1번 + 재시도 2번)
RETRY_BASE_SECONDS = 1.0    # 첫 재시도 전 대기 시간. 이후 2배씩 늘어남 (1초 → 2초)


class EcosApiError(RuntimeError):
    """ECOS가 오류 코드를 돌려준 경우 (키 오류, 잘못된 코드 등). 재시도해도 해결되지 않는 오류입니다."""


def _get_api_key() -> str:
    """환경변수에서 ECOS 키를 꺼냅니다. 없으면 바로 오류를 내서 원인을 알기 쉽게 합니다."""
    key = os.getenv("ECOS_API_KEY")
    if not key:
        raise RuntimeError("ECOS_API_KEY가 설정되지 않았습니다. .env 파일을 확인하세요.")
    return key


def _mask_key(text: str) -> str:
    """오류 메시지 속 API 키를 '***'로 가립니다.

    ECOS는 키가 URL 경로에 들어가서, 네트워크 오류 메시지에 URL이 찍히면 키가 노출됩니다.
    이 메시지가 LLM이나 로그로 넘어가지 않도록 반드시 가린 뒤 내보냅니다.
    """
    key = os.getenv("ECOS_API_KEY")
    return text.replace(key, "***") if key else text


def _request_json(url: str) -> dict:
    """URL을 호출해 JSON을 돌려줍니다. 일시적 장애면 간격을 늘려가며 재시도합니다."""
    last_error: Exception | None = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = httpx.get(url, timeout=30)
            response.raise_for_status()   # 4xx, 5xx면 HTTPStatusError 발생
            return response.json()

        except httpx.HTTPStatusError as e:
            # 4xx(요청 자체가 잘못됨)는 다시 보내도 결과가 같으므로 재시도하지 않음
            if e.response.status_code < 500:
                raise EcosApiError(_mask_key(f"ECOS HTTP 오류 {e.response.status_code}")) from None
            last_error = e   # 5xx(서버 일시 장애)는 재시도 대상

        except httpx.TransportError as e:
            # 타임아웃, 연결 실패 등 네트워크 문제 → 재시도 대상
            last_error = e

        # 마지막 시도가 아니면 잠깐 기다렸다가 다시 시도 (1초 → 2초)
        if attempt < MAX_ATTEMPTS:
            wait = RETRY_BASE_SECONDS * (2 ** (attempt - 1))
            logger.warning(
                "ECOS 요청 실패 (%d/%d회): %s → %.0f초 후 재시도",
                attempt, MAX_ATTEMPTS, _mask_key(str(last_error)), wait,
            )
            time.sleep(wait)

    # 모든 시도가 실패한 경우. 'from None'으로 원래 예외(키가 담긴 URL 포함 가능)를 이어 붙이지 않음
    raise RuntimeError(
        _mask_key(f"ECOS 요청이 {MAX_ATTEMPTS}회 모두 실패했습니다: {last_error}")
    ) from None


def fetch_series(
    stat_code: str,
    item_codes: tuple[str, ...],
    cycle: str,
    start: str,
    end: str,
) -> list[dict]:
    """ECOS 통계 조회(StatisticSearch) API로 한 항목 조합의 시계열 데이터를 가져옵니다.

    Args:
        stat_code:  통계표 코드 (예: "722Y001")
        item_codes: 항목 코드 묶음. 통계표 구조에 따라 1개 또는 여러 개입니다.
                    - 1차원 표 예: ("0101000",)            → 기준금리
                    - 2차원 표 예: ("MO3AA", "AB")         → 기업대출 × 은행전체
                    순서는 ECOS의 항목1, 항목2 … 순서와 같아야 합니다.
        cycle:      주기 (D=일, M=월, Q=분기, A=연)
        start:      시작 시점 (월별이면 "YYYYMM", 예: "202401")
        end:        종료 시점 (예: "202611")

    Returns:
        ECOS가 돌려준 원본 행(row) 리스트. 해당 기간에 데이터가 없으면 빈 리스트.
    """
    # 항목 코드들을 "/"로 이어 붙입니다. 예) ("MO3AA", "AB") → "MO3AA/AB"
    item_path = "/".join(item_codes)

    # URL 형식: /StatisticSearch/키/json/kr/시작번호/끝번호/통계표/주기/시작시점/종료시점/항목코드1/항목코드2...
    url = (
        f"{BASE_URL}/StatisticSearch/{_get_api_key()}/json/kr/1/1000/"
        f"{stat_code}/{cycle}/{start}/{end}/{item_path}"
    )
    data = _request_json(url)

    # 정상: 'StatisticSearch' 안에 'row'가 있음
    if "StatisticSearch" in data:
        return data["StatisticSearch"]["row"]

    # 'RESULT'로 온 경우 → 코드를 보고 구분
    result = data.get("RESULT", {})
    if result.get("CODE") == NO_DATA_CODE:
        # 데이터가 없는 건 오류가 아니라 '결과 0건'으로 취급합니다
        return []

    # 그 밖의 경우(키 오류, 코드 오류 등)는 재시도해도 소용없으므로 바로 알림
    raise EcosApiError(_mask_key(f"ECOS API 오류: {result or data}"))


def fetch_values(
    stat_code: str,
    item_codes: tuple[str, ...],
    cycle: str,
    start: str,
    end: str,
) -> list[dict]:
    """fetch_series()의 원본 응답에서 시점과 값만 뽑아 계산하기 쉬운 형태로 바꿉니다.

    원본은 필드가 많고 값이 문자열('2.5')이라, 아래처럼 정리합니다.
        [{"time": "202601", "value": 2.5}, {"time": "202602", "value": 2.5}, ...]

    Returns:
        시점 오름차순으로 정렬된 리스트. 값이 비어 있는 시점은 제외합니다.
    """
    rows = fetch_series(stat_code, item_codes, cycle, start, end)

    values = []
    for row in rows:
        raw = row.get("DATA_VALUE")
        # 값이 비어 있거나 숫자로 바꿀 수 없는 경우(공표 전 등)는 건너뜁니다
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        values.append({"time": row["TIME"], "value": value})

    # 혹시 순서가 섞여 와도 항상 오래된 시점 → 최신 시점 순서가 되도록 정렬
    values.sort(key=lambda v: v["time"])
    return values


# ─────────────────────────────────────────────
# 이 파일을 직접 실행했을 때만 도는 테스트 코드
# ─────────────────────────────────────────────
if __name__ == "__main__":
    # 1) 1차원 표: 기준금리
    print("기준금리:", fetch_values("722Y001", ("0101000",), "M", "202607", "202611"))

    # 2) 2차원 표: 기업대출 연체율 × 은행전체
    print("기업 연체율:", fetch_values("901Y124", ("MO3AA", "AB"), "M", "202607", "202611"))

    # 3) 데이터 없는 기간: 오류 없이 빈 리스트가 나와야 정상
    print("미래 기간:", fetch_values("901Y124", ("MO3AA", "AB"), "M", "203001", "203003"))