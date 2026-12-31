"""반배정 탭: srnch_members 조회, 조직 구분 편집."""

from __future__ import annotations

import hashlib
import json
import re
import ssl
from datetime import date
from pathlib import Path
from urllib.parse import quote

import httpx
import streamlit as st
import streamlit.components.v1 as components
from openai import OpenAI
from supabase import ClientOptions, create_client

VISIBLE_ROWS = 7
GRID_ROW_HEIGHT = 35
YEAR_OPTIONS = (2027,)
DEFAULT_YEAR = 2027

# 화면 컬럼 순서. 키는 DB 컬럼, 값은 표시명.
VISIBLE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("name", "이름"),
    ("name_distinct", "구분"),
    ("gender", "성별"),
    ("part", "부"),
    ("grade", "학년"),
    ("class", "반"),
    ("teacher_name", "담임 선생님"),
    ("birth_date", "생년월일"),
    ("age", "나이"),
    ("mobile", "휴대전화"),
    ("household_head", "세대주"),
    ("jibeon_address", "지번주소"),
)
PRE_PROMPT = """# 역할
저는 어린이를 교육하는 교사로써, 학생 명단을 보고 한국어로 답변하는 선생님.

# 답변 규칙
- 모든 대화와 후속 질문에서 항상 아래 members 배열을 참고하고, 필요한 경우 너의 지식도 포함하여 답한다.
- 현재 데이터 기준으로 친절하게 답변하라.
- 근거는 members 배열뿐이다. 배열에 없는 사실은 "데이터에 없습니다"라고 답한다.
- 인원과 조건 검색은 members의 필드를 직접 세고 비교한다.
- 학생을 지칭할 때는 반드시 `이름구분(부-학년-반)` 형식으로 쓴다. 예: 고승아A(2-1-13)
- 여러 명이면 그 형식으로 나열한다.

# 필드
- members 각 행은 srnch_members의 모든 컬럼을 포함한다.
- year와 part-grade-class로 만든 조직 키 기준으로 조인한 srnch_teacher 행은 teachers 배열에 모두 넣는다.
- teacher_name은 조인된 담임 이름을 이어 붙인 표시용 값이다.
- name: 회원 이름
- name_distinct: 동명이인 구분 한 글자. 없으면 빈 문자열
- part, grade, class: 부, 학년, 반 숫자. 예: 2, 2, 11
- children_group_div: part-grade-class를 이은 표시 값. 예: `2-2-11`
- children_group: "유년-유년2부-2학년-11반" 형태의 조직 경로. 화면 그리드에는 보이지 않는다.

# members
{members}
"""

_ORG_DIV_RE = re.compile(r"^(\d+)-(\d+)-(\d+)$")
_ORG_CLASS_SPAN = 30
_ORG_BOARD = components.declare_component(
    "org_board",
    path=str(Path(__file__).resolve().parent / "components" / "org_board"),
)
_PHOTO_ROOT = Path(__file__).resolve().parent / "photo"
_PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp"}
_PHOTO_URL = "https://raw.githubusercontent.com/okauto84/srnch/main/photo"

COLUMN_WIDTHS = {
    "이름": 90,
    "구분": 48,
    "성별": 48,
    "부": 56,
    "학년": 56,
    "반": 56,
    "담임 선생님": 90,
    "생년월일": 110,
    "나이": 48,
    "휴대전화": 130,
    "세대주": 90,
    "지번주소": 280,
}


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


def _db_client(url: str, key: str):
    """Supabase 클라이언트. TLS는 OS 인증서 저장소를 쓴다.

    사내망이 HTTPS를 KIPOSSL로 검사해도 Windows가 그 인증서를 신뢰하면 연결된다.
    """
    return create_client(
        url,
        key,
        options=ClientOptions(httpx_client=httpx.Client(verify=ssl.create_default_context())),
    )


def _homeroom_rows(client, year: int, columns: str = "*") -> list[dict]:
    """기준 연도 srnch_teacher 중 유형1이 담임인 행."""
    response = (
        client.table("srnch_teacher")
        .select(columns)
        .eq("year", year)
        .eq("member_type1", "담임")
        .limit(2000)
        .execute()
    )
    return response.data or []


def _teachers_by_group(client, year: int) -> dict[str, list[dict]]:
    """year, part, grade, class 기준 담임 행."""
    grouped: dict[str, list[dict]] = {}
    for row in _homeroom_rows(client, year):
        part = _as_int(row.get("part"))
        grade = _as_int(row.get("grade"))
        klass = _as_int(row.get("class"))
        if part is None or grade is None or klass is None:
            continue
        grouped.setdefault(f"{part}-{grade}-{klass}", []).append(row)
    return grouped


def _teacher_display_name(teachers: list[dict]) -> str:
    names = sorted(
        {
            str(row.get("teacher_name") or "").strip()
            for row in teachers
            if str(row.get("teacher_name") or "").strip()
        }
    )
    return ", ".join(names)


@st.cache_data(ttl=30, show_spinner=False)
def _fetch_members(url: str, key: str, year: int) -> list[dict]:
    """srnch_members 전체와, year·part-grade-class로 조인한 srnch_teacher 전체를 붙인다."""
    client = _db_client(url, key)
    response = (
        client.table("srnch_members")
        .select("*")
        .eq("year", year)
        .order("part", nullsfirst=False)
        .order("grade", nullsfirst=False)
        .order("class", nullsfirst=False)
        .order("name", nullsfirst=False)
        .limit(2000)
        .execute()
    )
    teachers_by_group = _teachers_by_group(client, year)
    rows = response.data or []
    for row in rows:
        row["children_group_div"] = _org_div_text(row)
        group_div = row["children_group_div"]
        teachers = teachers_by_group.get(group_div, [])
        row["teachers"] = teachers
        row["teacher_name"] = _teacher_display_name(teachers)
    rows.sort(key=_grid_sort_key)
    return rows


def _grid_sort_key(row: dict) -> tuple:
    """부, 학년, 반 오름차순. 비어 있으면 뒤로 보내고, 같은 반은 이름순이다."""
    part = _as_int(row.get("part"))
    grade = _as_int(row.get("grade"))
    klass = _as_int(row.get("class"))
    name = str(row.get("name") or "").strip()
    if part is None or grade is None or klass is None:
        return (True, part or 0, grade or 0, klass or 0, name)
    return (False, part, grade, klass, name)


@st.cache_data(ttl=30, show_spinner=False)
def _fetch_homerooms(url: str, key: str, year: int) -> list[dict]:
    """조직 구분용 담임. 학생이 없는 반의 담임도 포함한다."""
    return _homeroom_rows(
        _db_client(url, key),
        int(year),
        "year,teacher_name,part,grade,class,member_type2,member_type3,phone,address",
    )


