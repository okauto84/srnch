# 새꿈이

새로남교회 유년부 새꿈이를 관리하는 홈페이지입니다.

기준 연도의 학생과 선생님 정보를 보고, 반을 나누고, 운영단을 함께 관리합니다.

- **조직도:** 부·학년·반 학생과 운영단을 트리로 봅니다.
- **반 현황:** 학생을 반에 배치하고 반별 구성을 봅니다.
- **교사정보:** 담임과 운영단 정보를 저장하고 조회합니다.
- **검색:** 학생과 교사 정보를 통합 챗봇과 검색어로 찾습니다.
- **ADMIN:** 외부 회원 데이터를 불러와 맞춥니다.

## 실행

Python 3.11 이상이 필요합니다.

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
streamlit run index.py
```

접속 정보는 Streamlit Secrets에 둡니다. `SUPABASE_PROJECT`, `SUPABASE_KEY`, `ADMIN_PW`, `openai_api_key`와 회원 수집에 쓰는 주소·계정 값입니다. 비밀 값은 코드와 Git에 넣지 않습니다.
