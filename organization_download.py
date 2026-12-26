"""조직도 엑셀 다운로드: 파일 생성과 조직도 영역의 다운로드 버튼을 처리한다."""

from __future__ import annotations

import base64
import re
from io import BytesIO

import streamlit as st
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import pixels_to_EMU, points_to_pixels
from PIL import Image as PILImage
from PIL import ImageOps
from tab10_tree import (
    UNASSIGNED_CLASS,
    _ClassRows,
    _ORG_PASTOR_NAME,
    _as_int,
    _chosen_photo,
    _class_has_lead,
    _class_name,
    _class_teacher_names,
    _class_team,
    _group_rows,
    _lead_groups,
    _staff_is_lead,
    _staff_sort_key,
    _staff_type2_key,
    _teachers_of,
)
from tab11_student import DEFAULT_YEAR

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _staff_excel_columns(staff: list[dict]) -> tuple[list[tuple[str, list[str], list[str]]], int]:
    """유형1마다 (유형1, 1부 이름, 2부 이름)과 팀장 줄 수. 팀장 줄을 모든 열에서 맞추고, 2부가 아니면 1부 열에 둔다."""
    grouped: dict[str, list[dict]] = {}
    for row in staff:
        kind = str(row.get("member_type1") or "").strip() or "미지정"
        grouped.setdefault(kind, []).append(row)
    split: list[tuple[str, list[list[dict]], list[list[dict]]]] = []
    for kind in sorted(grouped, key=_staff_sort_key):
        leads: list[list[dict]] = [[], []]
        others: list[list[dict]] = [[], []]
        for row in grouped[kind]:
            side = 1 if _as_int(row.get("part")) == 2 else 0
            (leads if _staff_is_lead(row) else others)[side].append(row)
        split.append((kind, leads, others))
    lead_lines = max((len(people) for _, leads, _ in split for people in leads), default=0)

    def name(row: dict) -> str:
        return str(row.get("teacher_name") or "").strip() or "(이름 없음)"

    def other_key(row: dict) -> tuple:
        return (_staff_type2_key(str(row.get("member_type2") or "").strip()), name(row))

    columns: list[tuple[str, list[str], list[str]]] = []
    for kind, leads, others in split:
        lines = []
        for side in (0, 1):
            head = sorted(name(row) for row in leads[side])
            head += [""] * (lead_lines - len(head))
            lines.append(head + [name(row) for row in sorted(others[side], key=other_key)])
        columns.append((kind, lines[0], lines[1]))
    return columns, lead_lines


def _dept_excel_groups(classes: dict[int, list[dict]]) -> list[list[tuple[str, str, list[dict]]]]:
    """팀장 반부터 하위 반까지 (반, 담임, 학생) 줄 목록."""
    groups: list[list[tuple[str, str, list[dict]]]] = []
    for head, subs in _lead_groups(classes):
        if head is None:
            head, subs = subs[0], subs[1:]
        groups.append(
            [
                (
                    _class_name(klass),
                    ", ".join(_class_teacher_names(classes[klass])),
                    classes[klass],
                )
                for klass in (head, *subs)
            ]
        )
    return groups


_EXCEL_TEAM_ORDER = ("기섬부", "행정팀", "찬양팀", "예배지원팀", "공과팀", "새친구팀", "사랑팀")
_EXCEL_LEADERS = (
    ("지도", "김희정 전도사님", "010-3580-6748", _ORG_PASTOR_NAME),
    ("교장", "오정호 담임목사님", "", "오정호"),
)
_EXCEL_FONT = "맑은 고딕"
_EXCEL_TEACHER_FILL = PatternFill(fill_type="solid", fgColor="FDE9D9")
_EXCEL_ASSISTANT_FILL = PatternFill(fill_type="solid", fgColor="E2EFDA")
_EXCEL_MEDIUM = Side(style="medium")


def _excel_person_fill(kind: str) -> PatternFill | None:
    """부서 담임은 살구색, 보조는 옅은 초록색이다."""
    if kind == "homeroom":
        return _EXCEL_TEACHER_FILL
    if kind == "assistant":
        return _EXCEL_ASSISTANT_FILL
    return None


_EXCEL_THIN = Side(style="thin")
_EXCEL_NONE = Side(style=None)


def _excel_side(flag: str) -> Side:
    if flag == "m":
        return _EXCEL_MEDIUM
    if flag == "t":
        return _EXCEL_THIN
    return _EXCEL_NONE


def _excel_phone(phone: str, *, full: bool = False) -> str:
    """연락처를 010-0000-0000으로 맞춘다. 표 안은 010을 뺀 뒤 네 자리만 쓴다."""
    raw = str(phone or "").strip()
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("010"):
        body = f"{digits[3:7]}-{digits[7:]}"
        return f"010-{body}" if full else body
    if len(digits) == 8:
        body = f"{digits[:4]}-{digits[4:]}"
        return f"010-{body}" if full else body
    return raw


def _excel_header(title: str) -> str:
    if title == "예배지원팀":
        return "예배\n지원팀"
    return title


