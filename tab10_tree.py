"""목록 탭: 부·학년·반 트리로 회원을 보여 준다."""

from __future__ import annotations

import html
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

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
from supabase import create_client

from tab11_student import (
    DEFAULT_YEAR,
    YEAR_OPTIONS,
    _load_homerooms,
    _load_indexed,
    _render_chat,
    _secret,
    _supabase_url,
)
from tab20_teacher import TEACHER_TYPE_OPTIONS

_STAFF_TYPE_ORDER = [name for name in TEACHER_TYPE_OPTIONS if name != "담임"]
_PHOTO_ROOT = Path(__file__).resolve().parent / "photo"
_PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp"}
_PHOTO_ALPHA_RE = re.compile(r"[A-Za-z]")
_PHOTO_URL = "https://raw.githubusercontent.com/okauto84/srnch/main/photo"

PRE_PROMPT = """# 역할
저는 어린이를 교육하는 교사로써, 부서 학생 명단과 운영단 명단을 함께 보고 한국어로 답변하는 선생님.

# 답변 규칙
- 모든 대화와 후속 질문에서 항상 members 배열과 staff 배열을 함께 참고한다.
- members는 부서 영역의 전체 학생이고, staff는 운영단 영역의 전체 인원이다. 어느 한쪽만 보고 답하지 않는다.
- 질문이 부서인지 운영단인지 드러나지 않아도 두 배열을 모두 확인한다. 한쪽에만 있으면 그 영역을 밝히고, 양쪽에 있으면 둘 다 답한다.
- 인원과 무관한 설명에만 너의 지식을 보탠다. 사람, 인원, 연락처, 소속은 두 배열에 있는 사실만 말한다.
- 두 배열에 없는 사실은 "데이터에 없습니다"라고 답한다.
- 인원과 조건 검색은 해당 배열의 모든 행을 직접 세고 비교한다. 일부만 보고 추측하지 않는다.
- 학생을 지칭할 때는 반드시 `이름구분(부-학년-반)` 형식으로 쓴다. 예: 고승아A(2-1-13)
- 운영단을 지칭할 때는 `이름(유형1-유형2)` 형식으로 쓴다. 유형2가 없으면 `이름(유형1)`만 쓴다. 예: 김하나(행정팀-회계)
- 여러 명이면 그 형식으로 나열한다.
- 담임은 staff에 없다. 담임은 members의 teacher_name과 teachers를 본다.

# 필드
- members 각 행은 부서 학생이다. srnch_members의 모든 컬럼을 포함한다.
- year와 part-grade-class로 만든 조직 키 기준으로 조인한 srnch_teacher 행은 teachers 배열에 모두 넣는다.
- teacher_name은 조인된 담임 이름을 이어 붙인 표시용 값이다.
- name: 회원 이름
- name_distinct: 동명이인 구분 한 글자. 없으면 빈 문자열
- gender: 성별
- mobile: 학생 휴대전화
- part, grade, class: 부, 학년, 반 숫자. 예: 2, 2, 11
- children_group_div: part-grade-class를 이은 표시 값. 예: `2-2-11`
- children_group: "유년-유년2부-2학년-11반" 형태의 조직 경로.
- staff 각 행은 운영단이다. 기준 연도가 같고 유형1이 담임이 아닌 전체 행이다.
- staff.teacher_name: 운영단 이름
- staff.member_type1: 유형1. 기섬부, 행정팀, 찬양팀, 새친구팀, 사랑팀 등
- staff.member_type2: 유형2. 없으면 빈 문자열
- staff.phone: 연락처
- staff.year: 기준 연도

# members
{members}

# staff
{staff}
"""


def _as_int(value: object) -> int | None:
    try:
        if isinstance(value, bool) or value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _member_html(row: dict, *, photos: bool = False) -> str:
    """부서 학생 한 줄. 남학생은 파란색, 여학생은 핑크색이다.

    이름 옆에는 등급(level)을 작은 괄호 글자로 두고, photos면 그 옆에 학생 사진을 둔다.
    """
    name = str(row.get("name") or "").strip()
    mark = str(row.get("name_distinct") or "").strip()
    gender = str(row.get("gender") or "").strip()
    phone = str(row.get("mobile") or row.get("phone") or "").strip()
    level_raw = row.get("level")
    level = "" if level_raw is None else str(level_raw).strip()
    label = f"{name}{mark}" or "(이름 없음)"
    name_html = html.escape(label)
    if level:
        name_html += f'<span class="tree-level">({html.escape(level)})</span>'
    text = f'<span class="tree-member-name">{name_html}</span>'
    text += _photo_html("student", f"{name}{mark}", enabled=photos, css="tree-photo")
    if gender:
        text += f" ({html.escape(gender)})"
    if phone:
        text += f" · {html.escape(phone)}"
    tone = ""
    if gender == "남":
        tone = " tree-member-male"
    elif gender == "여":
        tone = " tree-member-female"
    return f'<p class="tree-member{tone}">{text}</p>'


UNASSIGNED_CLASS = 10_000


class _ClassRows(list):
    """한 반의 학생 행. teachers에 그 반 담임 행을 둔다."""

    def __init__(self, *args: object) -> None:
        super().__init__(*args)
        self.teachers: list[dict] = []


def _org_key(row: dict) -> tuple[int | None, int | None, int | None]:
    return _as_int(row.get("part")), _as_int(row.get("grade")), _as_int(row.get("class"))


def _group_rows(rows: list[dict], homerooms: list[dict] = ()) -> tuple[dict, list[dict]]:
    """부-학년-반으로 묶는다. 학생이 없는 반도 담임이 있으면 둔다.

    담임이 없는 반 학생과 반이 비어 있는 학생은 그 학년의 미배정 반에 두고,
    부·학년이 비어 있는 학생은 따로 둔다.
    """
    teachers: dict[tuple[int, int, int], dict[str, dict]] = {}
    for teacher in [*homerooms, *(t for row in rows for t in row.get("teachers") or [])]:
        key = _org_key(teacher)
        name = str(teacher.get("teacher_name") or "").strip()
        if None in key or not name:
            continue
        teachers.setdefault(key, {}).setdefault(name, teacher)

    tree: dict[int, dict[int, dict[int, _ClassRows]]] = {}

    def class_rows(part: int, grade: int, klass: int) -> _ClassRows:
        return tree.setdefault(part, {}).setdefault(grade, {}).setdefault(klass, _ClassRows())

    for (part, grade, klass), found in teachers.items():
        class_rows(part, grade, klass).teachers = [found[name] for name in sorted(found)]

    loose: list[dict] = []
    for row in rows:
        part, grade, klass = _org_key(row)
        if part is None or grade is None:
            loose.append(row)
            continue
        if klass is None or (part, grade, klass) not in teachers:
            klass = UNASSIGNED_CLASS
        class_rows(part, grade, klass).append(row)
    return tree, loose


def _teachers_of(rows: list[dict]) -> list[dict]:
    """반 담임 행. 묶은 반이면 반에 둔 담임을, 아니면 학생 행에 붙은 담임을 본다."""
    if isinstance(rows, _ClassRows):
        return rows.teachers
    return [teacher for row in rows for teacher in row.get("teachers") or []]


def _class_name(klass: int) -> str:
    return "미배정" if klass == UNASSIGNED_CLASS else f"{klass}반"


_ASSISTANT_MARK = "[*](#org-assistant)"