def _load_homerooms(year: int) -> list[dict]:
    return _fetch_homerooms(
        _supabase_url(_secret("SUPABASE_PROJECT")),
        _secret("SUPABASE_KEY"),
        year,
    )


def clear_members_cache() -> None:
    """목록·챗봇용 members 캐시와 조직 구분용 담임 캐시를 비운다."""
    _fetch_members.clear()
    _fetch_homerooms.clear()


def _load_indexed(year: int, *, force_refresh: bool = False) -> list[dict]:
    """그리드와 같은 정렬(조직, 이름)로 해당 연도 회원을 읽는다."""
    if force_refresh:
        clear_members_cache()
    return _fetch_members(
        _supabase_url(_secret("SUPABASE_PROJECT")),
        _secret("SUPABASE_KEY"),
        year,
    )


def _member_label(member: dict) -> str:
    """고승아A(2-1-13) 형식."""
    name = str(member.get("name") or "").strip()
    mark = str(member.get("name_distinct") or "").strip()
    group_div = str(member.get("children_group_div") or "").strip()
    return f"{name}{mark}({group_div})"


def _format_member_mentions(
    text: str,
    members: list[dict],
    *,
    protect: list[str] | None = None,
) -> str:
    """답변 속 학생 이름을 이름+구분+(조직 div)로 바꾼다."""
    if not text:
        return text

    grouped: dict[str, list[dict]] = {}
    for member in members:
        name = str(member.get("name") or "").strip()
        if name:
            grouped.setdefault(name, []).append(member)
    if not grouped:
        return text

    occupied = [False] * len(text)

    def occupy(start: int, end: int) -> None:
        for pos in range(start, end):
            occupied[pos] = True

    def is_free(start: int, end: int) -> bool:
        return not any(occupied[start:end])

    labels = {_member_label(member) for group in grouped.values() for member in group}
    protected = [item for item in (protect or []) if item]
    for label in sorted([*labels, *protected], key=len, reverse=True):
        start = 0
        while True:
            found = text.find(label, start)
            if found < 0:
                break
            occupy(found, found + len(label))
            start = found + len(label)

    spans: list[tuple[int, int, str]] = []
    marked = [
        (f"{name}{str(member.get('name_distinct') or '').strip()}", _member_label(member))
        for name, group in grouped.items()
        for member in group
        if str(member.get("name_distinct") or "").strip()
    ]
    for token, label in sorted(marked, key=lambda item: len(item[0]), reverse=True):
        start = 0
        while True:
            found = text.find(token, start)
            if found < 0:
                break
            end = found + len(token)
            if is_free(found, end):
                spans.append((found, end, label))
                occupy(found, end)
            start = end

    for name in sorted(grouped, key=len, reverse=True):
        labels_for_name = [_member_label(member) for member in grouped[name]]
        start = 0
        while True:
            found = text.find(name, start)
            if found < 0:
                break
            end = found + len(name)
            if is_free(found, end):
                spans.append((found, end, ", ".join(labels_for_name)))
                occupy(found, end)
            start = end

    if not spans:
        return text

    parts: list[str] = []
    cursor = 0
    for start, end, label in sorted(spans):
        parts.append(text[cursor:start])
        parts.append(label)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def _prompt_rows(rows: list[dict]) -> list[dict]:
    """그리드/챗봇용 members에 srnch_members·srnch_teacher 조인 결과를 모두 넣는다."""
    payload: list[dict] = []
    for row in rows:
        item = {}
        for key, value in row.items():
            item[key] = "" if value is None else value
        payload.append(item)
    return payload


def _to_display_rows(rows: list[dict]) -> list[dict]:
    display: list[dict] = []
    for row in rows:
        item = {}
        for key, label in VISIBLE_COLUMNS:
            value = row.get(key)
            item[label] = "" if value is None else value
        display.append(item)
    return display


def _members_json(rows: list[dict]) -> str:
    return json.dumps(_prompt_rows(rows), ensure_ascii=False, indent=2, default=str)


def _api_messages(
    rows: list[dict],
    history: list[dict[str, str]],
    *,
    pre_prompt: str | None = None,
    extra_rows: dict[str, list[dict]] | None = None,
    reference_note: str | None = None,
) -> list[dict[str, str]]:
    """화면에 보이는 대화와 달리, 모델에는 매 질문마다 참고 데이터를 붙인다."""
    members = _members_json(rows)
    extra_json = {
        key: _members_json(value)
        for key, value in (extra_rows or {}).items()
    }
    template = PRE_PROMPT if pre_prompt is None else pre_prompt
    messages = [{"role": "system", "content": template.format(members=members, **extra_json)}]
    note = reference_note or "아래 members만 참고해서 답하라."
    if extra_json:
        attached = "\n\n".join(
            [f"members\n{members}", *[f"{key}\n{payload}" for key, payload in extra_json.items()]]
        )
    else:
        attached = members
    for message in history:
        content = message["content"]
        if message["role"] == "user":
            content = f"{content}\n\n{note}\n{attached}"
        messages.append({"role": message["role"], "content": content})
    return messages


def _ask_openai(
    api_key: str,
    rows: list[dict],
    history: list[dict[str, str]],
    *,
    pre_prompt: str | None = None,
    extra_rows: dict[str, list[dict]] | None = None,
    reference_note: str | None = None,
) -> str:
    client = OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model="gpt-6.1-terra",
        reasoning_effort="none",
        temperature=0.2,
        messages=_api_messages(
            rows,
            history,
            pre_prompt=pre_prompt,
            extra_rows=extra_rows,
            reference_note=reference_note,
        ),
    )
    return (response.choices[0].message.content or "").strip()


