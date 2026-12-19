"""
ecos_client.py
한국은행 ECOS Open API 호출을 담당하는 모듈 (통신 계층)

역할을 나눈 이유:
- MCP 서버(server.py)는 "어떤 도구를 제공할지"에만 집중하고,
  "ECOS와 어떻게 통신하는지"는 이 파일이 전담합니다.
- 나중에 API 주소나 오류 처리 방식이 바뀌어도 이 파일만 고치면 됩니다.
"""

import os

import httpx
from dotenv import load_dotenv

# .env 파일에서 ECOS_API_KEY를 읽어옵니다
load_dotenv()

# ECOS API 기본 주소
BASE_URL = "https://ecos.bok.or.kr/api"

# ECOS가 "조회 결과가 없음"을 알릴 때 쓰는 코드
# (실제 응답에서 확인: {'RESULT': {'CODE': 'INFO-200', 'MESSAGE': '해당하는 데이터가 없습니다.'}})
NO_DATA_CODE = "INFO-200"


def _get_api_key() -> str:
    """환경변수에서 ECOS 키를 꺼냅니다. 없으면 바로 오류를 내서 원인을 알기 쉽게 합니다."""
    key = os.getenv("ECOS_API_KEY")
    if not key:
        raise RuntimeError("ECOS_API_KEY가 설정되지 않았습니다. .env 파일을 확인하세요.")
    return key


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
    response = httpx.get(url, timeout=30)
    response.raise_for_status()  # HTTP 오류(404, 500 등)면 여기서 예외 발생
    data = response.json()

    # 정상: 'StatisticSearch' 안에 'row'가 있음
    if "StatisticSearch" in data:
        return data["StatisticSearch"]["row"]

    # 'RESULT'로 온 경우 → 코드를 보고 구분
    result = data.get("RESULT", {})
    if result.get("CODE") == NO_DATA_CODE:
        # 데이터가 없는 건 오류가 아니라 '결과 0건'으로 취급합니다
        # (아직 공표 전인 달을 조회하는 경우 등. 에이전트가 판단할 수 있게 빈 리스트로 돌려줌)
        return []

    # 그 밖의 경우(키 오류, 코드 오류 등)는 원인을 알 수 있게 응답 그대로 예외로 올립니다
    raise RuntimeError(f"ECOS API 오류: {data}")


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