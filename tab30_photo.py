"""사진 탭: 사진 관련 기능을 제공한다."""

from __future__ import annotations

import streamlit as st


def render() -> None:
    st.subheader("사진")
    st.caption("사진 기능을 이 탭에서 구성합니다.")