def _render_chat(
    members: list[dict],
    *,
    messages_key: str = "member_messages",
    error_key: str = "member_chat_error",
    pre_prompt: str | None = None,
    extra_rows: dict[str, list[dict]] | None = None,
    reference_note: str | None = None,
    protect_labels: list[str] | None = None,
    placeholder: str | None = None,
    title: str = "챗봇",
) -> None:
    st.markdown(
        """
        <style>
        [data-testid="stMarkdownContainer"]:has(.chat-section) {
            margin-bottom: 0 !important;
        }
        .chat-section {
            margin: 0.8rem 0 0.2rem;
            padding-top: 0.22rem;
            border-top: 2px solid rgba(128, 128, 128, 0.55);
            font-size: 1rem;
            font-weight: 700;
            line-height: 1.2;
        }
        </style>
        """
        + f'<div class="chat-section">{title}</div>',
        unsafe_allow_html=True,
    )
    try:
        api_key = _secret("openai_api_key")
    except Exception as exc:  # noqa: BLE001
        st.error(str(exc))
        return

    if messages_key not in st.session_state:
        st.session_state[messages_key] = []

    error = st.session_state.pop(error_key, "")
    if error:
        st.error(error)

    for message in st.session_state[messages_key]:
        content = message["content"]
        if message["role"] == "assistant":
            content = _format_member_mentions(content, members, protect=protect_labels)
            with st.chat_message("assistant"):
                st.markdown('<span class="member-answer"></span>', unsafe_allow_html=True)
                st.markdown(content)
        else:
            with st.chat_message("user"):
                st.markdown(content)
    prompt = st.chat_input(
        placeholder or "(ChatGPT) 인원 정보에 대해 질문하세요.",
        key=f"{messages_key}_input",
    )

    if not prompt:
        return

    st.session_state[messages_key].append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        st.markdown('<span class="member-answer"></span>', unsafe_allow_html=True)
        pending = st.empty()
        with pending.container():
            st.markdown(
                """
                <div class="member-chat-wait" role="status">
                    <span class="member-chat-wait-spin" aria-hidden="true"></span>
                    <span>답변을 작성 중...</span>
                </div>
                """,
                unsafe_allow_html=True,
            )
            with st.spinner("답변을 작성 중...", show_time=True):
                try:
                    answer = _ask_openai(
                        api_key,
                        members,
                        st.session_state[messages_key],
                        pre_prompt=pre_prompt,
                        extra_rows=extra_rows,
                        reference_note=reference_note,
                    )
                except Exception as exc:  # noqa: BLE001
                    st.session_state[error_key] = f"답변을 받지 못했습니다: {exc}"
                    st.rerun()
        answer = _format_member_mentions(answer, members, protect=protect_labels)
        pending.markdown(answer)

    st.session_state[messages_key].append({"role": "assistant", "content": answer})
    st.rerun()


def _as_int(value: object) -> int | None:
    try:
        if isinstance(value, bool) or value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _org_div_text(row: dict) -> str:
    """part, grade, class를 화면용 부-학년-반 문자열로 만든다."""
    part = _as_int(row.get("part"))
    grade = _as_int(row.get("grade"))
    klass = _as_int(row.get("class"))
    if part is None or grade is None or klass is None:
        return ""
    return f"{part}-{grade}-{klass}"


def _parse_org_div(value: object) -> tuple[int, int, int] | None:
    match = _ORG_DIV_RE.fullmatch(str(value or "").strip())
    if not match:
        return None
    dept, grade, klass = (int(part) for part in match.groups())
    if not (1 <= dept <= 30 and 1 <= grade <= 30 and 1 <= klass <= 60):
        return None
    return dept, grade, klass


def _format_children_group(template: str, dept: int, grade: int, klass: int) -> str:
    """'03.유년 - 유년1부 - 2학년 - 05반' 형태에서 부·학년·반 숫자만 바꾼다."""
    text = (template or "").strip()
    dept_text = f"유년{dept}부"
    grade_text = f"{grade}학년"
    if not re.search(r"유년\s*\d+\s*부", text):
        return f"{dept_text} - {grade_text} - {klass:02d}반"
    width = 2
    found = re.search(r"(\d+)\s*반", text)
    if found:
        width = max(len(found.group(1)), len(str(klass)))
    klass_text = f"{str(klass).zfill(width)}반"
    text = re.sub(r"유년\s*\d+\s*부", dept_text, text, count=1)
    text = re.sub(r"\d+\s*학년", grade_text, text, count=1)
    text = re.sub(r"\d+\s*반", lambda _match: klass_text, text, count=1)
    return text


@st.cache_data(show_spinner=False)
def _student_photo_files() -> dict[str, str]:
    """photo/student에서 파일명(확장자 제외)이 학생 id인 사진을 고른다."""
    folder = _PHOTO_ROOT / "student"
    if not folder.is_dir():
        return {}
    found: dict[str, str] = {}
    for path in sorted(folder.iterdir(), key=lambda item: item.suffix.lower()):
        if not path.is_file() or path.suffix.lower() not in _PHOTO_EXTS:
            continue
        found.setdefault(path.stem, path.name)
    return found


def _student_photo_src(member_id: int) -> str:
    """교사 사진과 같은 주소에서 마지막 경로만 student로 바꾼다."""
    name = _student_photo_files().get(str(member_id), "")
    if not name:
        return ""
    return f"{_PHOTO_URL}/student/{quote(name)}"


def _class_columns(klasses: set[int]) -> list[int]:
    if not klasses:
        return []
    highest = max(klasses)
    if highest <= _ORG_CLASS_SPAN:
        return list(range(1, highest + 1))
    return sorted(klasses)


def _org_spec(
    year: int,
    rows: list[dict],
    homerooms: list[dict],
    prev_names: set[str] | None = None,
) -> dict | None:
    """기준 연도 학생과 담임을 부-학년-반으로 맞춰 조직 구분 데이터로 만든다.

    학생이 없는 반의 담임도 반 칸을 만들고, 부-학년-반이 비어 있는 학생은
    dept·grade·klass를 0으로 두어 미배정으로 보낸다.
    prev_names가 비어 있지 않으면 그 명단에 없는 담임을 신규(new)로 표시한다.
    """

    def is_new(name: str) -> bool:
        return bool(prev_names) and name not in prev_names

    pending: list[dict] = []
    seen: set[int] = set()
    grades_by_dept: dict[int, set[int]] = {}
    klasses: set[int] = set()
    pair_counts: dict[tuple[str, str], int] = {}
    for row in rows:
        parsed = _parse_org_div(_org_div_text(row))
        member_id = _as_int(row.get("id"))
        if member_id is None or member_id in seen:
            continue
        name = str(row.get("name") or "").strip()
        distinct = str(row.get("name_distinct") or "").strip()
        gender = str(row.get("gender") or "").strip()
        level_raw = row.get("level")
        level = "" if level_raw is None else str(level_raw).strip()
        label = f"{name}{distinct}"
        if not label:
            continue
        dept, grade, klass = parsed or (0, 0, 0)
        seen.add(member_id)
        pair = (name, distinct)
        pair_counts[pair] = pair_counts.get(pair, 0) + 1
        pending.append(
            {
                "id": member_id,
                "label": label,
                "level": level,
                "gender": gender if gender in ("남", "여") else "",
                "pair": pair,
                "dept": dept,
                "grade": grade,
                "klass": klass,
            }
        )
        if parsed is not None:
            grades_by_dept.setdefault(dept, set()).add(grade)
            klasses.add(klass)

    teacher_names: dict[tuple[int, int, int], dict[str, str]] = {}
    lead_cells: set[tuple[int, int, int]] = set()
    loose_teachers: dict[str, dict[str, object]] = {}
    for row in homerooms:
        name = str(row.get("teacher_name") or "").strip()
        if not name:
            continue
        team = str(row.get("member_type3") or "").strip()
        parsed = _parse_org_div(_org_div_text(row))
        if parsed is None:
            part = _as_int(row.get("part"))
            grade = _as_int(row.get("grade"))
            place = " ".join(
                bit
                for bit in (
                    f"{part}부" if part is not None else "",
                    f"{grade}학년" if grade is not None else "",
                )
                if bit
            )
            label = f"{name}({place})" if place else name
            info = loose_teachers.setdefault(label, {"new": False, "team": ""})
            info["new"] = bool(info["new"]) or is_new(name)
            if team and not info["team"]:
                info["team"] = team
            continue
        dept, grade, klass = parsed
        teams = teacher_names.setdefault(parsed, {})
        if name not in teams or (team and not teams[name]):
            teams[name] = team
        if str(row.get("member_type2") or "").strip() == "팀장":
            lead_cells.add(parsed)
        grades_by_dept.setdefault(dept, set()).add(grade)
        klasses.add(klass)

    members = [
        {
            "id": item["id"],
            "label": item["label"],
            "level": item["level"],
            "gender": item["gender"],
            "dept": item["dept"],
            "grade": item["grade"],
            "klass": item["klass"],
            "dup": pair_counts[item["pair"]] > 1,
            "photo": _student_photo_src(item["id"]),
        }
        for item in pending
    ]
    if not members and not teacher_names and not loose_teachers:
        return None
    members.sort(key=lambda item: (item["dept"], item["grade"], item["klass"], item["label"], item["id"]))
    return {
        "year": int(year),
        "classes": _class_columns(klasses),
        "depts": [
            {"dept": dept, "grades": sorted(grades)}
            for dept, grades in sorted(grades_by_dept.items())
        ],
        "members": members,
        "teachers": [
            {
                "dept": dept,
                "grade": grade,
                "klass": klass,
                "name": ", ".join(sorted(teams)),
                "names": [
                    {"name": name, "new": is_new(name), "team": teams[name]}
                    for name in sorted(teams)
                ],
                "lead": (dept, grade, klass) in lead_cells,
            }
            for (dept, grade, klass), teams in sorted(teacher_names.items())
        ],
        "loose_teachers": [
            {"name": label, "new": bool(info["new"]), "team": str(info["team"] or "")}
            for label, info in sorted(loose_teachers.items())
        ],
    }


