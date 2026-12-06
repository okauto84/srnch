"""목록 탭: 부·학년·반 트리로 회원을 보여 준다."""

from __future__ import annotations

import streamlit as st

from tab11_student import PRE_PROMPT, YEAR_OPTIONS, _load_indexed, _render_chat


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


def _dept_list_state(fold: bool, unfold: bool) -> tuple[bool, int]:
    """접기·펼치기 클릭을 부서 목록 전체의 열림 상태로 바꾼다."""
    opened = bool(st.session_state.get("tree_dept_open", False))
    generation = int(st.session_state.get("tree_dept_gen", 0))
    if fold:
        opened = False
        generation += 1
    elif unfold:
        opened = True
        generation += 1
    st.session_state["tree_dept_open"] = opened
    st.session_state["tree_dept_gen"] = generation
    return opened, generation


def _render_tree(rows: list[dict], *, opened: bool, generation: int) -> None:
    tree, loose = _group_rows(rows)
    for part in sorted(tree):
        grades = tree[part]
        part_count = sum(len(members) for classes in grades.values() for members in classes.values())
        with st.expander(
            f"유년{part}부 · {part_count}명",
            expanded=opened,
            key=f"tree_part_{generation}_{part}",
        ):
            for grade in sorted(grades):
                classes = grades[grade]
                grade_count = sum(len(members) for members in classes.values())
                with st.expander(
                    f"{grade}학년 · {grade_count}명",
                    expanded=opened,
                    key=f"tree_grade_{generation}_{part}_{grade}",
                ):
                    for klass in sorted(classes):
                        members = classes[klass]
                        with st.expander(
                            _class_label(members, klass),
                            expanded=opened,
                            key=f"tree_class_{generation}_{part}_{grade}_{klass}",
                        ):
                            for member in members:
                                st.write(_member_text(member))
    if loose:
        with st.expander(
            f"미배정 · {len(loose)}명",
            expanded=opened,
            key=f"tree_loose_{generation}",
        ):
            for member in loose:
                st.write(_member_text(member))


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
            padding: 0 0 0.22rem;
            border-bottom: 2px solid rgba(128, 128, 128, 0.55);
            font-size: 1rem;
            font-weight: 700;
            line-height: 1.2;
        }
        .tree-section-label {
            display: flex !important;
            align-items: center !important;
            height: auto;
            min-height: 0;
            margin: 0 !important;
            padding: 0 !important;
            border-bottom: 0;
            font-size: 1rem;
            font-weight: 700;
            line-height: 1 !important;
        }
        .tree-section-next {
            margin-top: 0.85rem;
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
            margin: 0 0 0.2rem !important;
            padding-bottom: 0;
            border-bottom: 2px solid rgba(128, 128, 128, 0.55);
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) > [data-testid="stColumn"] {
            display: flex !important;
            align-items: center !important;
            align-self: center !important;
            flex: 0 0 auto !important;
            width: auto !important;
            min-width: 0 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) > [data-testid="stColumn"]:nth-child(1) {
            flex-basis: 2.6rem !important;
            width: 2.6rem !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) > [data-testid="stColumn"]:last-child {
            flex: 1 1 auto !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stVerticalBlock"] {
            justify-content: center !important;
            align-items: center !important;
            gap: 0 !important;
            height: auto !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stElementContainer"],
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] {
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
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] button {
            display: inline-flex !important;
            align-items: center !important;
            justify-content: center !important;
            height: 1.05rem !important;
            min-height: 1.05rem !important;
            max-height: 1.05rem !important;
            padding: 0 0.32rem !important;
            border-radius: 4px;
            line-height: 1 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] button div,
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] button span {
            min-height: 0 !important;
            line-height: 1 !important;
        }
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] [data-testid="stMarkdownContainer"],
        [data-testid="stHorizontalBlock"]:has(.tree-section-label) [data-testid="stButton"] p {
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            height: auto !important;
            margin: 0 !important;
            padding: 0 !important;
            font-size: 0.62rem !important;
            font-weight: 700;
            line-height: 1 !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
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

    title_col, fold_col, unfold_col, _ = st.columns(
        [1, 1, 1, 6],
        vertical_alignment="center",
    )
    with title_col:
        st.markdown('<p class="tree-section-label">부서</p>', unsafe_allow_html=True)
    with fold_col:
        fold = st.button("접기", key="tree_dept_fold")
    with unfold_col:
        unfold = st.button("펼치기", key="tree_dept_unfold")
    opened, generation = _dept_list_state(fold, unfold)
    st.caption(f"총 {len(rows)}건")
    if not rows:
        st.info(f"{selected_year}년 표시할 회원이 없습니다.")
    else:
        _render_tree(rows, opened=opened, generation=generation)
    st.markdown('<p class="tree-section tree-section-next">운영단</p>', unsafe_allow_html=True)
    _render_chat(
        rows,
        messages_key="tree_messages",
        error_key="tree_chat_error",
        pre_prompt=PRE_PROMPT,
    )
