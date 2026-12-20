# encoding=utf-8
"""从智慧树接口与学生主页自动拉取账号课程清单，并可选写回 config.ini。"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
import json
import math
import os
import re
import time
from dataclasses import asdict, dataclass, field
from urllib.parse import urlparse

import requests

from modules.hike_navigation import (
    build_hike_play_url,
    fetch_hike_file_id_via_api,
    needs_hike_file_id_resolution,
    parse_hike_course_url,
)

STUDENT_HOME_URL = "https://onlineweb.zhihuishu.com/onlinestuh5"
SHARE_COURSE_LIST_URL = (
    "https://onlineservice-api.zhihuishu.com/gateway/t/v1/student/course/share/"
    "queryShareCourseInfo"
)
AI_COURSE_LIST_URL = (
    "https://onlineservice-api.zhihuishu.com/gateway/t/v1/student/"
    "queryStudentAICourseList"
)
HIKE_COURSE_LIST_URL = (
    "https://hikeservice.zhihuishu.com/student/course/aided/getMyCourseList"
)
ONLINE_SERVICE_SSO_URL = "https://onlineservice-api.zhihuishu.com/login/gologin"
HIKE_SERVICE_SSO_URL = "https://hikeservice.zhihuishu.com/login/gologin"
PASSPORT_LOGIN_URL = "https://passport.zhihuishu.com/login"
LOGIN_USER_INFO_URL = (
    "https://onlineservice-api.zhihuishu.com/gateway/f/v1/login/getLoginUserInfo"
)
_SHARE_PAGE_SIZE = 5
_MAX_SHARE_PAGES = 50

COURSE_HOST_LABELS = (
    ("ai-smart-course-student-pro.zhihuishu.com", "AI 智慧课"),
    ("wisdom-mooc.zhihuishu.com", "AI 慕课"),
    ("fusioncourseh5.zhihuishu.com/stuStudy/aiStudy", "AI 知识点课"),
    ("fusioncourseh5.zhihuishu.com", "融合共享课"),
    ("studywisdomh5.zhihuishu.com", "翻转 / 智慧课"),
    ("hike.zhihuishu.com", "翻转 / 智慧课"),
    ("studyvideoh5.zhihuishu.com", "智慧共享课"),
)

_URL_FIELDS = (
    "studyUrl",
    "playUrl",
    "pcUrl",
    "courseUrl",
    "linkUrl",
    "videoUrl",
    "jumpUrl",
    "h5Url",
    "newCourseUrl",
    "learnUrl",
    "studentUrl",
    "coursePlayUrl",
    "detailUrl",
    "webUrl",
    "href",
    "url",
)
_TITLE_FIELDS = ("courseName", "courseTitle", "name", "title")
_TEACHER_FIELDS = (
    "teacherName",
    "speakerName",
    "mainTeacher",
    "lecturerName",
    "masterTeacherName",
    "teacherNames",
    "teacher",
)
_SCHOOL_FIELDS = ("schoolName", "collegeName", "universityName", "orgName", "school")
_PROGRESS_FIELDS = (
    "progress",
    "studyProcess",
    "studyProgress",
    "lessonProgress",
    "learnProgress",
    "studyRate",
    "progressRate",
    "completeRate",
    "progressPercent",
    "finishedPercent",
    "schedule",
    "process",
    "finishPercent",
)
_SKIP_CONTAINER_KEYWORDS = (
    "recommend",
    "hotcourse",
    "banner",
    "advert",
    "adlist",
    "guesslike",
    "popular",
    "endcourse",
    "finishcourse",
    "finishedcourse",
    "overcourse",
    "historycourse",
    "pastcourse",
    "closedcourse",
)
_GENERIC_TITLES = frozenset(
    {
        "",
        "智慧共享课",
        "融合共享课",
        "翻转 / 智慧课",
        "校内学分课",
        "AI 慕课",
        "AI 知识点课",
        "AI 智慧课",
        "智慧树课程",
        "进入学习",
        "继续学习",
        "开始学习",
        "去学习",
        "立即学习",
        "查看详情",
        "进入课程",
        "开始上课",
    }
)
_STATIC_ASSET_EXTS = (
    ".js",
    ".css",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp4",
    ".m3u8",
    ".ts",
    ".map",
)


@dataclass
class FetchedCourse:
    title: str
    url: str
    course_type: str = "智慧树课程"
    teacher: str = ""
    school: str = ""
    progress: str = ""


@dataclass
class ApiCourseFetchResult:
    courses: list[FetchedCourse] = field(default_factory=list)
    display_name: str = ""
    school_name: str = ""
    session_valid: bool = False
    sources: dict[str, int] = field(default_factory=dict)
    cookies: list[dict] = field(default_factory=list)


def normalize_course_url(url: str) -> str:
    """规范化课程链接：补全协议、统一 https，并去掉末尾空锚点。"""
    text = str(url or "").strip()
    if not text:
        return ""
    if text.startswith("//"):
        text = "https:" + text
    elif text.startswith("http://"):
        text = "https://" + text[len("http://"):]
    if text.endswith("#/"):
        text = text[:-2]
    elif text.endswith("#"):
        text = text[:-1]
    return text


def classify_course_url(url: str) -> str | None:
    """识别智慧树有效课程播放页/答题任务页地址，返回类型标签；非有效地址返回 None。"""
    text = normalize_course_url(url)
    if not text.startswith("https://"):
        return None
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    is_zhs_host = host == "zhihuishu.com" or host.endswith(".zhihuishu.com")
    if is_zhs_host:
        lower_full = text.lower()
        if "/dohomework/" in lower_full:
            return "知到作业"
        if "/doexam/" in lower_full:
            return "知到考试"
        if (
            "/athomeworkexam/stu/homeworkq/exerciselist" in lower_full
            or "/athomeworkexam/stu/homeworkq/dohomework" in lower_full
            or (
                (host == "wenda.zhihuishu.com" or host.endswith(".wenda.zhihuishu.com"))
                and "/stu/courseinfo/homeworkexam" in (parsed.path or "").lower()
            )
        ):
            return "校内课作业"
        if (
            "/athomeworkexam/stu/examq/examexercise" in lower_full
            or "/athomeworkexam/stu/examq/doexam" in lower_full
        ):
            return "校内课考试"
        if "/testdetail/" in lower_full:
            return "AI 测试详情"
        if (
            (host == "wenda.zhihuishu.com" or host.endswith(".wenda.zhihuishu.com"))
            and "/stu/courseinfo/studyresource" in (parsed.path or "").lower()
        ):
            return "翻转 / 智慧课"
    path_lower = (parsed.path or "").lower()
    for target, label in COURSE_HOST_LABELS:
        if "/" in target:
            target_host, target_path = target.split("/", 1)
            target_host = target_host.lower()
            target_path = "/" + target_path.lower()
            if (host == target_host or host.endswith("." + target_host)) and (
                path_lower == target_path or path_lower.startswith(target_path + "/")
            ):
                return label
        elif host == target or host.endswith("." + target):
            return label
    return None


def _is_generic_title(title: str) -> bool:
    return str(title or "").strip() in _GENERIC_TITLES


def _should_skip_container_key(key: str) -> bool:
    lower = str(key or "").strip().lower()
    if not lower:
        return False
    return any(bad in lower for bad in _SKIP_CONTAINER_KEYWORDS)


def _is_truthy_flag(obj: dict, keys: tuple[str, ...]) -> bool:
    for key in keys:
        val = obj.get(key)
        if val is True or val == 1:
            return True
        if isinstance(val, str) and val.strip().lower() in ("1", "true"):
            return True
    return False


def _pick_str(obj: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return str(val)
    return ""


def _format_progress(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if text.endswith("%"):
        return text
    try:
        num = float(text)
    except ValueError:
        return text
    if 0 <= num <= 1 and "." in text:
        return f"{round(num * 100)}%"
    if 0 <= num <= 100:
        return f"{int(num) if num.is_integer() else round(num, 1)}%"
    return text


_AI_WORD_RE = re.compile(r"(?<![a-z])ai(?![a-z])")


def _build_course_from_dict(
    obj: dict,
    *,
    parent_key: str = "",
    source_url: str = "",
) -> FetchedCourse | None:
    if not isinstance(obj, dict):
        return None

    parent_lower = str(parent_key or "").lower()
    source_lower = str(source_url or "").lower()
    raw_title = _pick_str(obj, _TITLE_FIELDS)
    if len(raw_title) > 120:
        return None

    url = ""
    for url_field in _URL_FIELDS:
        candidate = obj.get(url_field)
        if isinstance(candidate, str):
            norm = normalize_course_url(candidate)
            if classify_course_url(norm):
                url = norm
                break

    has_course_marker = (
        "courseName" in obj
        or "courseTitle" in obj
        or "recruitAndCourseId" in obj
        or "courseId" in obj
        or "courseType" in obj
        or "teacherName" in obj
        or "schoolName" in obj
        or "course" in parent_lower
    )

    if not url:
        course_id = _pick_str(obj, ("courseId", "aiCourseId"))
        class_id = _pick_str(obj, ("classId", "recruitId"))
        ai_hint = " ".join(
            [
                str(obj.get(k) or "")
                for k in ("courseType", "typeName", "courseModel")
            ]
            + [parent_lower, source_lower]
        ).lower()
        is_ai_smart = (
            bool(obj.get("aiCourseId"))
            or "ai-smart" in ai_hint
            or "aicourse" in ai_hint
            or "ai_course" in ai_hint
            or "ai智慧" in ai_hint
            or "ai 智慧" in ai_hint
            or "querystudentaicourselist" in ai_hint
            or bool(_AI_WORD_RE.search(ai_hint))
        )
        if course_id and class_id and is_ai_smart:
            url = (
                "https://ai-smart-course-student-pro.zhihuishu.com/"
                f"learnPage?courseId={course_id}&classId={class_id}"
            )

    if not url and has_course_marker:
        secret = _pick_str(obj, ("secret", "recruitAndCourseId", "secretStr"))
        if secret and len(secret) >= 4 and not any(ch.isspace() for ch in secret):
            is_fusion_flag = _is_truthy_flag(
                obj, ("fusionCourseFlag", "isFusion", "fusionFlag")
            )
            course_type_raw = obj.get("courseType")
            try:
                course_type_num = int(str(course_type_raw).strip())
            except (TypeError, ValueError):
                course_type_num = 0
            mode_hint = " ".join(
                [
                    str(obj.get(k) or "")
                    for k in (
                        "courseType",
                        "shareType",
                        "courseModel",
                        "typeName",
                        "courseTag",
                        "courseName",
                    )
                ]
                + [parent_lower, source_lower]
            ).lower()
            is_fusion = (
                is_fusion_flag
                or course_type_num == 4
                or "fusion" in mode_hint
                or "融合" in mode_hint
            )
            if is_fusion:
                url = f"https://fusioncourseh5.zhihuishu.com/stuStudy?recruitAndCourseId={secret}"
            else:
                url = f"https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId={secret}"

    if not url and has_course_marker:
        course_id = _pick_str(obj, ("courseId",))
        pc_url_lower = _pick_str(obj, ("pcUrl", "studyUrl", "url")).lower()
        is_hike = (
            "startinng" in parent_lower
            or "starting" in parent_lower
            or "hike" in parent_lower
            or "aided" in parent_lower
            or "schoolcourse" in parent_lower
            or "creditcourse" in parent_lower
            or "hikeservice.zhihuishu.com" in source_lower
            or "hike.zhihuishu.com" in source_lower
            or "/aided/" in source_lower
            or obj.get("courseNature") is not None
            or obj.get("aidedTeaching") is not None
            or "hike" in pc_url_lower
        )
        if course_id and is_hike:
            file_id = _pick_str(obj, ("fileId", "lastStudyFileId", "lastFileId"))
            url = build_hike_play_url(course_id, file_id)

    course_type = classify_course_url(url)
    if not course_type:
        return None

    title = raw_title if not _is_generic_title(raw_title) else course_type
    return FetchedCourse(
        title=title,
        url=url,
        course_type=course_type,
        teacher=_pick_str(obj, _TEACHER_FIELDS),
        school=_pick_str(obj, _SCHOOL_FIELDS),
        progress=_format_progress(_pick_str(obj, _PROGRESS_FIELDS)),
    )


_COURSE_ENDPOINT_KEYWORDS = (
    "course",
    "share",
    "recommend",
    "banner",
    "hot",
    "teacher",
    "schoollist",
)
_PROFILE_URL_KEYWORDS = (
    "getloginuserinfo",
    "userinfo",
    "loginuser",
    "studentinfo",
    "getloginschoolinfo",
    "accountinfo",
)
_PROFILE_PARENT_KEYS = frozenset(
    {
        "userinfo",
        "loginuser",
        "loginuserinfo",
        "studentinfo",
        "accountinfo",
        "user",
    }
)
_USER_NAME_FIELDS = ("realName", "nickName", "userName", "studentName")
_USER_SCHOOL_FIELDS = ("schoolName", "collegeName", "universityName")


def _is_user_profile_context(source_url: str, parent_key: str) -> bool:
    url_lower = str(source_url or "").strip().lower()
    parent_lower = str(parent_key or "").strip().lower()
    if url_lower and any(bad in url_lower for bad in _COURSE_ENDPOINT_KEYWORDS):
        return False
    url_is_profile = bool(url_lower) and any(
        good in url_lower for good in _PROFILE_URL_KEYWORDS
    )
    return url_is_profile or parent_lower in _PROFILE_PARENT_KEYS


def extract_courses_and_profile_from_json(
    payload, *, source_url: str = ""
) -> tuple[list[FetchedCourse], str, str]:
    """递归从智慧树接口 JSON 响应中提取课程信息与当前学生姓名/学校。"""
    found: list[FetchedCourse] = []
    display_name = ""
    school_name = ""

    def _walk(node, parent_key: str = "") -> None:
        nonlocal display_name, school_name
        if isinstance(node, dict):
            item = _build_course_from_dict(
                node, parent_key=parent_key, source_url=source_url
            )
            looks_like_course = (
                item is not None
                or "courseName" in node
                or "courseTitle" in node
                or "recruitAndCourseId" in node
                or "secret" in node
                or "courseId" in node
            )
            if item is not None:
                found.append(item)
            elif not looks_like_course and _is_user_profile_context(
                source_url, parent_key
            ):
                if not display_name:
                    candidate = _pick_str(node, _USER_NAME_FIELDS)
                    if candidate and len(candidate) <= 32:
                        display_name = candidate
                if not school_name:
                    sch = _pick_str(node, _USER_SCHOOL_FIELDS)
                    if sch and len(sch) <= 48:
                        school_name = sch
            for key, value in node.items():
                if _should_skip_container_key(key):
                    continue
                if isinstance(value, (dict, list)):
                    _walk(value, str(key))
                elif (
                    isinstance(value, str)
                    and key in ("result", "data", "rt", "content")
                ):
                    trimmed = value.strip()
                    if (trimmed.startswith("{") and trimmed.endswith("}")) or (
                        trimmed.startswith("[") and trimmed.endswith("]")
                    ):
                        try:
                            nested = json.loads(trimmed)
                        except json.JSONDecodeError:
                            continue
                        _walk(nested, str(key))
        elif isinstance(node, list):
            for entry in node:
                if isinstance(entry, (dict, list)):
                    _walk(entry, parent_key)

    _walk(payload)
    return dedupe_courses(found), display_name, school_name


def extract_courses_from_json(payload, *, source_url: str = "") -> list[FetchedCourse]:
    """递归从智慧树接口 JSON 响应中提取课程信息。"""
    courses, _, _ = extract_courses_and_profile_from_json(
        payload, source_url=source_url
    )
    return courses


def extract_courses_from_captured(
    responses: list[dict] | None = None,
    dom_courses: list[dict] | None = None,
    *,
    dom_user_name: str = "",
    extra_courses: list[dict] | None = None,
) -> tuple[list[FetchedCourse], str, str]:
    """从浏览器 CDP 捕获的原始响应列表、DOM 课程列表与可选课程列表中统一提取、校验并去重。"""
    collected: list[FetchedCourse] = []
    display_name = ""
    school_name = ""

    for entry in responses or ():
        if not isinstance(entry, dict):
            continue
        source_url = str(entry.get("url") or "").strip()
        body = entry.get("body")
        if isinstance(body, str):
            trimmed = body.strip()
            if not (trimmed.startswith("{") or trimmed.startswith("[")):
                continue
            try:
                body = json.loads(trimmed)
            except json.JSONDecodeError:
                continue
        if not isinstance(body, (dict, list)):
            continue
        courses, name, school = extract_courses_and_profile_from_json(
            body, source_url=source_url
        )
        collected.extend(courses)
        if not display_name and name:
            display_name = name
        if not school_name and school:
            school_name = school

    for item in dom_courses or ():
        if not isinstance(item, dict):
            continue
        norm_url = normalize_course_url(str(item.get("url") or ""))
        course_type = classify_course_url(norm_url)
        if not course_type:
            continue
        raw_title = str(item.get("title") or "").strip()
        title = raw_title if not _is_generic_title(raw_title) else course_type
        collected.append(
            FetchedCourse(
                title=title,
                url=norm_url,
                course_type=course_type,
                teacher=str(item.get("teacher") or "").strip(),
                school=str(item.get("school") or "").strip(),
                progress=_format_progress(_pick_str(item, _PROGRESS_FIELDS)),
            )
        )

    for item in extra_courses or ():
        if not isinstance(item, dict):
            continue
        norm_url = normalize_course_url(str(item.get("url") or ""))
        course_type = classify_course_url(norm_url)
        if not course_type:
            continue
        raw_title = str(item.get("title") or "").strip()
        explicit_type = str(
            item.get("courseType") or item.get("course_type") or ""
        ).strip()
        effective_type = explicit_type or course_type
        title = raw_title if not _is_generic_title(raw_title) else effective_type
        collected.append(
            FetchedCourse(
                title=title,
                url=norm_url,
                course_type=effective_type,
                teacher=str(item.get("teacher") or "").strip(),
                school=str(item.get("school") or "").strip(),
                progress=_format_progress(str(item.get("progress") or "")),
            )
        )

    if not display_name:
        trimmed_dom_name = str(dom_user_name or "").strip()
        if trimmed_dom_name and len(trimmed_dom_name) <= 32:
            display_name = trimmed_dom_name

    return dedupe_courses(collected), display_name, school_name


def dedupe_courses(courses: list[FetchedCourse]) -> list[FetchedCourse]:
    """按课程 URL 去重（同一翻转课按 courseId 归并并优先保留带 fileId 的播放页），保留元数据更完整的一项。"""
    by_key: dict[str, FetchedCourse] = {}
    order: list[str] = []
    for item in courses:
        url = normalize_course_url(item.url)
        course_type = classify_course_url(url)
        if not course_type:
            continue
        hike_info = parse_hike_course_url(url)
        dedupe_key = f"hike:{hike_info['courseId']}" if hike_info else url
        title = item.title.strip()
        if _is_generic_title(title):
            title = item.course_type or course_type
        if dedupe_key not in by_key:
            by_key[dedupe_key] = FetchedCourse(
                title=title or course_type,
                url=url,
                course_type=item.course_type or course_type,
                teacher=item.teacher.strip(),
                school=item.school.strip(),
                progress=item.progress.strip(),
            )
            order.append(dedupe_key)
        else:
            prev = by_key[dedupe_key]
            if hike_info and hike_info.get("fileId"):
                prev_hike = parse_hike_course_url(prev.url)
                if not prev_hike.get("fileId"):
                    prev.url = url
            if _is_generic_title(prev.title) and not _is_generic_title(item.title):
                prev.title = item.title.strip()
            if not prev.teacher and item.teacher.strip():
                prev.teacher = item.teacher.strip()
            if not prev.school and item.school.strip():
                prev.school = item.school.strip()
            if not prev.progress and item.progress.strip():
                prev.progress = item.progress.strip()
    return [by_key[k] for k in order]


def save_fetched_courses(courses: list[FetchedCourse], output_path: str) -> str:
    """将拉取到的课程列表保存为 JSON 文件。"""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    data = [asdict(c) for c in courses]
    with open(output_path, "w", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")
    return output_path


def append_courses_to_config(config_path: str, courses: list[FetchedCourse]) -> int:
    """将尚未存在于 config.ini 中的课程链接追加到 [course-url] 段，返回新增条数。"""
    if not courses or not os.path.isfile(config_path):
        return 0

    raw = None
    used_encoding = "utf-8"
    for encoding in ("utf-8-sig", "gbk"):
        try:
            with open(config_path, encoding=encoding) as file:
                raw = file.read()
            used_encoding = "utf-8" if encoding == "utf-8-sig" else encoding
            break
        except UnicodeDecodeError:
            continue
    if raw is None:
        return 0

    existing_urls = {
        normalize_course_url(u)
        for u in re.findall(
            r"https?://[-A-Za-z0-9+&@#/%?=~_|!:,.;]+[-A-Za-z0-9+&@#/%=~_|]", raw
        )
        if normalize_course_url(u)
    }
    seen_new: set[str] = set()
    new_urls: list[str] = []
    for c in courses:
        norm = normalize_course_url(c.url)
        if not norm or norm in existing_urls or norm in seen_new:
            continue
        seen_new.add(norm)
        new_urls.append(norm)
    if not new_urls:
        return 0

    existing_indices = [
        int(m.group(1))
        for m in re.finditer(r"(?im)^[ \t]*URL(\d+)[ \t]*=", raw)
    ]
    next_index = max(existing_indices, default=0) + 1

    # 优先复用空的 URL1 = / URL2 = 占位行，避免配置文件里留下过多空行
    lines = raw.splitlines()
    in_course_section = False
    section_end_idx = len(lines)
    empty_slot_indices: list[tuple[int, str]] = []
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_course_section:
                section_end_idx = idx
                break
            in_course_section = stripped.lower() == "[course-url]"
            continue
        if in_course_section:
            match = _EMPTY_URL_SLOT_RE.match(line)
            if match:
                empty_slot_indices.append((idx, match.group(1)))

    added = 0
    remaining = list(new_urls)
    for line_idx, prefix in empty_slot_indices:
        if not remaining:
            break
        url = remaining.pop(0)
        lines[line_idx] = f"{prefix.rstrip()} {url}"
        added += 1

    if remaining:
        insert_lines = []
        if not in_course_section:
            insert_lines.append("")
            insert_lines.append("[course-url]")
        for url in remaining:
            insert_lines.append(f"URL{next_index} = {url}")
            next_index += 1
            added += 1
        lines[section_end_idx:section_end_idx] = insert_lines

    newline = "\r\n" if "\r\n" in raw else "\n"
    with open(config_path, "w", encoding=used_encoding, newline="") as file:
        file.write(newline.join(lines) + newline)
    return added


_EMPTY_URL_SLOT_RE = re.compile(r"^([ \t]*URL\d+[ \t]*=[ \t]*)$", flags=re.IGNORECASE)


@lru_cache(maxsize=16)
def _load_script(filename: str) -> str:
    from modules.utils import get_resource_path

    path = get_resource_path("resources", "scripts", filename)
    with open(path, encoding="utf-8") as file:
        return file.read()


def _has_host_cookie(session, host: str, name: str) -> bool:
    from modules.http_utils import has_host_cookie

    return has_host_cookie(session, host, name, allow_empty_domain=True)


def _is_auth_error(exc: Exception) -> bool:
    if isinstance(exc, requests.HTTPError):
        resp = getattr(exc, "response", None)
        status = getattr(resp, "status_code", None)
        if status in (401, 403):
            return True
    text = str(exc or "").lower()
    return any(tok in text for tok in ("401", "403", "unauthorized", "forbidden", "未登录"))


_API_FETCH_TIMEOUT = 8


def _refresh_onlineservice_sso(client, timeout: int = _API_FETCH_TIMEOUT) -> bool:
    ok = False
    try:
        ok = bool(client.ensure_service_sso(ONLINE_SERVICE_SSO_URL))
    except Exception:
        ok = False
    if not _has_host_cookie(client.session, "onlineservice-api.zhihuishu.com", "SESSION"):
        try:
            with client.lock:
                client.session.get(
                    PASSPORT_LOGIN_URL,
                    params={"service": ONLINE_SERVICE_SSO_URL},
                    timeout=timeout,
                )
            ok = ok or _has_host_cookie(
                client.session, "onlineservice-api.zhihuishu.com", "SESSION"
            )
        except Exception:
            pass
    return ok


def _fetch_login_user_profile(
    client,
    ensure_online_sso_once,
    sso_state: dict[str, bool],
    *,
    logger=None,
) -> tuple[bool, str, str, str]:
    """数据源 1：拉取智慧树用户基础信息（uuid / 姓名 / 就读学校）。"""
    def _request_profile() -> tuple[int, dict | None]:
        with client.lock:
            u_resp = client.session.get(
                f"{LOGIN_USER_INFO_URL}?time={int(time.time() * 1000)}",
                timeout=_API_FETCH_TIMEOUT,
            )
        u_status = int(getattr(u_resp, "status_code", 0) or 0)
        if u_status != 200:
            return u_status, None
        try:
            u_body = u_resp.json()
        except ValueError:
            return u_status, None
        u_res = u_body.get("result") if isinstance(u_body, dict) else None
        if isinstance(u_res, dict) and (
            u_res.get("uuid") or u_res.get("username") or u_res.get("realName")
        ):
            return u_status, u_res
        return u_status, None

    try:
        u_status, u_res = _request_profile()
        if (u_status != 200 or not u_res) and not sso_state["refreshed"]:
            ensure_online_sso_once()
            u_status, u_res = _request_profile()
        if u_res:
            uuid = str(u_res.get("uuid") or "").strip()
            display_name = str(
                u_res.get("realName")
                or u_res.get("nickName")
                or u_res.get("username")
                or ""
            ).strip()
            school_name = str(
                u_res.get("schoolName")
                or u_res.get("universityName")
                or u_res.get("collegeName")
                or ""
            ).strip()
            return True, uuid, display_name, school_name
    except Exception as exc:
        if logger:
            logger.debug(f"拉取智慧树用户信息失败: {exc}")
    return False, "", "", ""


def _fetch_share_courses_api(
    client,
    ensure_online_sso_once,
    sso_state: dict[str, bool],
    *,
    logger=None,
) -> tuple[bool, list[FetchedCourse]]:
    """数据源 2：拉取共享课 / 融合共享课列表（分页）。"""
    from modules.zhs_api import ZhsApiError

    def _query_share_page(page_no: int) -> dict:
        return client.query(
            "home_share",
            SHARE_COURSE_LIST_URL,
            {"status": 0, "pageNo": page_no, "pageSize": _SHARE_PAGE_SIZE},
        )

    try:
        try:
            first_page = _query_share_page(1)
        except (requests.RequestException, ZhsApiError) as exc:
            if _is_auth_error(exc) and not sso_state["refreshed"]:
                ensure_online_sso_once()
                first_page = _query_share_page(1)
            else:
                raise

        res = (
            first_page.get("result")
            if isinstance(first_page.get("result"), dict)
            else {}
        )
        dtos = list(res.get("courseOpenDtos") or [])
        try:
            total_count = int(res.get("totalCount") or 0)
        except (TypeError, ValueError):
            total_count = len(dtos)
        total_pages = min(
            max(1, math.ceil(total_count / _SHARE_PAGE_SIZE)) if total_count > 0 else 1,
            _MAX_SHARE_PAGES,
        )
        for page_no in range(2, total_pages + 1):
            try:
                page_body = _query_share_page(page_no)
            except Exception as exc:
                if logger:
                    logger.debug(f"共享课第 {page_no} 页拉取失败: {exc}")
                break
            page_res = (
                page_body.get("result")
                if isinstance(page_body.get("result"), dict)
                else {}
            )
            more = page_res.get("courseOpenDtos") or []
            if not more:
                break
            dtos.extend(more)
        courses = extract_courses_from_json(
            {"courseOpenDtos": dtos}, source_url=SHARE_COURSE_LIST_URL
        )
        return True, courses
    except Exception as exc:
        if logger:
            logger.debug(f"API 拉取共享课列表失败: {exc}")
        return False, []


def _fetch_ai_courses_api(
    client,
    ensure_online_sso_once,
    sso_state: dict[str, bool],
    *,
    logger=None,
) -> tuple[bool, list[FetchedCourse]]:
    """数据源 3：拉取 AI 智慧课列表。"""
    from modules.zhs_api import ZhsApiError

    def _query_ai_list() -> dict:
        return client.query("home_ai", AI_COURSE_LIST_URL, {"status": 3})

    try:
        try:
            ai_body = _query_ai_list()
        except (requests.RequestException, ZhsApiError) as exc:
            if _is_auth_error(exc) and not sso_state["refreshed"]:
                ensure_online_sso_once()
                ai_body = _query_ai_list()
            else:
                raise

        ai_code = ai_body.get("code")
        ai_status = str(ai_body.get("status") or "").strip()
        if (ai_code in (401, 403) or ai_status in ("401", "403")) and not sso_state["refreshed"]:
            ensure_online_sso_once()
            ai_body = _query_ai_list()
            ai_code = ai_body.get("code")
            ai_status = str(ai_body.get("status") or "").strip()

        if ai_status == "200" or ai_code in (0, 200):
            rt = ai_body.get("rt")
            courses = (
                extract_courses_from_json({"aiCourseList": rt}, source_url=AI_COURSE_LIST_URL)
                if isinstance(rt, list) and rt
                else []
            )
            return True, courses
    except Exception as exc:
        if logger:
            logger.debug(f"API 拉取 AI 智慧课列表失败: {exc}")
    return False, []


def _fetch_hike_courses_api(
    client,
    uuid: str,
    *,
    own_client: bool,
    logger=None,
) -> tuple[bool, list[FetchedCourse]]:
    """数据源 4：拉取校内学分课 / 翻转课（Hike）列表。"""
    if not uuid:
        return False, []
    try:
        hike_sso_refreshed = False

        def _ensure_hike_sso_once() -> None:
            nonlocal hike_sso_refreshed
            if hike_sso_refreshed:
                return
            hike_sso_refreshed = True
            client.ensure_service_sso(HIKE_SERVICE_SSO_URL)

        if own_client and not _has_host_cookie(
            client.session, "hikeservice.zhihuishu.com", "SESSION"
        ):
            _ensure_hike_sso_once()

        now = datetime.now(timezone.utc)
        params = {
            "uuid": uuid,
            "data": now.strftime("%Y-%m-%dT%H:%M:%S.")
            + f"{now.microsecond // 1000:03d}Z",
        }

        def _fetch_hike() -> tuple[int, dict | None, bool]:
            with client.lock:
                h_resp = client.session.get(
                    HIKE_COURSE_LIST_URL,
                    params=params,
                    timeout=_API_FETCH_TIMEOUT,
                )
            h_status = int(getattr(h_resp, "status_code", 0) or 0)
            if h_status in (401, 403):
                return h_status, None, True
            if h_status != 200:
                return h_status, None, False
            try:
                h_body = h_resp.json()
            except ValueError:
                return h_status, None, True
            if not isinstance(h_body, dict):
                return h_status, None, True
            h_code = h_body.get("code")
            h_st = str(h_body.get("status") or "").strip()
            h_msg = str(h_body.get("message") or h_body.get("msg") or "").lower()
            if (
                h_code in (401, 403)
                or h_st in ("401", "403")
                or any(tok in h_msg for tok in ("未登录", "unauthorized", "forbidden"))
            ):
                return h_status, h_body, True
            return h_status, h_body, False

        h_status, h_body, need_retry = _fetch_hike()
        if need_retry and not hike_sso_refreshed:
            _ensure_hike_sso_once()
            h_status, h_body, need_retry = _fetch_hike()

        if h_status == 200 and isinstance(h_body, dict) and not need_retry:
            h_code = h_body.get("code")
            h_res = (
                h_body.get("result")
                if isinstance(h_body.get("result"), dict)
                else None
            )
            valid = bool(
                h_code in (0, 200, "0", "200")
                or (isinstance(h_res, dict) and bool(h_res))
            )
            courses: list[FetchedCourse] = []
            if isinstance(h_res, dict):
                items = h_res.get("startInngcourseList") or []
                if isinstance(items, list) and items:
                    courses = extract_courses_from_json(
                        {"startInngcourseList": items},
                        source_url=HIKE_COURSE_LIST_URL,
                    )
                    study_sso_state = {"refreshed": False}
                    for course in courses:
                        if not needs_hike_file_id_resolution(course.url):
                            continue
                        info = parse_hike_course_url(course.url)
                        cid = info.get("courseId", "")
                        if not cid:
                            continue
                        fid = fetch_hike_file_id_via_api(
                            client,
                            cid,
                            uuid=uuid,
                            own_client=own_client,
                            sso_state=study_sso_state,
                            logger=logger,
                        )
                        if fid:
                            course.url = build_hike_play_url(
                                cid, fid, task_id=info.get("taskId", "")
                            )
            return valid, courses
    except Exception as exc:
        if logger:
            logger.debug(f"API 拉取翻转/校内课列表失败: {exc}")
    return False, []


def fetch_courses_via_api(
    cookies,
    *,
    proxy: str = "",
    logger=None,
    client=None,
) -> ApiCourseFetchResult:
    """直接调用智慧树官方课程接口（共享课 / AI 智慧课 / 校内翻转课 Hike）拉取课程列表。"""
    from modules.qr_login import requests_cookies_to_playwright
    from modules.zhs_api import ZhsApiClient, extract_caslogc_info

    own_client = client is None
    if own_client:
        if not cookies:
            return ApiCourseFetchResult()
        client = ZhsApiClient(
            cookies,
            proxy=proxy,
            total_retries=1,
            timeout=_API_FETCH_TIMEOUT,
        )
        client.session.headers.update(
            {
                "Origin": "https://onlineweb.zhihuishu.com",
                "Referer": "https://onlineweb.zhihuishu.com/",
            }
        )

    sso_state = {"refreshed": False}

    def _ensure_online_sso_once() -> None:
        if sso_state["refreshed"]:
            return
        sso_state["refreshed"] = True
        _refresh_onlineservice_sso(client)

    try:
        if own_client and not _has_host_cookie(
            client.session, "onlineservice-api.zhihuishu.com", "SESSION"
        ):
            _ensure_online_sso_once()

        caslogc = extract_caslogc_info(getattr(client.session, "cookies", None) or cookies)
        uuid = str(caslogc.get("uuid") or "").strip()
        display_name = str(
            caslogc.get("realName") or caslogc.get("username") or ""
        ).strip()
        school_name = str(
            caslogc.get("schoolName")
            or caslogc.get("universityName")
            or caslogc.get("collegeName")
            or ""
        ).strip()

        profile_valid, prof_uuid, prof_name, prof_school = _fetch_login_user_profile(
            client, _ensure_online_sso_once, sso_state, logger=logger
        )
        if profile_valid:
            uuid = uuid or prof_uuid
            display_name = prof_name or display_name
            school_name = prof_school or school_name

        if own_client and isinstance(client.session, requests.Session):
            def _make_worker_client():
                worker = ZhsApiClient(
                    [],
                    proxy=proxy,
                    total_retries=1,
                    timeout=_API_FETCH_TIMEOUT,
                )
                old_sess = worker.session
                worker.session = client.clone_session(total_retries=1)
                try:
                    old_sess.close()
                except Exception:
                    pass
                return worker

            def _merge_worker_cookies(worker) -> None:
                try:
                    with client.lock:
                        for cookie in list(worker.session.cookies):
                            try:
                                client.session.cookies.set_cookie(cookie)
                            except Exception:
                                pass
                except Exception:
                    pass

            def _run_share():
                w = _make_worker_client()
                w_sso = {"refreshed": bool(sso_state["refreshed"])}

                def _w_ensure():
                    if w_sso["refreshed"]:
                        return
                    w_sso["refreshed"] = True
                    _refresh_onlineservice_sso(w)

                try:
                    return _fetch_share_courses_api(w, _w_ensure, w_sso, logger=logger)
                finally:
                    _merge_worker_cookies(w)
                    w.close()

            def _run_ai():
                w = _make_worker_client()
                w_sso = {"refreshed": bool(sso_state["refreshed"])}

                def _w_ensure():
                    if w_sso["refreshed"]:
                        return
                    w_sso["refreshed"] = True
                    _refresh_onlineservice_sso(w)

                try:
                    return _fetch_ai_courses_api(w, _w_ensure, w_sso, logger=logger)
                finally:
                    _merge_worker_cookies(w)
                    w.close()

            def _run_hike():
                if not uuid:
                    return False, []
                w = _make_worker_client()
                try:
                    return _fetch_hike_courses_api(w, uuid, own_client=True, logger=logger)
                finally:
                    _merge_worker_cookies(w)
                    w.close()

            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="zhs-courses") as pool:
                fut_share = pool.submit(_run_share)
                fut_ai = pool.submit(_run_ai)
                fut_hike = pool.submit(_run_hike)
                share_valid, zhidao_courses = fut_share.result()
                ai_valid, ai_courses = fut_ai.result()
                hike_valid, hike_courses = fut_hike.result()
        else:
            share_valid, zhidao_courses = _fetch_share_courses_api(
                client, _ensure_online_sso_once, sso_state, logger=logger
            )
            ai_valid, ai_courses = _fetch_ai_courses_api(
                client, _ensure_online_sso_once, sso_state, logger=logger
            )
            hike_valid, hike_courses = _fetch_hike_courses_api(
                client, uuid, own_client=own_client, logger=logger
            )

        session_valid = bool(profile_valid or share_valid or ai_valid or hike_valid)
        merged = dedupe_courses(zhidao_courses + ai_courses + hike_courses)
        # 注意: 不得回退读取课程条目的 school 字段, 共享课/慕课的 school 是开课高校而非学生本人就读学校.

        exported_cookies = []
        if own_client:
            try:
                exported_cookies = requests_cookies_to_playwright(client.session.cookies)
            except Exception:
                exported_cookies = []

        return ApiCourseFetchResult(
            courses=merged,
            display_name=display_name,
            school_name=school_name,
            session_valid=session_valid,
            sources={
                "zhidao": len(zhidao_courses),
                "ai": len(ai_courses),
                "hike": len(hike_courses),
            },
            cookies=exported_cookies,
        )
    finally:
        if own_client:
            try:
                client.close()
            except Exception:
                pass


async def fetch_courses_from_page(
    page,
    *,
    wait_seconds: float = 5.0,
    logger=None,
    proxy: str = "",
) -> list[FetchedCourse]:
    """优先调用智慧树课程接口拉取全量课程，失败或为空时再回退学生首页网络响应与 DOM/Vue 状态。"""
    captured: list[FetchedCourse] = []
    api_courses: list[FetchedCourse] = []
    pending_tasks: list[asyncio.Task] = []

    async def _try_api_fetch() -> bool:
        try:
            context = getattr(page, "context", None)
            if context is not None and hasattr(context, "cookies"):
                ctx_cookies = await context.cookies()
                if ctx_cookies:
                    api_res = await asyncio.to_thread(
                        fetch_courses_via_api,
                        ctx_cookies,
                        proxy=proxy,
                        logger=logger,
                    )
                    if api_res.courses:
                        api_courses.extend(api_res.courses)
                    return bool(api_res.session_valid and api_res.courses)
        except Exception as exc:
            if logger:
                logger.debug(f"通过接口直拉课程列表失败: {exc}")
        return False

    # 先尝试使用当前浏览器上下文 Cookie 直拉官方接口，命中即免除首页 6.2s 等待
    if await _try_api_fetch():
        return dedupe_courses(api_courses)

    async def _inspect_response(response) -> None:
        try:
            url = response.url or ""
            url_lower = url.lower()
            if "zhihuishu.com" not in url_lower:
                return
            path = url_lower.split("?", 1)[0]
            if any(path.endswith(ext) for ext in _STATIC_ASSET_EXTS):
                return
            status = getattr(response, "status", 200)
            if not (200 <= status < 300):
                return
            content_type = (response.headers or {}).get("content-type", "").lower()
            resource_type = ""
            try:
                resource_type = (response.request.resource_type or "").lower()
            except Exception:
                pass
            if (
                "json" not in content_type
                and "text/plain" not in content_type
                and resource_type not in ("xhr", "fetch")
            ):
                return
            raw_text = (await response.text()).strip()
            if not (raw_text.startswith("{") or raw_text.startswith("[")):
                return
            body = json.loads(raw_text)
            extracted = extract_courses_from_json(body, source_url=url)
            if extracted:
                captured.extend(extracted)
        except Exception:
            return

    def _on_response(response) -> None:
        pending_tasks.append(asyncio.create_task(_inspect_response(response)))

    page.on("response", _on_response)
    try:
        try:
            await page.goto(STUDENT_HOME_URL, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(int(wait_seconds * 1000))

            # 尝试切换课程分类标签页与分页，触发各类型课程懒加载接口
            try:
                await page.evaluate(_load_script("zhs_tab_switch.js"))
                await page.wait_for_timeout(1200)
            except Exception as exc:
                if logger:
                    logger.debug(f"切换首页课程标签失败: {exc}")

            if pending_tasks:
                await asyncio.gather(*pending_tasks, return_exceptions=True)

            try:
                dom_result = await page.evaluate(_load_script("zhs_dom_extract.js"))
                if isinstance(dom_result, dict):
                    dom_items = dom_result.get("courses") or []
                elif isinstance(dom_result, list):
                    dom_items = dom_result
                else:
                    dom_items = []
                for item in dom_items:
                    norm_url = normalize_course_url(item.get("url", ""))
                    course_type = classify_course_url(norm_url)
                    if course_type:
                        raw_title = str(item.get("title") or "").strip()
                        captured.append(
                            FetchedCourse(
                                title=raw_title if not _is_generic_title(raw_title) else course_type,
                                url=norm_url,
                                course_type=course_type,
                                teacher=str(item.get("teacher") or "").strip(),
                                school=str(item.get("school") or "").strip(),
                                progress=_format_progress(str(item.get("progress") or "")),
                            )
                        )
            except Exception as exc:
                if logger:
                    logger.debug(f"扫描首页 DOM 课程链接失败: {exc}")
        except Exception as exc:
            if logger:
                logger.debug(f"加载学生首页失败，回退直接接口拉取: {exc}")

        # 访问首页可能刷新了子域 SESSION Cookie，若先前接口直拉未命中则再补充拉取一次
        if not api_courses:
            await _try_api_fetch()
    finally:
        try:
            page.remove_listener("response", _on_response)
        except Exception:
            pass
        if pending_tasks:
            for task in pending_tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*pending_tasks, return_exceptions=True)
            pending_tasks.clear()

    return dedupe_courses(api_courses + captured)