def _org_signature(year: int, spec: dict) -> str:
    parts = [
        f"{item['id']}:{item['dept']}-{item['grade']}-{item['klass']}:{item.get('level') or ''}:{item.get('photo') or ''}"
        for item in spec["members"]
    ]
    teacher_parts = [
        (
            f"{item['dept']}-{item['grade']}-{item['klass']}:"
            + ",".join(
                f"{entry.get('name') or ''}:{entry.get('team') or ''}"
                for entry in item.get("names") or []
            )
            + f":{int(bool(item.get('lead')))}"
        )
        for item in spec.get("teachers") or []
    ]
    loose_parts = [
        f"{item.get('name') or ''}:{item.get('team') or ''}:{int(bool(item.get('new')))}"
        for item in spec.get("loose_teachers") or []
    ]
    raw = f"{year}|{'|'.join(parts)}|{'|'.join(teacher_parts)}|{'|'.join(loose_parts)}"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _chunks(items: list[int], size: int):
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _apply_org_save(year: int, rows: list[dict], event: dict) -> tuple[int, int]:
    """메모리에 쌓인 반 이동·삭제를 srnch_members에 반영한다."""
    by_id: dict[int, dict] = {}
    template = ""
    for row in rows:
        member_id = _as_int(row.get("id"))
        if member_id is None:
            continue
        by_id[member_id] = row
        if not template and str(row.get("children_group") or "").strip():
            template = str(row.get("children_group") or "").strip()

    moves_in = event.get("moves") or []
    deletes_in = event.get("deletes") or []
    if not isinstance(moves_in, list) or not isinstance(deletes_in, list):
        raise ValueError("저장 데이터 형식이 올바르지 않습니다.")
    if len(moves_in) > 2000 or len(deletes_in) > 2000:
        raise ValueError("한 번에 저장할 수 있는 건수를 넘었습니다.")

    delete_ids: list[int] = []
    for raw in deletes_in:
        member_id = _as_int(raw)
        if member_id is None or member_id not in by_id:
            raise ValueError("삭제할 회원을 찾지 못했습니다.")
        if member_id not in delete_ids:
            delete_ids.append(member_id)
    delete_set = set(delete_ids)

    planned: list[tuple[int, int, int, int, str]] = []
    for raw in moves_in:
        if not isinstance(raw, dict):
            raise ValueError("이동 데이터가 올바르지 않습니다.")
        member_id = _as_int(raw.get("id"))
        dept = _as_int(raw.get("dept"))
        grade = _as_int(raw.get("grade"))
        klass = _as_int(raw.get("klass"))
        if member_id is None or member_id not in by_id or member_id in delete_set:
            continue
        if dept is None or grade is None or klass is None:
            raise ValueError("이동할 반 정보가 올바르지 않습니다.")
        if not (1 <= dept <= 30 and 1 <= grade <= 30 and 1 <= klass <= 60):
            raise ValueError("이동할 반 정보가 올바르지 않습니다.")
        source = str(by_id[member_id].get("children_group") or template)
        group = _format_children_group(source, dept, grade, klass)
        if _parse_org_div(_org_div_text(by_id[member_id])) == (dept, grade, klass) and group == source:
            continue
        planned.append((member_id, dept, grade, klass, group))

    client = _db_client(
        _supabase_url(_secret("SUPABASE_PROJECT")),
        _secret("SUPABASE_KEY"),
    )
    today = date.today().isoformat()
    for member_id, dept, grade, klass, group in planned:
        (
            client.table("srnch_members")
            .update(
                {
                    "part": dept,
                    "grade": grade,
                    "class": klass,
                    "children_group": group,
                    "updated_at": today,
                }
            )
            .eq("id", member_id)
            .eq("year", year)
            .execute()
        )
    for chunk in _chunks(delete_ids, 200):
        client.table("srnch_members").delete().in_("id", chunk).eq("year", year).execute()
    return len(planned), len(delete_ids)


_MEMBER_ADD_KEYS = (
    "member_add_name",
    "member_add_distinct",
    "member_add_gender",
    "member_add_part",
    "member_add_grade",
    "member_add_class",
)


def _next_member_id(client) -> int:
    response = (
        client.table("srnch_members")
        .select("id")
        .order("id", desc=True)
        .limit(1)
        .execute()
    )
    rows = response.data or []
    if not rows:
        return 1
    current = _as_int(rows[0].get("id"))
    return (current or 0) + 1


def _member_client():
    return _db_client(
        _supabase_url(_secret("SUPABASE_PROJECT")),
        _secret("SUPABASE_KEY"),
    )


def _children_group_path(dept: int, grade: int, klass: int) -> str:
    """조직 번호를 어린이 조직 경로로 바꾼다.

    1-2-4 → 유년-유년1부-2학년-04반
    2-2-11 → 유년-유년2부-2학년-11반
    """
    return f"유년-유년{dept}부-{grade}학년-{klass:02d}반"


