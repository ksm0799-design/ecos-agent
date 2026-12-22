# ─────────────────────────────────────────────
# ECOS MCP 서버 이미지
# ─────────────────────────────────────────────

# 1) 바탕 이미지: 파이썬 3.14가 설치된 가벼운(slim) 리눅스
#    개발 환경(Python 3.14.7)과 같은 3.14 계열로 맞춥니다
FROM python:3.14-slim

# 2) 파이썬 실행 설정
#    PYTHONDONTWRITEBYTECODE=1 : 컨테이너 안에 .pyc 캐시 파일을 만들지 않음
#    PYTHONUNBUFFERED=1        : 로그를 모아두지 않고 바로 출력 (docker 로그에 즉시 보이도록)
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# 3) 컨테이너 안의 작업 폴더
WORKDIR /app

# 4) 라이브러리 설치
#    코드보다 먼저 복사·설치하는 이유: Docker는 단계별로 결과를 저장(캐시)해서,
#    코드만 바뀌었을 때는 이 오래 걸리는 설치 단계를 다시 하지 않습니다
COPY requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt

# 5) MCP 서버 코드만 복사 (에이전트, 테스트, 평가 코드는 서버에 필요 없음)
COPY mcp_server/ mcp_server/

# 6) 보안: 관리자(root)가 아닌 일반 사용자로 실행
#    서버에 문제가 생겨도 컨테이너 안에서 할 수 있는 일을 최소한으로 제한하기 위해
RUN useradd --create-home appuser
USER appuser

# 7) 컨테이너 밖에서 접속할 수 있도록 모든 주소(0.0.0.0)에서 대기
#    (127.0.0.1이면 컨테이너 자기 자신만 접속할 수 있어서 밖에서 연결이 안 됨)
ENV MCP_HOST=0.0.0.0 \
    MCP_PORT=8000
EXPOSE 8000

# 8) 컨테이너가 시작될 때 실행할 명령: HTTP 모드로 MCP 서버 실행
#    API 키는 이미지에 넣지 않고, 컨테이너를 실행할 때 환경변수로 넘겨받습니다
CMD ["python", "-m", "mcp_server.server", "http"]