def _teacher_label(teacher: dict, *, photos: bool = False) -> str:
    """담임 이름 옆에 연락처가 있으면 붙인다. 유형2가 보조이면 이름 뒤에 윗첨자 *를 둔다.

    photos면 이름 바로 옆에 교사 사진을 둔다. 반 카드 헤더의 마크다운으로 그린다.
    """
    name = str(teacher.get("teacher_name") or "").strip()
    if not name:
        return ""
    photo = ""
    if photos:
        src = _photo_src("teacher", name)
        if src:
            photo = f" ![]({src})"
    if str(teacher.get("member_type2") or "").strip() == "보조":
        name = f"{name}{_ASSISTANT_MARK}"
    shown = f"{name}{photo}"
    phone = str(teacher.get("phone") or "").strip()
    if phone:
        return f"{shown} · {phone}"
    return shown


def _class_teachers(rows: list[dict], *, photos: bool = False) -> list[str]:
    """같은 반 담임 이름을 연락처와 함께, 이름순으로 모은다."""
    found: dict[tuple[str, str], str] = {}
    for teacher in _teachers_of(rows):
        label = _teacher_label(teacher, photos=photos)
        if not label:
            continue
        name = str(teacher.get("teacher_name") or "").strip()
        phone = str(teacher.get("phone") or "").strip()
        key = (name, phone)
        if key not in found or (_ASSISTANT_MARK in label and _ASSISTANT_MARK not in found[key]):
            found[key] = label
    if found:
        return [found[key] for key in sorted(found)]
    names: list[str] = []
    for row in rows:
        teacher = str(row.get("teacher_name") or "").strip()
        if teacher:
            names.append(teacher)
            break
    return names


def _class_label(rows: list[dict], klass: int, *, photos: bool = False) -> str:
    name = "미배정" if klass == UNASSIGNED_CLASS else f"{klass:02d}반"
    head = f"{name} · ({len(rows)}명)"
    teachers = _class_teachers(rows, photos=photos)
    if teachers:
        return f"{head} · {', '.join(teachers)}"
    return head


def _list_state(scope: str, fold: bool, unfold: bool) -> tuple[bool, int]:
    """접기·펼치기 클릭을 해당 목록 전체의 열림 상태로 바꾼다."""
    open_key = f"tree_{scope}_open"
    gen_key = f"tree_{scope}_gen"
    opened = bool(st.session_state.get(open_key, False))
    generation = int(st.session_state.get(gen_key, 0))
    if fold:
        opened = False
        generation += 1
    elif unfold:
        opened = True
        generation += 1
    st.session_state[open_key] = opened
    st.session_state[gen_key] = generation
    return opened, generation


def _section_controls(
    label: str,
    scope: str,
    *,
    next_section: bool = False,
    students: bool = True,
) -> tuple[bool, int]:
    """제목, 사진 체크, 접기·펼치기를 한 줄로 두고 목록의 열림 상태를 돌려준다.

    처음에는 교사 사진만 켜 둔다. students가 없으면 학생 사진 체크는 두지 않는다.
    """
    teacher_key = f"tree_{scope}_teacher_photos"
    student_key = f"tree_{scope}_student_photos"
    if teacher_key not in st.session_state:
        st.session_state[teacher_key] = True
    if students and student_key not in st.session_state:
        st.session_state[student_key] = False
    if students:
        title_col, teacher_col, student_col, fold_col, unfold_col, _ = st.columns(
            [1, 1, 1, 1, 1, 5],
            vertical_alignment="center",
        )
    else:
        title_col, teacher_col, fold_col, unfold_col, _ = st.columns(
            [1, 1, 1, 1, 6],
            vertical_alignment="center",
        )
        student_col = None
    css = "tree-section-label tree-section-next" if next_section else "tree-section-label"
    with title_col:
        st.markdown(f'<p class="{css}">{label}</p>', unsafe_allow_html=True)
    with teacher_col:
        st.checkbox("교사사진", key=teacher_key)
    if student_col is not None:
        with student_col:
            st.checkbox("학생사진", key=student_key)
    with fold_col:
        fold = st.button("접기", key=f"tree_{scope}_fold")
    with unfold_col:
        unfold = st.button("펼치기", key=f"tree_{scope}_unfold")
    return _list_state(scope, fold, unfold)


def _render_tree(
    rows: list[dict],
    homerooms: list[dict],
    *,
    opened: bool,
    generation: int,
    teacher_photos: bool = False,
    student_photos: bool = False,
) -> None:
    tree, loose = _group_rows(rows, homerooms)
    for part in sorted(tree):
        grades = tree[part]
        part_count = sum(len(members) for classes in grades.values() for members in classes.values())
        with st.expander(
            f"유년{part}부 · ({part_count}명)",
            expanded=opened,
            key=f"tree_part_{generation}_{part}",
        ):
            for grade in sorted(grades):
                classes = grades[grade]
                grade_count = sum(len(members) for members in classes.values())
                with st.expander(
                    f"{grade}학년 · ({grade_count}명)",
                    expanded=opened,
                    key=f"tree_grade_{generation}_{part}_{grade}",
                ):
                    for klass in sorted(classes):
                        members = classes[klass]
                        with st.expander(
                            _class_label(members, klass, photos=teacher_photos),
                            expanded=opened,
                            key=f"tree_class_{generation}_{part}_{grade}_{klass}",
                        ):
                            for member in members:
                                st.markdown(
                                    _member_html(member, photos=student_photos),
                                    unsafe_allow_html=True,
                                )
    if loose:
        with st.expander(
            f"미배정 · ({len(loose)}명)",
            expanded=opened,
            key=f"tree_loose_{generation}",
        ):
            for member in loose:
                st.markdown(_member_html(member, photos=student_photos), unsafe_allow_html=True)