def _excel_named(rows: list[dict], *, part: bool = False) -> list[dict]:
    """같은 이름은 한 번만 남긴다. part면 부가 다를 때 둘 다 남긴다."""
    found: dict[tuple, dict] = {}
    for row in rows:
        name = str(row.get("teacher_name") or "").strip()
        if not name:
            continue
        key = (name, _as_int(row.get("part")) if part else None)
        if key not in found:
            found[key] = row
    return list(found.values())


def _excel_person(
    row: dict,
    number: int | None = None,
    *,
    kind: str = "teacher",
    suffix: str = "",
) -> tuple[str, str, str, str]:
    """(표시 이름, 전화, 사진 이름, 구분). 부서 담임은 homeroom, 보조는 assistant이다."""
    name = str(row.get("teacher_name") or "").strip() or "(이름 없음)"
    phone = str(row.get("phone") or "").strip()
    shown = f"{name} {suffix}".strip() if suffix else name
    label = f"{number} {shown}" if number else shown
    return label, phone, name, kind


def _excel_student(row: dict, number: int) -> tuple[str, str, str, str]:
    """반 학생. 순번·이름·연락처(mobile)를 붙이고 사진은 photo/student/{이름}{이름구분}에서 찾는다."""
    name = str(row.get("name") or "").strip()
    mark = str(row.get("name_distinct") or "").strip()
    shown = f"{name}{mark}" or "(이름 없음)"
    phone = str(row.get("mobile") or row.get("phone") or "").strip()
    return f"{number} {shown}", phone, f"{name}{mark}", "student"


