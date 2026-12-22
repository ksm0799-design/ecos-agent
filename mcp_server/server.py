"""
server.py
ECOS 금융지표 보고서 에이전트가 사용할 MCP 서버 (도구 계층)

이 파일은 "에이전트에게 어떤 도구를 보여줄지"만 담당합니다.
- 실제 계산은 report_data.py, ECOS 통신은 ecos_client.py가 합니다.
- 각 도구의 docstring은 LLM이 읽고 "언제, 어떻게 쓸지" 판단하는 설명서라
  입력 형식과 반환 내용을 구체적으로 적었습니다.

오류 처리 (6일차 추가):
- 도구 안에서 예외가 나도 서버를 멈추지 않고, {"error", "error_type"} 형태로 돌려줍니다.
  - invalid_input : 입력이 잘못됨 (없는 지표 id, 잘못된 월 형식) → LLM이 고쳐서 다시 호출 가능
  - upstream_error: ECOS 장애나 키 오류 등 → 호출한 쪽에서 중단 여부를 판단
"""

import logging
import os
import sys
from pathlib import Path

from mcp.server import MCPServer

# 이 파일은 'mcp run mcp_server/server.py'처럼 파일 경로로 직접 실행됩니다.
# 이때 파이썬은 프로젝트 폴더(ecos-agent)를 import 경로에 넣어주지 않으므로,
# 'from mcp_server import ...' 형태의 불러오기가 되도록 프로젝트 폴더를 직접 추가합니다.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 경로를 추가한 '다음에' 불러와야 하므로 위치가 여기여야 합니다
from mcp_server import report_data             # noqa: E402
from mcp_server.indicators import INDICATORS   # noqa: E402

# 서버 로그는 표준 오류(stderr)로 출력됩니다 (표준 출력은 MCP 통신 전용)
logging.basicConfig(level=logging.INFO)
# httpx와 그 하위 라이브러리(httpcore)는 INFO 단계에서 '요청 주소 전체'를 로그로 남깁니다.
# ECOS는 API 키가 주소 경로에 들어가므로, 이대로 두면 키가 로그에 그대로 노출됩니다.
# 그래서 이 두 라이브러리는 경고(WARNING) 이상만 기록하도록 낮춥니다.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

mcp = MCPServer("ecos-report-server")


def _safe_call(func, *args) -> dict:
    """도구 함수를 실행하고, 예외가 나면 오류 정보를 담은 dict로 바꿔서 돌려줍니다."""
    try:
        return func(*args)
    except ValueError as e:
        # 입력값 문제: 메시지에 '사용 가능한 id' 등 고칠 방법이 들어 있음
        return {"error": str(e), "error_type": "invalid_input"}
    except Exception as e:
        # 그 밖의 문제(ECOS 장애, 키 오류 등): 서버 로그에 기록하고 오류 정보 반환
        # (ecos_client에서 이미 API 키를 가린 메시지라 그대로 내보내도 안전)
        logger.error("도구 실행 오류: %s", e)
        return {"error": str(e), "error_type": "upstream_error"}


@mcp.tool()
def list_indicators() -> list[dict]:
    """보고서에 사용할 수 있는 지표 목록을 돌려줍니다.

    다른 도구를 쓰기 전에 먼저 호출해서 indicator_id 값을 확인하세요.
    각 항목: indicator_id, 이름, 그룹(기준금리/대출금리/대출잔액/연체율), 단위,
    종류(rate=비율 지표로 변화는 %p, amount=금액 지표로 변화는 증감률 %)
    """
    return [
        {
            "indicator_id": ind.id,
            "name": ind.name,
            "group": ind.group,
            "unit": ind.unit,
            "kind": ind.kind,
        }
        for ind in INDICATORS.values()
    ]


@mcp.tool()
def find_common_base_month() -> dict:
    """모든 지표가 공통으로 데이터를 가진 가장 최근 달(보고서 기준월)을 찾습니다.

    지표마다 공표 시점이 달라서, 보고서는 이 기준월 하나로 통일해 작성해야 합니다.
    반환: base_month('YYYYMM'), latest_by_indicator(지표별 최신 공표 월)
    오류 시: error, error_type
    """
    return _safe_call(report_data.find_common_base_month)


@mcp.tool()
def get_indicator_snapshot(indicator_id: str, base_month: str) -> dict:
    """기준월의 지표 값과 전월 대비(mom), 전년 동월 대비(yoy) 변화를 돌려줍니다.

    보고서 서술에 쓰는 숫자는 반드시 이 도구의 결과를 그대로 사용하세요. 직접 계산하지 마세요.
    - rate 지표: diff를 %p 변화로 서술 (예: 0.25%p 상승)
    - amount 지표: diff(금액)와 change_rate_pct(증감률 %)로 서술
    - mom 또는 yoy가 null이면 비교할 과거 데이터가 없다는 뜻입니다.
    - error_type이 invalid_input이면 메시지를 보고 입력을 고쳐 다시 호출하세요.

    Args:
        indicator_id: list_indicators로 확인한 지표 id (예: "base_rate")
        base_month: 기준월 'YYYYMM' 형식 (예: "202609")
    """
    return _safe_call(report_data.get_snapshot, indicator_id, base_month)


@mcp.tool()
def get_indicator_series(indicator_id: str, start: str, end: str) -> dict:
    """지표의 월별 시계열을 돌려줍니다. 최근 몇 개월의 흐름(추세)을 설명할 때 사용합니다.

    Args:
        indicator_id: list_indicators로 확인한 지표 id
        start: 시작 월 'YYYYMM' (예: "202601")
        end: 종료 월 'YYYYMM' (예: "202609")
    """
    return _safe_call(report_data.get_series, indicator_id, start, end)


@mcp.tool()
def calc_change_rate(previous: float, current: float) -> dict:
    """임의의 두 값 사이의 증감폭과 증감률(%)을 계산합니다.

    기준월 비교는 get_indicator_snapshot이 이미 계산해 주므로,
    그 밖의 특별한 비교가 필요할 때만 사용하세요.

    Args:
        previous: 비교 기준 값
        current: 비교 대상 값
    """
    if previous == 0:
        return {
            "error": "기준값(previous)이 0이라 증감률을 계산할 수 없습니다.",
            "error_type": "invalid_input",
            "previous": previous,
            "current": current,
        }
    diff = current - previous
    return {
        "previous": previous,
        "current": current,
        "diff": round(diff, 4),
        "change_rate_pct": round(diff / abs(previous) * 100, 2),
    }


# ─────────────────────────────────────────────
# 직접 실행할 때의 진입점
# ─────────────────────────────────────────────
# 실행 방법
#   python -m mcp_server.server        → stdio 방식 (에이전트가 하위 프로세스로 띄울 때와 같은 방식)
#   python -m mcp_server.server http   → HTTP 서비스로 실행 (기본 주소 http://127.0.0.1:8000/mcp)
#
# 참고: 'mcp run mcp_server/server.py'로 실행하면 이 블록은 실행되지 않고,
#       mcp 명령어가 파일 안의 mcp 객체를 찾아서 stdio로 띄웁니다. (기존 방식 그대로 동작)
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "http":
        mcp.run(
            transport="streamable-http",
            # 환경변수로 바꿀 수 있게 하고, 없으면 공식 기본값 사용
            # (Docker에서는 컨테이너 밖에서 접속할 수 있도록 MCP_HOST를 0.0.0.0으로 바꿀 예정)
            host=os.getenv("MCP_HOST", "127.0.0.1"),
            port=int(os.getenv("MCP_PORT", "8000")),
        )
    else:
        mcp.run()  # 인자가 없으면 stdio