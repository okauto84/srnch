"""목록 탭: 부·학년·반 트리로 회원을 보여 준다."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from urllib.parse import quote

import streamlit as st
from tab11_student import (
    DEFAULT_YEAR,
    YEAR_OPTIONS,
    _db_client,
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
- 운영단을 지칭할 때는 `이름(유형1-유형2-유형3)` 형식으로 쓴다. 유형2가 없으면 `이름(유형1)`만 쓴다. 예: 김하나(행정팀-회계)
- 여러 명이면 그 형식으로 나열한다.
- 담임은 staff에 없다. 담임은 members의 teacher_name과 teachers를 본다.

# 필드
- members 각 행은 부서 학생이다. srnch_members의 컬럼을 포함한다.
- year와 part-grade-class로 만든 조직 키 기준으로 조인한 srnch_teacher 행은 teachers 배열에 모두 넣는다.
- teacher_name은 조인된 담임 이름을 이어 붙인 표시용 값이다.
- name: 회원 이름
- name_distinct: 동명이인 구분 한 글자. 없으면 빈 문자열
- gender: 성별
- phone: 학생 휴대전화
- part, grade, class: 부, 학년, 반 숫자. 예: 2, 2, 11
- children_group_div: part-grade-class를 이은 표시 값. 예: `2-2-11`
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


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _member_focus_id(row: dict) -> str:
    """트리에서 학생 줄을 찾을 때 쓰는 값."""
    member_id = _text(row.get("id"))
    if member_id:
        return member_id
    name = _text(row.get("name"))
    mark = _text(row.get("name_distinct"))
    part, grade, klass = _org_key(row)
    return f"{name}{mark}-{part}-{grade}-{klass}"


def _member_html(row: dict, *, photos: bool = False, focused: bool = False) -> str:
    """부서 학생 한 줄. 남학생은 파란색, 여학생은 핑크색이다.

    이름 옆에는 등급(level)을 작은 괄호 글자로 두고, photos면 그 옆에 학생 사진을 둔다.
    """
    name = str(row.get("name") or "").strip()
    mark = str(row.get("name_distinct") or "").strip()
    gender = str(row.get("gender") or "").strip()
    phone = str(row.get("phone") or "").strip()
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
    focus = " tree-member-focus" if focused else ""
    member_id = html.escape(_member_focus_id(row))
    return f'<p class="tree-member{tone}{focus}" id="tree-member-{member_id}">{text}</p>'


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


def _teacher_label(teacher: dict, *, photos: bool = False) -> str:
    """담임 이름 옆에 연락처가 있으면 붙인다. 유형2가 보조이면 이름을 괄호로 감싼다.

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
        name = f"({name})"
    shown = f"{name}{photo}"
    phone = str(teacher.get("phone") or "").strip()
    if phone:
        return f"{shown} · {phone}"
    return shown