def _excel_staff_parts(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """팀장과 나머지를 나눈다. 팀장이 없으면 첫 줄은 비워 다른 열의 팀장과 줄을 맞춘다."""
    leads = [row for row in rows if _staff_is_lead(row)]
    rest = [row for row in rows if not _staff_is_lead(row)]
    leads.sort(key=lambda row: str(row.get("teacher_name") or ""))
    rest.sort(
        key=lambda row: (
            _staff_type2_key(str(row.get("member_type2") or "").strip()),
            str(row.get("teacher_name") or ""),
        )
    )
    return leads, rest


def _excel_staff_people(rows: list[dict], lead_slots: int) -> list[tuple[str, str, str, str]]:
    leads, rest = _excel_staff_parts(rows)
    people = [_excel_person(row) for row in leads]
    people.extend([("", "", "", "teacher")] * max(0, lead_slots - len(leads)))
    people.extend(_excel_person(row) for row in rest)
    return people


def _excel_class_number(klass: int | None) -> int | None:
    """담임 이름 왼쪽에 붙일 반 번호. 미배정은 번호를 붙이지 않는다."""
    if klass is None or klass == UNASSIGNED_CLASS:
        return None
    return klass


def _excel_column_people(
    class_lists: list[tuple[int, list[dict]]],
    extra: list[dict] | None = None,
    *,
    with_students: bool = False,
) -> list[tuple[str, str, str, str]]:
    """팀장 반부터 각 담임·보조 이름 왼쪽에 그 반(class) 번호를 붙인다.

    보조는 이름 오른쪽에 '보조'를 붙이고 그 반 뒤에 둔다.
    with_students면 그 반 선생님 바로 아래에 학생을 1번부터 둔다.
    """
    people: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()

    def add(row: dict, klass: int | None) -> None:
        name = str(row.get("teacher_name") or "").strip()
        if not name or name in seen:
            return
        seen.add(name)
        is_assistant = str(row.get("member_type2") or "").strip() == "보조"
        suffix = "보조" if is_assistant else ""
        people.append(
            _excel_person(
                row,
                _excel_class_number(klass),
                kind="assistant" if is_assistant else "homeroom",
                suffix=suffix,
            )
        )

    for klass, item in class_lists:
        if isinstance(item, _ClassRows):
            teacher_rows = item.teachers
            students = list(item) if with_students else []
        else:
            teacher_rows = item
            students = []
        named = _excel_named(teacher_rows)
        regular = [row for row in named if str(row.get("member_type2") or "").strip() != "보조"]
        helpers = [row for row in named if str(row.get("member_type2") or "").strip() == "보조"]
        regular.sort(
            key=lambda row: (
                str(row.get("member_type2") or "").strip() != "팀장",
                str(row.get("teacher_name") or ""),
            )
        )
        helpers.sort(key=lambda row: str(row.get("teacher_name") or ""))
        for row in regular:
            add(row, klass)
        for row in helpers:
            add(row, klass)
        for student_number, member in enumerate(students, start=1):
            people.append(_excel_student(member, student_number))
    for row in extra or []:
        add(row, None)
    return people


def _excel_homeroom_columns(
    classes: dict[int, list[dict]],
    part: int,
    grade: int,
    assistants: list[dict],
    used_assistants: set[str],
    *,
    with_students: bool = False,
) -> list[tuple[str, list[tuple[str, str, str, str]]]]:
    """팀장 반과 그 아래 반을 한 팀 열로 모은다. 머리글은 팀명(유형3)이다."""
    columns: list[tuple[str, list[tuple[str, str, str, str]]]] = []
    for head, subs in _lead_groups(classes):
        if head is None:
            for klass in subs:
                columns.append(
                    (
                        _class_name(klass),
                        _excel_column_people([(klass, classes[klass])], with_students=with_students),
                    )
                )
            continue
        team = _class_team(classes[head]) if _class_has_lead(classes[head]) else ""
        klasses = [head, *subs]
        extra: list[dict] = []
        for row in assistants:
            name = str(row.get("teacher_name") or "").strip()
            if (
                not team
                or not name
                or name in used_assistants
                or str(row.get("member_type3") or "").strip() != team
                or _as_int(row.get("part")) not in (None, part)
                or _as_int(row.get("grade")) not in (None, grade)
            ):
                continue
            extra.append(row)
            used_assistants.add(name)
        title = team or ("미배정" if head == UNASSIGNED_CLASS else _class_name(head))
        columns.append(
            (
                title,
                _excel_column_people(
                    [(klass, classes[klass]) for klass in klasses],
                    extra,
                    with_students=with_students,
                ),
            )
        )
    return columns


def _excel_board_columns(
    rows: list[dict],
    staff: list[dict],
    homerooms: list[dict],
    assistants: list[dict],
    *,
    with_students: bool = False,
) -> list[tuple[str, list[str] | None, list[list[tuple[str, str, str, str]]]]]:
    """(머리글, 1부·2부 글자 또는 None, 칸별 사람 목록). 기섬부는 부를 나누지 않는다."""
    grouped: dict[str, list[dict]] = {}
    for row in staff:
        kind = str(row.get("member_type1") or "").strip()
        if not kind or kind == "담임":
            continue
        grouped.setdefault(kind, []).append(row)
    for kind in list(grouped):
        grouped[kind] = _excel_named(grouped[kind], part=True)

    ordered = [kind for kind in _EXCEL_TEAM_ORDER if kind in grouped]
    ordered.extend(sorted((kind for kind in grouped if kind not in ordered), key=_staff_sort_key))
    sides_by_kind: list[tuple[str, list[str] | None, list[list[dict]]]] = []
    for kind in ordered:
        people = grouped[kind]
        parts = {_as_int(row.get("part")) for row in people}
        if kind != "기섬부" and 1 in parts and 2 in parts:
            sides: list[list[dict]] = [[], []]
            for row in people:
                sides[1 if _as_int(row.get("part")) == 2 else 0].append(row)
            sides_by_kind.append((kind, ["1부", "2부"], sides))
        else:
            sides_by_kind.append((kind, None, [people]))
    lead_slots = max(
        (len(_excel_staff_parts(side)[0]) for _, _, sides in sides_by_kind for side in sides),
        default=0,
    )
    columns: list[tuple[str, list[str] | None, list[list[tuple[str, str, str, str]]]]] = []
    for kind, subtitles, sides in sides_by_kind:
        columns.append((kind, subtitles, [_excel_staff_people(side, lead_slots) for side in sides]))

    tree, _loose = _group_rows(rows, homerooms)
    homeroom_columns: list[tuple[str, list[tuple[str, str, str, str]], int, int]] = []
    used_assistants: set[str] = set()
    for part in sorted(tree):
        for grade in sorted(tree[part]):
            for label, people in _excel_homeroom_columns(
                tree[part][grade],
                part,
                grade,
                assistants,
                used_assistants,
                with_students=with_students,
            ):
                homeroom_columns.append((label, people, part, grade))
    repeated = {
        label
        for label, _people, _part, _grade in homeroom_columns
        if sum(item[0] == label for item in homeroom_columns) > 1
    }
    for label, people, part, grade in homeroom_columns:
        title = f"{label} {part}-{grade}" if label in repeated else label
        columns.append((title, None, [people]))
    return columns


@st.cache_data(show_spinner=False)
def _excel_jpeg(path: str, mtime_ns: int) -> bytes:
    """조직도 칸에 넣을 작은 사진. 원본이 커도 내려받는 파일을 가볍게 한다."""
    del mtime_ns
    with PILImage.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        image.thumbnail((180, 240))
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=72)
        return buffer.getvalue()


def _excel_picture(
    name: str,
    width: int,
    height: int,
    buffers: list[BytesIO],
    *,
    kind: str = "teacher",
) -> XLImage | None:
    path = _chosen_photo(kind, name)
    if path is None or not path.is_file():
        return None
    try:
        buffer = BytesIO(_excel_jpeg(str(path), path.stat().st_mtime_ns))
    except OSError:
        return None
    buffers.append(buffer)
    picture = XLImage(buffer)
    picture.width = width
    picture.height = height
    return picture


def _excel_col_pixels(width: float) -> int:
    """열 너비를 엑셀이 그리는 픽셀로 바꾼다. 기본 글꼴의 숫자 폭은 7픽셀이다."""
    digit = 7
    return int(((256 * width + int(128 / digit)) / 256) * digit)


