"""디모데 업로드용 엑셀: 기준 연도 학생을 조직 컬럼 양식으로 만든다."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ORG_CATEGORY = "어린이"
ORG1 = "03.유년"

HEADERS = (
    "교인 id",
    "교인 이름",
    "연도",
    "조직구분",
    "조직1",
    "조직2",
    "조직3",
    "조직4",
    "활동 여부",
    "기존 활동여부",
    "등록일",
)
_MEMBER_COLUMNS = "id,name,name_distinct,year,part,grade,class"
_FONT = "맑은 고딕"
_HEADER_FILL = PatternFill(fill_type="solid", fgColor="D9D9D9")
_THIN = Side(style="thin", color="B0B0B0")
_WIDTHS = (12, 16, 10, 12, 12, 12, 12, 12, 12, 14, 14)


def file_name(year: int) -> str:
    return f"디모데_업로드_{int(year)}.xlsx"


def _secret(name: str) -> str:
    import streamlit as st

    try:
        value = st.secrets[name]
    except Exception as exc:  # noqa: BLE001
        raise KeyError(f"secrets에 '{name}' 이(가) 없습니다.") from exc
    text = str(value).strip()
    if not text:
        raise ValueError(f"secrets '{name}' 값이 비어 있습니다.")
    return text


def _as_int(value: object) -> int | None:
    try:
        if isinstance(value, bool) or value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_text(value: object) -> str:
    if value is None:
        return ""
    return str(value).strip()


def member_display_name(row: dict[str, Any]) -> str:
    """이름과 이름 구분을 붙여 교인 이름을 만든다. 예: 강다니엘 + A → 강다니엘A"""
    return f"{_as_text(row.get('name'))}{_as_text(row.get('name_distinct'))}"


def org2_from_part(part: object) -> str:
    """part 1 → 유년1부, part 2 → 유년2부."""
    part_no = _as_int(part)
    if part_no is None:
        return ""
    return f"유년{part_no}부"


def org3_from_grade(grade: object) -> str:
    """grade 1 → 1학년."""
    grade_no = _as_int(grade)
    if grade_no is None:
        return ""
    return f"{grade_no}학년"


def org4_from_class(klass: object) -> str:
    """class 1 → 01반, 15 → 15반."""
    class_no = _as_int(klass)
    if class_no is None:
        return ""
    return f"{class_no:02d}반"


def _sort_key(row: dict[str, Any]) -> tuple:
    part = _as_int(row.get("part"))
    grade = _as_int(row.get("grade"))
    klass = _as_int(row.get("class"))
    name = _as_text(row.get("name"))
    distinct = _as_text(row.get("name_distinct"))
    member_id = _as_int(row.get("id")) or 0
    missing = part is None or grade is None or klass is None
    return (missing, part or 0, grade or 0, klass or 0, name, distinct, member_id)


def fetch_members(year: int) -> list[dict[str, Any]]:
    """기준 연도 srnch_members를 모두 읽는다."""
    from tab11_student import _db_client, _supabase_url

    client = _db_client(_supabase_url(_secret("SUPABASE_PROJECT")), _secret("SUPABASE_KEY"))
    found: list[dict[str, Any]] = []
    start = 0
    page = 1000
    while True:
        response = (
            client.table("srnch_members")
            .select(_MEMBER_COLUMNS)
            .eq("year", int(year))
            .range(start, start + page - 1)
            .execute()
        )
        batch = response.data or []
        found.extend(row for row in batch if isinstance(row, dict))
        if len(batch) < page:
            break
        start += page
    found.sort(key=_sort_key)
    return found


def member_excel_row(row: dict[str, Any], year: int) -> list[Any]:
    """첨부 양식 한 줄. 활동 여부·기존 활동여부·등록일은 공백이다."""
    return [
        _as_int(row.get("id")),
        member_display_name(row),
        int(year),
        ORG_CATEGORY,
        ORG1,
        org2_from_part(row.get("part")),
        org3_from_grade(row.get("grade")),
        org4_from_class(row.get("class")),
        "",
        "",
        "",
    ]


def build_upload_xlsx(year: int) -> tuple[bytes, int]:
    """기준 연도 학생 전체를 디모데 업로드 엑셀로 만든다."""
    members = fetch_members(year)
    book = Workbook()
    sheet = book.active
    sheet.title = "디모데업로드"
    header_font = Font(name=_FONT, size=10, bold=True)
    body_font = Font(name=_FONT, size=10)
    center = Alignment(horizontal="center", vertical="center")
    left = Alignment(horizontal="left", vertical="center")
    border = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)

    for col, label in enumerate(HEADERS, start=1):
        cell = sheet.cell(row=1, column=col, value=label)
        cell.font = header_font
        cell.fill = _HEADER_FILL
        cell.alignment = center
        cell.border = border

    for index, member in enumerate(members, start=2):
        values = member_excel_row(member, year)
        for col, value in enumerate(values, start=1):
            cell = sheet.cell(row=index, column=col, value=value if value != "" else None)
            cell.font = body_font
            cell.alignment = left if col == 2 else center
            cell.border = border

    for col, width in enumerate(_WIDTHS, start=1):
        sheet.column_dimensions[get_column_letter(col)].width = width
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{max(1, len(members) + 1)}"
    sheet.freeze_panes = "A2"
    sheet.row_dimensions[1].height = 20

    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue(), len(members)
