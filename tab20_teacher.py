"""담임정보 탭: 담임 정보를 srnch_teacher에 저장·조회한다."""

from __future__ import annotations

import re
from datetime import date

import streamlit as st
from supabase import create_client

_LEGACY_GROUP_RE = re.compile(r"^(\d+)-(\d+)-(\d+)$")
YEAR_OPTIONS = (2026, 2027)
DEFAULT_YEAR = 2027
TEACHER_TYPE_OPTIONS = ("담임", "기섬부", "행정팀", "찬양팀", "새친구팀", "사랑팀", "예배지원팀", "공과팀")
GRID_TYPE_OPTIONS = ("전체", *TEACHER_TYPE_OPTIONS)
GRID_PART_ALL = "전체"
GRID_COLUMNS = (
    ("year", "연도"),
    ("part", "부"),
    ("grade", "학년"),
    ("class", "반"),
    ("teacher_name", "이름"),
    ("member_type1", "유형1"),
    ("member_type2", "유형2"),
    ("member_type3", "유형3"),
    ("phone", "연락처"),
    ("address", "주소"),
)
VISIBLE_ROWS = 6
GRID_ROW_HEIGHT = 35
COLUMN_WIDTHS = {
    "연도": 80,
    "부": 56,
    "학년": 56,
    "반": 56,
    "이름": 110,
    "유형1": 80,
    "유형2": 100,
    "유형3": 100,
    "연락처": 140,
    "주소": 280,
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


# srnch_teacher 기본 키. 이 네 값이 모두 맞을 때만 한 행을 고치거나 지운다.
TEACHER_KEY_FIELDS = ("year", "teacher_name", "part", "member_type1")
TEACHER_KEY_SELECT = "year,teacher_name,part,member_type1"


def _client():
    return create_client(_supabase_url(_secret("SUPABASE_PROJECT")), _secret("SUPABASE_KEY"))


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
) -> dict:
    key = _make_teacher_key(year, teacher_name, part, member_type1)
    return {
        **key,
        "grade": _optional_org_int(grade),
        "class": _optional_org_int(klass),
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
) -> None:
    """연도, 부, 학년, 반, 이름, 연락처, 유형1~3, 주소를 srnch_teacher에 새로 저장한다."""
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
) -> None:
    """선택한 행만, 기본 키 네 값으로 고친다. 키 자체는 바꾸지 않는다."""
    old_key = _as_teacher_key(edit_key)
    new_key = _make_teacher_key(year, teacher_name, part, member_type1)
    if old_key != new_key:
        raise ValueError("기본 키가 바뀌었습니다. 같은 연도, 이름, 부, 유형1만 수정할 수 있습니다.")
    payload = {
        "grade": _optional_org_int(grade),
        "class": _optional_org_int(klass),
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
        .select("year,part,grade,class,teacher_name,member_type1,member_type2,member_type3,phone,address")
        .eq("year", year)
        .order("part")
        .order("grade")
        .order("class")
        .order("teacher_name")
        .execute()
    )
    return response.data or []


def _copy_teachers_to_next_year(source_year: int) -> tuple[int, int, int]:
    """선택 연도 담임 전체를 내년(year+1)으로 복사한다.

    Returns:
        (복사 건수, 이미 있어 건너뛴 건수, 대상 연도)
    """
    target_year = int(source_year) + 1
    client = _client()
    source_rows = (
        client.table("srnch_teacher")
        .select("part,grade,class,teacher_name,member_type1,member_type2,member_type3,phone,address")
        .eq("year", source_year)
        .execute()
    ).data or []
    if not source_rows:
        raise LookupError(f"{source_year}년 담임 정보가 없습니다.")

    existing_rows = (
        client.table("srnch_teacher")
        .select("teacher_name,part,member_type1")
        .eq("year", target_year)
        .execute()
    ).data or []
    existing_keys = {
        (
            str(row.get("teacher_name") or "").strip(),
            _parse_positive_int(row.get("part")),
            str(row.get("member_type1") or "").strip(),
        )
        for row in existing_rows
    }

    today = _today()
    payloads: list[dict] = []
    skipped = 0
    for row in source_rows:
        name = str(row.get("teacher_name") or "").strip()
        if not name:
            skipped += 1
            continue
        type1 = str(row.get("member_type1") or "").strip()
        try:
            part = _require_part(row.get("part"))
            grade = _optional_org_int(row.get("grade"))
            klass = _optional_org_int(row.get("class"))
        except ValueError:
            skipped += 1
            continue
        if not type1 or (name, part, type1) in existing_keys:
            skipped += 1
            continue
        payloads.append(
            {
                "year": target_year,
                "teacher_name": name,
                "part": part,
                "grade": grade,
                "class": klass,
                "phone": row.get("phone"),
                "address": row.get("address"),
                "member_type1": type1,
                "member_type2": row.get("member_type2"),
                "member_type3": row.get("member_type3"),
                "create_at": today,
                "update_at": today,
            }
        )

    if payloads:
        client.table("srnch_teacher").insert(payloads).execute()
    return len(payloads), skipped, target_year


