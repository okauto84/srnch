"""검색 탭: 학생·교사 정보를 통합 챗봇과 검색어로 찾는다."""

from __future__ import annotations

import re
from datetime import date

import streamlit as st
from tab11_student import (
    DEFAULT_YEAR,
    YEAR_OPTIONS,
    _as_int,
    _db_client,
    _grid_sort_key,
    _org_div_text,
    _render_chat,
    _secret,
    _supabase_url,
    _teacher_display_name,
)
from tab20_teacher import TEACHER_TYPE_OPTIONS

VISIBLE_ROWS = 8
GRID_ROW_HEIGHT = 35
PAGE_SIZE = 1000

# (DB 컬럼, 표시명, 너비)
STUDENT_COLUMNS = (
    ("id", "id", 70),
    ("name", "이름", 90),
    ("name_distinct", "구분", 56),
    ("gender", "성별", 56),
    ("part", "부", 56),
    ("grade", "학년", 56),
    ("class", "반", 56),
    ("level", "등급", 56),
    ("teacher_name", "담임 선생님", 110),
    ("birth_date", "생년월일", 110),
    ("mobile", "휴대전화", 130),
    ("family", "가족", 220),
    ("jibeon_address", "지번주소", 280),
)
TEACHER_COLUMNS = (
    ("id", "id", 70),
    ("teacher_name", "이름", 110),
    ("part", "부", 56),
    ("grade", "학년", 56),
    ("class", "반", 56),
    ("birth_date", "생년월일", 110),
    ("phone", "휴대전화", 130),
    ("member_type1", "유형1", 100),
    ("member_type2", "유형2", 110),
    ("member_type3", "유형3", 100),
)
LEFT_ALIGNED = {"family", "jibeon_address"}
ORG_FIELDS = ("part", "grade", "class")
DIGIT_FIELDS = {"birth_date", "mobile", "phone"}

_ORG_DIV_RE = re.compile(r"^([0-9]{1,2})-([0-9]{1,2})-([0-9]{1,3})$")
_ORG_UNIT_RE = re.compile(r"^([0-9]+)(부|학년|반)$")
_ORG_UNIT_FIELDS = {"부": "part", "학년": "grade", "반": "class"}
_LEVEL_RE = re.compile(r"^([a-z])등급$")

PRE_PROMPT = """# 역할
저는 어린이를 교육하는 교사로써, 학생 정보와 교사 정보를 함께 보고 한국어로 답변하는 선생님.

# 답변 규칙
- 모든 대화와 후속 질문에서 항상 members(학생 정보)와 teachers(교사 정보) 배열을 함께 참고한다.
- 두 배열은 YEAR_PLACEHOLDER년 기준의 전체 명단이다. 화면의 검색어와 상관없이 전체가 들어 있다.
- 질문이 학생인지 교사인지 드러나지 않아도 두 배열을 모두 확인한다. 한쪽에만 있으면 학생인지 교사인지 밝히고, 양쪽에 있으면 둘 다 답한다.
- 학생과 교사를 연결할 때는 part, grade, class가 같은지 보거나 members의 teacher_name을 본다.
- 학생의 family에 teachers의 teacher_name이 있으면 가족 관계로 볼 수 있다. 동명이인일 수 있으니 이름으로만 맞춘 결과임을 함께 밝힌다.
- 인원과 무관한 설명에만 너의 지식을 보탠다. 사람, 인원, 연락처, 소속, 생년월일, 가족, 주소는 두 배열에 있는 사실만 말한다.
- 현재 데이터 기준으로 친절하게 답변한다.
- 두 배열에 없는 사실은 "데이터에 없습니다"라고 답한다.
- 인원과 조건 검색은 해당 배열의 모든 행을 직접 세고 비교한다. 일부만 보고 추측하지 않는다.
- 한 교사가 여러 역할을 맡으면 teachers에 행이 여러 개다. 교사 수를 물으면 teacher_name 기준으로 한 번만 센다.
- 학생을 지칭할 때는 반드시 `이름구분(부-학년-반)` 형식으로 쓴다. 예: 고승아A(2-1-13)
- 교사를 지칭할 때는 각 행의 label 값을 그대로 쓴다.
- 여러 명이면 그 형식으로 나열한다.
- 오늘 날짜는 TODAY_PLACEHOLDER이다. 나이는 따로 말이 없으면 오늘 기준 만 나이로 계산한다.

# 필드
- 값이 없으면 빈 문자열이다.
- id: 회원 번호
- part, grade, class: 부, 학년, 반 숫자. 예: 2, 2, 11
- birth_date: 생년월일. YYYY-MM-DD

## members (학생 정보)
- name: 학생 이름
- name_distinct: 동명이인 구분 한 글자
- gender: 성별
- level: 등급
- teacher_name: 담임 선생님 이름
- mobile: 휴대전화
- family: 가족 이름 목록
- jibeon_address: 지번주소

## teachers (교사 정보)
- teacher_name: 교사 이름
- phone: 휴대전화
- member_type1: 유형1. 담임, 기섬부, 행정팀, 찬양팀, 새친구팀, 사랑팀, 예배지원팀, 공과팀
- member_type2: 유형2. 팀장, 보조, 총무 같은 역할
- member_type3: 유형3. 담임이 속한 팀 이름. 예: 2-1-A

# members
{members}

# teachers
{teachers}
"""

