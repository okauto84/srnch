"""사진 탭: 교사·학생 사진을 GitHub photo 폴더에 업로드한다."""

from __future__ import annotations

import base64
from pathlib import Path
from urllib.parse import quote, urlparse

import requests
import streamlit as st

from tab10_tree import _PHOTO_EXTS, _PHOTO_URL

_KIND_FOLDER = {"교사": "teacher", "학생": "student"}


def _secret(name: str) -> str:
    try:
        value = st.secrets[name]
    except Exception as exc:  # noqa: BLE001
        raise KeyError(f"secrets에 '{name}' 이(가) 없습니다.") from exc
    text = str(value).strip()
    if not text:
        raise ValueError(f"secrets '{name}' 값이 비어 있습니다.")
    return text


def _photo_repo() -> tuple[str, str, str, str]:
    """목록 탭 사진 주소에서 owner, repo, branch, photo 루트를 꺼낸다.

    예: https://raw.githubusercontent.com/okauto84/srnch/main/photo
        → okauto84, srnch, main, photo
    """
    parsed = urlparse(_PHOTO_URL)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.netloc != "raw.githubusercontent.com" or len(parts) < 4:
        raise ValueError(f"사진 주소를 해석할 수 없습니다: {_PHOTO_URL}")
    owner, repo, branch = parts[0], parts[1], parts[2]
    return owner, repo, branch, "/".join(parts[3:])


def _photo_filename(name: str) -> str:
    filename = Path(str(name or "")).name.strip()
    suffix = Path(filename).suffix.lower()
    if not filename or filename in {".", ".."} or suffix not in _PHOTO_EXTS:
        allowed = ", ".join(sorted(ext.lstrip(".") for ext in _PHOTO_EXTS))
        raise ValueError(f"{allowed} 사진 파일만 업로드할 수 있습니다.")
    return filename


def _github_error(response: requests.Response) -> str:
    message = ""
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        payload = None
    if isinstance(payload, dict):
        message = str(payload.get("message") or "").strip()
    if message:
        return f"GitHub 업로드에 실패했습니다. ({response.status_code}) {message}"
    return f"GitHub 업로드에 실패했습니다. ({response.status_code})"


def _upload_photo(kind: str, filename: str, data: bytes) -> str:
    """선택한 사진을 photo/teacher 또는 photo/student에 커밋한다."""
    folder = _KIND_FOLDER.get(kind)
    if folder is None:
        raise ValueError("교사 또는 학생을 선택하세요.")
    filename = _photo_filename(filename)
    if not data:
        raise ValueError("사진 파일이 비어 있습니다.")

    owner, repo, branch, root = _photo_repo()
    repo_path = f"{root}/{folder}/{filename}"
    encoded = "/".join(quote(part) for part in repo_path.split("/"))
    url = f"https://api.github.com/repos/{owner}/{repo}/contents/{encoded}"
    headers = {
        "Authorization": f"Bearer {_secret('GITHUB_TOKEN')}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "srnch-photo-upload",
    }

    existing = requests.get(url, headers=headers, params={"ref": branch}, timeout=30)
    sha = ""
    if existing.status_code == 200:
        body = existing.json()
        sha = str(body.get("sha") or "") if isinstance(body, dict) else ""
    elif existing.status_code != 404:
        raise RuntimeError(_github_error(existing))

    payload: dict[str, str] = {
        "message": f"사진 업로드: {repo_path}",
        "content": base64.b64encode(data).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha

    saved = requests.put(url, headers=headers, json=payload, timeout=60)
    if saved.status_code not in {200, 201}:
        raise RuntimeError(_github_error(saved))
    return repo_path


def render() -> None:
    st.subheader("사진")
    notice = st.session_state.pop("photo_upload_notice", "")
    if notice:
        st.success(notice)

    kind = st.radio(
        "구분",
        ("교사", "학생"),
        horizontal=True,
        key="photo_target",
    )
    if st.button("사진 업로드", key="photo_upload_btn"):
        st.session_state["photo_upload_open"] = True

    if not st.session_state.get("photo_upload_open"):
        return

    seq = int(st.session_state.get("photo_upload_seq", 0))
    uploaded = st.file_uploader(
        "사진 파일",
        type=sorted(ext.lstrip(".") for ext in _PHOTO_EXTS),
        key=f"photo_file_{seq}",
    )
    if not st.button("확인", key="photo_upload_confirm"):
        return
    if uploaded is None:
        st.error("사진 파일을 선택하세요.")
        return
    try:
        repo_path = _upload_photo(kind, uploaded.name, uploaded.getvalue())
    except Exception as exc:  # noqa: BLE001
        st.error(str(exc))
        return

    st.session_state["photo_upload_notice"] = f"업로드했습니다. {repo_path}"
    st.session_state["photo_upload_open"] = False
    st.session_state["photo_upload_seq"] = seq + 1
    st.rerun()
