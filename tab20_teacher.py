"""담임정보 탭: 담임 정보를 srnch_teacher에 저장·조회한다."""

from __future__ import annotations

import re
from datetime import date
from io import BytesIO

import streamlit as st
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from tab11_student import _db_client, _render_chat

_LEGACY_GROUP_RE = re.compile(r"^(\d+)-(\d+)-(\d+)$")
# 1980-03-05, 1980.3.5, 1980/03/05, 19800305
_BIRTH_DATE_RE = re.compile(r"^([0-9]{4})([-./])([0-9]{1,2})\2([0-9]{1,2})$")
_BIRTH_DATE_COMPACT_RE = re.compile(r"^([0-9]{4})([0-9]{2})([0-9]{2})$")
_BIRTH_DATE_ERROR = "생년월일은 1980-03-05 또는 19800305 형식으로 입력하세요."
YEAR_OPTIONS = (2027,)
DEFAULT_YEAR = 2027
TEACHER_TYPE_OPTIONS = ("담임", "기섬부", "행정팀", "찬양팀", "새친구팀", "사랑팀", "예배지원팀", "공과팀")
GRID_TYPE_OPTIONS = ("전체", *TEACHER_TYPE_OPTIONS)
GRID_PART_ALL = "전체"
GRID_COLUMNS = (
    ("id", "id"),
    ("year", "연도"),
    ("part", "부"),
    ("grade", "학년"),
    ("class", "반"),
    ("teacher_name", "이름"),
    ("member_type1", "유형1"),
    ("member_type2", "유형2"),
    ("member_type3", "유형3"),
    ("birth_date", "생년월일"),
    ("phone", "연락처"),
    ("address", "주소"),
)
VISIBLE_ROWS = 6
GRID_ROW_HEIGHT = 35
COLUMN_WIDTHS = {
    "id": 70,
    "연도": 80,
    "부": 56,
    "학년": 56,
    "반": 56,
    "이름": 110,
    "유형1": 80,
    "유형2": 100,
    "유형3": 100,
    "생년월일": 110,
    "연락처": 140,
    "주소": 280,
}
_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_EXCEL_FONT = "맑은 고딕"
_EXCEL_HEADER_FILL = PatternFill(fill_type="solid", fgColor="D9D9D9")
_EXCEL_THIN = Side(style="thin", color="B0B0B0")
PRE_PROMPT = """# 역할
저는 어린이를 교육하는 교사로써, 담임과 운영단 선생님 명단을 보고 한국어로 답변하는 선생님.

# 답변 규칙
- 모든 대화와 후속 질문에서 항상 아래 members 배열을 참고한다.
- members는 선택한 기준 연도의 담임과 운영단 전체 명단이다. 화면의 부·유형1 필터와 상관없이 전체가 들어 있다.
- 인원과 무관한 설명에만 너의 지식을 보탠다. 사람, 인원, 연락처, 소속, 생년월일, 주소는 members에 있는 사실만 말한다.
- 현재 데이터 기준으로 친절하게 답변한다.
- members에 없는 사실은 "데이터에 없습니다"라고 답한다.
- 인원과 조건 검색은 members의 모든 행을 직접 세고 비교한다. 일부만 보고 추측하지 않는다.
- 한 사람이 여러 역할을 맡으면 행이 여러 개다. 사람 수를 물으면 teacher_name 기준으로 한 번만 센다.
- 선생님을 지칭할 때 학년·반이 있는 담임은 `이름(부-학년-반)` 형식으로 쓴다. 예: 김하나(2-1-13)
- 그 밖에는 `이름(유형1-유형2)` 형식으로 쓰고, 유형2가 없으면 `이름(유형1)`로 쓴다. 예: 김하나(행정팀-총무)
- 여러 명이면 그 형식으로 나열한다.
- 오늘 날짜는 TODAY_PLACEHOLDER이다. 나이는 따로 말이 없으면 오늘 기준 만 나이로 계산한다.

# 필드
- 값이 없으면 빈 문자열이다.
- year: 기준 연도
- part, grade, class: 부, 학년, 반 숫자. 예: 2, 2, 11
- teacher_name: 선생님 이름
- member_type1: 유형1. 담임, 기섬부, 행정팀, 찬양팀, 새친구팀, 사랑팀, 예배지원팀, 공과팀
- member_type2: 유형2. 팀장, 보조, 총무 같은 역할
- member_type3: 유형3. 담임이 속한 팀 이름. 예: 2-1-A
- birth_date: 생년월일. YYYY-MM-DD
- phone: 연락처
- address: 주소

# members
{members}
"""


def _secret(name: str) -> str:
    try:
        value = st.secrets[name]
    except Exception as exc:  # noqa: BLE001
        raise KeyError(f"secrets에 '{name}' 이(가) 없습니다.") from exc
    text = str(value).strip()
    if not text:
        raise ValueError(f"secrets '{name}' 값이 비어 있습니다.")
    return text


def _supabase_url(project: str) -> str:
    project = project.strip().rstrip("/")
    if project.startswith("http://") or project.startswith("https://"):
        return project
    return f"https://{project}.supabase.co"


# srnch_teacher 기본 키. 이 네 값이 모두 맞을 때만 한 행을 고치거나 지운다.
TEACHER_KEY_FIELDS = ("year", "teacher_name", "part", "member_type1")
TEACHER_KEY_SELECT = "year,teacher_name,part,member_type1"


def _client():
    return _db_client(_supabase_url(_secret("SUPABASE_PROJECT")), _secret("SUPABASE_KEY"))


def _parse_positive_int(value: object) -> int | None:
    """1 이상의 정수만 받는다. 01은 1로 본다."""
    text = str(value if value is not None else "").strip()
    if not text.isdigit():
        return None
    number = int(text)
    if number < 1:
        return None
    return number