def _same_year(value: object, year: int) -> bool:
    """기준 연도와 같은 행만 남긴다. 2026과 '2026'을 같은 연도로 본다."""
    text = str(value if value is not None else "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text == str(int(year))


def _staff_sort_key(kind: str) -> tuple:
    if kind in _STAFF_TYPE_ORDER:
        return (0, _STAFF_TYPE_ORDER.index(kind), kind)
    if kind == "미지정":
        return (2, 0, kind)
    return (1, 0, kind)


def _staff_mention(row: dict) -> str:
    """운영단 지칭. 이름(유형1-유형2), 유형2가 없으면 이름(유형1)."""
    name = str(row.get("teacher_name") or "").strip()
    if not name:
        return ""
    type1 = str(row.get("member_type1") or "").strip() or "미지정"
    type2 = str(row.get("member_type2") or "").strip()
    if type2:
        return f"{name}({type1}-{type2})"
    return f"{name}({type1})"


def _staff_html(row: dict, *, photos: bool = False) -> str:
    """운영단 한 줄. photos면 이름 바로 옆에 교사 사진을 둔다."""
    name = str(row.get("teacher_name") or "").strip() or "(이름 없음)"
    phone = str(row.get("phone") or "").strip()
    text = html.escape(name)
    text += _photo_html("teacher", name, enabled=photos, css="tree-photo")
    if phone:
        text += f" · {html.escape(phone)}"
    return f'<p class="tree-member">{text}</p>'


@st.cache_data(ttl=30, show_spinner=False)
def _fetch_staff(url: str, key: str, year: int) -> list[dict]:
    """기준 연도와 같고, 유형1이 담임이 아닌 srnch_teacher 행."""
    year = int(year)
    response = (
        create_client(url, key)
        .table("srnch_teacher")
        .select("year,teacher_name,part,member_type1,member_type2,phone")
        .eq("year", year)
        .limit(2000)
        .execute()
    )
    staff: list[dict] = []
    for row in response.data or []:
        if not _same_year(row.get("year"), year):
            continue
        kind = str(row.get("member_type1") or "").strip()
        if kind == "담임":
            continue
        staff.append(row)
    return staff


def _load_staff(year: int, *, force_refresh: bool = False) -> list[dict]:
    if force_refresh:
        _fetch_staff.clear()
    return _fetch_staff(
        _supabase_url(_secret("SUPABASE_PROJECT")),
        _secret("SUPABASE_KEY"),
        year,
    )


@st.cache_data(ttl=30, show_spinner=False)
def _fetch_team_assistants(url: str, key: str, year: int) -> list[dict]:
    """반 배정 없이 팀(유형3)에만 속한 보조(유형2) srnch_teacher 행."""
    year = int(year)
    response = (
        create_client(url, key)
        .table("srnch_teacher")
        .select("year,teacher_name,part,grade,class,member_type2,member_type3")
        .eq("year", year)
        .eq("member_type2", "보조")
        .limit(2000)
        .execute()
    )
    return [
        row
        for row in response.data or []
        if _same_year(row.get("year"), year)
        and (_as_int(row.get("grade")) is None or _as_int(row.get("class")) is None)
        and str(row.get("member_type3") or "").strip()
    ]


def _load_team_assistants(year: int, *, force_refresh: bool = False) -> list[dict]:
    if force_refresh:
        _fetch_team_assistants.clear()
    return _fetch_team_assistants(
        _supabase_url(_secret("SUPABASE_PROJECT")),
        _secret("SUPABASE_KEY"),
        year,
    )


def _render_staff(
    rows: list[dict],
    *,
    year: int,
    opened: bool,
    generation: int,
    photos: bool = False,
) -> None:
    """유형1별로 묶어 부서 목록과 같은 펼침 목록으로 보여 준다."""
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        kind = str(row.get("member_type1") or "").strip() or "미지정"
        grouped.setdefault(kind, []).append(row)

    for index, kind in enumerate(sorted(grouped, key=_staff_sort_key)):
        people = sorted(
            grouped[kind],
            key=lambda row: (
                str(row.get("member_type2") or "").strip(),
                str(row.get("teacher_name") or "").strip(),
            ),
        )
        with st.expander(
            f"{kind} · ({len(people)}명)",
            expanded=opened,
            key=f"tree_staff_{year}_{generation}_{index}",
        ):
            subgroups: dict[str, list[dict]] = {}
            for person in people:
                type2 = str(person.get("member_type2") or "").strip()
                subgroups.setdefault(type2, []).append(person)
            if set(subgroups) == {""}:
                for person in subgroups[""]:
                    st.markdown(_staff_html(person, photos=photos), unsafe_allow_html=True)
                continue
            for sub_index, type2 in enumerate(sorted(subgroups, key=lambda value: (value == "", value))):
                members = subgroups[type2]
                with st.expander(
                    f"{type2 or '기타'} · ({len(members)}명)",
                    expanded=opened,
                    key=f"tree_staff_{year}_{generation}_{index}_{sub_index}",
                ):
                    for person in members:
                        st.markdown(_staff_html(person, photos=photos), unsafe_allow_html=True)


def _org_node(
    label: str,
    sub: str = "",
    *,
    css: str = "",
    children: list[str] | None = None,
    photo_name: str = "",
) -> str:
    """조직도 한 칸. 자식이 있으면 아래에 선으로 잇는다.

    photo_name이 있으면 교사 폴더에서 사진을 찾아 제목 아래에 둔다.
    """
    text = f'<span class="org-label">{html.escape(label)}</span>'
    if photo_name:
        photo = (
            _pastor_photo_html()
            if css == "org-root"
            else _photo_html("teacher", photo_name)
        )
        if photo:
            text += f'<span class="org-photos">{photo}</span>'
    if sub:
        text += f'<span class="org-sub">{html.escape(sub)}</span>'
    box = f'<div class="org-box {css}">{text}</div>'
    if children:
        box += f'<ul>{"".join(children)}</ul>'
    return f"<li>{box}</li>"


def _org_leaf(label: str, names: list[str]) -> str:
    """맨 아래 칸. 제목과 이름을 가로 글자로 줄마다 둔다."""
    lines = [f'<span class="org-label">{html.escape(label)}</span>']
    lines.extend(f'<span class="org-sub">{html.escape(name)}</span>' for name in names)
    return f'<li><div class="org-box">{"".join(lines)}</div></li>'


def _photo_key(text: str) -> str:
    """이름 비교용. 영문과 확장자는 빼고 한글만 남긴다."""
    stem = Path(str(text or "").strip()).stem
    return _PHOTO_ALPHA_RE.sub("", stem).strip()


def _choose_photo(paths: list[Path], name: str) -> Path | None:
    """한글만 맞춰 고르되, 돌려주는 경로는 알파벳과 확장자가 있는 실제 파일이다.

    예: 이름 강경희 → photo/teacher/강경희B.png
    """
    raw = str(name or "").strip()
    key = _photo_key(raw)
    if not key:
        return None
    matched = [path for path in paths if _photo_key(path.name) == key and path.suffix]
    if not matched:
        return None
    exact = [path for path in matched if path.stem == raw]
    if exact:
        return exact[0]
    bare = [path for path in matched if path.stem == key]
    if bare:
        return bare[0]
    return sorted(matched, key=lambda path: (len(path.stem), path.name.lower()))[0]


def _choose_student_photo(paths: list[Path], photo_name: object) -> Path | None:
    """파일명(확장자 제외)이 이름+이름구분과 같은 사진만 고른다. 예: 고승아A → 고승아A.jpg"""
    key = str(photo_name or "").strip()
    if not key:
        return None
    matched = [path for path in paths if path.stem == key and path.suffix]
    if not matched:
        return None
    return sorted(matched, key=lambda path: path.suffix.lower())[0]


def _photo_dir_token(kind: str) -> tuple[int, int]:
    """폴더 안 사진이 바뀌면 캐시가 이전 파일명을 계속 쓰지 않게 한다."""
    folder = _PHOTO_ROOT / kind
    if not folder.is_dir():
        return (0, 0)
    files = [
        path
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in _PHOTO_EXTS
    ]
    latest = max((path.stat().st_mtime_ns for path in files), default=0)
    return (len(files), latest)


@st.cache_data(show_spinner=False)
def _photo_paths(kind: str, token: tuple[int, int]) -> list[str]:
    del token
    folder = _PHOTO_ROOT / kind
    if not folder.is_dir():
        return []
    return sorted(
        str(path)
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in _PHOTO_EXTS
    )


def _chosen_photo(kind: str, name: object) -> Path | None:
    """로컬 photo 폴더에서 이름에 맞는 사진 파일을 고른다."""
    folder = "student" if kind == "student" else "teacher"
    paths = [Path(file_name) for file_name in _photo_paths(folder, _photo_dir_token(folder))]
    chosen = (
        _choose_student_photo(paths, name)
        if folder == "student"
        else _choose_photo(paths, str(name or ""))
    )
    if chosen is not None:
        return chosen
    raw = str(name or "").strip()
    if not raw:
        return None
    folder_path = _PHOTO_ROOT / folder
    for ext in sorted(_PHOTO_EXTS):
        candidate = folder_path / f"{raw}{ext}"
        if candidate.is_file():
            return candidate
    return None


def _photo_src(kind: str, name: object) -> str:
    """사진 주소. 학생은 교사 주소에서 마지막 경로 teacher만 student로 바꾼다.

    예: .../photo/teacher/강경희B.png
        .../photo/student/고승아A.jpg
    blob 페이지 주소는 그림이 아니라 HTML이라 칸만 생기고 사진이 깨진다.
    """
    folder = "student" if kind == "student" else "teacher"
    chosen = _chosen_photo(kind, name)
    if chosen is None or not chosen.suffix:
        return ""
    src = f"{_PHOTO_URL}/teacher/{quote(chosen.name)}"
    if folder == "student":
        return src.replace("/teacher/", "/student/", 1)
    return src


def _pastor_photo_file() -> Path | None:
    """교사 사진 폴더에서 파일명(확장자 제외)이 김희정인 파일을 고른다."""
    folder = _PHOTO_ROOT / "teacher"
    if folder.is_dir():
        matched = [
            path
            for path in folder.iterdir()
            if path.is_file()
            and path.stem == _ORG_PASTOR_NAME
            and path.suffix.lower() in _PHOTO_EXTS
        ]
        if matched:
            return sorted(matched, key=lambda path: path.suffix.lower())[0]
    return _chosen_photo("teacher", _ORG_PASTOR_NAME)


def _pastor_photo_html() -> str:
    """전도사 사진. 교사사진 체크가 켜져 있을 때 교사 폴더의 김희정 사진을 붙인다."""
    if not _org_photo_enabled("teacher"):
        return ""
    chosen = _pastor_photo_file()
    file_name = chosen.name if chosen is not None and chosen.suffix else f"{_ORG_PASTOR_NAME}.png"
    src = f"{_PHOTO_URL}/teacher/{quote(file_name)}"
    return f'<img class="org-photo" alt="" src="{src}">'


def _org_photo_enabled(kind: str) -> bool:
    """조직도 사진 체크. 처음에는 교사 사진만 켜져 있다."""
    if kind == "student":
        return bool(st.session_state.get("tree_org_student_photos"))
    return bool(st.session_state.get("tree_org_teacher_photos", True))


def _photo_html(
    kind: str,
    name: object,
    *,
    enabled: bool | None = None,
    css: str = "org-photo",
) -> str:
    """사진 체크가 켜져 있고 파일이 있을 때만 이미지를 붙인다.

    enabled를 생략하면 조직도의 교사·학생 사진 체크를 따른다.
    """
    if enabled is None:
        enabled = _org_photo_enabled(kind)
    if not enabled:
        return ""
    src = _photo_src(kind, name)
    if not src:
        return ""
    return f'<img class="{html.escape(css, quote=True)}" alt="" src="{src}">'


def _org_student_html(row: dict) -> str:
    name = str(row.get("name") or "").strip()
    mark = str(row.get("name_distinct") or "").strip()
    gender = str(row.get("gender") or "").strip()
    tone = {"남": " org-male", "여": " org-female"}.get(gender, "")
    label = f"{name}{mark}" or "(이름 없음)"
    photo = _photo_html("student", f"{name}{mark}")
    return (
        f'<span class="org-student{tone}">'
        f'{photo}<span class="org-person-name">{html.escape(label)}</span></span>'
    )


def _org_class_html(klass: int, members: list[dict], *, name_lines: int) -> str:
    """반 칸. 반 이름 아래 담임 사진을 두고 그 아래에 담임(인원)을 쓴다.

    name_lines가 있으면 그 줄 수 높이의 사각형에 학생을 두고, 사진은 이름 위에 둔다.
    """
    teachers = ", ".join(_class_teacher_labels(members))
    count = f"{teachers}({len(members)}명)" if teachers else f"{len(members)}명"
    has_lead = _class_has_lead(members)
    lead = " org-lead" if has_lead else ""
    team = _class_team(members) if has_lead else ""
    team_html = f'<span class="org-team">{html.escape(team)}</span>' if team else ""
    teacher_photos = "".join(
        _photo_html("teacher", name) for name in _class_teacher_names(members)
    )
    photos_html = f'<span class="org-photos">{teacher_photos}</span>' if teacher_photos else ""
    box = (
        f'<div class="org-box{lead}">{team_html}<span class="org-label">{_class_name(klass)}</span>'
        f'{photos_html}<span class="org-sub">{count}</span></div>'
    )
    if name_lines:
        names = "".join(_org_student_html(member) for member in members)
        photo_class = " org-names-photos" if _org_photo_enabled("student") else ""
        box += (
            f'<div class="org-names org-names-fixed{photo_class}" '
            f'style="--name-lines: {name_lines};">{names}</div>'
        )
    return f'<div class="org-class">{box}</div>'


def _lead_groups(classes: dict[int, list[dict]]) -> list[tuple[int | None, list[int]]]:
    """팀장 반부터 다음 팀장 반 전까지를 하위 반으로 묶는다. 첫 팀장 반 앞의 반은 머리 없이 둔다.

    미배정 반은 어느 팀에도 넣지 않고 맨 끝에 따로 둔다.
    """
    groups: list[tuple[int | None, list[int]]] = []
    for klass in sorted(classes):
        if klass == UNASSIGNED_CLASS:
            continue
        if _class_has_lead(classes[klass]):
            groups.append((klass, []))
        elif groups:
            groups[-1][1].append(klass)
        else:
            groups.append((None, [klass]))
    if UNASSIGNED_CLASS in classes:
        groups.append((UNASSIGNED_CLASS, []))
    return groups


def _team_assistant_names(assistants: list[dict], part: int, team: str) -> list[str]:
    """팀명(유형3)이 같은 반 미배정 보조 이름. 보조에 부가 있으면 같은 부만 본다."""
    names = {
        str(row.get("teacher_name") or "").strip()
        for row in assistants
        if str(row.get("member_type3") or "").strip() == team
        and _as_int(row.get("part")) in (None, part)
    }
    return sorted(name for name in names if name)


def _org_assistant_html(names: list[str]) -> str:
    """팀 맨 아래 '보조' 칸. 이름을 칸 안에 한 줄씩 두고, 사진이 있으면 그 아래에 이름을 둔다."""
    parts: list[str] = []
    for name in names:
        photo = _photo_html("teacher", name)
        photo_html = f'<span class="org-photos">{photo}</span>' if photo else ""
        parts.append(
            f'<span class="org-sub org-person">'
            f"{photo_html}"
            f'<span class="org-person-name">{html.escape(name)}</span></span>'
        )
    box = f'<div class="org-box org-assist"><span class="org-label">보조</span>{"".join(parts)}</div>'
    return f'<div class="org-class">{box}</div>'


def _org_grade_node(
    part: int,
    grade: int,
    classes: dict[int, list[dict]],
    *,
    name_lines: int,
    assistants: list[dict],
) -> str:
    """학년 칸 아래 팀장 반을 가지로 두고, 하위 반은 팀장 반 아래 세로로 나열한다."""
    count = sum(len(members) for members in classes.values())
    items: list[str] = []
    for head, subs in _lead_groups(classes):
        if head is None:
            head, subs = subs[0], subs[1:]
        stack = "".join(
            f'<div class="org-stack-item">{_org_class_html(klass, classes[klass], name_lines=name_lines)}</div>'
            for klass in subs
        )
        team = _class_team(classes[head]) if _class_has_lead(classes[head]) else ""
        helpers = _team_assistant_names(assistants, part, team) if team else []
        if helpers:
            stack += f'<div class="org-stack-item">{_org_assistant_html(helpers)}</div>'
        head_html = _org_class_html(head, classes[head], name_lines=name_lines)
        stack_html = f'<div class="org-stack">{stack}</div>' if stack else ""
        items.append(f"<li>{head_html}{stack_html}</li>")
    box = (
        f'<div class="org-box"><span class="org-label">{grade}학년</span>'
        f'<span class="org-sub">{count}명</span></div>'
    )
    return f'<li>{box}<ul class="org-grade-row">{"".join(items)}</ul></li>'


def _class_has_lead(rows: list[dict]) -> bool:
    """반 담임 중 srnch_teacher.member_type2가 팀장인 사람이 있는지 본다."""
    return any(
        str(teacher.get("member_type2") or "").strip() == "팀장"
        for teacher in _teachers_of(rows)
    )


def _class_team(rows: list[dict]) -> str:
    """반 팀장(유형2)의 팀명(srnch_teacher.member_type3)."""
    teams = sorted(
        {
            str(teacher.get("member_type3") or "").strip()
            for teacher in _teachers_of(rows)
            if str(teacher.get("member_type2") or "").strip() == "팀장"
        }
        - {""}
    )
    return ", ".join(teams)


def _class_teacher_names(rows: list[dict]) -> list[str]:
    names: set[str] = set()
    for teacher in _teachers_of(rows):
        name = str(teacher.get("teacher_name") or "").strip()
        if name:
            names.add(name)
    if not names:
        for row in rows:
            name = str(row.get("teacher_name") or "").strip()
            if name:
                names.add(name)
    return sorted(names)


def _class_teacher_labels(rows: list[dict]) -> list[str]:
    """조직도 반 칸용 담임 이름. 유형2가 보조이면 이름 뒤에 윗첨자 *를 붙인다."""
    assistant: dict[str, bool] = {}
    for teacher in _teachers_of(rows):
        name = str(teacher.get("teacher_name") or "").strip()
        if not name:
            continue
        is_assistant = str(teacher.get("member_type2") or "").strip() == "보조"
        assistant[name] = assistant.get(name, False) or is_assistant
    if not assistant:
        return [html.escape(name) for name in _class_teacher_names(rows)]
    labels: list[str] = []
    for name in sorted(assistant):
        text = html.escape(name)
        if assistant[name]:
            text += "<sup>*</sup>"
        labels.append(text)
    return labels


def _org_dept_nodes(
    rows: list[dict],
    homerooms: list[dict],
    *,
    show_names: bool,
    assistants: list[dict],
) -> list[str]:
    tree, loose = _group_rows(rows, homerooms)
    largest = max(
        (
            len(loose),
            *(len(members) for grades in tree.values() for classes in grades.values() for members in classes.values()),
        ),
    )
    name_lines = max(largest, 1) if show_names else 0
    nodes: list[str] = []
    for part in sorted(tree):
        grades = tree[part]
        part_count = sum(len(members) for classes in grades.values() for members in classes.values())
        grade_nodes = [
            _org_grade_node(
                part,
                grade,
                grades[grade],
                name_lines=name_lines,
                assistants=assistants,
            )
            for grade in sorted(grades)
        ]
        nodes.append(_org_node(f"유년{part}부", f"{part_count}명", children=grade_nodes))
    if loose:
        nodes.append(f"<li>{_org_class_html(UNASSIGNED_CLASS, loose, name_lines=name_lines)}</li>")
    return nodes


def _org_names_box(lines: list[str], name_lines: int) -> str:
    """이름 HTML을 파란 칸 아래 흰 상자에 한 줄씩 두고, name_lines 줄 높이로 맞춘다."""
    if not lines:
        return ""
    photo_class = " org-names-photos" if _org_photo_enabled("teacher") else ""
    return (
        f'<div class="org-names org-names-fixed{photo_class}" '
        f'style="--name-lines: {name_lines};">{"".join(lines)}</div>'
    )


def _staff_person_name(row: dict) -> str:
    return str(row.get("teacher_name") or "").strip() or "(이름 없음)"


def _staff_role_label(row: dict) -> str:
    """명단 이름. 역할2(member_type2)가 있으면 괄호로 붙인다."""
    name = _staff_person_name(row)
    role = str(row.get("member_type2") or "").strip()
    if role:
        return f"{name}({role})"
    return name


def _staff_part_label(part: int | None) -> str:
    return "미지정" if part is None else f"{part}부"


def _staff_part_sort(part: int | None) -> tuple:
    if part is None:
        return (1, 0)
    return (0, part)


def _staff_roster(people: list[dict]) -> list[str]:
    """부 명단 HTML. 이름 옆에 역할2를 붙이고, 사진이 있으면 그 아래에 이름을 둔다."""
    ordered = sorted(
        people,
        key=lambda row: (
            _staff_type2_key(str(row.get("member_type2") or "").strip()),
            _staff_person_name(row),
        ),
    )
    lines: list[str] = []
    for row in ordered:
        name = _staff_person_name(row)
        lines.append(
            f'<span class="org-student">{_photo_html("teacher", name)}'
            f'<span class="org-person-name">{html.escape(_staff_role_label(row))}</span></span>'
        )
    return lines


def _staff_type2_key(value: str) -> tuple:
    """역할2 정렬. 팀장을 앞에, 비어 있는 역할을 뒤에 둔다."""
    if value == "팀장":
        return (0, value)
    if value == "":
        return (2, value)
    return (1, value)


def _org_staff_nodes(staff: list[dict]) -> list[str]:
    """부·팀 칸(팀장 이름과 전체 인원) 아래 부(part) 칸을 두고, 그 아래 명단을 둔다."""
    grouped: dict[str, list[dict]] = {}
    for row in staff:
        kind = str(row.get("member_type1") or "").strip() or "미지정"
        grouped.setdefault(kind, []).append(row)
    nodes: list[str] = []
    for kind in sorted(grouped, key=_staff_sort_key):
        people = grouped[kind]
        by_part: dict[int | None, list[dict]] = {}
        for row in people:
            by_part.setdefault(_as_int(row.get("part")), []).append(row)
        rosters = {part: _staff_roster(rows) for part, rows in by_part.items()}
        name_lines = max((len(names) for names in rosters.values()), default=1)
        parts: list[str] = []
        for part in sorted(by_part, key=_staff_part_sort):
            label = _staff_part_label(part)
            count = len(by_part[part])
            part_box = (
                f'<div class="org-box"><span class="org-label">{html.escape(label)}</span>'
                f'<span class="org-sub">({count}명)</span></div>'
            )
            unit = f'<div class="org-staff-unit">{part_box}{_org_names_box(rosters[part], name_lines)}</div>'
            parts.append(f"<li>{unit}</li>")
        leads = [row for row in people if _staff_is_lead(row)]
        lead_names = ", ".join(
            _staff_person_name(row) for row in sorted(leads, key=_staff_person_name)
        )
        head = f"{lead_names}({len(people)}명)" if lead_names else f"({len(people)}명)"
        lead_photos = "".join(
            _photo_html("teacher", _staff_person_name(row))
            for row in sorted(leads, key=_staff_person_name)
        )
        photos_html = f'<span class="org-photos">{lead_photos}</span>' if lead_photos else ""
        box = (
            f'<div class="org-box org-lead"><span class="org-label">{html.escape(kind)}</span>'
            f'{photos_html}<span class="org-sub">{html.escape(head)}</span></div>'
        )
        nodes.append(f'<li>{box}<ul>{"".join(parts)}</ul></li>')
    return nodes


def _staff_is_lead(row: dict) -> bool:
    """운영단 팀장 여부. 기섬부는 부장이 팀장이다."""
    kind = str(row.get("member_type1") or "").strip()
    type2 = str(row.get("member_type2") or "").strip()
    return type2 == ("부장" if kind == "기섬부" else "팀장")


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


_ORG_PASTORS = (("교장", "오정호 담임목사"), ("지도", "김희정 전도사"))
_ORG_PASTOR_NAME = "김희정"
_EXCEL_TEAM_ORDER = ("기섬부", "행정팀", "찬양팀", "예배지원팀", "공과팀", "새친구팀", "사랑팀")
_EXCEL_LEADERS = (
    ("지도", "김희정 전도사님", "010-3580-6748", _ORG_PASTOR_NAME),
    ("교장", "오정호 담임목사님", "", "오정호"),
)
_EXCEL_FONT = "맑은 고딕"
_EXCEL_TEACHER_FILL = PatternFill(fill_type="solid", fgColor="FDE9D9")
_EXCEL_MEDIUM = Side(style="medium")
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
) -> tuple[str, str, str, str]:
    """(표시 이름, 전화, 사진 이름, 구분). 부서 담임은 homeroom이다."""
    name = str(row.get("teacher_name") or "").strip() or "(이름 없음)"
    phone = str(row.get("phone") or "").strip()
    label = f"{number} {name}" if number else name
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


