"""
test_ecos.py
ECOS 인증키가 정상 동작하는지 확인하는 1회용 테스트 스크립트

- '통계표 목록(StatisticTableList)' API는 통계표 코드 없이 호출할 수 있어서
  키 확인용으로 적당합니다.
- 키를 화면에 출력하지 않도록 주의해서 작성했습니다.
"""

import os

import httpx                     # 외부 API를 호출하는 HTTP 라이브러리
from dotenv import load_dotenv   # .env 파일의 값을 환경변수로 읽어오는 라이브러리

# 1) .env 파일을 읽어서 ECOS_API_KEY 값을 환경변수로 등록
load_dotenv()
api_key = os.getenv("ECOS_API_KEY")

# 키를 못 읽었으면 여기서 멈춤 (.env 파일 이름이나 위치가 틀린 경우)
if not api_key:
    raise SystemExit("ECOS_API_KEY를 찾지 못했습니다. .env 파일을 확인하세요.")

# 2) 요청 주소 만들기
#    형식: /api/서비스명/인증키/응답형식/언어/시작번호/끝번호
#    - json : 응답을 JSON 형식으로 받음
#    - kr   : 한국어
#    - 1/5  : 목록 중 1번부터 5번까지만 받음 (테스트라 조금만)
url = f"https://ecos.bok.or.kr/api/StatisticTableList/{api_key}/json/kr/1/5"

# 3) API 호출 (10초 안에 응답이 없으면 오류)
response = httpx.get(url, timeout=10)
print("HTTP 상태 코드:", response.status_code)  # 200이면 통신 성공

data = response.json()

# 4) 결과 확인
#    성공하면 'StatisticTableList' 안에 'row'(목록)가 들어 있고,
#    키가 틀리는 등 문제가 있으면 'RESULT' 안에 오류 코드와 메시지가 들어 있습니다.
if "StatisticTableList" in data:
    rows = data["StatisticTableList"]["row"]
    print(f"성공! 통계표 {len(rows)}개를 받았습니다.\n")
    for row in rows:
        # 받은 항목의 키(컬럼 이름)를 모두 그대로 출력해서 구조를 눈으로 확인합니다
        print(row)
else:
    # 성공 형식이 아니면 응답 전체를 출력해서 무엇이 왔는지 봅니다 (키는 응답에 포함되지 않음)
    print("응답이 예상과 다릅니다:")
    print(data)