def _optional_org_int(value: object) -> int | None:
    """학년·반은 비워 둘 수 있다. 값이 있으면 1 이상의 정수만 받는다."""
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    number = _parse_positive_int(text)
    if number is None:
        raise ValueError("학년, 반은 비우거나 1 이상의 숫자로 입력하세요.")
    return number


def _require_part(value: object) -> int:
    """부는 기본 키라 비울 수 없다."""
    number = _parse_positive_int(value)
    if number is None:
        raise ValueError("부는 1 이상의 숫자로 입력하세요.")
    return number


def _required_type(value: object) -> str:
    """삭제 키로 쓰는 유형1. 저장값 그대로 보내고, 비어 있으면 거부한다."""
    text = str(value or "").strip()
    if not text:
        raise ValueError("유형1을 선택하세요.")
    return text


def _make_teacher_key(
    year: int,
    teacher_name: str,
    part: object,
    member_type1: object,
) -> dict:
    """기본 키 네 값을 정규화한다. 하나라도 없으면 저장할 수 없다."""
    name = str(teacher_name).strip()
    if not isinstance(year, int):
        year = int(year)
    if not name:
        raise ValueError("이름을 입력하세요.")
    return {
        "year": year,
        "teacher_name": name,
        "part": _require_part(part),
        "member_type1": _teacher_type(member_type1),
    }


def _as_teacher_key(raw: dict | None) -> dict:
    """세션/선택 값에서 기본 키 네 값만 뽑아 검증한다."""
    if not raw:
        raise ValueError("담임 키가 없습니다.")
    source = dict(raw)
    if source.get("part") in (None, ""):
        match = _LEGACY_GROUP_RE.fullmatch(str(source.get("children_group_div") or "").strip())
        if match:
            source["part"] = int(match.group(1))
    missing = [
        label
        for field, label in (
            ("year", "연도"),
            ("teacher_name", "이름"),
            ("part", "부"),
            ("member_type1", "유형1"),
        )
        if source.get(field) in (None, "")
    ]
    if missing:
        raise ValueError("필수 항목이 없습니다: " + ", ".join(missing))
    return {
        "year": int(source["year"]),
        "teacher_name": str(source["teacher_name"]).strip(),
        "part": _require_part(source["part"]),
        "member_type1": _required_type(source["member_type1"]),
    }


def _filter_by_teacher_key(query, key: dict):
    """연도·이름·부·유형1이 같은 행만 고른다."""
    key = _as_teacher_key(key)
    return (
        query.eq("year", key["year"])
        .eq("teacher_name", key["teacher_name"])
        .eq("part", key["part"])
        .eq("member_type1", key["member_type1"])
    )


def _require_one_row(rows: list | None, action: str) -> dict:
    if not rows:
        raise LookupError(f"{action}할 담임 정보를 찾지 못했습니다.")
    if len(rows) != 1:
        raise RuntimeError(
            f"{action} 대상이 {len(rows)}건입니다. "
            "year, teacher_name, part, member_type1 키가 한 행만 가리켜야 합니다."
        )
    return rows[0]


def _teacher_exists(key: dict) -> bool:
    """같은 기본 키 행이 이미 있는지 확인한다."""
    response = (
        _filter_by_teacher_key(
            _client().table("srnch_teacher").select("year"),
            key,
        )
        .limit(1)
        .execute()
    )
    return bool(response.data)


def _today() -> str:
    """연-월-일만 저장한다. 시간은 넣지 않는다."""
    return date.today().isoformat()


def _teacher_type(value: object) -> str:
    """유형1은 정해진 항목만 저장한다."""
    text = str(value or "").strip()
    if text not in TEACHER_TYPE_OPTIONS:
        raise ValueError("유형1은 담임, 기섬부, 행정팀, 찬양팀, 새친구팀, 사랑팀, 예배지원팀, 공과팀 중에서 선택하세요.")
    return text


def _optional_text(value: object) -> str | None:
    text = str(value or "").strip()
    return text or None


def _optional_birth_date(value: object) -> str | None:
    """생년월일은 비워 둘 수 있다. 값이 있으면 YYYY-MM-DD로 맞춘다."""
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    match = _BIRTH_DATE_RE.fullmatch(text)
    if match:
        year, _sep, month, day = match.groups()
    else:
        match = _BIRTH_DATE_COMPACT_RE.fullmatch(text)
        if not match:
            raise ValueError(_BIRTH_DATE_ERROR)
        year, month, day = match.groups()
    try:
        parsed = date(int(year), int(month), int(day))
    except ValueError as exc:
        raise ValueError(f"없는 날짜입니다: {text}") from exc
    if parsed.year < 1900 or parsed > date.today():
        raise ValueError("생년월일은 1900년부터 오늘까지의 날짜로 입력하세요.")
    return parsed.isoformat()


def _teacher_payload(
    year: int,
    part: object,
    grade: object,
    klass: object,
    teacher_name: str,
    phone: str,
    address: str,
    member_type1: str,
    member_type2: str,
    member_type3: str,
    birth_date: object = None,
) -> dict:
    key = _make_teacher_key(year, teacher_name, part, member_type1)
    return {
        **key,
        "grade": _optional_org_int(grade),
        "class": _optional_org_int(klass),
        "birth_date": _optional_birth_date(birth_date),
        "phone": phone or None,
        "address": address or None,
        "member_type2": _optional_text(member_type2),
        "member_type3": _optional_text(member_type3),
    }