def _class_teachers(rows: list[dict], *, photos: bool = False) -> list[str]:
    """같은 반 담임 이름을 연락처와 함께 모은다. 담임을 앞에, 보조를 뒤에 둔다."""
    found: dict[tuple[str, str], tuple[str, bool]] = {}
    for teacher in _teachers_of(rows):
        label = _teacher_label(teacher, photos=photos)
        if not label:
            continue
        name = str(teacher.get("teacher_name") or "").strip()
        phone = str(teacher.get("phone") or "").strip()
        is_assistant = str(teacher.get("member_type2") or "").strip() == "보조"
        key = (name, phone)
        if key not in found or (is_assistant and not found[key][1]):
            found[key] = (label, is_assistant)
    if found:
        ordered = sorted(found, key=lambda key: (found[key][1], key[0], key[1]))
        return [found[key][0] for key in ordered]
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

    처음에는 교사·학생 사진을 모두 끈다. students가 없으면 학생 사진 체크는 두지 않는다.
    """
    teacher_key = f"tree_{scope}_teacher_photos"
    student_key = f"tree_{scope}_student_photos"
    if teacher_key not in st.session_state:
        st.session_state[teacher_key] = False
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


def _dept_suggest_items(rows: list[dict]) -> list[dict]:
    """부서 자동완성 팁에 쓸 학생 이름과 표시 정보."""
    items: list[dict] = []
    for row in rows:
        name = _text(row.get("name"))
        if not name:
            continue
        distinct = _text(row.get("name_distinct"))
        display = f"{name}{distinct}"
        div = _text(row.get("children_group_div"))
        title = f"{display}({div})" if div else display
        details = [
            _text(row.get("gender")),
            f"{_text(row.get('part'))}부" if _text(row.get("part")) else "",
            f"{_text(row.get('grade'))}학년" if _text(row.get("grade")) else "",
            f"{_text(row.get('class'))}반" if _text(row.get("class")) else "",
            f"담임 {_text(row.get('teacher_name'))}" if _text(row.get("teacher_name")) else "",
            _text(row.get("phone")),
        ]
        items.append(
            {
                "name": name,
                "full": display,
                "query": display,
                "title": title,
                "detail": " · ".join(part for part in details if part),
                "focus": _member_focus_id(row),
            }
        )
    return items


def _dept_query_matches(rows: list[dict], query: str) -> list[dict]:
    """입력한 이름과 같은 부서 학생. 트리에서는 이름이 같을 때만 찾는다."""
    q = query.strip().lower()
    if not q:
        return []
    found: list[dict] = []
    for row in rows:
        name = _text(row.get("name"))
        full = f"{name}{_text(row.get('name_distinct'))}"
        if full.lower() == q or name.lower() == q:
            found.append(row)
    return found


def _dept_focus_places(
    rows: list[dict],
    homerooms: list[dict],
    matches: list[dict],
) -> tuple[set[tuple[int, int, int]], bool]:
    """찾은 학생이 들어 있는 부·학년·반과 미배정 여부."""
    if not matches:
        return set(), False
    wanted = {_member_focus_id(row) for row in matches}
    tree, loose = _group_rows(rows, homerooms)
    places: set[tuple[int, int, int]] = set()
    for part, grades in tree.items():
        for grade, classes in grades.items():
            for klass, members in classes.items():
                if any(_member_focus_id(member) in wanted for member in members):
                    places.add((part, grade, klass))
    loose_hit = any(_member_focus_id(member) in wanted for member in loose)
    return places, loose_hit


_DEPT_SUGGEST_JS = r"""
(function () {
  const VERSION = "2";
  if (window.__srnchDeptSuggestVersion === VERSION && window.__srnchDeptSuggestInstall) return;
  window.__srnchDeptSuggestVersion = VERSION;
  const MAX_TIPS = 12;
  const BOX_ID = "srnch-dept-suggest-box";

  function findInput() {
    return document.querySelector('input[aria-label="부서 학생 찾기"]')
      || Array.from(document.querySelectorAll("input")).find((el) =>
        (el.getAttribute("placeholder") || "") === "이름"
      );
  }

  function ensureBox() {
    let box = document.getElementById(BOX_ID);
    if (box) return box;
    box = document.createElement("div");
    box.id = BOX_ID;
    box.setAttribute("role", "listbox");
    box.style.cssText = [
      "display:none",
      "position:fixed",
      "z-index:10050",
      "max-height:16.5rem",
      "overflow:auto",
      "margin:0",
      "padding:0.2rem 0",
      "border:1px solid rgba(128,128,128,0.35)",
      "border-radius:6px",
      "background:var(--background-color, #fff)",
      "color:var(--text-color, #111)",
      "box-shadow:0 6px 18px rgba(0,0,0,0.14)",
      "font-size:0.86rem",
      "line-height:1.3",
    ].join(";");
    document.body.appendChild(box);
    return box;
  }

  function hideBox() {
    const box = document.getElementById(BOX_ID);
    if (box) box.style.display = "none";
  }

  function placeBox(input, box) {
    const rect = input.getBoundingClientRect();
    box.style.left = rect.left + "px";
    box.style.top = (rect.bottom + 4) + "px";
    box.style.width = Math.max(rect.width, 240) + "px";
  }

  function matches(item, query) {
    const q = query.trim().toLowerCase();
    if (!q) return false;
    return item.name.toLowerCase().startsWith(q) || item.full.toLowerCase().startsWith(q);
  }

  function setInputValue(input, value) {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setter.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function highlight(box, index) {
    const items = Array.from(box.querySelectorAll('[role="option"]'));
    if (!items.length) return;
    const next = (index + items.length) % items.length;
    items.forEach((item, i) => {
      item.style.background = i === next ? "rgba(128,128,128,0.16)" : "transparent";
    });
    box.dataset.active = String(next);
  }

  function renderTips(input) {
    const box = ensureBox();
    const query = (input.value || "").trim();
    const rows = window.__srnchDeptSuggest || [];
    const found = rows.filter((item) => matches(item, query));
    if (!query || !found.length) {
      hideBox();
      return;
    }
    const shown = found.slice(0, MAX_TIPS);
    box.innerHTML = "";
    shown.forEach((row, index) => {
      const item = document.createElement("button");
      item.type = "button";
      item.setAttribute("role", "option");
      item.dataset.index = String(index);
      item.style.cssText = [
        "display:block",
        "width:100%",
        "margin:0",
        "padding:0.42rem 0.7rem",
        "border:0",
        "background:transparent",
        "color:inherit",
        "text-align:left",
        "cursor:pointer",
      ].join(";");
      const title = document.createElement("div");
      title.textContent = row.title;
      title.style.fontWeight = "700";
      item.appendChild(title);
      if (row.detail) {
        const detail = document.createElement("div");
        detail.textContent = row.detail;
        detail.style.cssText = "margin-top:0.08rem;font-size:0.76rem;opacity:0.75;";
        item.appendChild(detail);
      }
      item.addEventListener("mousedown", (event) => event.preventDefault());
      item.addEventListener("mouseenter", () => highlight(box, index));
      item.addEventListener("click", () => {
        setInputValue(input, row.query);
        hideBox();
        const form = input.closest('[data-testid="stForm"]');
        const button = form && form.querySelector("button");
        if (button) button.click();
      });
      box.appendChild(item);
    });
    if (found.length > shown.length) {
      const more = document.createElement("div");
      more.textContent = "외 " + (found.length - shown.length) + "명";
      more.style.cssText = "padding:0.28rem 0.7rem 0.4rem;font-size:0.74rem;opacity:0.7;";
      box.appendChild(more);
    }
    box.dataset.active = "0";
    placeBox(input, box);
    box.style.display = "block";
    highlight(box, 0);
  }

  function bind(input) {
    if (input.dataset.srnchDeptSuggestBound === "1") return;
    input.dataset.srnchDeptSuggestBound = "1";
    input.setAttribute("autocomplete", "off");
    const refresh = () => renderTips(input);
    input.addEventListener("input", refresh);
    input.addEventListener("compositionupdate", refresh);
    input.addEventListener("compositionend", refresh);
    input.addEventListener("focus", refresh);
    input.addEventListener("blur", () => {
      window.setTimeout(() => {
        if (document.activeElement !== input) hideBox();
      }, 120);
    });
    input.addEventListener("keydown", (event) => {
      const box = document.getElementById(BOX_ID);
      if (!box || box.style.display === "none") return;
      const items = Array.from(box.querySelectorAll('[role="option"]'));
      if (!items.length) return;
      const current = Number(box.dataset.active || "0");
      if (event.key === "ArrowDown") {
        event.preventDefault();
        highlight(box, current + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        highlight(box, current - 1);
      } else if (event.key === "Enter" && items[current]) {
        event.preventDefault();
        event.stopPropagation();
        items[current].click();
      } else if (event.key === "Escape") {
        hideBox();
      }
    });
  }

  function install(attempt) {
    const input = findInput();
    if (!input) {
      if ((attempt || 0) < 40) window.requestAnimationFrame(() => install((attempt || 0) + 1));
      return;
    }
    bind(input);
    const box = ensureBox();
    if (!box.dataset.srnchBound) {
      box.dataset.srnchBound = "1";
      window.addEventListener("resize", () => {
        const current = findInput();
        if (current && box.style.display !== "none") placeBox(current, box);
      });
      document.addEventListener("scroll", () => {
        const current = findInput();
        if (current && box.style.display !== "none") placeBox(current, box);
      }, true);
    }
  }

  window.__srnchDeptSuggestInstall = install;
  install();
})();
"""


def _render_dept_autocomplete(rows: list[dict], focus_id: str = "") -> None:
    """부서 입력 칸에 글자마다 같은 이름 정보를 팁으로 보여 준다."""
    payload = json.dumps(_dept_suggest_items(rows), ensure_ascii=False).replace("<", "\\u003c")
    script = json.dumps(_DEPT_SUGGEST_JS)
    focus = json.dumps(focus_id)
    st.iframe(
        """
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>srnch-dept-suggest</title></head>
<body>
<script>
(function () {
  const host = window.parent;
  host.__srnchDeptSuggest = __PAYLOAD__;
  if (host.__srnchDeptSuggestVersion !== "2") {
    const script = host.document.createElement("script");
    script.textContent = __SCRIPT__;
    host.document.body.appendChild(script);
  }
  if (host.__srnchDeptSuggestInstall) host.__srnchDeptSuggestInstall();
  const focusId = __FOCUS__;
  if (focusId) {
    window.setTimeout(() => {
      const target = host.document.getElementById("tree-member-" + focusId);
      if (target) target.scrollIntoView({ block: "center", behavior: "smooth" });
    }, 250);
  }
})();
</script>
</body>
</html>
        """.replace("__PAYLOAD__", payload).replace("__SCRIPT__", script).replace("__FOCUS__", focus),
        height=1,
    )


def _staff_suggest_js() -> str:
    """부서 자동완성과 같은 동작을 운영단 입력 칸에만 붙인다."""
    script = _DEPT_SUGGEST_JS.replace(
        """function findInput() {
    return document.querySelector('input[aria-label="부서 학생 찾기"]')
      || Array.from(document.querySelectorAll("input")).find((el) =>
        (el.getAttribute("placeholder") || "") === "이름"
      );
  }""",
        """function findInput() {
    return document.querySelector('input[aria-label="운영단 찾기"]');
  }""",
    )
    script = script.replace("window.__srnchDeptSuggestVersion", "window.__srnchStaffSuggestVersion")
    script = script.replace("window.__srnchDeptSuggestInstall", "window.__srnchStaffSuggestInstall")
    script = script.replace("window.__srnchDeptSuggest", "window.__srnchStaffSuggest")
    script = script.replace("srnch-dept-suggest-box", "srnch-staff-suggest-box")
    script = script.replace("srnchDeptSuggestBound", "srnchStaffSuggestBound")
    script = script.replace("box.dataset.srnchBound", "box.dataset.srnchStaffBound")
    return script.replace('const VERSION = "2";', 'const VERSION = "1";')


def _render_staff_autocomplete(rows: list[dict], focus_id: str = "") -> None:
    """운영단 입력 칸에 글자마다 같은 이름 정보를 팁으로 보여 준다."""
    payload = json.dumps(_staff_suggest_items(rows), ensure_ascii=False).replace("<", "\\u003c")
    script = json.dumps(_staff_suggest_js())
    focus = json.dumps(focus_id)
    st.iframe(
        """
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>srnch-staff-suggest</title></head>
<body>
<script>
(function () {
  const host = window.parent;
  host.__srnchStaffSuggest = __PAYLOAD__;
  if (host.__srnchStaffSuggestVersion !== "1") {
    const script = host.document.createElement("script");
    script.textContent = __SCRIPT__;
    host.document.body.appendChild(script);
  }
  if (host.__srnchStaffSuggestInstall) host.__srnchStaffSuggestInstall();
  const focusId = __FOCUS__;
  if (focusId) {
    window.setTimeout(() => {
      const target = host.document.getElementById("tree-staff-" + focusId);
      if (target) target.scrollIntoView({ block: "center", behavior: "smooth" });
    }, 250);
  }
})();
</script>
</body>
</html>
        """.replace("__PAYLOAD__", payload).replace("__SCRIPT__", script).replace("__FOCUS__", focus),
        height=1,
    )


def _render_tree(
    rows: list[dict],
    homerooms: list[dict],
    *,
    opened: bool,
    generation: int,
    teacher_photos: bool = False,
    student_photos: bool = False,
    focus_ids: set[str] | None = None,
    focus_places: set[tuple[int, int, int]] | None = None,
    focus_loose: bool = False,
    focus_token: str = "",
) -> None:
    tree, loose = _group_rows(rows, homerooms)
    focused = focus_ids or set()
    places = focus_places or set()
    token = focus_token or "none"
    for part in sorted(tree):
        grades = tree[part]
        part_count = sum(len(members) for classes in grades.values() for members in classes.values())
        part_open = opened or any(place[0] == part for place in places)
        with st.expander(
            f"유년{part}부 · ({part_count}명)",
            expanded=part_open,
            key=f"tree_part_{generation}_{token}_{part}",
        ):
            for grade in sorted(grades):
                classes = grades[grade]
                grade_count = sum(len(members) for members in classes.values())
                grade_open = opened or any(place[0] == part and place[1] == grade for place in places)
                with st.expander(
                    f"{grade}학년 · ({grade_count}명)",
                    expanded=grade_open,
                    key=f"tree_grade_{generation}_{token}_{part}_{grade}",
                ):
                    for klass in sorted(classes):
                        members = classes[klass]
                        class_open = opened or (part, grade, klass) in places
                        with st.expander(
                            _class_label(members, klass, photos=teacher_photos),
                            expanded=class_open,
                            key=f"tree_class_{generation}_{token}_{part}_{grade}_{klass}",
                        ):
                            for member in members:
                                st.markdown(
                                    _member_html(
                                        member,
                                        photos=student_photos,
                                        focused=_member_focus_id(member) in focused,
                                    ),
                                    unsafe_allow_html=True,
                                )
    if loose:
        with st.expander(
            f"미배정 · ({len(loose)}명)",
            expanded=opened or focus_loose,
            key=f"tree_loose_{generation}_{token}",
        ):
            for member in loose:
                st.markdown(
                    _member_html(
                        member,
                        photos=student_photos,
                        focused=_member_focus_id(member) in focused,
                    ),
                    unsafe_allow_html=True,
                )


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


def _staff_focus_rows(rows: list[dict]) -> list[dict]:
    """자동완성과 목록이 같은 운영단 줄을 가리키도록 표시 번호를 붙인다."""
    marked: list[dict] = []
    for index, row in enumerate(rows):
        marked.append({**row, "_focus": str(index)})
    return marked


def _staff_suggest_items(rows: list[dict]) -> list[dict]:
    """운영단 자동완성 팁에 쓸 이름과 표시 정보."""
    items: list[dict] = []
    for row in rows:
        name = _text(row.get("teacher_name"))
        if not name:
            continue
        type1 = _text(row.get("member_type1")) or "미지정"
        type2 = _text(row.get("member_type2"))
        part = _text(row.get("part"))
        title = _staff_mention(row) or name
        details = [
            type1,
            type2,
            f"{part}부" if part else "",
            _text(row.get("phone")),
        ]
        items.append(
            {
                "name": name,
                "full": title,
                "query": title,
                "title": title,
                "detail": " · ".join(part for part in details if part),
                "focus": _text(row.get("_focus")),
            }
        )
    return items


def _staff_query_matches(rows: list[dict], query: str) -> list[dict]:
    """입력한 이름 또는 이름(유형)과 같은 운영단."""
    q = query.strip().lower()
    if not q:
        return []
    found: list[dict] = []
    for row in rows:
        name = _text(row.get("teacher_name")).lower()
        mention = _staff_mention(row).lower()
        if q == name or q == mention:
            found.append(row)
    return found


def _staff_html(row: dict, *, photos: bool = False, focused: bool = False) -> str:
    """운영단 한 줄. photos면 이름 바로 옆에 교사 사진을 둔다."""
    name = str(row.get("teacher_name") or "").strip() or "(이름 없음)"
    phone = str(row.get("phone") or "").strip()
    text = html.escape(name)
    text += _photo_html("teacher", name, enabled=photos, css="tree-photo")
    if phone:
        text += f" · {html.escape(phone)}"
    focus = " tree-member-focus" if focused else ""
    focus_id = html.escape(_text(row.get("_focus")))
    return f'<p class="tree-member{focus}" id="tree-staff-{focus_id}">{text}</p>'


@st.cache_data(ttl=30, show_spinner=False)
def _fetch_staff(url: str, key: str, year: int) -> list[dict]:
    """기준 연도와 같고, 유형1이 담임이 아닌 srnch_teacher 행."""
    year = int(year)
    response = (
        _db_client(url, key)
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
        _db_client(url, key)
        .table("srnch_teacher")
        .select("year,teacher_name,part,grade,class,member_type2,member_type3,phone,address")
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
    focus_ids: set[str] | None = None,
    focus_token: str = "",
) -> None:
    """유형1별로 묶어 부서 목록과 같은 펼침 목록으로 보여 준다."""
    grouped: dict[str, list[dict]] = {}
    focused = focus_ids or set()
    token = focus_token or "none"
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
        kind_open = opened or any(_text(row.get("_focus")) in focused for row in people)
        with st.expander(
            f"{kind} · ({len(people)}명)",
            expanded=kind_open,
            key=f"tree_staff_{year}_{generation}_{token}_{index}",
        ):
            subgroups: dict[str, list[dict]] = {}
            for person in people:
                type2 = str(person.get("member_type2") or "").strip()
                subgroups.setdefault(type2, []).append(person)
            if set(subgroups) == {""}:
                for person in subgroups[""]:
                    st.markdown(
                        _staff_html(
                            person,
                            photos=photos,
                            focused=_text(person.get("_focus")) in focused,
                        ),
                        unsafe_allow_html=True,
                    )
                continue
            for sub_index, type2 in enumerate(sorted(subgroups, key=lambda value: (value == "", value))):
                members = subgroups[type2]
                type_open = opened or any(_text(row.get("_focus")) in focused for row in members)
                with st.expander(
                    f"{type2 or '기타'} · ({len(members)}명)",
                    expanded=type_open,
                    key=f"tree_staff_{year}_{generation}_{token}_{index}_{sub_index}",
                ):
                    for person in members:
                        st.markdown(
                            _staff_html(
                                person,
                                photos=photos,
                                focused=_text(person.get("_focus")) in focused,
                            ),
                            unsafe_allow_html=True,
                        )


def _org_export_attr(export: str) -> str:
    """명단 엑셀을 받을 칸이면 클릭 범위와 안내 문구를 붙인다."""
    if not export:
        return ""
    return (
        f' data-org-export="{html.escape(export, quote=True)}"'
        ' title="클릭하면 학생 명단 엑셀을 받습니다"'
        ' role="button"'
    )


def _org_node(
    label: str,
    sub: str = "",
    *,
    css: str = "",
    children: list[str] | None = None,
    photo_name: str = "",
    export: str = "",
) -> str:
    """조직도 한 칸. 자식이 있으면 아래에 선으로 잇는다.

    photo_name이 있으면 교사 폴더에서 사진을 찾아 제목 아래에 둔다.
    export가 있으면 그 범위의 학생 명단을 받을 수 있게 표시한다.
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
    extra = " org-export" if export else ""
    box = f'<div class="org-box {css}{extra}"{_org_export_attr(export)}>{text}</div>'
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
    """조직도 사진 체크. 처음에는 교사·학생 사진을 모두 끈다."""
    if kind == "student":
        return bool(st.session_state.get("tree_org_student_photos"))
    return bool(st.session_state.get("tree_org_teacher_photos"))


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


def _org_class_html(
    klass: int,
    members: list[dict],
    *,
    name_lines: int,
    part: int | None = None,
    grade: int | None = None,
) -> str:
    """반 칸. 반 이름 아래 담임 사진을 두고 그 아래에 담임 이름을 쓴다.

    교사 사진이 켜져 있으면 각 사진 아래에 이름을 두고, 보조는 괄호로 감싼다.
    name_lines가 있으면 그 줄 수 높이의 사각형에 학생을 두고, 사진은 이름 위에 둔다.
    part와 grade가 있으면 그 반 명단을 받을 수 있게 표시한다.
    """
    entries = _class_teacher_entries(members)
    teachers = ", ".join(_class_teacher_labels(members))
    photos_on = _org_photo_enabled("teacher")
    people: list[str] = []
    if photos_on:
        for name, is_assistant in entries:
            label = f"({name})" if is_assistant else name
            photo = _photo_html("teacher", name)
            photo_html = f'<span class="org-photos">{photo}</span>' if photo else ""
            people.append(
                f'<span class="org-person">'
                f"{photo_html}"
                f'<span class="org-person-name">{html.escape(label)}</span></span>'
            )
    photos_html = (
        f'<span class="org-photos org-teacher-people">{"".join(people)}</span>'
        if people
        else ""
    )
    if photos_html:
        count = f"({len(members)}명)"
    else:
        count = f"{teachers}({len(members)}명)" if teachers else f"{len(members)}명"
    export = f"class:{part}:{grade}:{klass}" if part is not None and grade is not None else ""
    extra = " org-export" if export else ""
    box = (
        f'<div class="org-box{extra}"{_org_export_attr(export)}>'
        f'<span class="org-label">{_class_name(klass)}</span>'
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
            f'<span class="org-person-name">({html.escape(name)})</span></span>'
        )
    box = f'<div class="org-box org-assist"><span class="org-label">보조</span>{"".join(parts)}</div>'
    return f'<div class="org-class">{box}</div>'


def _org_team_html(team: str, *, export: str = "") -> str:
    """학년 아래 팀명 칸. 팀명이 없으면 반 줄 맞춤용 빈 칸을 둔다.

    export가 있으면 그 팀의 반 명단을 받을 수 있게 표시한다.
    """
    if not team:
        return '<div class="org-team-box org-team-empty"></div>'
    extra = " org-export" if export else ""
    return (
        f'<div class="org-box org-lead org-team-box{extra}"{_org_export_attr(export)}>'
        f'<span class="org-label">{html.escape(team)}</span></div>'
    )


def _org_grade_node(
    part: int,
    grade: int,
    classes: dict[int, list[dict]],
    *,
    name_lines: int,
    assistants: list[dict],
) -> str:
    """학년 칸 아래 팀명 칸을 두고, 그 아래 팀장 반과 하위 반을 세로로 나열한다."""
    count = sum(len(members) for members in classes.values())
    items: list[str] = []
    for head, subs in _lead_groups(classes):
        if head is None:
            head, subs = subs[0], subs[1:]
        stack = "".join(
            f'<div class="org-stack-item">{_org_class_html(klass, classes[klass], name_lines=name_lines, part=part, grade=grade)}</div>'
            for klass in subs
        )
        team = _class_team(classes[head]) if _class_has_lead(classes[head]) else ""
        helpers = _team_assistant_names(assistants, part, team) if team else []
        if helpers:
            stack += f'<div class="org-stack-item">{_org_assistant_html(helpers)}</div>'
        head_html = _org_class_html(
            head,
            classes[head],
            name_lines=name_lines,
            part=part,
            grade=grade,
        )
        stack_html = f'<div class="org-stack">{stack}</div>' if stack else ""
        team_export = f"team:{part}:{grade}:{team}" if team else ""
        items.append(f"<li>{_org_team_html(team, export=team_export)}{head_html}{stack_html}</li>")
    export = f"grade:{part}:{grade}"
    box = (
        f'<div class="org-box org-export"{_org_export_attr(export)}>'
        f'<span class="org-label">{grade}학년</span>'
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


def _class_teacher_entries(rows: list[dict]) -> list[tuple[str, bool]]:
    """반 교사 이름과 보조 여부. 담임을 앞에, 보조를 뒤에 이름순으로 둔다."""
    assistant: dict[str, bool] = {}
    for teacher in _teachers_of(rows):
        name = str(teacher.get("teacher_name") or "").strip()
        if not name:
            continue
        is_assistant = str(teacher.get("member_type2") or "").strip() == "보조"
        assistant[name] = assistant.get(name, False) or is_assistant
    if not assistant:
        return [(name, False) for name in _class_teacher_names(rows)]
    regular = sorted(name for name, flag in assistant.items() if not flag)
    helpers = sorted(name for name, flag in assistant.items() if flag)
    return [(name, False) for name in regular] + [(name, True) for name in helpers]


def _class_teacher_labels(rows: list[dict]) -> list[str]:
    """조직도 반 칸용 담임 이름. 유형2가 보조이면 이름을 괄호로 감싼다."""
    labels: list[str] = []
    for name, is_assistant in _class_teacher_entries(rows):
        text = html.escape(name)
        labels.append(f"({text})" if is_assistant else text)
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
        nodes.append(
            _org_node(
                f"유년{part}부",
                f"{part_count}명",
                children=grade_nodes,
                export=f"part:{part}",
            )
        )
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


def _org_chief(staff: list[dict]) -> dict | None:
    """운영단에서 부장을 고른다. 기섬부 부장을 앞에 둔다."""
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
    return chiefs[0] if chiefs else None


def _org_leader_card(role: str, display_name: str, photo_name: str) -> str:
    """조직도 맨 위 지도·교장·부장 칸. 역할, 사진, 이름을 위에서부터 둔다."""
    photo = _photo_html("teacher", photo_name) if photo_name else ""
    name = (
        f'<span class="org-sub">{html.escape(display_name)}</span>'
        if display_name
        else ""
    )
    return (
        f'<div class="org-box org-leader">'
        f'<span class="org-label">{html.escape(role)}</span>'
        f"{photo}{name}</div>"
    )


def _org_leaders_html(staff: list[dict]) -> str:
    """전도사 자리. 지도, 교장, 부장을 가로로 둔다."""
    cards = [
        _org_leader_card(role, f"{name} {title}", name)
        for role, name, title in _ORG_LEADERS
    ]
    chief = _org_chief(staff)
    chief_name = str((chief or {}).get("teacher_name") or "").strip()
    cards.append(
        _org_leader_card(
            "부장",
            f"{chief_name} 부장님" if chief_name else "",
            chief_name,
        )
    )
    return (
        f'<div class="org-leaders-box">'
        f'<div class="org-leaders">{"".join(cards)}</div>'
        f"</div>"
    )


_ORG_LEADERS = (
    ("지도", "김희정", "전도사님"),
    ("교장", "오정호", "담임목사님"),
)
_ORG_PASTOR_NAME = "김희정"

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
.org-leaders-box {
    display: inline-flex;
    justify-content: center;
    padding: 0.7rem 0.9rem;
    border: 2px solid #4a7fd4;
    background: #fff;
    box-sizing: border-box;
}
.org-leaders {
    display: flex;
    justify-content: center;
    align-items: stretch;
    gap: 1.6rem;
}
.org-leader {
    width: 8.6rem;
    min-width: 8.6rem;
    box-sizing: border-box;
}
.org-leader .org-photo {
    width: 3.6rem;
    height: 4.6rem;
    min-height: 4.6rem;
    max-height: 4.6rem;
    margin-top: 0.12rem;
    object-fit: cover;
}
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
.org-box.org-team-box {
    min-width: 5.5rem;
    box-sizing: border-box;
    justify-content: center;
}
.org-team-empty {
    min-width: 5.5rem;
    min-height: 0;
}
.org-box.org-assist {
    background: #e6e6e6;
    color: #333;
}
.org-box.org-export { cursor: pointer; }
.org-box:hover {
    outline: 2px solid #0f3d36;
    outline-offset: 1px;
    filter: brightness(1.08);
}
.org-box .org-label { font-weight: 700; }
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
.org-class > .org-box .org-teacher-people {
    align-items: flex-start;
    min-height: 0;
}
.org-class > .org-box .org-teacher-people .org-person {
    display: flex;
    flex-direction: column;
    align-items: center;
}
.org-class > .org-box .org-teacher-people .org-photos {
    min-height: 0;
    flex: 0 0 auto;
}
.org-class > .org-box .org-teacher-people .org-person-name {
    margin-top: 0.12rem;
    font-size: 0.72rem;
    line-height: 1.25;
    opacity: 0.9;
}
.org-class > .org-box .org-photo {
    width: 3.6rem;
    height: 100%;
    min-height: 4.6rem;
    flex: 0 0 auto;
    object-fit: cover;
}
.org-class > .org-box .org-teacher-people .org-photo {
    height: 4.6rem;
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
    grid-template-rows: auto auto auto auto;
    align-items: stretch;
    justify-content: center;
}
.org-grade-row > li {
    display: grid;
    grid-template-rows: subgrid;
    grid-row: span 4;
    align-items: stretch;
    justify-items: stretch;
}
.org-grade-row > li > .org-team-box {
    grid-row: 1;
    align-self: stretch;
    justify-self: stretch;
    width: 100%;
}
.org-grade-row > li > .org-class {
    display: grid;
    grid-template-rows: subgrid;
    grid-row: 2 / span 2;
    position: relative;
    width: 100%;
    margin-top: 18px;
}
.org-grade-row > li > .org-class::before {
    content: "";
    position: absolute;
    top: -18px;
    left: 50%;
    height: 18px;
    border-left: 2px solid #4a7fd4;
}
.org-grade-row > li > .org-stack {
    grid-row: 4;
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
    """지도·교장·부장을 큰 상자에 두고, 그 상자에서 부서와 운영단으로 선을 잇는다."""
    import organization_download

    st.markdown(_ORG_CHART_CSS, unsafe_allow_html=True)
    if "tree_org_teacher_photos" not in st.session_state:
        st.session_state["tree_org_teacher_photos"] = False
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
        organization_download.render_download(
            rows,
            staff,
            year=year,
            assistants=assistants,
            homerooms=homerooms,
            teacher_photos=teacher_photos,
            student_photos=student_photos,
        )
    with students_col:
        organization_download.render_download(
            rows,
            staff,
            year=year,
            assistants=assistants,
            homerooms=homerooms,
            teacher_photos=teacher_photos,
            student_photos=student_photos,
            students=True,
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
    dept = _org_node("부서", f"{len(rows)}명", children=dept_nodes or None, export="dept")
    staff_node = _org_node("운영단", f"{len(staff)}명", children=_org_staff_nodes(staff) or None)
    root = f"<li>{_org_leaders_html(staff)}<ul>{dept}{staff_node}</ul></li>"
    st.html(f'<div class="org-chart"><ul>{root}</ul></div>')
    organization_download.render_roster_clicks(
        rows,
        year=year,
        assistants=assistants,
        homerooms=homerooms,
    )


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
        p.tree-member-male { color: #1565c0 !important; }
        p.tree-member-female { color: #e23d84 !important; }
        p.tree-member-focus {
            background: rgba(255, 213, 79, 0.5);
            border-radius: 4px;
            padding: 0.08rem 0.28rem;
        }
        .st-key-tree_dept_search_row,
        .st-key-tree_staff_search_row {
            width: fit-content !important;
            margin: 0.08rem 0 0.1rem !important;
        }
        .st-key-tree_dept_search_row [data-testid="stHorizontalBlock"],
        .st-key-tree_dept_search_row[data-testid="stHorizontalBlock"],
        .st-key-tree_staff_search_row [data-testid="stHorizontalBlock"],
        .st-key-tree_staff_search_row[data-testid="stHorizontalBlock"] {
            align-items: center !important;
            flex-wrap: nowrap !important;
            gap: 0.35rem !important;
            width: fit-content !important;
        }
        .st-key-tree_dept_search_row [data-testid="stLayoutWrapper"],
        .st-key-tree_dept_search_row [data-testid="stElementContainer"],
        .st-key-tree_staff_search_row [data-testid="stLayoutWrapper"],
        .st-key-tree_staff_search_row [data-testid="stElementContainer"] {
            width: fit-content !important;
            flex: 0 0 auto !important;
        }
        p.tree-dept-search-label {
            margin: 0 !important;
            padding: 0 !important;
            font-size: 0.72rem !important;
            line-height: 1.15 !important;
            white-space: nowrap !important;
        }
        .st-key-tree_dept_search_row [data-testid="stMarkdownContainer"]:has(.tree-dept-search-label),
        .st-key-tree_staff_search_row [data-testid="stMarkdownContainer"]:has(.tree-dept-search-label) {
            margin-bottom: 0 !important;
        }
        .st-key-tree_dept_query,
        .st-key-tree_staff_query {
            width: 7.2rem !important;
            max-width: 7.2rem !important;
            margin: 0 !important;
        }
        .st-key-tree_dept_query [data-testid="stTextInput"],
        .st-key-tree_dept_query [data-testid="stTextInputRootElement"],
        .st-key-tree_dept_query .react-aria-TextField,
        .st-key-tree_staff_query [data-testid="stTextInput"],
        .st-key-tree_staff_query [data-testid="stTextInputRootElement"],
        .st-key-tree_staff_query .react-aria-TextField {
            width: 7.2rem !important;
            height: 1.25rem !important;
            min-height: 1.25rem !important;
            max-height: 1.25rem !important;
        }
        .st-key-tree_dept_query input,
        .st-key-tree_staff_query input {
            height: 1.25rem !important;
            min-height: 1.25rem !important;
            max-height: 1.25rem !important;
            padding: 0.04rem 0.32rem !important;
            font-size: 0.72rem !important;
            line-height: 1.15 !important;
        }
        [data-testid="stForm"]:has(.st-key-tree_dept_query) [data-testid="stVerticalBlock"],
        [data-testid="stForm"]:has(.st-key-tree_staff_query) [data-testid="stVerticalBlock"] {
            gap: 0 !important;
        }
        .st-key-tree_dept_find_btn,
        .st-key-tree_staff_find_btn {
            display: none !important;
            height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
        }
        [data-testid="stForm"]:has(.st-key-tree_dept_query),
        [data-testid="stForm"]:has(.st-key-tree_staff_query) {
            border: 0 !important;
            padding: 0 !important;
            gap: 0 !important;
        }
        [data-testid="stElementContainer"]:has(.st-key-tree_dept_query),
        [data-testid="stElementContainer"]:has(.st-key-tree_staff_query) {
            margin-bottom: 0.1rem !important;
        }
        [data-testid="stElementContainer"]:has(iframe[srcdoc*="srnch-dept-suggest"]),
        [data-testid="stElementContainer"]:has(iframe[srcdoc*="srnch-staff-suggest"]) {
            display: none !important;
            height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
        }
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
    with st.form("tree_dept_find", border=False, enter_to_submit=True):
        with st.container(horizontal=True, vertical_alignment="center", key="tree_dept_search_row"):
            st.markdown('<p class="tree-dept-search-label">검색</p>', unsafe_allow_html=True)
            dept_query = st.text_input(
                "부서 학생 찾기",
                key="tree_dept_query",
                placeholder="이름",
                label_visibility="collapsed",
            )
        st.form_submit_button("찾기", key="tree_dept_find_btn")
    matches = _dept_query_matches(rows, dept_query)
    focus_ids = {_member_focus_id(row) for row in matches}
    focus_places, focus_loose = _dept_focus_places(rows, homerooms, matches)
    _render_dept_autocomplete(rows, next(iter(focus_ids), "") if len(matches) == 1 else "")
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
            focus_ids=focus_ids,
            focus_places=focus_places,
            focus_loose=focus_loose,
            focus_token=dept_query.strip(),
        )
    staff_opened, staff_generation = _section_controls("운영단", "staff", next_section=True, students=False)
    staff_photos = bool(st.session_state.get("tree_staff_teacher_photos"))
    staff: list[dict] = []
    try:
        staff_year = int(selected_year)
        staff = _staff_focus_rows(_load_staff(staff_year, force_refresh=force_refresh))
    except Exception as exc:  # noqa: BLE001
        st.error(f"운영단 목록을 불러오지 못했습니다: {exc}")
    else:
        with st.form("tree_staff_find", border=False, enter_to_submit=True):
            with st.container(horizontal=True, vertical_alignment="center", key="tree_staff_search_row"):
                st.markdown('<p class="tree-dept-search-label">검색</p>', unsafe_allow_html=True)
                staff_query = st.text_input(
                    "운영단 찾기",
                    key="tree_staff_query",
                    placeholder="이름",
                    label_visibility="collapsed",
                )
            st.form_submit_button("찾기", key="tree_staff_find_btn")
        staff_matches = _staff_query_matches(staff, staff_query)
        staff_focus_ids = {_text(row.get("_focus")) for row in staff_matches}
        _render_staff_autocomplete(
            staff,
            next(iter(staff_focus_ids), "") if len(staff_matches) == 1 else "",
        )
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
                focus_ids=staff_focus_ids,
                focus_token=staff_query.strip(),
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