_STYLE = """
<style>
[data-testid="stChatInput"] textarea {
    min-height: 2rem !important;
    height: 2rem !important;
    padding-top: 0.25rem;
    padding-bottom: 0.25rem;
    line-height: 1.3;
}
[data-testid="stChatMessage"]:has(.member-answer) {
    margin-left: 1.15rem;
}
[data-testid="stChatMessage"]:has(.member-answer) [data-testid="stMarkdown"]:has(.member-answer) {
    display: none;
}
.member-chat-wait {
    position: fixed;
    left: 50%;
    bottom: calc(3.5rem + env(safe-area-inset-bottom));
    transform: translateX(-50%);
    z-index: 1001;
    display: flex;
    align-items: center;
    gap: 0.55rem;
    max-width: calc(100% - 2rem);
    padding: 0.5rem 0.95rem;
    border-radius: 999px;
    background: var(--secondary-background-color);
    color: var(--text-color);
    border: 1px solid rgba(128, 128, 128, 0.35);
    box-shadow: 0 2px 10px rgba(0, 0, 0, 0.12);
    font-size: 0.95rem;
    line-height: 1.3;
}
.member-chat-wait-spin {
    width: 0.95rem;
    height: 0.95rem;
    flex: 0 0 auto;
    border: 2px solid rgba(128, 128, 128, 0.35);
    border-top-color: currentColor;
    border-radius: 50%;
    animation: member-chat-spin 0.8s linear infinite;
}
@keyframes member-chat-spin {
    to { transform: rotate(360deg); }
}
.tree-section {
    margin: 0.15rem 0 0.2rem;
    padding: 0.22rem 0 0;
    border-top: 2px solid rgba(128, 128, 128, 0.55);
    font-size: 1rem;
    font-weight: 700;
    line-height: 1.2;
}
[data-testid="stElementContainer"]:has(.tree-section) {
    margin-bottom: 0.1rem;
}
[data-testid="stElementContainer"]:has(.tree-section) [data-testid="stMarkdownContainer"] {
    margin-bottom: 0;
}
</style>
"""


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _select_all(client, table: str, columns: str, year: int, order: tuple[str, ...]) -> list[dict]:
    """한 번에 받을 수 있는 행 수를 넘어도 끝까지 읽는다."""
    rows: list[dict] = []
    while True:
        query = client.table(table).select(columns).eq("year", year)
        for field in order:
            query = query.order(field)
        page = query.range(len(rows), len(rows) + PAGE_SIZE - 1).execute().data or []
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            return rows


def _teacher_sort_key(row: dict) -> tuple:
    kind = _text(row.get("member_type1"))
    rank = TEACHER_TYPE_OPTIONS.index(kind) if kind in TEACHER_TYPE_OPTIONS else len(TEACHER_TYPE_OPTIONS)
    return (rank, *_grid_sort_key({**row, "name": row.get("teacher_name")}))


