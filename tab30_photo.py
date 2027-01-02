"""사진 탭: 교사·학생 사진을 GitHub photo 폴더에 업로드한다."""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, urlparse

import requests
import streamlit as st
from PIL import Image as PILImage
from PIL import ImageDraw, ImageFont, ImageOps

from tab10_tree import _PHOTO_EXTS, _PHOTO_URL

_KIND_FOLDER = {"교사": "teacher", "학생": "student", "학생(일상)": "student_type1"}
_PHOTO_MAIN_KINDS = ("교사", "학생")
_PHOTO_DAILY_KIND = "학생(일상)"
_PHOTO_KIND_CSS = """
<style>
.st-key-photo_kind_row {
    margin: 0.15rem 0 0.55rem !important;
}
.st-key-photo_kind_row [data-testid="stHorizontalBlock"] {
    align-items: center !important;
    flex-wrap: nowrap !important;
    gap: 0.85rem !important;
}
.st-key-photo_kind_official {
    position: relative !important;
    width: fit-content !important;
    gap: 0 !important;
    margin-top: 0.5rem !important;
    padding: 0.1rem 0.3rem !important;
}
.st-key-photo_kind_official::before {
    content: "조직도";
    position: absolute;
    top: -0.5rem;
    left: 0.5rem;
    padding: 0 0.3rem;
    background: var(--background-color, #fff);
    color: var(--text-color, #31333f);
    font-size: 0.78rem;
    line-height: 1.2;
}
.st-key-photo_kind_main [data-testid="stRadio"],
.st-key-photo_kind_main [data-testid="stRadioGroup"],
.st-key-photo_kind_daily [data-testid="stRadio"],
.st-key-photo_kind_daily [data-testid="stRadioGroup"] {
    min-height: 0 !important;
}
.st-key-photo_kind_row .st-key-photo_kind_daily {
    margin-top: 0.2rem !important;
}
.st-key-photo_kind_main,
.st-key-photo_kind_daily {
    margin: 0 !important;
}
.st-key-photo_kind_main [data-testid="stWidgetLabel"],
.st-key-photo_kind_daily [data-testid="stWidgetLabel"] {
    display: none !important;
}
p.photo-kind-label {
    margin: 0 0 0.35rem !important;
    font-size: 1rem !important;
    line-height: 1.4 !important;
}
@media (max-width: 768px) {
    .st-key-photo_kind_row [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
        min-width: 0 !important;
        width: auto !important;
        flex: 0 0 auto !important;
    }
}
</style>
"""
_FORMAT_EXT = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "BMP": ".bmp",
    "GIF": ".gif",
    "WEBP": ".webp",
}
_SAVE_FORMAT = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".bmp": "BMP",
    ".gif": "GIF",
    ".webp": "WEBP",
}
_NAME_FORBIDDEN = set('\\/:*?"<>|')
# 배포 서버에는 한글 글꼴이 없을 수 있어 프로젝트에 포함한 글꼴을 쓴다.
_FONT_PATH = Path(__file__).resolve().parent / "fonts" / "NanumGothic-Regular.ttf"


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


def _person_stem(name: str) -> str:
    """입력 이름을 파일명으로 쓴다. 비어 있으면 업로드할 수 없다."""
    text = str(name or "").strip()
    if not text:
        raise ValueError("이름을 입력하세요.")
    if Path(text).suffix.lower() in _PHOTO_EXTS:
        text = Path(text).stem.strip()
    if (
        not text
        or text in {".", ".."}
        or any(char in _NAME_FORBIDDEN or ord(char) < 32 for char in text)
    ):
        raise ValueError("이름에 사용할 수 없는 문자가 있습니다.")
    return text


def _photo_suffix(filename: str, data: bytes) -> str:
    """확장자와 파일 내용이 모두 사진일 때만 저장 확장자를 돌려준다."""
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix not in _PHOTO_EXTS:
        raise ValueError("사진 파일만 업로드할 수 있습니다.")
    try:
        with PILImage.open(BytesIO(data)) as image:
            image_format = (image.format or "").upper()
            image.verify()
    except Exception as exc:  # noqa: BLE001
        raise ValueError("사진 파일만 업로드할 수 있습니다.") from exc
    detected = _FORMAT_EXT.get(image_format)
    if detected is None or detected not in _PHOTO_EXTS:
        raise ValueError("사진 파일만 업로드할 수 있습니다.")
    return detected


def _saved_filename(person_name: str, source_name: str, data: bytes) -> str:
    return f"{_person_stem(person_name)}{_photo_suffix(source_name, data)}"


def _name_font(size: int) -> ImageFont.FreeTypeFont:
    """한글과 영문 이름을 그릴 글꼴."""
    try:
        return ImageFont.truetype(BytesIO(_FONT_PATH.read_bytes()), size=size)
    except OSError as exc:
        raise ValueError(f"글꼴 파일을 열 수 없습니다: fonts/{_FONT_PATH.name}") from exc


