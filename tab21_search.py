"""검색 탭: 학생·교사 정보를 통합 챗봇과 검색어로 찾는다."""

from __future__ import annotations

import json
import re
from datetime import date
from io import BytesIO

import streamlit as st
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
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
_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_EXCEL_FONT = "맑은 고딕"
_EXCEL_HEADER_FILL = PatternFill(fill_type="solid", fgColor="D9D9D9")
_EXCEL_THIN = Side(style="thin", color="B0B0B0")
_FILE_UNSAFE_RE = re.compile(r'[\\/:*?"<>|]+')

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
.search-section-label {
    margin: 0 !important;
    padding: 0;
    font-size: 1rem;
    font-weight: 700;
    line-height: 1.2;
    white-space: nowrap !important;
}
[data-testid="stHorizontalBlock"]:has(.search-section-label) {
    align-items: center !important;
    border-top: 2px solid rgba(128, 128, 128, 0.55);
    margin: 0.15rem 0 0.45rem;
    padding-top: 0.22rem;
    gap: 0.45rem;
    flex-wrap: nowrap !important;
}
[data-testid="stHorizontalBlock"]:has(.search-section-label) [data-testid="stMarkdownContainer"] {
    margin-bottom: 0;
}
[data-testid="stColumn"]:has(.search-section-label) {
    flex: 0 0 auto !important;
    width: auto !important;
    min-width: 2.8rem !important;
}
[data-testid="stColumn"]:has(.st-key-search_student_excel),
[data-testid="stColumn"]:has(.st-key-search_teacher_excel) {
    flex: 0 0 auto !important;
    width: auto !important;
    min-width: 3.4rem !important;
}
[data-testid="stColumn"]:has(.st-key-search_student_excel) [data-testid="stVerticalBlock"],
[data-testid="stColumn"]:has(.st-key-search_teacher_excel) [data-testid="stVerticalBlock"] {
    gap: 0 !important;
    justify-content: center !important;
}
[data-testid="stColumn"]:has(.st-key-search_student_excel) [data-testid="stElementContainer"],
[data-testid="stColumn"]:has(.st-key-search_teacher_excel) [data-testid="stElementContainer"],
[data-testid="stColumn"]:has(.search-section-label) [data-testid="stElementContainer"] {
    margin: 0 !important;
    padding: 0 !important;
}
[data-testid="stHorizontalBlock"]:has(.search-section-label) [data-testid="stDownloadButton"] {
    display: flex !important;
    align-items: center !important;
    height: auto !important;
    min-height: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
}
[data-testid="stHorizontalBlock"]:has(.search-section-label) [data-testid="stDownloadButton"] button {
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    height: 1.55rem !important;
    min-height: 1.55rem !important;
    max-height: 1.55rem !important;
    padding: 0 0.45rem !important;
    border-radius: 4px;
    line-height: 1 !important;
}
[data-testid="stHorizontalBlock"]:has(.search-section-label) [data-testid="stDownloadButton"] button p,
[data-testid="stHorizontalBlock"]:has(.search-section-label) [data-testid="stDownloadButton"] p {
    margin: 0 !important;
    padding: 0 !important;
    font-size: 0.78rem !important;
    font-weight: 700;
    line-height: 1 !important;
}
@media (max-width: 768px) {
    [data-testid="stHorizontalBlock"]:has(.search-section-label) {
        flex-wrap: nowrap !important;
        gap: 0.28rem;
    }
    [data-testid="stHorizontalBlock"]:has(.search-section-label) > [data-testid="stColumn"] {
        flex-grow: 0 !important;
        flex-shrink: 1 !important;
        min-width: 0 !important;
    }
    [data-testid="stHorizontalBlock"]:has(.search-section-label) > [data-testid="stColumn"]:has(.search-section-label) {
        flex: 0 0 auto !important;
        flex-shrink: 0 !important;
        width: auto !important;
        min-width: max-content !important;
        max-width: none !important;
    }
    [data-testid="stHorizontalBlock"]:has(.search-section-label) > [data-testid="stColumn"]:has(.st-key-search_student_excel),
    [data-testid="stHorizontalBlock"]:has(.search-section-label) > [data-testid="stColumn"]:has(.st-key-search_teacher_excel) {
        flex: 0 0 auto !important;
        flex-shrink: 0 !important;
        width: auto !important;
        min-width: 3.2rem !important;
        max-width: none !important;
    }
    [data-testid="stHorizontalBlock"]:has(.search-section-label) > [data-testid="stColumn"]:last-child {
        display: none !important;
    }
    [data-testid="stForm"]:has(.st-key-search_student_input) [data-testid="stHorizontalBlock"],
    [data-testid="stForm"]:has(.st-key-search_teacher_input) [data-testid="stHorizontalBlock"] {
        flex-wrap: nowrap !important;
        align-items: center !important;
        gap: 0.4rem !important;
    }
    [data-testid="stForm"]:has(.st-key-search_student_input) [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
    [data-testid="stForm"]:has(.st-key-search_teacher_input) [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        min-width: 0 !important;
        max-width: none !important;
    }
    [data-testid="stColumn"]:has(.st-key-search_student_input),
    [data-testid="stColumn"]:has(.st-key-search_teacher_input) {
        flex: 1 1 auto !important;
        width: auto !important;
    }
    [data-testid="stColumn"]:has(.st-key-search_student_btn),
    [data-testid="stColumn"]:has(.st-key-search_teacher_btn) {
        flex: 0 0 4.4rem !important;
        width: 4.4rem !important;
        min-width: 4.4rem !important;
    }
    [data-testid="stForm"]:has(.st-key-search_student_input) [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child,
    [data-testid="stForm"]:has(.st-key-search_teacher_input) [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {
        display: none !important;
    }
    [data-testid="stColumn"]:has(.st-key-search_student_input) [data-testid="stTextInput"],
    [data-testid="stColumn"]:has(.st-key-search_teacher_input) [data-testid="stTextInput"],
    [data-testid="stColumn"]:has(.st-key-search_student_btn) button,
    [data-testid="stColumn"]:has(.st-key-search_teacher_btn) button {
        width: 100% !important;
    }
}
[data-testid="stElementContainer"]:has(iframe[srcdoc*="srnch-search-suggest"]) {
    display: none !important;
    height: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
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


def _display_rows(rows: list[dict], columns: tuple) -> list[dict]:
    """테이블에 넘기는 표시 행. 엑셀도 같은 값·열 이름을 쓴다."""
    return [{name: _text(row.get(key)) for key, name, _width in columns} for row in rows]


def _excel_file_name(title: str, year: int, query: str) -> str:
    """화면 검색어를 파일 이름에 남겨, 받은 엑셀이 어떤 목록인지 알 수 있게 한다."""
    parts = [title.replace(" ", ""), str(int(year))]
    term = _FILE_UNSAFE_RE.sub("", query).strip()
    if term:
        parts.append(term[:40])
    return "_".join(parts) + ".xlsx"


def _search_xlsx(rows: list[dict], columns: tuple, title: str) -> bytes:
    """테이블에 넘기는 표시 행·열 순서 그대로 엑셀을 만든다."""
    display = _display_rows(rows, columns)
    labels = [name for _key, name, _width in columns]
    left_labels = {name for key, name, _width in columns if key in LEFT_ALIGNED}
    widths = {name: width for _key, name, width in columns}
    book = Workbook()
    sheet = book.active
    sheet.title = title
    header_font = Font(name=_EXCEL_FONT, size=10, bold=True)
    body_font = Font(name=_EXCEL_FONT, size=10)
    center = Alignment(horizontal="center", vertical="center")
    left = Alignment(horizontal="left", vertical="center")
    border = Border(
        left=_EXCEL_THIN,
        right=_EXCEL_THIN,
        top=_EXCEL_THIN,
        bottom=_EXCEL_THIN,
    )
    for col, label in enumerate(labels, start=1):
        cell = sheet.cell(row=1, column=col, value=label)
        cell.font = header_font
        cell.fill = _EXCEL_HEADER_FILL
        cell.alignment = center
        cell.border = border
    for index, item in enumerate(display, start=2):
        for col, label in enumerate(labels, start=1):
            value = item[label]
            cell = sheet.cell(row=index, column=col, value=value if value != "" else None)
            cell.font = body_font
            cell.alignment = left if label in left_labels else center
            cell.border = border
            cell.number_format = "@"
    for col, label in enumerate(labels, start=1):
        sheet.column_dimensions[get_column_letter(col)].width = max(8, round(widths[label] / 8))
    last_row = max(1, len(display) + 1)
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(labels))}{last_row}"
    sheet.freeze_panes = "A2"
    sheet.row_dimensions[1].height = 20
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _suggest_org_parts(row: dict) -> list[str]:
    """자동완성 팁에 쓸 부·학년·반. 학년 앞에 부를 둔다."""
    parts: list[str] = []
    if _text(row.get("part")):
        parts.append(f"{_text(row.get('part'))}부")
    if _text(row.get("grade")):
        parts.append(f"{_text(row.get('grade'))}학년")
    if _text(row.get("class")):
        parts.append(f"{_text(row.get('class'))}반")
    return parts


def _student_suggest_items(rows: list[dict]) -> list[dict]:
    """자동완성 팁에 쓸 학생 이름과 표시 정보."""
    items: list[dict] = []
    for row in rows:
        name = _text(row.get("name"))
        if not name:
            continue
        distinct = _text(row.get("name_distinct"))
        display = f"{name}{distinct}"
        div = _org_div_text(row)
        title = f"{display}({div})" if div else display
        details = [
            _text(row.get("gender")),
            *_suggest_org_parts(row),
            f"담임 {_text(row.get('teacher_name'))}" if _text(row.get("teacher_name")) else "",
            _text(row.get("mobile")),
        ]
        items.append(
            {
                "name": name,
                "full": display,
                "query": display,
                "title": title,
                "detail": " · ".join(part for part in details if part),
            }
        )
    return items


def _teacher_suggest_items(rows: list[dict]) -> list[dict]:
    """자동완성 팁에 쓸 교사 이름과 표시 정보."""
    items: list[dict] = []
    for row in rows:
        name = _text(row.get("teacher_name"))
        if not name:
            continue
        details = [
            *_suggest_org_parts(row),
            _text(row.get("member_type1")),
            _text(row.get("member_type2")),
            _text(row.get("member_type3")),
            _text(row.get("phone")),
        ]
        items.append(
            {
                "name": name,
                "full": name,
                "query": name,
                "title": _teacher_label(row),
                "detail": " · ".join(part for part in details if part),
            }
        )
    return items


_SEARCH_SUGGEST_JS = r"""
(function () {
  const VERSION = "4";
  if (window.__srnchSearchSuggestVersion === VERSION && window.__srnchSearchSuggestInstall) return;
  window.__srnchSearchSuggestVersion = VERSION;
  const MAX_TIPS = 12;
  const SCOPES = {
    student: {
      boxId: "srnch-student-suggest-box",
      label: "학생 검색",
      placeholder: "이름, 담임, 가족",
    },
    teacher: {
      boxId: "srnch-teacher-suggest-box",
      label: "교사 검색",
      placeholder: "이름, 연락처, 유형",
    },
  };

  function findInput(scope) {
    const conf = SCOPES[scope];
    return document.querySelector('input[aria-label="' + conf.label + '"]')
      || Array.from(document.querySelectorAll("input")).find((el) =>
        (el.getAttribute("placeholder") || "").includes(conf.placeholder)
      );
  }

  function ensureBox(scope) {
    const boxId = SCOPES[scope].boxId;
    let box = document.getElementById(boxId);
    if (box) return box;
    box = document.createElement("div");
    box.id = boxId;
    box.dataset.scope = scope;
    box.setAttribute("role", "listbox");
    box.style.cssText = [
      "display:none",
      "position:fixed",
      "z-index:10050",
      "max-height:16.5rem",
      "overflow:auto",
      "margin:0",
      "padding:0.2rem 0",
      "border:1px solid rgba(128,128,128,0.35)",
      "border-radius:6px",
      "background:var(--background-color, #fff)",
      "color:var(--text-color, #111)",
      "box-shadow:0 6px 18px rgba(0,0,0,0.14)",
      "font-size:0.86rem",
      "line-height:1.3",
    ].join(";");
    document.body.appendChild(box);
    return box;
  }

  function hideBox(scope) {
    const box = document.getElementById(SCOPES[scope].boxId);
    if (box) box.style.display = "none";
  }

  function hideAllBoxes() {
    Object.keys(SCOPES).forEach(hideBox);
  }

  function placeBox(input, box) {
    const rect = input.getBoundingClientRect();
    box.style.left = rect.left + "px";
    box.style.top = (rect.bottom + 4) + "px";
    box.style.width = Math.max(rect.width, 240) + "px";
  }

  function matches(item, query) {
    const q = query.trim().toLowerCase();
    if (!q) return false;
    return item.name.toLowerCase().startsWith(q) || item.full.toLowerCase().startsWith(q);
  }

  function setInputValue(input, value) {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function submitSearch(input) {
    const form = input.closest('[data-testid="stForm"]');
    const button = form && Array.from(form.querySelectorAll("button")).find((el) =>
      (el.innerText || "").trim() === "검색"
    );
    if (button) button.click();
  }

  function highlight(box, index) {
    const items = Array.from(box.querySelectorAll('[role="option"]'));
    if (!items.length) return;
    const next = (index + items.length) % items.length;
    items.forEach((item, i) => {
      item.style.background = i === next ? "rgba(128,128,128,0.16)" : "transparent";
    });
    box.dataset.active = String(next);
  }

  function renderTips(scope, input) {
    const box = ensureBox(scope);
    const query = (input.value || "").trim();
    const rows = (window.__srnchSearchSuggest && window.__srnchSearchSuggest[scope]) || [];
    const found = rows.filter((item) => matches(item, query));
    if (!query || !found.length) {
      hideBox(scope);
      return;
    }
    hideAllBoxes();
    const shown = found.slice(0, MAX_TIPS);
    box.innerHTML = "";
    shown.forEach((row, index) => {
      const item = document.createElement("button");
      item.type = "button";
      item.setAttribute("role", "option");
      item.dataset.index = String(index);
      item.style.cssText = [
        "display:block",
        "width:100%",
        "margin:0",
        "padding:0.42rem 0.7rem",
        "border:0",
        "background:transparent",
        "color:inherit",
        "text-align:left",
        "cursor:pointer",
      ].join(";");
      const title = document.createElement("div");
      title.textContent = row.title;
      title.style.fontWeight = "700";
      item.appendChild(title);
      if (row.detail) {
        const detail = document.createElement("div");
        detail.textContent = row.detail;
        detail.style.cssText = "margin-top:0.08rem;font-size:0.76rem;opacity:0.75;";
        item.appendChild(detail);
      }
      item.addEventListener("mousedown", (event) => event.preventDefault());
      item.addEventListener("mouseenter", () => highlight(box, index));
      item.addEventListener("click", () => {
        setInputValue(input, row.query);
        hideBox(scope);
        submitSearch(input);
      });
      box.appendChild(item);
    });
    if (found.length > shown.length) {
      const more = document.createElement("div");
      more.textContent = "외 " + (found.length - shown.length) + "명";
      more.style.cssText = "padding:0.28rem 0.7rem 0.4rem;font-size:0.74rem;opacity:0.7;";
      box.appendChild(more);
    }
    box.dataset.active = "0";
    placeBox(input, box);
    box.style.display = "block";
    highlight(box, 0);
  }

  function bind(scope, input) {
    if (input.dataset.srnchSuggestBound === "1") return;
    input.dataset.srnchSuggestBound = "1";
    input.setAttribute("autocomplete", "off");
    const refresh = () => renderTips(scope, input);
    input.addEventListener("input", refresh);
    input.addEventListener("compositionupdate", refresh);
    input.addEventListener("compositionend", refresh);
    input.addEventListener("focus", () => {
      hideAllBoxes();
      refresh();
    });
    input.addEventListener("blur", () => {
      window.setTimeout(() => {
        if (document.activeElement !== input) hideBox(scope);
      }, 120);
    });
    input.addEventListener("keydown", (event) => {
      const box = document.getElementById(SCOPES[scope].boxId);
      if (!box || box.style.display === "none") return;
      const items = Array.from(box.querySelectorAll('[role="option"]'));
      if (!items.length) return;
      const current = Number(box.dataset.active || "0");
      if (event.key === "ArrowDown") {
        event.preventDefault();
        highlight(box, current + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        highlight(box, current - 1);
      } else if (event.key === "Enter" && items[current]) {
        event.preventDefault();
        event.stopPropagation();
        items[current].click();
      } else if (event.key === "Escape") {
        hideBox(scope);
      }
    });
  }

  function bindScope(scope) {
    const input = findInput(scope);
    if (!input) return false;
    bind(scope, input);
    const box = ensureBox(scope);
    if (!box.dataset.srnchBound) {
      box.dataset.srnchBound = "1";
      window.addEventListener("resize", () => {
        const current = findInput(scope);
        if (current && box.style.display !== "none") placeBox(current, box);
      });
      document.addEventListener("scroll", () => {
        const current = findInput(scope);
        if (current && box.style.display !== "none") placeBox(current, box);
      }, true);
    }
    return true;
  }

  function install(attempt) {
    const studentReady = bindScope("student");
    const teacherReady = bindScope("teacher");
    if ((!studentReady || !teacherReady) && (attempt || 0) < 40) {
      window.requestAnimationFrame(() => install((attempt || 0) + 1));
    }
  }

  window.__srnchSearchSuggestInstall = install;
  install();
})();
"""


def _render_search_autocomplete(scope: str, rows: list[dict]) -> None:
    """검색 칸에 글자마다 같은 이름 정보를 팁으로 보여 준다."""
    items = _student_suggest_items(rows) if scope == "student" else _teacher_suggest_items(rows)
    payload = json.dumps(items, ensure_ascii=False).replace("<", "\\u003c")
    script = json.dumps(_SEARCH_SUGGEST_JS)
    st.iframe(
        """
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>srnch-search-suggest</title></head>
<body>
<script>
(function () {
  const host = window.parent;
  host.__srnchSearchSuggest = host.__srnchSearchSuggest || {};
  host.__srnchSearchSuggest["__SCOPE__"] = __PAYLOAD__;
  if (host.__srnchSearchSuggestVersion !== "4") {
    const script = host.document.createElement("script");
    script.textContent = __SCRIPT__;
    host.document.body.appendChild(script);
  }
  if (host.__srnchSearchSuggestInstall) host.__srnchSearchSuggestInstall();
})();
</script>
</body>
</html>
        """.replace("__SCOPE__", scope).replace("__PAYLOAD__", payload).replace("__SCRIPT__", script),
        height=1,
    )


def _section_header(
    scope: str,
    title: str,
    year: int,
    query: str,
    rows: list[dict],
    columns: tuple,
) -> None:
    """제목 옆에 엑셀 버튼을 두고, 테이블과 같은 목록을 받게 한다."""
    title_col, excel_col, _ = st.columns([0.9, 0.5, 5], vertical_alignment="center")
    with title_col:
        st.markdown(f'<p class="search-section-label">{title}</p>', unsafe_allow_html=True)
    with excel_col:
        can_download = bool(rows)
        st.download_button(
            "엑셀",
            data=_search_xlsx(rows, columns, title) if can_download else b"",
            file_name=_excel_file_name(title, year, query),
            mime=_XLSX_MIME,
            key=f"search_{scope}_excel",
            disabled=not can_download,
            help="테이블에 보이는 순서대로 엑셀을 받습니다.",
            width="content",
        )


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
    input_key = f"search_{scope}_input"
    query_key = f"search_{scope}_query"
    # 다른 탭에 다녀오면 입력 칸 값이 사라지므로 마지막 검색어로 되살린다.
    if input_key not in st.session_state:
        st.session_state[input_key] = st.session_state.get(query_key, "")

    query = st.session_state.get(query_key, "")
    found = _search(rows, query, columns)
    _section_header(scope, title, year, query, found, columns)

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

    _render_search_autocomplete(scope, rows)

    if not rows:
        st.info(f"{year}년 {title}가 없습니다.")
        return
    if not found:
        st.info(f"'{query}' 검색 결과가 없습니다.")
        return

    st.caption(f"검색 결과 {len(found)}건 (전체 {len(rows)}건)" if query else f"전체 {len(rows)}건")
    st.dataframe(
        _display_rows(found, columns),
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
