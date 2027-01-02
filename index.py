"""새꿈이 — Streamlit 원프레임 진입점."""

from __future__ import annotations

import streamlit as st

import tab10_tree
import tab11_student
import tab20_teacher
import tab21_search
import tab30_photo
import tab90_admin

st.set_page_config(
    page_title="새꿈이",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
    [data-testid="stSidebar"] { display: none; }
    [data-testid="stHeader"] { background: transparent; }
    .block-container {
        padding-top: 0.75rem;
        padding-bottom: 1.5rem;
        max-width: 100%;
    }
    [data-testid="stMarkdownContainer"] p.app-title {
        margin: 0 0 0.35rem !important;
        font-size: 1.35rem !important;
        font-weight: 700 !important;
        line-height: 1.25 !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def _admin_password_ok(scope: str) -> bool:
    """secrets의 ADMIN_PW와 입력값이 일치하면 해당 탭 접근을 허용한다."""
    unlocked_key = f"{scope}_unlocked"
    if st.session_state.get(unlocked_key):
        return True

    try:
        expected = str(st.secrets["ADMIN_PW"]).strip()
    except Exception:  # noqa: BLE001
        st.error("secrets에 ADMIN_PW가 필요합니다.")
        return False

    if not expected:
        st.error("secrets의 ADMIN_PW 값이 비어 있습니다.")
        return False

    entered = st.text_input(
        "관리자 비밀번호",
        type="password",
        key=f"{scope}_pw_input",
    )
    if st.button("확인", key=f"{scope}_pw_submit"):
        if entered == expected:
            st.session_state[unlocked_key] = True
            st.rerun()
        st.error("비밀번호가 올바르지 않습니다.")
    return False


# 상단 메뉴바: 왼쪽 제목
st.markdown('<p class="app-title">새꿈이</p>', unsafe_allow_html=True)

# 메뉴 탭 + 하단 콘텐츠 영역
# 조직도·반 현황 탭을 고르면 다시 실행해 DB에서 members를 다시 읽는다.
tab_tree, tab_student, tab_teacher, tab_search, tab_photo, tab_admin = st.tabs(
    ["조직도", "반 현황", "교사정보", "검색", "사진", "ADMIN"],
    key="main_tabs",
    on_change="rerun",
)

if tab_tree.open:
    with tab_tree:
        tab10_tree.render(force_refresh=True)

if tab_student.open:
    with tab_student:
        tab11_student.render(force_refresh=True)

if tab_teacher.open:
    with tab_teacher:
        tab20_teacher.render()

if tab_search.open:
    with tab_search:
        tab21_search.render()

if tab_photo.open:
    with tab_photo:
        tab30_photo.render()

if tab_admin.open:
    with tab_admin:
        if _admin_password_ok("admin"):
            tab90_admin.render()