def _member_org(part_text: str, grade_text: str, class_text: str) -> tuple[int, int, int]:
    """부, 학년, 반 입력값을 조직 번호로 읽는다."""
    parsed = _parse_org_div(f"{part_text.strip()}-{grade_text.strip()}-{class_text.strip()}")
    if parsed is None:
        raise ValueError("부, 학년, 반은 숫자로 입력하세요. 부는 1–30, 학년은 1–30, 반은 1–60입니다.")
    return parsed


def _member_payload(
    name: str,
    distinct: str,
    gender: str,
    part: int,
    grade: int,
    klass: int,
) -> dict:
    return {
        "name": name,
        "name_distinct": distinct or None,
        "gender": gender or None,
        "part": part,
        "grade": grade,
        "class": klass,
        "children_group": _children_group_path(part, grade, klass),
        "updated_at": date.today().isoformat(),
    }


def _insert_member(
    year: int,
    name: str,
    distinct: str,
    gender: str,
    part: int,
    grade: int,
    klass: int,
) -> None:
    """이름, 구분, 성별, 부, 학년, 반을 선택 연도의 srnch_members에 추가한다."""
    client = _member_client()
    today = date.today().isoformat()
    payload = _member_payload(name, distinct, gender, part, grade, klass)
    payload["id"] = _next_member_id(client)
    payload["year"] = int(year)
    payload["created_at"] = today
    client.table("srnch_members").insert(payload).execute()


def _update_member(
    year: int,
    member_id: int,
    name: str,
    distinct: str,
    gender: str,
    part: int,
    grade: int,
    klass: int,
) -> None:
    """선택한 회원 한 명의 이름, 구분, 성별, 부, 학년, 반을 고친다."""
    payload = _member_payload(name, distinct, gender, part, grade, klass)
    response = (
        _member_client()
        .table("srnch_members")
        .update(payload)
        .eq("id", member_id)
        .eq("year", int(year))
        .execute()
    )
    if not response.data:
        raise LookupError("수정할 회원을 찾지 못했습니다.")


def _delete_member(year: int, member_id: int) -> None:
    """선택한 회원 한 명을 srnch_members에서 지운다."""
    response = (
        _member_client()
        .table("srnch_members")
        .delete()
        .eq("id", member_id)
        .eq("year", int(year))
        .execute()
    )
    if not response.data:
        raise LookupError("삭제할 회원을 찾지 못했습니다.")


def _field_text(value: object) -> str:
    return "" if value is None else str(value)


def _apply_member_form() -> None:
    """선택 행을 입력 칸이 그려지기 전에 반영한다."""
    if st.session_state.pop("member_add_clear", False):
        for key in _MEMBER_ADD_KEYS:
            st.session_state[key] = ""
        st.session_state.pop("member_selected_id", None)
        st.session_state.pop("member_loaded_id", None)
        return
    fill = st.session_state.pop("member_pending_fill", None)
    if not fill:
        return
    st.session_state["member_add_name"] = fill["name"]
    st.session_state["member_add_distinct"] = fill["distinct"]
    st.session_state["member_add_gender"] = fill["gender"]
    st.session_state["member_add_part"] = fill["part"]
    st.session_state["member_add_grade"] = fill["grade"]
    st.session_state["member_add_class"] = fill["class"]
    st.session_state["member_selected_id"] = fill["id"]


def _queue_member_selection(rows: list[dict], selected: list[int]) -> None:
    """고른 행이 바뀌면 입력 칸에 넣기 위해 한 번 더 그린다."""
    if st.session_state.pop("member_ignore_selection", False):
        return
    if not selected:
        return
    index = selected[0]
    if index < 0 or index >= len(rows):
        return
    row = rows[index]
    member_id = _as_int(row.get("id"))
    if member_id is None or member_id == st.session_state.get("member_loaded_id"):
        return
    st.session_state["member_loaded_id"] = member_id
    st.session_state["member_pending_fill"] = {
        "id": member_id,
        "name": _field_text(row.get("name")).strip(),
        "distinct": _field_text(row.get("name_distinct")).strip(),
        "gender": _field_text(row.get("gender")).strip(),
        "part": "" if _as_int(row.get("part")) is None else str(_as_int(row.get("part"))),
        "grade": "" if _as_int(row.get("grade")) is None else str(_as_int(row.get("grade"))),
        "class": "" if _as_int(row.get("class")) is None else str(_as_int(row.get("class"))),
    }
    st.rerun()


def _queue_member_save(
    year: int,
    name: str,
    distinct: str,
    gender: str,
    part_text: str,
    grade_text: str,
    class_text: str,
) -> bool:
    """입력값을 검사하고, 확인 레이어에서 쓸 저장 내용을 담아 둔다."""
    name = name.strip()
    distinct = distinct.strip()
    gender = gender.strip()
    part_text = part_text.strip()
    grade_text = grade_text.strip()
    class_text = class_text.strip()
    if not name:
        st.error("이름을 입력하세요.")
        return False
    missing = [
        label
        for label, value in (("부", part_text), ("학년", grade_text), ("반", class_text))
        if not value
    ]
    if missing:
        st.error("빈칸이 있습니다: " + ", ".join(missing))
        return False
    try:
        part, grade, klass = _member_org(part_text, grade_text, class_text)
    except Exception as exc:  # noqa: BLE001
        st.error(f"저장하지 못했습니다: {exc}")
        return False
    st.session_state["member_save_pending"] = {
        "year": int(year),
        "member_id": _as_int(st.session_state.get("member_selected_id")),
        "name": name,
        "distinct": distinct,
        "gender": gender,
        "part": part,
        "grade": grade,
        "class": klass,
    }
    return True


def _apply_member_save(pending: dict) -> None:
    """확인된 회원 내용을 srnch_members에 반영한다."""
    year = int(pending["year"])
    member_id = pending["member_id"]
    name = str(pending["name"])
    distinct = str(pending["distinct"])
    gender = str(pending["gender"])
    part = int(pending["part"])
    grade = int(pending["grade"])
    klass = int(pending["class"])
    if member_id is None:
        _insert_member(year, name, distinct, gender, part, grade, klass)
        st.session_state["member_add_clear"] = True
        st.session_state["member_added_msg"] = "회원을 저장했습니다."
    else:
        _update_member(year, int(member_id), name, distinct, gender, part, grade, klass)
        st.session_state["member_loaded_id"] = int(member_id)
        st.session_state["member_ignore_selection"] = True
        st.session_state["member_added_msg"] = "회원을 수정했습니다."
    clear_members_cache()