def _save_teacher(
    year: int,
    part: object,
    grade: object,
    klass: object,
    teacher_name: str,
    phone: str,
    address: str,
    member_type1: str,
    member_type2: str,
    member_type3: str,
    birth_date: object = None,
) -> None:
    """연도, 부, 학년, 반, 이름, 생년월일, 연락처, 유형1~3, 주소를 srnch_teacher에 새로 저장한다."""
    today = _today()
    payload = _teacher_payload(
        year,
        part,
        grade,
        klass,
        teacher_name,
        phone,
        address,
        member_type1,
        member_type2,
        member_type3,
        birth_date,
    )
    payload["create_at"] = today
    payload["update_at"] = today
    _client().table("srnch_teacher").insert(payload).execute()


def _update_teacher(
    edit_key: dict,
    year: int,
    part: object,
    grade: object,
    klass: object,
    teacher_name: str,
    phone: str,
    address: str,
    member_type1: str,
    member_type2: str,
    member_type3: str,
    birth_date: object = None,
) -> None:
    """선택한 행만, 기본 키 네 값으로 고친다. 키 자체는 바꾸지 않는다."""
    old_key = _as_teacher_key(edit_key)
    new_key = _make_teacher_key(year, teacher_name, part, member_type1)
    if old_key != new_key:
        raise ValueError("기본 키가 바뀌었습니다. 같은 연도, 이름, 부, 유형1만 수정할 수 있습니다.")
    payload = {
        "grade": _optional_org_int(grade),
        "class": _optional_org_int(klass),
        "birth_date": _optional_birth_date(birth_date),
        "phone": phone or None,
        "address": address or None,
        "member_type2": _optional_text(member_type2),
        "member_type3": _optional_text(member_type3),
        "update_at": _today(),
    }

    response = _filter_by_teacher_key(
        _client().table("srnch_teacher").update(payload),
        old_key,
    ).select(TEACHER_KEY_SELECT).execute()
    _require_one_row(response.data, "수정")


def _delete_teacher(key: dict) -> None:
    """year, teacher_name, part, member_type1이 모두 같은 한 행만 지운다."""
    key = _as_teacher_key(key)
    response = _filter_by_teacher_key(
        _client().table("srnch_teacher").delete(),
        key,
    ).select(TEACHER_KEY_SELECT).execute()
    _require_one_row(response.data, "삭제")


@st.cache_data(ttl=30, show_spinner=False)
def _fetch_teachers(year: int, _version: int) -> list[dict]:
    response = (
        _client()
        .table("srnch_teacher")
        .select("id,year,part,grade,class,teacher_name,member_type1,member_type2,member_type3,birth_date,phone,address")
        .eq("year", year)
        .order("part")
        .order("grade")
        .order("class")
        .order("teacher_name")
        .execute()
    )
    return response.data or []


def _to_display_rows(rows: list[dict]) -> list[dict]:
    display: list[dict] = []
    for row in rows:
        item = {}
        for key, label in GRID_COLUMNS:
            value = row.get(key)
            item[label] = "" if value is None else str(value)
        display.append(item)
    return display


def _teacher_excel_file_name(year: int, part_filter: str, type_filter: str) -> str:
    """화면 필터를 파일 이름에 남겨, 받은 엑셀이 어떤 목록인지 알 수 있게 한다."""
    parts = [f"담임정보_{int(year)}"]
    if part_filter != GRID_PART_ALL:
        parts.append(f"{part_filter}부")
    if type_filter != "전체":
        parts.append(str(type_filter))
    return "_".join(parts) + ".xlsx"


def _teacher_xlsx(rows: list[dict]) -> bytes:
    """테이블에 넘기는 표시 행·열 순서 그대로 엑셀을 만든다."""
    display = _to_display_rows(rows)
    labels = [label for _key, label in GRID_COLUMNS]
    book = Workbook()
    sheet = book.active
    sheet.title = "데이터"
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
            cell.alignment = left if label == "주소" else center
            cell.border = border
            cell.number_format = "@"
    for col, label in enumerate(labels, start=1):
        sheet.column_dimensions[get_column_letter(col)].width = max(
            8, round(COLUMN_WIDTHS[label] / 8)
        )
    last_row = max(1, len(display) + 1)
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(labels))}{last_row}"
    sheet.freeze_panes = "A2"
    sheet.row_dimensions[1].height = 20
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _alert(message: str) -> None:
    st.error(message)
    st.toast(message, icon="⚠️")


def _same_teacher(edit_key: dict | None, key: dict) -> bool:
    if not edit_key:
        return False
    try:
        return _as_teacher_key(edit_key) == _as_teacher_key(key)
    except (KeyError, TypeError, ValueError):
        return False


def _remember_saved(key: dict) -> None:
    """방금 저장한 행을 이어서 고칠 수 있게 둔다."""
    key = _as_teacher_key(key)
    st.session_state["teacher_edit_key"] = key
    st.session_state["teacher_loaded_sig"] = (
        str(key["year"]),
        str(key["part"]),
        key["teacher_name"],
        key["member_type1"],
    )


