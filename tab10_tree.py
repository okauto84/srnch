"""목록 탭: 부·학년·반 트리로 회원을 보여 준다."""

from __future__ import annotations

import streamlit as st

from tab11_student import YEAR_OPTIONS, _load_indexed


def _as_int(value: object) -> int | None:
    try:
        if isinstance(value, bool) or value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _member_text(row: dict) -> str:
    """이름구분과 성별을 한 줄로 만든다."""
    name = str(row.get("name") or "").strip()
    mark = str(row.get("name_distinct") or "").strip()
    gender = str(row.get("gender") or "").strip()
    label = f"{name}{mark}" or "(이름 없음)"
    if gender:
        return f"{label} · {gender}"
    return label


def _group_rows(rows: list[dict]) -> tuple[dict, list[dict]]:
    """부-학년-반으로 묶고, 조직이 비어 있는 회원은 따로 둔다."""
    tree: dict[int, dict[int, dict[int, list[dict]]]] = {}
    loose: list[dict] = []
    for row in rows:
        part = _as_int(row.get("part"))
        grade = _as_int(row.get("grade"))
        klass = _as_int(row.get("class"))
        if part is None or grade is None or klass is None:
            loose.append(row)
            continue
        tree.setdefault(part, {}).setdefault(grade, {}).setdefault(klass, []).append(row)
    return tree, loose


def _class_label(rows: list[dict], klass: int) -> str:
    teacher = ""
    for row in rows:
        teacher = str(row.get("teacher_name") or "").strip()
        if teacher:
            break
    head = f"{klass:02d}반 · {len(rows)}명"
    if teacher:
        return f"{head} · {teacher}"
    return head


def _render_tree(rows: list[dict]) -> None:
    tree, loose = _group_rows(rows)
    for part in sorted(tree):
        grades = tree[part]
        part_count = sum(len(members) for classes in grades.values() for members in classes.values())
        with st.expander(f"유년{part}부 · {part_count}명", expanded=False):
            for grade in sorted(grades):
                classes = grades[grade]
                grade_count = sum(len(members) for members in classes.values())
                with st.expander(f"{grade}학년 · {grade_count}명", expanded=False):
                    for klass in sorted(classes):
                        members = classes[klass]
                        with st.expander(_class_label(members, klass), expanded=False):
                            for member in members:
                                st.write(_member_text(member))
    if loose:
        with st.expander(f"미배정 · {len(loose)}명", expanded=False):
            for member in loose:
                st.write(_member_text(member))


def render(*, force_refresh: bool = False) -> None:
    """선택한 연도의 회원을 부·학년·반 트리로 보여 준다."""
    if st.session_state.get("tree_list_year") not in YEAR_OPTIONS:
        st.session_state["tree_list_year"] = YEAR_OPTIONS[0]
    year_col, _ = st.columns([1, 5])
    with year_col:
        selected_year = st.selectbox("연도", options=list(YEAR_OPTIONS), key="tree_list_year")

    try:
        rows = _load_indexed(int(selected_year), force_refresh=force_refresh)
    except Exception as exc:  # noqa: BLE001
        st.error(f"회원 목록을 불러오지 못했습니다: {exc}")
        return

    st.caption(f"총 {len(rows)}건")
    if not rows:
        st.info(f"{selected_year}년 표시할 회원이 없습니다.")
        return
    _render_tree(rows)