def _excel_place(sheet, picture: XLImage, row: int, col: int, *, span: int = 1) -> None:
    """사진을 칸 가운데에 둔다. span은 가로로 합친 열 수다."""
    width = 0
    for offset in range(span):
        column = sheet.column_dimensions[get_column_letter(col + offset)].width
        width += _excel_col_pixels(float(column if column is not None else 8.43))
    height_pt = sheet.row_dimensions[row].height
    height = points_to_pixels(float(height_pt if height_pt else 15))
    dx = max(0, (width - int(picture.width)) // 2)
    dy = max(0, (height - int(picture.height)) // 2)
    picture.anchor = OneCellAnchor(
        _from=AnchorMarker(
            col=col - 1,
            colOff=pixels_to_EMU(dx),
            row=row - 1,
            rowOff=pixels_to_EMU(dy),
        ),
        ext=XDRPositiveSize2D(pixels_to_EMU(int(picture.width)), pixels_to_EMU(int(picture.height))),
    )
    sheet.add_image(picture)


def _excel_add(
    sheet,
    row: int,
    col: int,
    name: str,
    buffers: list[BytesIO],
    *,
    kind: str = "teacher",
    width: int = 40,
    height: int = 46,
    dx: int = 0,
) -> None:
    """칸에 사진을 붙인다. dx는 같은 칸에 여러 장을 가로로 놓을 때 쓴다."""
    picture = _excel_picture(name, width, height, buffers, kind=kind)
    if picture is None:
        return
    if dx:
        picture.anchor = OneCellAnchor(
            _from=AnchorMarker(
                col=col - 1,
                colOff=pixels_to_EMU(dx),
                row=row - 1,
                rowOff=0,
            ),
            ext=XDRPositiveSize2D(pixels_to_EMU(width), pixels_to_EMU(height)),
        )
        sheet.add_image(picture)
        return
    sheet.add_image(picture, f"{get_column_letter(col)}{row}")


def _org_board_xlsx(
    rows: list[dict],
    staff: list[dict],
    *,
    homerooms: list[dict],
    assistants: list[dict] | None = None,
    year: int,
    teacher_photos: bool = True,
    student_photos: bool = False,
    students: bool = False,
) -> bytes:
    """조직도 데이터 양식. 위는 이름과 전화번호, 사진은 켠 종류만 넣는다.

    students면 각 반 선생님 아래에 순번, 학생 이름, 연락처(mobile)를 붙인다.
    부서 담임 칸은 살구색, 보조 칸은 옅은 초록색 바탕을 칠해 학생과 구분한다.
    """
    book = Workbook()
    sheet = book.active
    sheet.title = "조직도"
    columns = _excel_board_columns(
        rows,
        staff,
        homerooms,
        assistants or [],
        with_students=students,
    )
    width = sum(len(groups) for _, _, groups in columns)
    leader_count = 3
    leader_span = leader_count * 2 + (leader_count - 1)
    width = max(width, leader_span, 1)
    first = 2
    last = first + width - 1
    sheet.column_dimensions["A"].width = 3.1
    for col in range(first, last + 1):
        sheet.column_dimensions[get_column_letter(col)].width = 10
    sheet.column_dimensions[get_column_letter(last + 1)].width = 3.1
    font_title = Font(name=_EXCEL_FONT, size=18, bold=True)
    font_head = Font(name=_EXCEL_FONT, size=11)
    font_name = Font(name=_EXCEL_FONT, size=10)
    font_phone = Font(name=_EXCEL_FONT, size=9)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    buffers: list[BytesIO] = []

    def paint(
        row: int,
        col: int,
        value: str,
        font: Font,
        left: str,
        right: str,
        top: str,
        bottom: str,
        *,
        fill: PatternFill | None = None,
    ) -> None:
        cell = sheet.cell(row=row, column=col, value=value or None)
        cell.font = font
        cell.alignment = center
        cell.border = Border(
            left=_excel_side(left),
            right=_excel_side(right),
            top=_excel_side(top),
            bottom=_excel_side(bottom),
        )
        if fill is not None:
            cell.fill = fill

    def merge(row: int, col: int, end_col: int) -> None:
        if end_col > col:
            sheet.merge_cells(start_row=row, start_column=col, end_row=row, end_column=end_col)

    sheet.merge_cells(start_row=1, start_column=first, end_row=1, end_column=last)
    title = sheet.cell(row=1, column=first, value=f"{int(year)}년도 교사 반편성")
    title.font = font_title
    title.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[1].height = 26

    chiefs = [
        row
        for row in staff
        if str(row.get("member_type2") or "").strip() == "부장"
    ]
    chiefs.sort(
        key=lambda row: (
            str(row.get("member_type1") or "").strip() != "기섬부",
            str(row.get("teacher_name") or ""),
        )
    )
    leaders = list(_EXCEL_LEADERS)
    if chiefs:
        chief_name = str(chiefs[0].get("teacher_name") or "").strip()
        leaders.append(("부장", f"{chief_name} 부장님", str(chiefs[0].get("phone") or ""), chief_name))
    else:
        leaders.append(("부장", "", "", ""))
    origin = first + max(0, (width - leader_span) // 2)
    leader_row_height = 70
    leader_photo_height = max(1, points_to_pixels(leader_row_height) - 4)
    for index, (role, name, phone, photo_name) in enumerate(leaders):
        col = origin + index * 3
        paint(3, col, role, font_head, "m", "", "m", "t")
        paint(3, col + 1, "", font_head, "", "m", "m", "t")
        merge(3, col, col + 1)
        paint(4, col, "", font_name, "m", "", "", "")
        paint(4, col + 1, "", font_name, "", "m", "", "")
        merge(4, col, col + 1)
        sheet.row_dimensions[4].height = leader_row_height if teacher_photos else 16
        phone_text = _excel_phone(phone, full=True)
        if phone_text:
            paint(5, col, name, font_name, "m", "", "", "")
            paint(5, col + 1, "", font_name, "", "m", "", "")
            merge(5, col, col + 1)
            paint(6, col, phone_text, font_phone, "m", "", "", "m")
            paint(6, col + 1, "", font_phone, "", "m", "", "m")
            merge(6, col, col + 1)
        else:
            paint(5, col, name, font_name, "m", "", "", "")
            paint(5, col + 1, "", font_name, "", "m", "", "")
            paint(6, col, "", font_name, "m", "", "", "m")
            paint(6, col + 1, "", font_name, "", "m", "", "m")
            sheet.merge_cells(start_row=5, start_column=col, end_row=6, end_column=col + 1)
        if teacher_photos and photo_name:
            picture = _excel_picture(photo_name, 100, leader_photo_height, buffers)
            if picture is not None:
                _excel_place(sheet, picture, 4, col, span=2)

    header = 8
    places: list[tuple[int, list[tuple[str, str, str, str]]]] = []
    col = first
    for _title_text, _subtitles, groups in columns:
        for people in groups:
            places.append((col, people))
            col += 1

    def paint_band(top_row: int) -> None:
        """부·팀 칸은 굵은 테두리로 감싼다. 1부와 2부도 각각 굵은 칸이다."""
        band_col = first
        for title_text, subtitles, groups in columns:
            count = len(groups)
            for offset in range(count):
                title = _excel_header(title_text) if offset == 0 else ""
                if subtitles:
                    left = "m" if offset == 0 else ""
                    right = "m" if offset == count - 1 else ""
                    paint(top_row, band_col + offset, title, font_head, left, right, "m", "m")
                    paint(top_row + 1, band_col + offset, subtitles[offset], font_head, "m", "m", "", "m")
                else:
                    paint(top_row, band_col + offset, title, font_head, "m", "m", "m", "")
                    paint(top_row + 1, band_col + offset, "", font_head, "m", "m", "", "m")
            if subtitles:
                merge(top_row, band_col, band_col + count - 1)
            else:
                sheet.merge_cells(
                    start_row=top_row,
                    start_column=band_col,
                    end_row=top_row + 1,
                    end_column=band_col,
                )
            band_col += count

    paint_band(header)
    depth = max((len(people) for _, people in places), default=0)

    def contact_rows(index: int) -> tuple[int, int]:
        if index == 0:
            return header + 2, header + 3
        return header + 5 + (index - 1) * 2, header + 6 + (index - 1) * 2

    def card_edges(index: int, count: int) -> tuple[str, str]:
        last = count <= 1 or index >= count - 1
        top = "" if index == 0 else ("m" if index == 1 else "t")
        bottom = "m" if index == 0 or last else "t"
        return top, bottom

    def draw_contact(index: int) -> None:
        name_row, phone_row = contact_rows(index)
        for place, people in places:
            if index >= len(people):
                if index == 0:
                    top, bottom = card_edges(index, 0)
                    paint(name_row, place, "", font_name, "m", "m", top, "")
                    paint(phone_row, place, "", font_phone, "m", "m", "", bottom)
                continue
            top, bottom = card_edges(index, len(people))
            label, phone, _photo, kind = people[index]
            fill = _excel_person_fill(kind)
            paint(name_row, place, label, font_name, "m", "m", top, "", fill=fill)
            paint(phone_row, place, _excel_phone(phone), font_phone, "m", "m", "", bottom, fill=fill)

    if depth:
        draw_contact(0)
        for index in range(1, depth):
            draw_contact(index)
    contact_end = contact_rows(depth - 1)[1] if depth else header + 1
    last_row = contact_end
    if teacher_photos or student_photos:
        photo_header = contact_end + 3
        paint_band(photo_header)

        def photo_rows(index: int) -> tuple[int, int]:
            if index == 0:
                return photo_header + 2, photo_header + 3
            return photo_header + 5 + (index - 1) * 2, photo_header + 6 + (index - 1) * 2

        last_row = photo_header + 1
        for index in range(depth):
            photo_row, name_row = photo_rows(index)
            sheet.row_dimensions[photo_row].height = 51
            for place, people in places:
                if index >= len(people):
                    if index == 0:
                        top, bottom = card_edges(index, 0)
                        paint(photo_row, place, "", font_name, "m", "m", top, "")
                        paint(name_row, place, "", font_name, "m", "m", "", bottom)
                    continue
                top, bottom = card_edges(index, len(people))
                label, _phone, photo_name, photo_kind = people[index]
                fill = _excel_person_fill(photo_kind)
                paint(photo_row, place, "", font_name, "m", "m", top, "", fill=fill)
                paint(name_row, place, label, font_name, "m", "m", "", bottom, fill=fill)
                show_photo = student_photos if photo_kind == "student" else teacher_photos
                picture = (
                    _excel_picture(photo_name, 46, 60, buffers, kind=photo_kind)
                    if show_photo and photo_name
                    else None
                )
                if picture is not None:
                    _excel_place(sheet, picture, photo_row, place)
            last_row = name_row

    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_margins.left = 0.25
    sheet.page_margins.right = 0.25
    sheet.page_margins.top = 0.6
    sheet.page_margins.bottom = 0.6
    sheet.print_area = f"A1:{get_column_letter(last + 1)}{last_row}"
    sheet.sheet_view.zoomScale = 110
    sheet.page_setup.horizontalCentered = True

    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _org_chart_xlsx(
    rows: list[dict],
    staff: list[dict],
    *,
    homerooms: list[dict] = (),
    students: bool = False,
    year: int | None = None,
    assistants: list[dict] | None = None,
    teacher_photos: bool = True,
    student_photos: bool = False,
) -> bytes:
    """조직도 엑셀. 반편성 양식이고, students면 반 선생님 아래에 학생을 둔다."""
    return _org_board_xlsx(
        rows,
        staff,
        homerooms=homerooms,
        assistants=assistants,
        year=int(year or DEFAULT_YEAR),
        teacher_photos=teacher_photos,
        student_photos=student_photos,
        students=students,
    )


def render_download(
    rows: list[dict],
    staff: list[dict],
    *,
    year: int,
    assistants: list[dict],
    homerooms: list[dict],
    teacher_photos: bool,
    student_photos: bool,
    students: bool = False,
) -> None:
    """조직도 영역의 엑셀 다운로드 버튼. students면 학생 포함 파일을 받는다."""
    st.download_button(
        "엑셀(학생포함)" if students else "엑셀",
        data=_org_chart_xlsx(
            rows,
            staff,
            homerooms=homerooms,
            assistants=assistants,
            year=year,
            students=students,
            teacher_photos=teacher_photos,
            student_photos=student_photos,
        ),
        file_name=f"조직도(학생포함)_{year}.xlsx" if students else f"조직도_{year}.xlsx",
        mime=_XLSX_MIME,
        key="tree_org_download_students" if students else "tree_org_download",
    )


_ROSTER_HEADERS = ("순번", "부", "학년", "반", "구분", "이름", "성별", "연락처", "주소", "역할", "팀")
_ROSTER_ADDRESS_COL = _ROSTER_HEADERS.index("주소") + 1
_ROSTER_CLICK = st.components.v2.component(
    "org_roster_click",
    html="<div hidden></div>\n",
    js="""
export default function (component) {
  const { data } = component
  const files = (data && data.files) || {}
  const onClick = (event) => {
    const target = event.target
    if (!(target instanceof Element)) return
    const box = target.closest("[data-org-export]")
    if (!box || !box.closest(".org-chart")) return
    const scope = box.getAttribute("data-org-export")
    const file = files[scope]
    if (!file || !file.b64) return
    event.preventDefault()
    event.stopPropagation()
    const binary = atob(file.b64)
    const bytes = new Uint8Array(binary.length)
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
    const blob = new Blob([bytes], {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement("a")
    link.href = url
    link.download = file.name || "명단.xlsx"
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  }
  document.addEventListener("click", onClick)
  return () => document.removeEventListener("click", onClick)
}
""",
)


def _roster_part_label(part: int | None) -> str:
    return "" if part is None else f"유년{part}부"


def _roster_grade_label(grade: int | None) -> str:
    return "" if grade is None else f"{grade}학년"


def _roster_teacher_role(row: dict) -> str:
    role = str(row.get("member_type2") or "").strip()
    return role or "담임"


def _roster_teacher_sort(row: dict) -> tuple:
    role = str(row.get("member_type2") or "").strip()
    if role == "팀장":
        order = 0
    elif role == "보조":
        order = 2
    else:
        order = 1
    return (order, str(row.get("teacher_name") or "").strip())


def _roster_student_name(row: dict) -> str:
    name = str(row.get("name") or "").strip()
    mark = str(row.get("name_distinct") or "").strip()
    return f"{name}{mark}" or "(이름 없음)"


def _roster_student_address(row: dict) -> str:
    return str(row.get("jibeon_address") or "").strip()


def _roster_teacher_address(row: dict) -> str:
    return str(row.get("address") or "").strip()


def _roster_scope_title(
    scope: str,
    *,
    part: int | None = None,
    grade: int | None = None,
    klass: int | None = None,
    team: str = "",
) -> str:
    if scope == "dept":
        return "부서"
    if scope == "part":
        return _roster_part_label(part)
    if scope == "grade":
        return f"{_roster_part_label(part)} {_roster_grade_label(grade)}"
    if scope == "team":
        return f"{_roster_part_label(part)} {_roster_grade_label(grade)} {team}".strip()
    return f"{_roster_part_label(part)} {_roster_grade_label(grade)} {_class_name(klass or 0)}"


def _roster_file_name(year: int, title: str) -> str:
    safe = re.sub(r'[\\/:*?"<>|]+', "_", title).strip() or "명단"
    return f"{safe}_교사학생명단_{int(year)}.xlsx"


def _roster_assistants(
    assistants: list[dict],
    *,
    part: int,
    grade: int | None,
    teams: set[str],
) -> list[dict]:
    found: dict[str, dict] = {}
    for row in assistants:
        name = str(row.get("teacher_name") or "").strip()
        team = str(row.get("member_type3") or "").strip()
        if not name or team not in teams:
            continue
        if _as_int(row.get("part")) not in (None, part):
            continue
        if grade is not None and _as_int(row.get("grade")) not in (None, grade):
            continue
        found.setdefault(name, row)
    return [found[name] for name in sorted(found)]


def _roster_class_team(members: list[dict]) -> str:
    """반 학생에게 넣을 팀명. 팀장 팀이 있으면 그걸 쓰고, 없으면 담임 팀명을 쓴다."""
    team = _class_team(members)
    if team:
        return team
    teams = sorted(
        {
            str(teacher.get("member_type3") or "").strip()
            for teacher in _teachers_of(members)
        }
        - {""}
    )
    return ", ".join(teams)


def _roster_class_records(
    part: int | None,
    grade: int | None,
    klass: int | None,
    members: list[dict],
) -> list[dict]:
    records: list[dict] = []
    teachers = []
    if isinstance(members, _ClassRows):
        teachers = list(members.teachers)
    elif members:
        teachers = list(_teachers_of(members))
    seen: set[str] = set()
    class_team = _roster_class_team(members)
    for teacher in sorted(teachers, key=_roster_teacher_sort):
        name = str(teacher.get("teacher_name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        records.append(
            {
                "part": _roster_part_label(part),
                "grade": _roster_grade_label(grade),
                "klass": _class_name(klass) if klass is not None else "",
                "kind": "교사",
                "name": name,
                "gender": "",
                "phone": _excel_phone(str(teacher.get("phone") or ""), full=True),
                "address": _roster_teacher_address(teacher),
                "role": _roster_teacher_role(teacher),
                "team": str(teacher.get("member_type3") or "").strip() or class_team,
            }
        )
    students = sorted(members, key=_roster_student_name)
    for member in students:
        records.append(
            {
                "part": _roster_part_label(part if part is not None else _as_int(member.get("part"))),
                "grade": _roster_grade_label(grade if grade is not None else _as_int(member.get("grade"))),
                "klass": (
                    _class_name(klass)
                    if klass is not None
                    else _class_name(_as_int(member.get("class")) or UNASSIGNED_CLASS)
                ),
                "kind": "학생",
                "name": _roster_student_name(member),
                "gender": str(member.get("gender") or "").strip(),
                "phone": _excel_phone(
                    str(member.get("mobile") or member.get("phone") or ""),
                    full=True,
                ),
                "address": _roster_student_address(member),
                "role": "",
                "team": class_team,
            }
        )
    return records


def _roster_records(
    rows: list[dict],
    homerooms: list[dict],
    assistants: list[dict],
    scope: str,
) -> tuple[str, list[dict]]:
    tree, loose = _group_rows(rows, homerooms)
    bits = str(scope or "").split(":")
    kind = bits[0] if bits else "dept"
    part = _as_int(bits[1]) if len(bits) > 1 else None
    grade = _as_int(bits[2]) if len(bits) > 2 else None
    klass = _as_int(bits[3]) if kind != "team" and len(bits) > 3 else None
    team_name = ":".join(bits[3:]).strip() if kind == "team" and len(bits) > 3 else ""
    records: list[dict] = []

    def add_class(part_no: int, grade_no: int, class_no: int) -> None:
        members = tree.get(part_no, {}).get(grade_no, {}).get(class_no)
        if members is None:
            return
        records.extend(_roster_class_records(part_no, grade_no, class_no, members))

    def add_team_assistants(part_no: int, grade_no: int, team: str) -> None:
        """팀 보조는 그 팀의 반 목록 바로 다음에 둔다."""
        if not team:
            return
        for teacher in _roster_assistants(assistants, part=part_no, grade=grade_no, teams={team}):
            records.append(
                {
                    "part": _roster_part_label(part_no),
                    "grade": _roster_grade_label(grade_no),
                    "klass": "",
                    "kind": "교사",
                    "name": str(teacher.get("teacher_name") or "").strip(),
                    "gender": "",
                    "phone": _excel_phone(str(teacher.get("phone") or ""), full=True),
                    "address": _roster_teacher_address(teacher),
                    "role": "보조",
                    "team": team,
                }
            )

    def add_grade(part_no: int, grade_no: int) -> None:
        classes = tree.get(part_no, {}).get(grade_no, {})
        for head, subs in _lead_groups(classes):
            if head is None:
                for class_no in subs:
                    add_class(part_no, grade_no, class_no)
                continue
            add_class(part_no, grade_no, head)
            for class_no in subs:
                add_class(part_no, grade_no, class_no)
            team = _class_team(classes[head]) if _class_has_lead(classes[head]) else ""
            add_team_assistants(part_no, grade_no, team)

    def add_team(part_no: int, grade_no: int, team: str) -> None:
        """팀장 반부터 그 팀의 하위 반까지 넣고, 팀 보조를 그 다음에 둔다."""
        classes = tree.get(part_no, {}).get(grade_no, {})
        for head, subs in _lead_groups(classes):
            if head is None:
                continue
            found = _class_team(classes[head]) if _class_has_lead(classes[head]) else ""
            if found != team:
                continue
            add_class(part_no, grade_no, head)
            for class_no in subs:
                add_class(part_no, grade_no, class_no)
            add_team_assistants(part_no, grade_no, team)
            return

    if kind == "class" and part is not None and grade is not None and klass is not None:
        add_class(part, grade, klass)
        title = _roster_scope_title("class", part=part, grade=grade, klass=klass)
        return title, records
    if kind == "team" and part is not None and grade is not None and team_name:
        add_team(part, grade, team_name)
        title = _roster_scope_title("team", part=part, grade=grade, team=team_name)
        return title, records
    if kind == "grade" and part is not None and grade is not None:
        add_grade(part, grade)
        return _roster_scope_title("grade", part=part, grade=grade), records
    if kind == "part" and part is not None:
        for grade_no in sorted(tree.get(part, {})):
            add_grade(part, grade_no)
        return _roster_scope_title("part", part=part), records
    for part_no in sorted(tree):
        for grade_no in sorted(tree[part_no]):
            add_grade(part_no, grade_no)
    if loose:
        records.extend(_roster_class_records(None, None, UNASSIGNED_CLASS, loose))
    return _roster_scope_title("dept"), records


def _roster_xlsx(title: str, records: list[dict], *, year: int) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "명단"
    last_col = len(_ROSTER_HEADERS)
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_col)
    heading = sheet.cell(row=1, column=1, value=f"{int(year)}년도 {title} 교사·학생 명단")
    heading.font = Font(name=_EXCEL_FONT, size=16, bold=True)
    heading.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[1].height = 24
    header_fill = PatternFill(fill_type="solid", fgColor="4A7FD4")
    header_font = Font(name=_EXCEL_FONT, size=10, bold=True, color="FFFFFF")
    body_font = Font(name=_EXCEL_FONT, size=10)
    teacher_fill = _EXCEL_TEACHER_FILL
    center = Alignment(horizontal="center", vertical="center")
    thin = Border(
        left=_EXCEL_THIN,
        right=_EXCEL_THIN,
        top=_EXCEL_THIN,
        bottom=_EXCEL_THIN,
    )
    for col, label in enumerate(_ROSTER_HEADERS, start=1):
        cell = sheet.cell(row=2, column=col, value=label)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center
        cell.border = thin
    for index, record in enumerate(records, start=1):
        values = (
            index,
            record["part"],
            record["grade"],
            record["klass"],
            record["kind"],
            record["name"],
            record["gender"],
            record["phone"],
            record.get("address") or "",
            record["role"],
            record["team"],
        )
        fill = teacher_fill if record["kind"] == "교사" else None
        for col, value in enumerate(values, start=1):
            cell = sheet.cell(row=index + 2, column=col, value=value if value != "" else None)
            cell.font = body_font
            cell.alignment = (
                Alignment(horizontal="left", vertical="center")
                if col == _ROSTER_ADDRESS_COL
                else center
            )
            cell.border = thin
            if fill is not None:
                cell.fill = fill
    widths = (8, 12, 10, 10, 8, 14, 8, 16, 40, 10, 12)
    for col, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(col)].width = width
    sheet.auto_filter.ref = f"A2:{get_column_letter(last_col)}{max(2, len(records) + 2)}"
    sheet.freeze_panes = "A3"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_title_rows = "1:2"
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _roster_scopes(rows: list[dict], homerooms: list[dict]) -> list[str]:
    tree, _loose = _group_rows(rows, homerooms)
    scopes = ["dept"]
    for part in sorted(tree):
        scopes.append(f"part:{part}")
        for grade in sorted(tree[part]):
            scopes.append(f"grade:{part}:{grade}")
            classes = tree[part][grade]
            for head, _subs in _lead_groups(classes):
                if head is None:
                    continue
                team = _class_team(classes[head]) if _class_has_lead(classes[head]) else ""
                if team:
                    scopes.append(f"team:{part}:{grade}:{team}")
            for klass in sorted(classes):
                scopes.append(f"class:{part}:{grade}:{klass}")
    return scopes


@st.cache_data(ttl=30, show_spinner=False)
def _cached_roster_files(
    year: int,
    rows: list[dict],
    homerooms: list[dict],
    assistants: list[dict],
) -> dict[str, dict[str, str]]:
    files: dict[str, dict[str, str]] = {}
    for scope in _roster_scopes(rows, homerooms):
        title, records = _roster_records(rows, homerooms, assistants, scope)
        payload = _roster_xlsx(title, records, year=year)
        files[scope] = {
            "name": _roster_file_name(year, title),
            "b64": base64.b64encode(payload).decode("ascii"),
        }
    return files


def render_roster_clicks(
    rows: list[dict],
    *,
    year: int,
    assistants: list[dict],
    homerooms: list[dict],
) -> None:
    """조직도 반·팀·학년·부·부서 칸을 누르면 해당 범위 명단 엑셀을 받는다."""
    files = _cached_roster_files(int(year), rows, homerooms, assistants)
    _ROSTER_CLICK(
        data={"files": files},
        key="tree_org_roster_click",
        width="content",
    )