def _excel_column_people(
    class_lists: list,
    extra: list[dict] | None = None,
    *,
    with_students: bool = False,
) -> list[tuple[str, str, str, str]]:
    """팀장 반부터 담임 번호를 붙이고, 보조는 번호 없이 그 반 뒤에 둔다.

    with_students면 그 반 선생님 바로 아래에 학생을 1번부터 둔다.
    """
    people: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    number = 0

    def add(row: dict, numbered: bool) -> None:
        nonlocal number
        name = str(row.get("teacher_name") or "").strip()
        if not name or name in seen:
            return
        seen.add(name)
        if numbered:
            number += 1
            people.append(_excel_person(row, number, kind="homeroom"))
        else:
            people.append(_excel_person(row, kind="homeroom"))

    for item in class_lists:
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
            add(row, True)
        for row in helpers:
            add(row, False)
        for student_number, member in enumerate(students, start=1):
            people.append(_excel_student(member, student_number))
    for row in extra or []:
        add(row, False)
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
                        _excel_column_people([classes[klass]], with_students=with_students),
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
                    [classes[klass] for klass in klasses],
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
    부서 선생님 칸은 이름과 연락처에 살구색 바탕을 칠해 학생과 구분한다.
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
    for index, (role, name, phone, photo_name) in enumerate(leaders):
        col = origin + index * 3
        paint(3, col, role, font_head, "m", "", "m", "t")
        paint(3, col + 1, "", font_head, "", "m", "m", "t")
        merge(3, col, col + 1)
        paint(4, col, "", font_name, "m", "", "", "")
        paint(4, col + 1, "", font_name, "", "m", "", "")
        merge(4, col, col + 1)
        sheet.row_dimensions[4].height = 51 if teacher_photos else 16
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
            picture = _excel_picture(photo_name, 100, 64, buffers)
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
            fill = _EXCEL_TEACHER_FILL if kind == "homeroom" else None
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
                fill = _EXCEL_TEACHER_FILL if photo_kind == "homeroom" else None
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