@st.dialog("알림", width="small", dismissible=False)
def _confirm_member_save() -> None:
    """저장 전에 변경 내용을 레이어에서 한 번 더 확인한다."""
    st.markdown("변경 내용으로 저장하시겠습니까?")
    cancel_col, ok_col = st.columns(2)
    with cancel_col:
        cancel = st.button("취소", key="member_save_cancel", use_container_width=True)
    with ok_col:
        confirm = st.button(
            "확인",
            key="member_save_ok",
            type="primary",
            use_container_width=True,
        )
    if cancel:
        st.session_state.pop("member_save_pending", None)
        st.rerun()
    if not confirm:
        return
    pending = st.session_state.get("member_save_pending")
    if not isinstance(pending, dict):
        st.session_state.pop("member_save_pending", None)
        st.rerun()
        return
    try:
        _apply_member_save(pending)
    except Exception as exc:  # noqa: BLE001
        st.error(f"저장하지 못했습니다: {exc}")
        return
    st.session_state.pop("member_save_pending", None)
    st.rerun()


def _render_member_add(year: int) -> None:
    """인원 현황 아래 회원 수정."""
    _apply_member_form()
    added = st.session_state.pop("member_added_msg", "")
    deleted_msg = st.session_state.pop("member_deleted_msg", "")
    if added:
        st.success(added)
    if deleted_msg:
        st.success(deleted_msg)

    st.markdown('<span class="member-quick-add"></span>', unsafe_allow_html=True)
    (
        name_col,
        distinct_col,
        gender_col,
        part_col,
        grade_col,
        class_col,
        delete_col,
        save_col,
    ) = st.columns(
        [1.1, 0.55, 0.55, 0.5, 0.55, 0.5, 0.85, 0.85],
        vertical_alignment="bottom",
        wrap=False,
    )
    with name_col:
        name = st.text_input("이름", key="member_add_name")
    with distinct_col:
        distinct = st.text_input("구분", key="member_add_distinct")
    with gender_col:
        gender = st.text_input("성별", key="member_add_gender")
    with part_col:
        part_text = st.text_input("부", placeholder="2", key="member_add_part")
    with grade_col:
        grade_text = st.text_input("학년", placeholder="2", key="member_add_grade")
    with class_col:
        class_text = st.text_input("반", placeholder="11", key="member_add_class")
    with delete_col:
        deleted = st.button("삭제", key="member_add_delete_btn", type="secondary")
    with save_col:
        submitted = st.button("저장", key="member_add_save_btn", type="primary")

    if deleted:
        st.session_state.pop("member_save_pending", None)
        member_id = _as_int(st.session_state.get("member_selected_id"))
        if member_id is None:
            st.error("그리드에서 삭제할 회원을 선택하세요.")
            return
        try:
            _delete_member(int(year), member_id)
        except Exception as exc:  # noqa: BLE001
            st.error(f"삭제하지 못했습니다: {exc}")
            return
        st.session_state["member_add_clear"] = True
        st.session_state["member_grid_generation"] = (
            int(st.session_state.get("member_grid_generation", 0)) + 1
        )
        st.session_state["member_deleted_msg"] = "회원을 삭제했습니다."
        clear_members_cache()
        st.rerun()

    if submitted and not _queue_member_save(
        int(year),
        name,
        distinct,
        gender,
        part_text,
        grade_text,
        class_text,
    ):
        st.session_state.pop("member_save_pending", None)
        return

    if st.session_state.get("member_save_pending"):
        _confirm_member_save()


def _org_saved_text(moved: int, deleted: int) -> str:
    parts: list[str] = []
    if moved:
        parts.append(f"이동 {moved}건")
    if deleted:
        parts.append(f"삭제 {deleted}건")
    detail = ", ".join(parts) if parts else "변경 없음"
    return f"조직 구분을 저장했습니다. {detail}."


def _toggle_org_edit() -> None:
    st.session_state["org_edit_mode"] = not st.session_state.get("org_edit_mode", False)


def _render_org_board(year: int, rows: list[dict]) -> None:
    """인원 현황 위 조직 구분. 이동·삭제는 화면 메모리에 두고 저장 때 DB에 반영한다."""
    editing = bool(st.session_state.get("org_edit_mode", False))
    title_col, edit_col, _ = st.columns([1, 1, 8], vertical_alignment="center")
    with title_col:
        st.markdown('<p class="org-section-label">조직 구분</p>', unsafe_allow_html=True)
    with edit_col:
        st.button(
            "수정가능한 상태" if editing else "수정불가한 상태",
            key="org_edit_toggle",
            type="primary" if editing else "secondary",
            on_click=_toggle_org_edit,
        )
    saved = st.session_state.pop("org_saved_msg", "")
    error = st.session_state.pop("org_error_msg", "")
    if saved:
        st.success(saved)
    if error:
        st.error(error)

    try:
        homerooms = _load_homerooms(year)
    except Exception as exc:  # noqa: BLE001
        st.error(f"담임 목록을 불러오지 못했습니다: {exc}")
        homerooms = []
    try:
        prev_names = {
            str(row.get("teacher_name") or "").strip()
            for row in _load_homerooms(year - 1)
        } - {""}
    except Exception:  # noqa: BLE001
        prev_names = set()
    spec = _org_spec(year, rows, homerooms, prev_names)
    if spec is None:
        st.info(f"{year}년 조직 구분에 표시할 학생과 담임이 없습니다.")
        return

    signature = _org_signature(year, spec)
    reset_token = int(st.session_state.get("org_reset_token", 0))
    spec["sig"] = f"{signature}:{reset_token}"
    spec["error_nonce"] = str(st.session_state.get("org_error_nonce") or "")
    spec["editable"] = editing
    event = _ORG_BOARD(
        spec=spec,
        key=f"org_board_{year}_{signature}_{reset_token}",
        default=None,
    )
    if not isinstance(event, dict) or event.get("action") not in ("save", "reset"):
        return
    nonce = str(event.get("nonce") or "").strip()
    event_year = _as_int(event.get("year"))
    if not nonce or event_year != int(year):
        return
    if nonce == st.session_state.get("org_applied_nonce"):
        return
    if not editing:
        return
    if event.get("action") == "reset":
        st.session_state["org_applied_nonce"] = nonce
        st.session_state["org_error_nonce"] = ""
        st.session_state["org_reset_token"] = reset_token + 1
        clear_members_cache()
        st.rerun()
        return

    try:
        with st.spinner("조직 구분을 저장하는 중..."):
            moved, deleted = _apply_org_save(int(year), rows, event)
    except Exception as exc:  # noqa: BLE001
        st.session_state["org_applied_nonce"] = nonce
        st.session_state["org_error_nonce"] = nonce
        st.session_state["org_error_msg"] = f"조직 구분을 저장하지 못했습니다: {exc}"
        st.rerun()
        return

    st.session_state["org_applied_nonce"] = nonce
    st.session_state["org_error_nonce"] = ""
    st.session_state["org_saved_msg"] = _org_saved_text(moved, deleted)
    st.session_state["org_edit_mode"] = False
    clear_members_cache()
    st.rerun()