def _handle_copy_next_year(source_year: int) -> bool:
    """내년도 복사 후 목록을 새로고침한다."""
    try:
        copied, skipped, target_year = _copy_teachers_to_next_year(int(source_year))
    except Exception as exc:  # noqa: BLE001
        _alert(f"내년도 복사에 실패했습니다: {exc}")
        return False

    if copied == 0 and skipped == 0:
        _alert(f"{source_year}년 담임 정보가 없습니다.")
        return False

    st.session_state["teacher_copied_msg"] = {
        "source_year": int(source_year),
        "target_year": target_year,
        "copied": copied,
        "skipped": skipped,
    }
    _refresh_teacher_list(target_year)
    return True


def _to_display_rows(rows: list[dict]) -> list[dict]:
    display: list[dict] = []
    for row in rows:
        item = {}
        for key, label in GRID_COLUMNS:
            value = row.get(key)
            item[label] = "" if value is None else str(value)
        display.append(item)
    return display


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
            )
    except Exception as exc:  # noqa: BLE001
        _alert(f"저장하지 못했습니다: {exc}")
        return None

    _remember_saved(new_key)
    return new_key["year"]


_INPUT_KEYS = (
    "teacher_input_year",
    "teacher_input_part",
    "teacher_input_grade",
    "teacher_input_class",
    "teacher_input_name",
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
    st.session_state["teacher_grid_generation"] = (
        int(st.session_state.get("teacher_grid_generation", 0)) + 1
    )


def _list_year_options() -> list[int]:
    """기본 연도 + 내년도 복사로 생긴 연도를 선택지에 포함한다."""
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

    fill = st.session_state.pop("teacher_pending_fill", None)
    if not fill:
        return
    st.session_state["teacher_input_year"] = fill["year"]
    st.session_state["teacher_input_part"] = fill["part"]
    st.session_state["teacher_input_grade"] = fill["grade"]
    st.session_state["teacher_input_class"] = fill["class"]
    st.session_state["teacher_input_name"] = fill["name"]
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

    year_col, copy_col, _ = st.columns([1, 1.2, 3.8], vertical_alignment="bottom")
    with year_col:
        selected_year = st.selectbox(
            "기준 연도",
            options=year_options,
            index=year_options.index(st.session_state["teacher_list_year"]),
            key="teacher_list_year",
            accept_new_options=False,
            filter_mode=None,
        )
    with copy_col:
        copy_clicked = st.button(
            "내년도 복사",
            use_container_width=True,
            key="teacher_copy_next_year_btn",
            disabled=True,
        )

    if copy_clicked:
        if _handle_copy_next_year(int(selected_year)):
            st.rerun()

    copied_msg = st.session_state.pop("teacher_copied_msg", None)
    if copied_msg:
        copied = int(copied_msg["copied"])
        skipped = int(copied_msg["skipped"])
        source_year = int(copied_msg["source_year"])
        target_year = int(copied_msg["target_year"])
        if copied > 0:
            msg = f"{source_year}년 → {target_year}년으로 {copied}건 복사했습니다."
            if skipped:
                msg += f" (이미 있어 건너뜀 {skipped}건)"
            st.success(msg)
        else:
            st.info(
                f"{target_year}년에 이미 같은 담임이 있어 새로 복사한 건이 없습니다."
                f" (건너뜀 {skipped}건)"
            )

    st.markdown(
        """
        <style>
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
            [data-testid="stHorizontalBlock"]:has(.data-filter-label) > [data-testid="stColumn"]:last-child {
                display: none !important;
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

    title_col, part_label_col, part_col, type_label_col, type_col, _ = st.columns(
        [0.7, 0.28, 0.65, 0.45, 0.7, 4.05],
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
        if st.session_state.get("teacher_grid_type") not in GRID_TYPE_OPTIONS:
            st.session_state["teacher_grid_type"] = TEACHER_TYPE_OPTIONS[0]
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

    col_address, col_save, col_delete = st.columns(
        [4.2, 0.7, 0.7], vertical_alignment="bottom"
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