@st.cache_data(ttl=30, max_entries=4, show_spinner=False)
def _load_data(year: int) -> tuple[list[dict], list[dict]]:
    """기준 연도의 학생·교사 정보. 학생에는 같은 반 담임 이름을 붙인다."""
    client = _db_client(_supabase_url(_secret("SUPABASE_PROJECT")), _secret("SUPABASE_KEY"))
    student_fields = ",".join(key for key, _label, _width in STUDENT_COLUMNS if key != "teacher_name")
    teacher_fields = ",".join(key for key, _label, _width in TEACHER_COLUMNS)
    students = _select_all(client, "srnch_members", student_fields, year, ("id",))
    teachers = _select_all(
        client,
        "srnch_teacher",
        teacher_fields,
        year,
        ("teacher_name", "part", "member_type1"),
    )

    homerooms: dict[str, list[dict]] = {}
    for teacher in teachers:
        div = _org_div_text(teacher)
        if div and _text(teacher.get("member_type1")) == "담임":
            homerooms.setdefault(div, []).append(teacher)
    for student in students:
        student["teacher_name"] = _teacher_display_name(homerooms.get(_org_div_text(student), []))

    students.sort(key=_grid_sort_key)
    teachers.sort(key=_teacher_sort_key)
    return students, teachers


def _refresh() -> None:
    _load_data.clear()


def _teacher_label(row: dict) -> str:
    """담임은 이름(부-학년-반), 그 밖에는 이름(유형1-유형2)."""
    name = _text(row.get("teacher_name"))
    kind = _text(row.get("member_type1")) or "미지정"
    div = _org_div_text(row)
    if kind == "담임" and div:
        return f"{name}({div})"
    role = _text(row.get("member_type2"))
    return f"{name}({kind}-{role})" if role else f"{name}({kind})"


def _matches(row: dict, term: str, fields: tuple[str, ...]) -> bool:
    """검색어 하나가 이 행에 맞는지 본다."""
    values = {field: _text(row.get(field)).lower() for field in fields}

    div = _ORG_DIV_RE.match(term)
    if div:
        return all(_as_int(row.get(f)) == int(n) for f, n in zip(ORG_FIELDS, div.groups()))
    unit = _ORG_UNIT_RE.match(term)
    if unit:
        return _as_int(row.get(_ORG_UNIT_FIELDS[unit.group(2)])) == int(unit.group(1))
    level = _LEVEL_RE.match(term)
    if level and "level" in values:
        return values["level"] == level.group(1)

    # 짧은 숫자나 영문 한 글자는 전화번호·주소에 너무 많이 걸리므로 정확히 일치할 때만 찾는다.
    if term.isascii() and term.isdigit() and len(term) <= 2:
        return any(_as_int(row.get(f)) == int(term) for f in ORG_FIELDS)
    if term.isascii() and term.isalpha() and len(term) == 1:
        return term in (values.get("level"), values.get("name_distinct"))

    if any(term in value for value in values.values()):
        return True
    if "name_distinct" in values and term in values["name"] + values["name_distinct"]:
        return True
    # 01012345678, 20180305처럼 하이픈 없이 입력해도 찾는다.
    if term.isascii() and term.isdigit() and len(term) >= 4:
        return any(
            term in re.sub(r"\D", "", values[field])
            for field in DIGIT_FIELDS & values.keys()
        )
    return False


def _search(rows: list[dict], query: str, columns: tuple) -> list[dict]:
    """띄어 쓴 검색어를 모두 만족하는 행만 남긴다."""
    terms = query.lower().split()
    if not terms:
        return rows
    fields = tuple(key for key, _label, _width in columns)
    return [row for row in rows if all(_matches(row, term, fields) for term in terms)]


def _section(title: str) -> None:
    st.markdown(f'<p class="tree-section">{title}</p>', unsafe_allow_html=True)


def _submit_search(scope: str) -> None:
    st.session_state[f"search_{scope}_query"] = _text(st.session_state.get(f"search_{scope}_input"))
    _refresh()