_ORG_CHART_CSS = """
<style>
.org-chart {
    overflow-x: auto;
    padding: 0.5rem 0 0.75rem;
}
.org-chart ul {
    position: relative;
    display: flex;
    justify-content: center;
    margin: 0;
    padding: 18px 0 0;
}
.org-chart > ul { padding-top: 0; width: max-content; min-width: 100%; }
.org-chart li {
    position: relative;
    list-style: none;
    display: flex;
    flex-direction: column;
    align-items: center;
    margin: 0;
    padding: 18px 3px 0;
}
.org-chart li::before,
.org-chart li::after {
    content: "";
    position: absolute;
    top: 0;
    right: 50%;
    width: 50%;
    height: 18px;
    border-top: 2px solid #4a7fd4;
}
.org-chart li::after {
    right: auto;
    left: 50%;
    border-left: 2px solid #4a7fd4;
}
.org-chart li:first-child::before,
.org-chart li:last-child::after { border: 0 none; }
.org-chart li:last-child::before { border-right: 2px solid #4a7fd4; }
.org-chart li:only-child::before { display: none; }
.org-chart li:only-child::after {
    border-top: 0 none;
    border-left: 2px solid #4a7fd4;
}
.org-chart ul ul::before {
    content: "";
    position: absolute;
    top: 0;
    left: 50%;
    height: 18px;
    border-left: 2px solid #4a7fd4;
}
.org-chart > ul > li { padding-top: 0; }
.org-chart > ul > li:only-child::before,
.org-chart > ul > li:only-child::after { display: none; }
.org-box {
    display: inline-flex;
    flex-direction: column;
    align-items: center;
    gap: 1px;
    min-width: 4.5rem;
    padding: 0.4rem 0.7rem;
    background: #4a7fd4;
    color: #fff;
    font-size: 0.85rem;
    line-height: 1.25;
    white-space: nowrap;
}
.org-box.org-root { min-width: 7rem; font-size: 0.95rem; }
.org-box.org-root .org-photo {
    width: 3.6rem;
    height: 4.6rem;
    min-height: 4.6rem;
    max-height: 4.6rem;
    flex: 0 0 auto;
    object-fit: cover;
}
.org-box.org-lead {
    background: #5ddec8;
    color: #0f3d36;
}
.org-box.org-assist {
    background: #e6e6e6;
    color: #333;
}
.org-box .org-label { font-weight: 700; }
.org-box .org-team { font-weight: 800; }
.org-box .org-sub { font-size: 0.72rem; opacity: 0.9; }
.org-box .org-sub sup { font-size: 0.75em; line-height: 0; }
.org-class {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    flex-shrink: 0;
}
.org-class > .org-box {
    box-sizing: border-box;
    justify-content: flex-start;
    min-height: 4.4rem;
}
.org-grade-row:has(.org-photo) .org-class > .org-box {
    min-height: 9.2rem;
}
.org-class > .org-box.org-assist .org-person {
    flex: 1 1 auto;
    align-self: stretch;
    justify-content: flex-start;
    width: 100%;
}
.org-class > .org-box .org-photos {
    flex: 1 1 auto;
    flex-wrap: nowrap;
    align-items: stretch;
    justify-content: center;
    width: 100%;
    min-height: 4.6rem;
}
.org-class > .org-box .org-photo {
    width: 3.6rem;
    height: 100%;
    min-height: 4.6rem;
    flex: 0 0 auto;
    object-fit: cover;
}
.org-class .org-box { min-width: 5.5rem; box-sizing: border-box; }
.org-names.org-names-fixed {
    box-sizing: border-box;
    justify-content: flex-start;
    flex-shrink: 0;
    height: calc(var(--name-lines) * 1.35em + 0.6rem + 2px);
}
.org-grade-row:has(.org-names .org-photo) .org-names.org-names-fixed {
    height: calc(var(--name-lines) * (1.35em + 3.22rem) + 0.6rem + 2px);
}
.org-names {
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: center;
    min-width: 5.5rem;
    margin-top: 10px;
    padding: 0.3rem 0.5rem;
    border: 1px solid #4a7fd4;
    background: #fff;
    color: #243044;
    font-size: 0.75rem;
    line-height: 1.35;
}
.org-names::before {
    content: "";
    position: absolute;
    top: -11px;
    left: 50%;
    height: 10px;
    border-left: 2px solid #4a7fd4;
}
.org-stack {
    display: flex;
    flex-direction: column;
    align-items: center;
}
.org-stack-item {
    position: relative;
    display: flex;
    justify-content: center;
    padding-top: 18px;
}
.org-stack-item::before {
    content: "";
    position: absolute;
    top: 0;
    left: 50%;
    height: 18px;
    border-left: 2px solid #4a7fd4;
    z-index: 0;
}
.org-stack-item .org-box { position: relative; z-index: 1; }
.org-chart ul.org-grade-row {
    display: grid;
    grid-auto-flow: column;
    grid-auto-columns: max-content;
    grid-template-rows: auto auto auto;
    align-items: stretch;
    justify-content: center;
}
.org-grade-row > li {
    display: grid;
    grid-template-rows: subgrid;
    grid-row: span 3;
    align-items: stretch;
    justify-items: stretch;
}
.org-grade-row > li > .org-class {
    display: grid;
    grid-template-rows: subgrid;
    grid-row: span 2;
    width: 100%;
}
.org-grade-row > li > .org-stack {
    grid-row: 3;
    align-self: start;
    justify-self: center;
}
.org-grade-row > li > .org-class > .org-box,
.org-grade-row > li > .org-class > .org-names {
    align-self: stretch;
    justify-self: stretch;
    width: 100%;
    height: auto;
}
.org-grade-row > li > .org-class > .org-names.org-names-fixed {
    min-height: calc(var(--name-lines) * 1.35em + 0.6rem + 2px);
}
.org-grade-row:has(.org-names .org-photo) > li > .org-class > .org-names.org-names-fixed {
    min-height: calc(var(--name-lines) * (1.35em + 3.22rem) + 0.6rem + 2px);
}
.org-chart li:has(> .org-staff-unit) {
    align-items: stretch;
}
.org-staff-unit {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    align-items: stretch;
    width: 100%;
}
.org-staff-unit .org-box,
.org-staff-unit .org-names {
    align-self: stretch;
    box-sizing: border-box;
}
.org-staff-unit .org-box { min-width: 5.5rem; }
.org-staff-unit .org-names.org-names-fixed {
    flex: 1 1 auto;
    height: auto;
    min-height: calc(var(--name-lines) * 1.35em + 0.6rem + 2px);
}
.org-staff-unit .org-names.org-names-photos.org-names-fixed {
    min-height: calc(var(--name-lines) * (1.35em + 4.85rem) + 0.6rem + 2px);
}
.org-staff-unit .org-photo,
.org-box.org-lead .org-photo {
    width: 3.6rem;
    height: 4.6rem;
    min-height: 4.6rem;
    max-height: 4.6rem;
    flex: 0 0 auto;
    object-fit: cover;
}
.org-student {
    display: flex;
    flex-direction: column;
    align-items: center;
    white-space: nowrap;
}
.org-student.org-male { color: #1565c0; }
.org-student.org-female { color: #e23d84; }
.org-student .org-photo,
.org-person .org-photos { margin-top: 0; }
.org-student .org-photo + .org-person-name,
.org-person .org-photos + .org-person-name { margin-top: 0.12rem; }
.org-class > .org-box > .org-photos + .org-sub,
.org-box.org-lead > .org-photos + .org-sub,
.org-box.org-root > .org-photos + .org-sub { margin-top: 0.12rem; }
.org-photos {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 0.15rem;
    margin-top: 0.15rem;
}
.org-photo {
    display: block;
    width: 2.5rem;
    height: 3.1rem;
    object-fit: cover;
    margin-top: 0.12rem;
    background: #fff;
}
.org-sub.org-person {
    display: flex;
    flex-direction: column;
    align-items: center;
}
</style>
"""