def _composition_counts(rows: list[dict]) -> dict[tuple[int, int], dict[int, dict[str, int]]]:
    """부-학년별로 반마다 남·여·미상 인원을 센다. 부-학년-반이 없는 학생은 뺀다."""
    counts: dict[tuple[int, int], dict[int, dict[str, int]]] = {}
    seen: set[int] = set()
    for row in rows:
        parsed = _parse_org_div(_org_div_text(row))
        member_id = _as_int(row.get("id"))
        if parsed is None or member_id is None or member_id in seen:
            continue
        seen.add(member_id)
        dept, grade, klass = parsed
        gender = str(row.get("gender") or "").strip()
        key = gender if gender in ("남", "여") else "?"
        cell = counts.setdefault((dept, grade), {}).setdefault(klass, {"남": 0, "여": 0, "?": 0})
        cell[key] += 1
    return counts


def _composition_card(dept: int, grade: int, classes: dict[int, dict[str, int]]) -> str:
    widest = max(sum(cell.values()) for cell in classes.values()) or 1
    has_unknown = any(cell["?"] for cell in classes.values())
    legend = [
        '<span class="comp-key"><i style="background:#6497d9"></i>남학생</span>',
        '<span class="comp-key"><i style="background:#e89aae"></i>여학생</span>',
    ]
    if has_unknown:
        legend.append('<span class="comp-key"><i style="background:#b8bcc4"></i>미상</span>')
    lines = [
        '<div class="comp-card">',
        f'<div class="comp-title">{dept}부 {grade}학년</div>',
        f'<div class="comp-head"><div>{"".join(legend)}</div><span>단위: 명</span></div>',
    ]
    totals = {"남": 0, "여": 0, "?": 0}
    for klass in sorted(classes):
        cell = classes[klass]
        total = sum(cell.values())
        segments = []
        for key, cls in (("남", "comp-m"), ("여", "comp-f"), ("?", "comp-u")):
            totals[key] += cell[key]
            if cell[key]:
                segments.append(
                    f'<div class="{cls}" style="width:{cell[key] / widest * 100:.2f}%">{cell[key]}</div>'
                )
        lines.append(
            f'<div class="comp-row"><span class="comp-label">{klass}반</span>'
            f'<div class="comp-bar">{"".join(segments)}</div>'
            f'<span class="comp-total">{total}명</span></div>'
        )
    summary = f'남 {totals["남"]}명 / 여 {totals["여"]}명'
    if totals["?"]:
        summary += f' / 미상 {totals["?"]}명'
    summary += f' / 총 {sum(totals.values())}명'
    lines.append(f'<div class="comp-sum"><span>합계</span><span>{summary}</span></div>')
    lines.append("</div>")
    return "".join(lines)


def _render_composition(rows: list[dict]) -> None:
    """조직 구분 아래 부-학년별 반 남녀 구성 차트."""
    st.markdown('<p class="tree-section">구성 현황</p>', unsafe_allow_html=True)
    counts = _composition_counts(rows)
    if not counts:
        st.info("구성 현황에 표시할 학생이 없습니다.")
        return
    cards = "".join(
        _composition_card(dept, grade, counts[(dept, grade)]) for dept, grade in sorted(counts)
    )
    st.markdown(f'<div class="comp-grid">{cards}</div>', unsafe_allow_html=True)