def _render_search(
    scope: str,
    title: str,
    label: str,
    placeholder: str,
    year: int,
    rows: list[dict],
    columns: tuple,
) -> None:
    _section(title)
    input_key = f"search_{scope}_input"
    query_key = f"search_{scope}_query"
    # 다른 탭에 다녀오면 입력 칸 값이 사라지므로 마지막 검색어로 되살린다.
    if input_key not in st.session_state:
        st.session_state[input_key] = st.session_state.get(query_key, "")

    with st.form(f"search_{scope}_form", border=False):
        input_col, button_col, _ = st.columns([3, 0.8, 2.2], vertical_alignment="bottom")
        with input_col:
            st.text_input(label, key=input_key, placeholder=placeholder, label_visibility="collapsed")
        with button_col:
            st.form_submit_button(
                "검색",
                key=f"search_{scope}_btn",
                width="stretch",
                on_click=_submit_search,
                args=(scope,),
            )

    query = st.session_state.get(query_key, "")
    found = _search(rows, query, columns)
    if not rows:
        st.info(f"{year}년 {title}가 없습니다.")
        return
    if not found:
        st.info(f"'{query}' 검색 결과가 없습니다.")
        return

    st.caption(f"검색 결과 {len(found)}건 (전체 {len(rows)}건)" if query else f"전체 {len(rows)}건")
    st.dataframe(
        [{name: _text(row.get(key)) for key, name, _width in columns} for row in found],
        hide_index=True,
        width="stretch",
        height=GRID_ROW_HEIGHT * (min(len(found), VISIBLE_ROWS) + 1) + 3,
        row_height=GRID_ROW_HEIGHT,
        column_order=[name for _key, name, _width in columns],
        key=f"search_{scope}_grid_{year}",
        column_config={
            name: st.column_config.TextColumn(
                name,
                width=width,
                alignment="left" if key in LEFT_ALIGNED else "center",
            )
            for key, name, width in columns
        },
    )


def _render_unified_chat(year: int, students: list[dict], teachers: list[dict]) -> None:
    members = [{**row, "children_group_div": _org_div_text(row)} for row in students]
    labeled = [{"label": _teacher_label(row), **row} for row in teachers]
    prompt = PRE_PROMPT.replace("YEAR_PLACEHOLDER", str(year)).replace(
        "TODAY_PLACEHOLDER", date.today().isoformat()
    )
    _render_chat(
        members,
        title="통합 챗봇 검색",
        messages_key=f"search_messages_{year}",
        error_key="search_chat_error",
        pre_prompt=prompt,
        extra_rows={"teachers": labeled},
        reference_note="아래 members(학생 정보)와 teachers(교사 정보)만 참고해서 답하라.",
        protect_labels=[row["label"] for row in labeled],
        placeholder="(ChatGPT) 학생·교사 정보에 대해 질문하세요.",
    )


def render() -> None:
    """기준 연도, 통합 챗봇, 학생 검색, 교사 검색."""
    st.markdown(_STYLE, unsafe_allow_html=True)

    year_col, _ = st.columns([1, 5])
    with year_col:
        year = int(
            st.selectbox(
                "기준연도",
                options=list(YEAR_OPTIONS),
                index=YEAR_OPTIONS.index(DEFAULT_YEAR),
                key="search_year",
                accept_new_options=False,
                filter_mode=None,
                on_change=_refresh,
            )
        )

    try:
        students, teachers = _load_data(year)
    except Exception as exc:  # noqa: BLE001
        st.error(f"학생·교사 정보를 불러오지 못했습니다: {exc}")
        return

    _render_unified_chat(year, students, teachers)
    _render_search(
        "student",
        "학생 정보",
        "학생 검색",
        "이름, 담임, 가족, 연락처, A등급, 2부, 2-1-3 등",
        year,
        students,
        STUDENT_COLUMNS,
    )
    _render_search(
        "teacher",
        "교사 정보",
        "교사 검색",
        "이름, 연락처, 유형, 2부, 3반, 2-1-3 등",
        year,
        teachers,
        TEACHER_COLUMNS,
    )