def _render_org_chart(
    rows: list[dict],
    staff: list[dict],
    *,
    year: int,
    assistants: list[dict],
    homerooms: list[dict],
) -> None:
    """전도사 아래 부서(부·학년·반)와 운영단(유형1·유형2)을 도형과 선으로 그린다."""
    st.markdown(_ORG_CHART_CSS, unsafe_allow_html=True)
    if "tree_org_teacher_photos" not in st.session_state:
        st.session_state["tree_org_teacher_photos"] = True
    if "tree_org_student_photos" not in st.session_state:
        st.session_state["tree_org_student_photos"] = False
    teacher_photos = bool(st.session_state["tree_org_teacher_photos"])
    student_photos = bool(st.session_state["tree_org_student_photos"])
    title_col, download_col, students_col, photo_col, radio_col, _option_pad = st.columns(
        [1, 1, 1.4, 1, 2.6, 3],
        vertical_alignment="center",
    )
    with title_col:
        st.markdown(
            '<p class="tree-section-label tree-section-next org-toolbar">조직도</p>',
            unsafe_allow_html=True,
        )
    with download_col:
        st.download_button(
            "엑셀",
            data=_org_chart_xlsx(
                rows,
                staff,
                homerooms=homerooms,
                assistants=assistants,
                year=year,
                teacher_photos=teacher_photos,
                student_photos=student_photos,
            ),
            file_name=f"조직도_{year}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="tree_org_download",
        )
    with students_col:
        st.download_button(
            "엑셀(학생포함)",
            data=_org_chart_xlsx(
                rows,
                staff,
                homerooms=homerooms,
                assistants=assistants,
                year=year,
                students=True,
                teacher_photos=teacher_photos,
                student_photos=student_photos,
            ),
            file_name=f"조직도(학생포함)_{year}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="tree_org_download_students",
        )
    with photo_col:
        st.checkbox("교사사진", key="tree_org_teacher_photos")
        st.checkbox("학생사진", key="tree_org_student_photos")
    with radio_col:
        names_option = st.radio(
            "학생 이름",
            options=["학생(O)", "학생(X)"],
            key="tree_org_names_short",
            horizontal=True,
            label_visibility="collapsed",
        )
    show_names = names_option == "학생(O)"
    dept_nodes = _org_dept_nodes(
        rows,
        homerooms,
        show_names=show_names,
        assistants=assistants,
    )
    dept = _org_node("부서", f"{len(rows)}명", children=dept_nodes or None)
    staff_node = _org_node("운영단", f"{len(staff)}명", children=_org_staff_nodes(staff) or None)
    root = _org_node(
        "전도사",
        _ORG_PASTOR_NAME,
        css="org-root",
        children=[dept, staff_node],
        photo_name=_ORG_PASTOR_NAME,
    )
    st.html(f'<div class="org-chart"><ul>{root}</ul></div>')