def _handle_save(
    year_text: str,
    part_text: str,
    grade_text: str,
    class_text: str,
    name_text: str,
    phone_text: str,
    address_text: str,
    member_type1: str,
    member_type2: str,
    member_type3: str,
    birth_date_text: str = "",
) -> int | None:
    phone_text = phone_text.strip()
    address_text = address_text.strip()
    parsed = _parse_teacher_key(
        year_text,
        part_text,
        grade_text,
        class_text,
        name_text,
        member_type1,
    )
    if parsed is None:
        return None
    year, part, grade, klass, name_text, member_type1 = parsed
    try:
        birth_date = _optional_birth_date(birth_date_text)
    except ValueError as exc:
        _alert(str(exc))
        return None
    new_key = _make_teacher_key(year, name_text, part, member_type1)

    edit_raw = st.session_state.get("teacher_edit_key")
    try:
        edit_key = _as_teacher_key(edit_raw) if edit_raw else None
        # 선택한 행과 키 네 값이 같을 때만 수정한다.
        # 연도·이름·부·유형1이 다르면 새 행이다. 이전 행의 키를 바꿔 쓰면
        # 다른 사람 행이 사라진다.
        if edit_key and _same_teacher(edit_key, new_key):
            _update_teacher(
                edit_key,
                new_key["year"],
                new_key["part"],
                grade,
                klass,
                new_key["teacher_name"],
                phone_text,
                address_text,
                new_key["member_type1"],
                member_type2,
                member_type3,
                birth_date,
            )
        else:
            if _teacher_exists(new_key):
                _alert(
                    "이미 같은 데이터가 있습니다: "
                    f"{new_key['year']} / {new_key['part']}부 / {new_key['teacher_name']} / {new_key['member_type1']}"
                )
                return None
            _save_teacher(
                new_key["year"],
                new_key["part"],
                grade,
                klass,
                new_key["teacher_name"],
                phone_text,
                address_text,
                new_key["member_type1"],
                member_type2,
                member_type3,
                birth_date,
            )
    except Exception as exc:  # noqa: BLE001
        _alert(f"저장하지 못했습니다: {exc}")
        return None

    _remember_saved(new_key)
    # 19800305처럼 입력한 값을 저장된 형식(1980-03-05)으로 보여 준다.
    st.session_state["teacher_pending_birth_date"] = birth_date or ""
    return new_key["year"]


_INPUT_KEYS = (
    "teacher_input_year",
    "teacher_input_part",
    "teacher_input_grade",
    "teacher_input_class",
    "teacher_input_name",
    "teacher_input_birth_date",
    "teacher_input_phone",
    "teacher_input_type2",
    "teacher_input_type3",
    "teacher_input_address",
)


def _clear_form() -> None:
    """입력 칸과 선택 상태를 비운다."""
    for key in _INPUT_KEYS:
        st.session_state[key] = ""
    st.session_state["teacher_input_type"] = TEACHER_TYPE_OPTIONS[0]
    st.session_state.pop("teacher_edit_key", None)
    st.session_state.pop("teacher_loaded_sig", None)
    st.session_state.pop("teacher_pending_fill", None)
    st.session_state.pop("teacher_pending_birth_date", None)
    st.session_state["teacher_grid_generation"] = (
        int(st.session_state.get("teacher_grid_generation", 0)) + 1
    )


def _list_year_options() -> list[int]:
    """기본 연도 + 저장·삭제로 추가된 연도를 선택지에 포함한다."""
    options = list(YEAR_OPTIONS)
    extra = st.session_state.get("teacher_extra_years") or []
    for year in extra:
        try:
            value = int(year)
        except (TypeError, ValueError):
            continue
        if value not in options:
            options.append(value)
    options.sort()
    return options


def _queue_list_year(year: int) -> None:
    """기준 연도는 콤보 키라, 위젯이 생긴 뒤에 넣으면 오류가 난다. 다음 실행에 넘긴다."""
    year = int(year)
    options = _list_year_options()
    if year not in options:
        extra = list(st.session_state.get("teacher_extra_years") or [])
        if year not in extra:
            extra.append(year)
            st.session_state["teacher_extra_years"] = extra
    st.session_state["teacher_pending_list_year"] = year


def _apply_pending_list_year() -> None:
    """저장·삭제 뒤 기준 연도를, 콤보박스가 생기기 전에 맞춘다."""
    pending = st.session_state.pop("teacher_pending_list_year", None)
    if pending is None:
        return
    try:
        year = int(pending)
    except (TypeError, ValueError):
        return
    options = _list_year_options()
    if year not in options:
        extra = list(st.session_state.get("teacher_extra_years") or [])
        if year not in extra:
            extra.append(year)
            st.session_state["teacher_extra_years"] = extra
        options = _list_year_options()
    if year in options:
        st.session_state["teacher_list_year"] = year


def _refresh_teacher_list(year: int | None = None) -> None:
    """저장·삭제 뒤 캐시를 비우고 그리드가 최신 목록을 다시 읽게 한다."""
    _fetch_teachers.clear()
    st.session_state["teacher_data_version"] = int(st.session_state.get("teacher_data_version", 0)) + 1
    st.session_state["teacher_grid_generation"] = (
        int(st.session_state.get("teacher_grid_generation", 0)) + 1
    )
    if year is None:
        return
    _queue_list_year(year)


def _parse_teacher_key(
    year_text: str,
    part_text: str,
    grade_text: str,
    class_text: str,
    name_text: str,
    member_type1: str,
) -> tuple[int, int, int | None, int | None, str, str] | None:
    """저장·삭제 전 필수 키와 학년·반을 검사한다."""
    year_text = year_text.strip()
    part_text = part_text.strip()
    grade_text = grade_text.strip()
    class_text = class_text.strip()
    name_text = name_text.strip()
    member_type1 = str(member_type1 or "").strip()
    missing = [
        label
        for label, value in (
            ("연도", year_text),
            ("부", part_text),
            ("이름", name_text),
            ("유형1", member_type1),
        )
        if not value
    ]
    if missing:
        _alert("필수 항목을 입력하세요: " + ", ".join(missing))
        return None
    try:
        year = int(year_text)
    except ValueError:
        _alert("연도는 숫자로 입력하세요.")
        return None
    if not 2000 <= year <= 2100:
        _alert("연도는 2000년부터 2100년까지 입력하세요.")
        return None
    try:
        part = _require_part(part_text)
    except ValueError as exc:
        _alert(str(exc))
        return None
    if member_type1 not in TEACHER_TYPE_OPTIONS:
        _alert("유형1은 담임, 기섬부, 행정팀, 찬양팀, 새친구팀, 사랑팀, 예배지원팀, 공과팀 중에서 선택하세요.")
        return None
    try:
        grade = _optional_org_int(grade_text)
        klass = _optional_org_int(class_text)
    except ValueError as exc:
        _alert(str(exc))
        return None
    return year, part, grade, klass, name_text, member_type1