def _stamp_name(data: bytes, person_name: str, suffix: str) -> bytes:
    """사진 오른쪽 아래에 이름 글자를 넣고 같은 형식의 사진으로 돌려준다."""
    label = _person_stem(person_name)
    save_format = _SAVE_FORMAT.get(suffix.lower())
    if save_format is None:
        raise ValueError("사진 파일만 업로드할 수 있습니다.")

    with PILImage.open(BytesIO(data)) as source:
        image = ImageOps.exif_transpose(source)
        canvas = image.convert("RGBA")
        draw = ImageDraw.Draw(canvas)
        short = min(canvas.size)
        pad = max(8, short // 30)
        font_size = max(22, short // 9)
        while True:
            font = _name_font(font_size)
            outline = max(1, font_size // 12)
            left, top, right, bottom = draw.textbbox((0, 0), label, font=font, stroke_width=outline)
            if right - left <= canvas.width - pad * 2 or font_size <= 12:
                break
            font_size -= 2
        # 글자 테두리까지 포함한 영역의 오른쪽 아래를 여백에 맞춘다.
        draw.text(
            (canvas.width - pad - right, canvas.height - pad - bottom),
            label,
            font=font,
            fill=(255, 255, 255, 255),
            stroke_width=outline,
            stroke_fill=(0, 0, 0, 255),
        )

        if save_format in {"JPEG", "BMP", "GIF"}:
            canvas = canvas.convert("RGB")
        elif canvas.mode != "RGBA":
            canvas = canvas.convert("RGBA")

        out = BytesIO()
        save_kwargs: dict[str, object] = {}
        if save_format == "JPEG":
            save_kwargs["quality"] = 92
        canvas.save(out, format=save_format, **save_kwargs)
        return out.getvalue()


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
    """선택한 사진을 photo/teacher, photo/student, photo/student_type1에 커밋한다."""
    folder = _KIND_FOLDER.get(kind)
    if folder is None:
        raise ValueError("교사, 학생, 학생(일상) 중에서 선택하세요.")
    filename = Path(str(filename or "")).name
    if Path(filename).suffix.lower() not in _PHOTO_EXTS or not Path(filename).stem:
        raise ValueError("사진 파일만 업로드할 수 있습니다.")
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


def _ensure_photo_kind_state() -> None:
    """교사·학생과 학생(일상) 라디오가 하나만 선택되도록 초기값을 맞춘다."""
    target = str(st.session_state.get("photo_target") or "교사")
    if target not in _KIND_FOLDER:
        target = "교사"
    st.session_state["photo_target"] = target
    if "photo_kind_main" not in st.session_state and "photo_kind_daily" not in st.session_state:
        if target == _PHOTO_DAILY_KIND:
            st.session_state["photo_kind_main"] = None
            st.session_state["photo_kind_daily"] = _PHOTO_DAILY_KIND
        else:
            st.session_state["photo_kind_main"] = target
            st.session_state["photo_kind_daily"] = None


def _pick_main_kind() -> None:
    picked = st.session_state.get("photo_kind_main")
    if picked in _PHOTO_MAIN_KINDS:
        st.session_state["photo_target"] = picked
        st.session_state["photo_kind_daily"] = None


def _pick_daily_kind() -> None:
    picked = st.session_state.get("photo_kind_daily")
    if picked == _PHOTO_DAILY_KIND:
        st.session_state["photo_target"] = picked
        st.session_state["photo_kind_main"] = None


@st.dialog("알림", width="small")
def _name_required_popup() -> None:
    st.markdown("이름을 입력하세요. (예) 홍길동C")
    if st.button("확인", key="photo_name_alert_ok", use_container_width=True):
        st.rerun()


def render() -> None:
    st.markdown(_PHOTO_KIND_CSS, unsafe_allow_html=True)
    st.markdown(
        '<p class="photo-kind-label">1. 누구의 사진을 업로드할 것인지 선택해주세요.</p>',
        unsafe_allow_html=True,
    )
    _ensure_photo_kind_state()
    with st.container(horizontal=True, vertical_alignment="center", key="photo_kind_row"):
        with st.container(border=True, width="content", key="photo_kind_official"):
            st.radio(
                "교사 또는 학생",
                _PHOTO_MAIN_KINDS,
                index=None,
                horizontal=True,
                key="photo_kind_main",
                label_visibility="collapsed",
                on_change=_pick_main_kind,
            )
        st.radio(
            "학생(일상)",
            (_PHOTO_DAILY_KIND,),
            index=None,
            horizontal=True,
            key="photo_kind_daily",
            label_visibility="collapsed",
            on_change=_pick_daily_kind,
        )
    kind = str(st.session_state.get("photo_target") or "교사")
    person_name = st.text_input(
        "2. 알파벳을 포함한 이름을 적어주세요.(홍길동C)",
        key="photo_person_name",
    )
    seq = int(st.session_state.get("photo_upload_seq", 0))
    uploaded = st.file_uploader(
        "3. 사진을 업로드해주세요. 자동으로 파일명이 이름으로 바뀝니다.",
        type=sorted(ext.lstrip(".") for ext in _PHOTO_EXTS),
        key=f"photo_file_{seq}",
    )
    st.markdown("4. 업로드를 시작합니다.")
    upload_clicked = st.button("확인", key="photo_upload_btn")
    # 업로드 결과 메시지는 모두 확인 버튼 아래, 화면 가장 하단에 보여 준다.
    notice = st.session_state.pop("photo_upload_notice", "")
    if not upload_clicked:
        if notice:
            st.success(notice)
        return
    if not str(person_name or "").strip():
        _name_required_popup()
        return
    if uploaded is None:
        st.error("사진 파일을 선택하세요.")
        return
    mime = str(getattr(uploaded, "type", "") or "").lower()
    if mime and not mime.startswith("image/"):
        st.error("사진 파일만 업로드할 수 있습니다.")
        return
    try:
        raw = uploaded.getvalue()
        filename = _saved_filename(person_name, uploaded.name, raw)
        if kind == _PHOTO_DAILY_KIND:
            raw = _stamp_name(raw, person_name, Path(filename).suffix)
        _upload_photo(kind, filename, raw)
    except Exception as exc:  # noqa: BLE001
        st.error(str(exc))
        return

    st.session_state["photo_upload_notice"] = "업로드 하였습니다."
    st.session_state["photo_upload_seq"] = seq + 1
    st.rerun()