def render(*, force_refresh: bool = False) -> None:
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
        [data-testid="stElementContainer"]:has([data-testid="stCustomComponentV1"]) {
            margin-bottom: 0 !important;
        }
        [data-testid="stElementContainer"]:has([data-testid="stCustomComponentV1"]) + [data-testid="stElementContainer"] {
            margin-top: -0.85rem !important;
        }
        .tree-section {
            margin: 0 0 0.2rem;
            padding: 0.22rem 0 0;
            border-top: 2px solid rgba(128, 128, 128, 0.55);
            font-size: 1rem;
            font-weight: 700;
            line-height: 1.2;
        }
        [data-testid="stMarkdownContainer"] p.tree-section {
            margin-top: 0.85rem;
        }
        [data-testid="stElementContainer"]:has(.tree-section) {
            margin-bottom: 0.1rem;
        }
        [data-testid="stElementContainer"]:has(.tree-section) [data-testid="stMarkdownContainer"] {
            margin-bottom: 0;
        }
        .org-section-label {
            margin: 0 !important;
            padding: 0 !important;
            font-size: 1rem;
            font-weight: 700;
            line-height: 1.2 !important;
            white-space: nowrap;
        }
        [data-testid="stHorizontalBlock"]:has(.org-section-label) {
            align-items: center !important;
            flex-wrap: nowrap !important;
            gap: 0.35rem !important;
            margin: 0.85rem 0 0.2rem !important;
            padding-top: 0.22rem;
            border-top: 2px solid rgba(128, 128, 128, 0.55);
        }
        [data-testid="stHorizontalBlock"]:has(.org-section-label) > [data-testid="stColumn"] {
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-section-label) > [data-testid="stColumn"]:last-child {
            flex: 1 1 auto !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-section-label) [data-testid="stVerticalBlock"] {
            gap: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-section-label) [data-testid="stElementContainer"],
        [data-testid="stHorizontalBlock"]:has(.org-section-label) [data-testid="stMarkdownContainer"] {
            margin: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-section-label) [data-testid="stButton"] button {
            height: 1.05rem !important;
            min-height: 1.05rem !important;
            padding: 0 0.32rem !important;
            border-radius: 4px;
            line-height: 1 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.org-section-label) [data-testid="stButton"] p {
            margin: 0 !important;
            font-size: 0.62rem !important;
            font-weight: 700;
            line-height: 1 !important;
            white-space: nowrap;
        }
        .comp-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
            gap: 0.9rem;
            margin: 0.3rem 0 0.4rem;
        }
        .comp-card {
            padding: 0.6rem 0.75rem;
            border: 1px solid rgba(128, 128, 128, 0.25);
            border-radius: 8px;
            font-size: 0.8rem;
        }
        .comp-title {
            margin-bottom: 0.35rem;
            font-size: 0.9rem;
            font-weight: 700;
        }
        .comp-head,
        .comp-sum {
            display: flex;
            justify-content: space-between;
            align-items: center;
            color: rgba(128, 128, 128, 0.95);
            font-size: 0.72rem;
        }
        .comp-head { margin-bottom: 0.35rem; }
        .comp-key { margin-right: 0.6rem; white-space: nowrap; }
        .comp-key i {
            display: inline-block;
            width: 0.7rem;
            height: 0.7rem;
            margin-right: 0.2rem;
            border-radius: 2px;
            vertical-align: -0.1rem;
        }
        .comp-row {
            display: flex;
            align-items: center;
            gap: 0.5rem;
            margin: 0.28rem 0;
        }
        .comp-label { flex: 0 0 2.4rem; font-weight: 600; }
        .comp-total { flex: 0 0 2.4rem; text-align: right; font-weight: 700; }
        .comp-bar {
            flex: 1 1 auto;
            display: flex;
            height: 1.15rem;
        }
        .comp-bar > div:first-child { border-radius: 3px 0 0 3px; }
        .comp-bar > div:last-child { border-top-right-radius: 3px; border-bottom-right-radius: 3px; }
        .comp-bar > div {
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 0.7rem;
            font-weight: 600;
        }
        .comp-m { background: #6497d9; color: #fff; }
        .comp-f { background: #e89aae; color: #5a2a36; }
        .comp-u { background: #b8bcc4; color: #333; }
        .comp-sum {
            margin-top: 0.5rem;
            padding-top: 0.4rem;
            border-top: 1px solid rgba(128, 128, 128, 0.2);
            color: var(--text-color);
            font-weight: 700;
        }
        [data-testid="stCaptionContainer"] {
            margin-top: 0 !important;
            margin-bottom: 0.15rem !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add):not(:has([data-testid="stTabs"])) {
            gap: 0.15rem;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stTextInput"] {
            margin-bottom: 0;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stTextInput"] label {
            font-size: 0.68rem;
            line-height: 1.1;
            min-height: 0;
            margin-bottom: 0.05rem;
            padding-bottom: 0;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stTextInput"] label p {
            font-size: 0.68rem;
            line-height: 1.1;
            margin: 0;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stTextInput"] [data-baseweb="input"],
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stTextInput"] [data-baseweb="base-input"] {
            min-height: 0.8rem !important;
            height: 0.8rem !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stTextInput"] input {
            min-height: 0.8rem !important;
            height: 0.8rem !important;
            padding-top: 0 !important;
            padding-bottom: 0 !important;
            font-size: 0.7rem;
            line-height: 0.8rem;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stHorizontalBlock"]:has([data-testid="stTextInput"]):has([data-testid="stBaseButton-secondary"]) {
            flex-wrap: nowrap !important;
            overflow-x: auto !important;
            overflow-y: hidden !important;
            width: 100% !important;
            max-width: 100% !important;
            gap: 0.35rem !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stHorizontalBlock"]:has([data-testid="stTextInput"]):has([data-testid="stBaseButton-secondary"]) > [data-testid="stColumn"] {
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 0 !important;
            max-width: none !important;
            overflow: visible !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stHorizontalBlock"]:has([data-testid="stTextInput"]):has([data-testid="stBaseButton-secondary"]) > [data-testid="stColumn"]:nth-child(1) {
            flex-basis: 6.25rem !important;
            width: 6.25rem !important;
            min-width: 6.25rem !important;
            max-width: 6.25rem !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stHorizontalBlock"]:has([data-testid="stTextInput"]):has([data-testid="stBaseButton-secondary"]) > [data-testid="stColumn"]:nth-child(2),
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stHorizontalBlock"]:has([data-testid="stTextInput"]):has([data-testid="stBaseButton-secondary"]) > [data-testid="stColumn"]:nth-child(3),
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stHorizontalBlock"]:has([data-testid="stTextInput"]):has([data-testid="stBaseButton-secondary"]) > [data-testid="stColumn"]:nth-child(5) {
            flex-basis: 2.7rem !important;
            width: 2.7rem !important;
            min-width: 2.7rem !important;
            max-width: 2.7rem !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stHorizontalBlock"]:has([data-testid="stTextInput"]):has([data-testid="stBaseButton-secondary"]) > [data-testid="stColumn"]:nth-child(4),
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stHorizontalBlock"]:has([data-testid="stTextInput"]):has([data-testid="stBaseButton-secondary"]) > [data-testid="stColumn"]:nth-child(6) {
            flex-basis: 2.35rem !important;
            width: 2.35rem !important;
            min-width: 2.35rem !important;
            max-width: 2.35rem !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stTextInput"] {
            width: 100% !important;
            min-width: 0 !important;
            max-width: 100% !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stButton"] button {
            min-height: 0;
            height: auto;
            padding: 8px 28px;
            border-radius: 8px !important;
            font-size: 14px;
            font-weight: 700;
            line-height: 1.2;
            white-space: nowrap;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stBaseButton-primary"] {
            border: 0 !important;
            background: #2563eb !important;
            color: #fff !important;
            box-shadow: 0 1px 2px rgba(0, 0, 0, 0.12);
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stBaseButton-primary"]:hover {
            background: #1d4ed8 !important;
            color: #fff !important;
            border: 0 !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stBaseButton-primary"] p {
            font-size: 14px;
            font-weight: 700;
            color: #fff;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stBaseButton-secondary"] {
            border: 1px solid #b42318 !important;
            background: #fff !important;
            color: #b42318 !important;
            box-shadow: none;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stBaseButton-secondary"]:hover {
            background: #fff5f5 !important;
            color: #b42318 !important;
            border: 1px solid #b42318 !important;
        }
        [data-testid="stVerticalBlock"]:has(.member-quick-add) [data-testid="stBaseButton-secondary"] p {
            font-size: 14px;
            font-weight: 700;
            color: #b42318;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    if st.session_state.get("member_list_year") not in YEAR_OPTIONS:
        st.session_state["member_list_year"] = DEFAULT_YEAR
    year_col, _ = st.columns([1, 5])
    with year_col:
        selected_year = st.selectbox(
            "기준 연도",
            options=list(YEAR_OPTIONS),
            index=YEAR_OPTIONS.index(DEFAULT_YEAR),
            key="member_list_year",
            accept_new_options=False,
            filter_mode=None,
        )

    try:
        indexed = _load_indexed(int(selected_year), force_refresh=force_refresh)
    except Exception as exc:  # noqa: BLE001
        st.error(f"회원 목록을 불러오지 못했습니다: {exc}")
        return

    _render_org_board(int(selected_year), indexed)
    _render_composition(indexed)

    st.markdown('<p class="tree-section">인원 현황</p>', unsafe_allow_html=True)
    st.caption(f"총 {len(indexed)}건")
    if not indexed:
        st.info(f"{selected_year}년 표시할 회원이 없습니다.")
    else:
        generation = int(st.session_state.get("member_grid_generation", 0))
        selected_state = st.dataframe(
            _to_display_rows(indexed),
            hide_index=True,
            use_container_width=True,
            height=GRID_ROW_HEIGHT * (min(len(indexed), VISIBLE_ROWS) + 1),
            column_order=[label for _key, label in VISIBLE_COLUMNS],
            on_select="rerun",
            selection_mode="single-row",
            key=f"member_grid_{selected_year}_{generation}",
            column_config={
                label: st.column_config.TextColumn(label, width=COLUMN_WIDTHS[label])
                for _key, label in VISIBLE_COLUMNS
            },
        )
        _queue_member_selection(indexed, list(selected_state.selection.rows))
    _render_member_add(int(selected_year))
    _render_chat(indexed)