def _handle_delete(
    year_text: str,
    part_text: str,
    grade_text: str,
    class_text: str,
    name_text: str,
    member_type1: str,
) -> bool:
    """year, teacher_name, part, member_type1로만 한 행을 지운다."""
    edit_raw = st.session_state.get("teacher_edit_key")
    try:
        if edit_raw:
            # 그리드에서 고른 행의 키만 보낸다. 입력 칸을 바꿔도 다른 행이 지워지지 않는다.
            key = _as_teacher_key(edit_raw)
        else:
            parsed = _parse_teacher_key(
                year_text,
                part_text,
                grade_text,
                class_text,
                name_text,
                member_type1,
            )
            if parsed is None:
                return False
            year, part, _grade, _klass, name, member_type1 = parsed
            key = _make_teacher_key(year, name, part, member_type1)
        _delete_teacher(key)
    except Exception as exc:  # noqa: BLE001
        _alert(f"삭제하지 못했습니다: {exc}")
        return False

    st.session_state["teacher_clear_requested"] = True
    _refresh_teacher_list(key["year"])
    return True


def _apply_form_overrides() -> None:
    """선택 행을 위젯이 그려지기 전에 입력 칸에 반영한다."""
    if st.session_state.pop("teacher_clear_requested", False):
        _clear_form()
        return

    saved_birth_date = st.session_state.pop("teacher_pending_birth_date", None)
    if saved_birth_date is not None:
        st.session_state["teacher_input_birth_date"] = saved_birth_date

    fill = st.session_state.pop("teacher_pending_fill", None)
    if not fill:
        return
    st.session_state["teacher_input_year"] = fill["year"]
    st.session_state["teacher_input_part"] = fill["part"]
    st.session_state["teacher_input_grade"] = fill["grade"]
    st.session_state["teacher_input_class"] = fill["class"]
    st.session_state["teacher_input_name"] = fill["name"]
    st.session_state["teacher_input_birth_date"] = fill.get("birth_date", "")
    st.session_state["teacher_input_phone"] = fill["phone"]
    st.session_state["teacher_input_type"] = fill["member_type1"]
    st.session_state["teacher_input_type2"] = fill["member_type2"]
    st.session_state["teacher_input_type3"] = fill["member_type3"]
    st.session_state["teacher_input_address"] = fill["address"]
    st.session_state["teacher_edit_key"] = _as_teacher_key(fill["key"])


def _queue_selected_row(rows: list[dict], selected: list[int]) -> None:
    """고른 행이 바뀌면 입력 칸에 넣기 위해 한 번 더 그린다."""
    if not selected:
        return
    index = selected[0]
    if index < 0 or index >= len(rows):
        return
    row = rows[index]
    year = int(row["year"])
    part = row.get("part")
    grade = row.get("grade")
    klass = row.get("class")
    name = str(row.get("teacher_name") or "")
    member_type1 = str(row.get("member_type1") or "").strip()
    sig = (str(year), str(part), name, member_type1)
    if sig == st.session_state.get("teacher_loaded_sig"):
        return
    try:
        key = {
            "year": year,
            "teacher_name": name.strip(),
            "part": _require_part(part),
            "member_type1": _required_type(member_type1),
        }
    except ValueError:
        return
    st.session_state["teacher_loaded_sig"] = sig
    st.session_state["teacher_pending_fill"] = {
        "year": str(year),
        "part": str(key["part"]),
        "grade": "" if grade is None else str(grade),
        "class": "" if klass is None else str(klass),
        "name": name,
        "birth_date": "" if row.get("birth_date") is None else str(row.get("birth_date")),
        "phone": "" if row.get("phone") is None else str(row.get("phone")),
        "member_type1": (
            str(row.get("member_type1")).strip()
            if str(row.get("member_type1") or "").strip() in TEACHER_TYPE_OPTIONS
            else TEACHER_TYPE_OPTIONS[0]
        ),
        "member_type2": "" if row.get("member_type2") is None else str(row.get("member_type2")),
        "member_type3": "" if row.get("member_type3") is None else str(row.get("member_type3")),
        "address": "" if row.get("address") is None else str(row.get("address")),
        "key": key,
    }
    st.rerun()


def _grid_part_options(rows: list[dict]) -> list[str]:
    """데이터 영역 부 필터. 해당 연도에 있는 부만 고를 수 있다."""
    parts = {
        number
        for row in rows
        if (number := _parse_positive_int(row.get("part"))) is not None
    }
    return [GRID_PART_ALL, *[str(part) for part in sorted(parts)]]