def render(*, force_refresh: bool = False) -> None:
    """선택한 연도의 회원을 부·학년·반 트리로 보여 준다."""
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
            font-size: 1rem;
            font-weight: 700;
            line-height: 1.2;
        }
        p.tree-member {
            display: flex;
            align-items: center;
            gap: 0.45rem;
            margin: 0 0 0.35rem;
        }
        p.tree-member .tree-photo {
            width: 2.5rem;
            height: 3.1rem;
            flex: 0 0 auto;
            object-fit: cover;
            background: #fff;
        }
        p.tree-member .tree-level {
            font-size: 0.72em;
            font-weight: 500;
            margin-left: 1px;
        }
        [data-testid="stExpander"] summary img {
            width: 2.5rem !important;
            height: 3.1rem !important;
            max-height: 3.1rem !important;
            object-fit: cover;
            vertical-align: middle;
            margin: 0 0.2rem;
            background: #fff;
        }
        [data-testid="stExpander"] a[href$="#org-assistant"] {
            color: inherit !important;
            font-size: 0.65em;
            line-height: 0;
            vertical-align: super;
            text-decoration: none !important;
            pointer-events: none;
        }
        p.tree-member-male { color: #1565c0 !important; }
        p.tree-member-female { color: #e23d84 !important; }
        .tree-section-label {
            display: block !important;
            height: auto;
            min-height: 0;
            margin: 0 !important;
            padding: 0 !important;
            border-bottom: 0;
            font-size: 1rem;
            font-weight: 700;
            line-height: 1.2 !important;
        }
        [data-testid="stElementContainer"]:has(.tree-section) {
            margin-bottom: 0.1rem;
        }
        [data-testid="stElementContainer"]:has(.tree-section) [data-testid="stMarkdownContainer"],
        [data-testid="stElementContainer"]:has(.tree-section-label) [data-testid="stMarkdownContainer"] {
            margin-bottom: 0;
        }
        [data-testid="stElementContainer"]:has(.tree-section-label) {
            margin-bottom: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) {
            align-items: center !important;
            flex-wrap: nowrap !important;
            gap: 0.35rem !important;
            margin: 0.15rem 0 0.2rem !important;
            padding-top: 0.22rem;
            overflow: visible !important;
            border-top: 2px solid rgba(128, 128, 128, 0.55);
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-next) {
            margin-top: 0.85rem !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) > [data-testid="stColumn"] {
            display: flex !important;
            align-items: center !important;
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) > [data-testid="stColumn"]:nth-child(1) {
            flex-basis: 3.4rem !important;
            width: 3.4rem !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) > [data-testid="stColumn"]:last-child {
            flex: 1 1 auto !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stCheckbox"] {
            display: flex !important;
            align-items: center !important;
            min-height: 1.45rem !important;
            height: auto !important;
            overflow: visible !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stCheckbox"] label {
            display: flex !important;
            align-items: center !important;
            gap: 0.3rem !important;
            min-height: 1.45rem !important;
            margin: 0 !important;
            font-size: 0.85rem !important;
            line-height: 1.2 !important;
            white-space: nowrap !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stCheckbox"] label p {
            margin: 0 !important;
            font-size: 0.85rem !important;
            line-height: 1.2 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stElementContainer"]:has([data-testid="stCheckbox"]) {
            min-height: 1.45rem !important;
            height: auto !important;
            overflow: visible !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stVerticalBlock"] {
            justify-content: center !important;
            align-items: center !important;
            gap: 0 !important;
            height: auto !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stElementContainer"],
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"],
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stDownloadButton"] {
            display: flex !important;
            align-items: center !important;
            height: auto !important;
            min-height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
            line-height: 1 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stMarkdownContainer"] {
            display: flex;
            align-items: center;
            margin: 0 !important;
            padding: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] button,
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stDownloadButton"] button {
            display: inline-flex !important;
            align-items: center !important;
            justify-content: center !important;
            height: 2rem !important;
            min-height: 2rem !important;
            max-height: 2rem !important;
            padding: 0 0.55rem !important;
            border-radius: 4px;
            line-height: 1 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] button div,
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] button span,
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stDownloadButton"] button div,
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stDownloadButton"] button span {
            min-height: 0 !important;
            line-height: 1 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] [data-testid="stMarkdownContainer"],
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] p,
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stDownloadButton"] [data-testid="stMarkdownContainer"],
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stDownloadButton"] p {
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            height: auto !important;
            margin: 0 !important;
            padding: 0 !important;
            font-size: 0.78rem !important;
            font-weight: 700;
            line-height: 1 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) {
            display: grid !important;
            grid-template-columns: max-content max-content max-content 1fr !important;
            grid-template-rows: auto auto !important;
            align-items: center !important;
            justify-content: start !important;
            column-gap: 1.35rem !important;
            row-gap: 0.35rem !important;
            width: 100% !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"] {
            width: auto !important;
            min-width: 0 !important;
            max-width: none !important;
            height: auto !important;
            flex: none !important;
            align-self: center !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(1) {
            grid-column: 1;
            grid-row: 1;
            width: auto !important;
            flex-basis: auto !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(2) {
            grid-column: 2;
            grid-row: 1;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(3) {
            grid-column: 3;
            grid-row: 1;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(4) {
            grid-column: 1;
            grid-row: 2;
            justify-content: flex-start !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(4) [data-testid="stVerticalBlock"] {
            flex-direction: row !important;
            flex-wrap: nowrap !important;
            align-items: center !important;
            justify-content: flex-start !important;
            gap: 0.75rem !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(4) [data-testid="stElementContainer"] {
            width: auto !important;
            flex: 0 0 auto !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(5) {
            grid-column: 2 / 4;
            grid-row: 2;
            display: grid !important;
            grid-template-columns: subgrid;
            width: 100% !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(6) {
            grid-column: 4;
            grid-row: 1 / span 2;
            flex: none !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(5) [data-testid="stVerticalBlock"],
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(5) [data-testid="stElementContainer"],
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(5) [data-testid="stRadio"],
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) > [data-testid="stColumn"]:nth-child(5) [role="radiogroup"] {
            display: grid !important;
            grid-template-columns: subgrid;
            grid-column: 1 / -1;
            width: 100% !important;
            min-width: 0 !important;
            height: auto !important;
            margin: 0 !important;
            padding: 0 !important;
            gap: 0 !important;
            align-items: center !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) [data-testid="stRadio"] [data-testid="stWidgetLabel"] {
            display: none !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) [role="radiogroup"] > label {
            justify-self: center;
            width: max-content;
            margin: 0 !important;
            white-space: nowrap !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) [data-testid="stDownloadButton"] button {
            height: 1.25rem !important;
            min-height: 1.25rem !important;
            max-height: 1.25rem !important;
            padding: 0 0.32rem !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-toolbar) [data-testid="stDownloadButton"] p {
            font-size: 0.62rem !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    if st.session_state.get("tree_list_year") not in YEAR_OPTIONS:
        st.session_state["tree_list_year"] = DEFAULT_YEAR
    year_col, _ = st.columns([1, 5], vertical_alignment="bottom")
    with year_col:
        selected_year = st.selectbox(
            "기준 연도",
            options=list(YEAR_OPTIONS),
            index=YEAR_OPTIONS.index(DEFAULT_YEAR),
            key="tree_list_year",
            accept_new_options=False,
            filter_mode=None,
        )

    try:
        rows = _load_indexed(int(selected_year), force_refresh=force_refresh)
    except Exception as exc:  # noqa: BLE001
        st.error(f"회원 목록을 불러오지 못했습니다: {exc}")
        return

    homerooms: list[dict] = []
    try:
        # force_refresh면 _load_indexed → clear_members_cache로 담임 캐시도 비운다.
        homerooms = _load_homerooms(int(selected_year))
    except Exception as exc:  # noqa: BLE001
        st.error(f"담임 목록을 불러오지 못했습니다: {exc}")

    opened, generation = _section_controls("부서", "dept")
    dept_teacher_photos = bool(st.session_state.get("tree_dept_teacher_photos"))
    dept_student_photos = bool(st.session_state.get("tree_dept_student_photos"))
    st.caption(f"총 {len(rows)}건")
    tree, loose = _group_rows(rows, homerooms)
    if not tree and not loose:
        st.info(f"{selected_year}년 표시할 회원과 담임이 없습니다.")
    else:
        _render_tree(
            rows,
            homerooms,
            opened=opened,
            generation=generation,
            teacher_photos=dept_teacher_photos,
            student_photos=dept_student_photos,
        )
    staff_opened, staff_generation = _section_controls("운영단", "staff", next_section=True, students=False)
    staff_photos = bool(st.session_state.get("tree_staff_teacher_photos"))
    staff: list[dict] = []
    try:
        staff_year = int(selected_year)
        staff = _load_staff(staff_year, force_refresh=force_refresh)
    except Exception as exc:  # noqa: BLE001
        st.error(f"운영단 목록을 불러오지 못했습니다: {exc}")
    else:
        st.caption(f"총 {len(staff)}건")
        if not staff:
            st.info(f"{staff_year}년 담임이 아닌 운영단 정보가 없습니다.")
        else:
            _render_staff(
                staff,
                year=staff_year,
                opened=staff_opened,
                generation=staff_generation,
                photos=staff_photos,
            )
    assistants: list[dict] = []
    try:
        assistants = _load_team_assistants(int(selected_year), force_refresh=force_refresh)
    except Exception as exc:  # noqa: BLE001
        st.error(f"보조 명단을 불러오지 못했습니다: {exc}")
    _render_org_chart(
        rows,
        staff,
        year=int(selected_year),
        assistants=assistants,
        homerooms=homerooms,
    )
    _render_chat(
        rows,
        messages_key="tree_messages",
        error_key="tree_chat_error",
        pre_prompt=PRE_PROMPT,
        extra_rows={"staff": staff},
        reference_note="아래 members(부서)와 staff(운영단)만 참고해서 답하라.",
        protect_labels=[_staff_mention(row) for row in staff],
        placeholder="(ChatGPT) 부서·운영단 정보에 대해 질문하세요.",
    )