def render() -> None:
    """담임 정보 입력과 연도별 목록."""
    _apply_form_overrides()
    _apply_pending_list_year()

    version = int(st.session_state.get("teacher_data_version", 0))
    year_options = _list_year_options()
    if st.session_state.get("teacher_list_year") not in year_options:
        st.session_state["teacher_list_year"] = (
            DEFAULT_YEAR if DEFAULT_YEAR in year_options else year_options[0]
        )

    year_col, _ = st.columns([1, 5], vertical_alignment="bottom")
    with year_col:
        selected_year = st.selectbox(
            "기준 연도",
            options=year_options,
            index=year_options.index(st.session_state["teacher_list_year"]),
            key="teacher_list_year",
            accept_new_options=False,
            filter_mode=None,
        )

    st.markdown(
        """
        <style>
        [data-testid="stBottom"] {
            position: fixed !important;
            left: 0 !important;
            right: 0 !important;
            bottom: 0 !important;
            width: 100% !important;
            z-index: 1000;
            background: var(--background-color);
            padding-bottom: env(safe-area-inset-bottom);
        }
        [data-testid="stChatInput"] textarea {
            min-height: 2rem !important;
            height: 2rem !important;
            padding-top: 0.25rem;
            padding-bottom: 0.25rem;
            line-height: 1.3;
        }
        [data-testid="stChatInput"],
        [data-testid="stBottomBlockContainer"] {
            padding-top: 0.15rem;
            padding-bottom: 0.15rem;
        }
        .block-container {
            padding-bottom: 4.5rem;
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
            line-height: 1.2;
        }
        .tree-section .tree-title {
            margin: 0 !important;
            padding: 0;
            font-size: 1rem;
            font-weight: 700;
            line-height: 1.2;
        }
        .tree-section .tree-hint {
            margin: 0.12rem 0 0 !important;
            padding: 0;
            font-size: 0.78rem;
            font-weight: 400;
            line-height: 1.35;
            opacity: 0.75;
        }
        [data-testid="stElementContainer"]:has(.tree-section) {
            margin-bottom: 0.1rem;
        }
        [data-testid="stElementContainer"]:has(.tree-section) [data-testid="stMarkdownContainer"] {
            margin-bottom: 0;
        }
        .data-filter-label {
            margin: 0 !important;
            padding: 0;
            font-size: 1rem;
            font-weight: 700;
            line-height: 1.2;
            white-space: nowrap !important;
        }
        .data-type-label {
            margin: 0 !important;
            padding: 0;
            font-size: 0.82rem;
            font-weight: 500;
            line-height: 1.2;
            white-space: nowrap;
        }
        [data-testid="stElementContainer"]:has(.data-type-filter),
        [data-testid="stElementContainer"]:has(.data-part-filter) {
            display: none !important;
        }
        [data-testid="stHorizontalBlock"]:has(.data-filter-label) {
            align-items: center !important;
            border-top: 2px solid rgba(128, 128, 128, 0.55);
            margin: 0.15rem 0 0.45rem;
            padding-top: 0.22rem;
            gap: 0.45rem;
            flex-wrap: nowrap !important;
        }
        [data-testid="stHorizontalBlock"]:has(.data-filter-label) [data-testid="stMarkdownContainer"] {
            margin-bottom: 0;
        }
        [data-testid="stColumn"]:has(.data-part-filter) {
            flex: 0 0 5.5rem !important;
            width: 5.5rem !important;
            min-width: 5.5rem !important;
            max-width: 5.5rem !important;
        }
        [data-testid="stColumn"]:has(.data-type-filter) {
            flex: 0 0 6.4rem !important;
            width: 6.4rem !important;
            min-width: 6.4rem !important;
            max-width: 6.4rem !important;
        }
        [data-testid="stColumn"]:has(.data-type-label) {
            flex: 0 0 auto !important;
            width: auto !important;
        }
        [data-testid="stColumn"]:has(.data-filter-label) {
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 2.8rem !important;
        }
        [data-testid="stColumn"]:has(.st-key-teacher_excel_download) {
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 3.4rem !important;
        }
        [data-testid="stColumn"]:has(.st-key-teacher_excel_download) [data-testid="stVerticalBlock"] {
            gap: 0 !important;
            justify-content: center !important;
        }
        [data-testid="stColumn"]:has(.st-key-teacher_excel_download) [data-testid="stElementContainer"],
        [data-testid="stColumn"]:has(.data-filter-label) [data-testid="stElementContainer"] {
            margin: 0 !important;
            padding: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.data-filter-label) [data-testid="stDownloadButton"] {
            display: flex !important;
            align-items: center !important;
            height: auto !important;
            min-height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.data-filter-label) [data-testid="stDownloadButton"] button {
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
        [data-testid="stHorizontalBlock"]:has(.data-filter-label) [data-testid="stDownloadButton"] button p,
        [data-testid="stHorizontalBlock"]:has(.data-filter-label) [data-testid="stDownloadButton"] p {
            margin: 0 !important;
            padding: 0 !important;
            font-size: 0.78rem !important;
            font-weight: 700;
            line-height: 1 !important;
        }
        [data-testid="stColumn"]:has(.data-part-filter) [data-testid="stVerticalBlock"],
        [data-testid="stColumn"]:has(.data-type-filter) [data-testid="stVerticalBlock"] {
            gap: 0 !important;
        }
        [data-testid="stColumn"]:has(.data-part-filter) [data-testid="stSelectbox"] [data-baseweb="select"] > div,
        [data-testid="stColumn"]:has(.data-type-filter) [data-testid="stSelectbox"] [data-baseweb="select"] > div {
            min-height: 1.55rem !important;
            height: 1.55rem !important;
            padding-top: 0 !important;
            padding-bottom: 0 !important;
            font-size: 0.78rem !important;
        }
        [data-testid="stColumn"]:has(.data-part-filter) [data-testid="stSelectbox"] [data-baseweb="select"] span,
        [data-testid="stColumn"]:has(.data-type-filter) [data-testid="stSelectbox"] [data-baseweb="select"] span {
            font-size: 0.78rem !important;
            line-height: 1.2 !important;
        }
        @media (max-width: 768px) {
            [data-testid="stHorizontalBlock"]:has(.data-filter-label) {
                flex-wrap: nowrap !important;
                gap: 0.28rem;
            }
            [data-testid="stHorizontalBlock"]:has(.data-filter-label) > [data-testid="stColumn"] {
                flex-grow: 0 !important;
                flex-shrink: 1 !important;
                min-width: 0 !important;
            }
            [data-testid="stColumn"]:has(.data-part-filter) {
                flex: 0 0 5.5rem !important;
                width: 5.5rem !important;
                min-width: 5.5rem !important;
                max-width: 5.5rem !important;
            }
            [data-testid="stColumn"]:has(.data-type-filter) {
                flex: 0 0 6.4rem !important;
                width: 6.4rem !important;
                min-width: 6.4rem !important;
                max-width: 6.4rem !important;
            }
            [data-testid="stHorizontalBlock"]:has(.data-filter-label) > [data-testid="stColumn"]:has(.data-filter-label) {
                flex: 0 0 auto !important;
                flex-shrink: 0 !important;
                width: auto !important;
                min-width: max-content !important;
                max-width: none !important;
            }
            [data-testid="stHorizontalBlock"]:has(.data-filter-label) > [data-testid="stColumn"]:has(.st-key-teacher_excel_download) {
                flex: 0 0 auto !important;
                flex-shrink: 0 !important;
                width: auto !important;
                min-width: 3.2rem !important;
                max-width: none !important;
            }
            [data-testid="stHorizontalBlock"]:has(.data-filter-label) > [data-testid="stColumn"]:last-child {
                display: none !important;
            }
            [data-testid="stHorizontalBlock"]:has(.st-key-teacher_input_year),
            [data-testid="stHorizontalBlock"]:has(.st-key-teacher_input_birth_date) {
                flex-wrap: wrap !important;
                gap: 0.45rem 0.5rem !important;
            }
            [data-testid="stHorizontalBlock"]:has(.st-key-teacher_input_year) > [data-testid="stColumn"],
            [data-testid="stHorizontalBlock"]:has(.st-key-teacher_input_birth_date) > [data-testid="stColumn"] {
                min-width: 0 !important;
                max-width: none !important;
            }
            [data-testid="stColumn"]:has(.st-key-teacher_input_year),
            [data-testid="stColumn"]:has(.st-key-teacher_input_birth_date),
            [data-testid="stColumn"]:has(.st-key-teacher_input_address) {
                flex: 1 1 100% !important;
                width: 100% !important;
            }
            [data-testid="stColumn"]:has(.st-key-teacher_input_part),
            [data-testid="stColumn"]:has(.st-key-teacher_input_grade),
            [data-testid="stColumn"]:has(.st-key-teacher_input_class),
            [data-testid="stColumn"]:has(.st-key-teacher_input_type),
            [data-testid="stColumn"]:has(.st-key-teacher_input_type2),
            [data-testid="stColumn"]:has(.st-key-teacher_input_type3) {
                flex: 1 1 calc((100% - 1rem) / 3) !important;
                width: calc((100% - 1rem) / 3) !important;
            }
            [data-testid="stColumn"]:has(.st-key-teacher_input_name),
            [data-testid="stColumn"]:has(.st-key-teacher_input_phone),
            [data-testid="stColumn"]:has(.st-key-teacher_save_btn),
            [data-testid="stColumn"]:has(.st-key-teacher_delete_btn) {
                flex: 1 1 calc((100% - 0.5rem) / 2) !important;
                width: calc((100% - 0.5rem) / 2) !important;
            }
            [data-testid="stColumn"]:has(.st-key-teacher_input_year) [data-testid="stTextInput"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_part) [data-testid="stTextInput"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_grade) [data-testid="stTextInput"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_class) [data-testid="stTextInput"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_name) [data-testid="stTextInput"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_phone) [data-testid="stTextInput"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_type) [data-testid="stSelectbox"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_type2) [data-testid="stTextInput"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_type3) [data-testid="stTextInput"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_birth_date) [data-testid="stTextInput"],
            [data-testid="stColumn"]:has(.st-key-teacher_input_address) [data-testid="stTextInput"] {
                width: 100% !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    try:
        fetched = _fetch_teachers(int(selected_year), version)
    except Exception as exc:  # noqa: BLE001
        st.error(f"담임 목록을 불러오지 못했습니다: {exc}")
        fetched = None

    part_options = _grid_part_options(fetched or [])
    if st.session_state.get("teacher_grid_part") not in part_options:
        st.session_state["teacher_grid_part"] = GRID_PART_ALL

    title_col, excel_col, part_label_col, part_col, type_label_col, type_col, _ = st.columns(
        [0.7, 0.5, 0.28, 0.65, 0.45, 0.7, 3.5],
        vertical_alignment="center",
    )
    with title_col:
        st.markdown('<p class="data-filter-label">데이터</p>', unsafe_allow_html=True)
    with part_label_col:
        st.markdown('<p class="data-type-label">부</p>', unsafe_allow_html=True)
    with part_col:
        st.markdown('<span class="data-part-filter"></span>', unsafe_allow_html=True)
        part_filter = st.selectbox(
            "부",
            options=part_options,
            key="teacher_grid_part",
            label_visibility="collapsed",
            accept_new_options=False,
            filter_mode=None,
        )
    with type_label_col:
        st.markdown('<p class="data-type-label">유형1</p>', unsafe_allow_html=True)
    with type_col:
        st.markdown('<span class="data-type-filter"></span>', unsafe_allow_html=True)
        if not st.session_state.get("teacher_grid_type_ready"):
            st.session_state["teacher_grid_type"] = GRID_TYPE_OPTIONS[0]
            st.session_state["teacher_grid_type_ready"] = True
        elif st.session_state.get("teacher_grid_type") not in GRID_TYPE_OPTIONS:
            st.session_state["teacher_grid_type"] = GRID_TYPE_OPTIONS[0]
        type_filter = st.selectbox(
            "유형1",
            options=list(GRID_TYPE_OPTIONS),
            key="teacher_grid_type",
            label_visibility="collapsed",
            accept_new_options=False,
            filter_mode=None,
        )

    rows = fetched
    if rows is not None:
        if part_filter != GRID_PART_ALL:
            wanted_part = int(part_filter)
            rows = [
                row
                for row in rows
                if _parse_positive_int(row.get("part")) == wanted_part
            ]
        if type_filter != "전체":
            rows = [
                row
                for row in rows
                if str(row.get("member_type1") or "").strip() == type_filter
            ]

    with excel_col:
        can_download = bool(rows)
        st.download_button(
            "엑셀",
            data=_teacher_xlsx(rows) if can_download else b"",
            file_name=_teacher_excel_file_name(int(selected_year), part_filter, type_filter),
            mime=_XLSX_MIME,
            key="teacher_excel_download",
            disabled=not can_download,
            help="테이블에 보이는 순서대로 엑셀을 받습니다.",
            width="content",
        )

    if rows is not None and not rows:
        if part_filter == GRID_PART_ALL and type_filter == "전체":
            scope = "전체"
        elif part_filter == GRID_PART_ALL:
            scope = type_filter
        elif type_filter == "전체":
            scope = f"{part_filter}부"
        else:
            scope = f"{part_filter}부 {type_filter}"
        st.info(f"{selected_year}년 {scope} 데이터가 없습니다.")
    elif rows:
        labels = [label for _key, label in GRID_COLUMNS]
        generation = int(st.session_state.get("teacher_grid_generation", 0))
        visible_rows = min(len(rows), VISIBLE_ROWS)
        selected = st.dataframe(
            _to_display_rows(rows),
            hide_index=True,
            use_container_width=True,
            height=GRID_ROW_HEIGHT * (visible_rows + 1),
            column_order=labels,
            on_select="rerun",
            selection_mode="single-row",
            key=f"teacher_grid_{selected_year}_{part_filter}_{type_filter}_{generation}",
            column_config={
                label: st.column_config.TextColumn(
                    label,
                    width=COLUMN_WIDTHS[label],
                    alignment="left" if label == "주소" else "center",
                )
                for label in labels
            },
        )
        _queue_selected_row(rows, list(selected.selection.rows))

    st.markdown(
        """
        <div class="tree-section">
            <p class="tree-title">담임 정보</p>
            <p class="tree-hint">수정: 테이블에서 체크박스 선택</p>
            <p class="tree-hint">추가: 체크박스 선택없이 입력</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.session_state.get("teacher_input_type") not in TEACHER_TYPE_OPTIONS:
        st.session_state["teacher_input_type"] = TEACHER_TYPE_OPTIONS[0]
    (
        col_year,
        col_part,
        col_grade,
        col_class,
        col_name,
        col_phone,
        col_type,
        col_type2,
        col_type3,
    ) = st.columns(
        [0.9, 0.6, 0.6, 0.6, 1.1, 1.4, 1.0, 1.2, 1.2], vertical_alignment="bottom"
    )
    with col_year:
        year_text = st.text_input("연도", key="teacher_input_year")
    with col_part:
        part_text = st.text_input("부", key="teacher_input_part")
    with col_grade:
        grade_text = st.text_input("학년", key="teacher_input_grade")
    with col_class:
        class_text = st.text_input("반", key="teacher_input_class")
    with col_name:
        name_text = st.text_input("이름", key="teacher_input_name")
    with col_phone:
        phone_text = st.text_input("연락처", key="teacher_input_phone")
    with col_type:
        member_type1 = st.selectbox(
            "유형1",
            options=list(TEACHER_TYPE_OPTIONS),
            key="teacher_input_type",
            accept_new_options=False,
            filter_mode=None,
        )
    with col_type2:
        member_type2 = st.text_input("유형2", key="teacher_input_type2")
    with col_type3:
        member_type3 = st.text_input("유형3", key="teacher_input_type3")

    col_birth_date, col_address, col_save, col_delete = st.columns(
        [1.0, 3.2, 0.7, 0.7], vertical_alignment="bottom"
    )
    with col_birth_date:
        birth_date_text = st.text_input(
            "생년월일",
            key="teacher_input_birth_date",
            placeholder="YYYY-MM-DD",
        )
    with col_address:
        address_text = st.text_input("주소", key="teacher_input_address")
    with col_save:
        submitted = st.button("저장", use_container_width=True, key="teacher_save_btn")
    with col_delete:
        deleted = st.button("삭제", use_container_width=True, key="teacher_delete_btn")

    if submitted:
        saved = _handle_save(
            year_text,
            part_text,
            grade_text,
            class_text,
            name_text,
            phone_text,
            address_text,
            member_type1,
            member_type2,
            member_type3,
            birth_date_text,
        )
        if saved is not None:
            st.session_state["teacher_saved_msg"] = True
            _refresh_teacher_list(saved)
            st.rerun()

    if deleted:
        if _handle_delete(
            year_text,
            part_text,
            grade_text,
            class_text,
            name_text,
            member_type1,
        ):
            st.session_state["teacher_deleted_msg"] = True
            st.rerun()

    if st.session_state.pop("teacher_saved_msg", False):
        st.success("저장했습니다.")
    if st.session_state.pop("teacher_deleted_msg", False):
        st.success("삭제했습니다.")

    # 화면 필터와 상관없이 기준 연도 전체 명단으로 답한다.
    if fetched is not None:
        _render_chat(
            fetched,
            messages_key="teacher_messages",
            error_key="teacher_chat_error",
            pre_prompt=PRE_PROMPT.replace("TODAY_PLACEHOLDER", _today()),
            reference_note="아래 members(담임·운영단 선생님 명단)만 참고해서 답하라.",
            placeholder="(ChatGPT) 선생님 정보에 대해 질문하세요.",
        )
