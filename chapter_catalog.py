"""当前课程的章节目录与工作文件。"""
import json
import os
import re
import tempfile
from urllib.parse import parse_qs, urlsplit


def course_key(host, course_id, class_id):
    host = str(host or "").lower()
    course_id, class_id = str(course_id or ""), str(class_id or "")
    if (not re.fullmatch(r"(?:[a-z0-9-]+\.)*chaoxing\.com", host)
            or not re.fullmatch(r"[0-9]+", course_id)
            or not re.fullmatch(r"[0-9]+", class_id)):
        return None
    return f"{host}-{course_id}-{class_id}"


def course_url_parts(url):
    try:
        parts = urlsplit(url or "")
        query = {k: values[0] for k, values in parse_qs(parts.query).items()}
        if (parts.scheme != "https" or parts.username is not None
                or parts.port not in (None, 443)
                or parts.path not in ("/mycourse/studentstudy", "/mycourse/studentcourse",
                                      "/mooc-ans/mycourse/studentstudy", "/mooc-ans/mycourse/studentcourse")
                or not course_key(parts.hostname, query.get("courseId"), query.get("clazzid"))):
            return None
        return parts.hostname, query
    except ValueError:
        return None


def course_key_from_url(url):
    parts = course_url_parts(url)
    if parts:
        host, qs = parts
        return course_key(host, qs["courseId"], qs["clazzid"])
    return None


def chapter_rows(items):
    if not isinstance(items, list):
        return []
    rows = {}
    for chapter in items:
        if not isinstance(chapter, dict):
            continue
        chapter_id = str(chapter.get("chapterId") or "")
        if re.fullmatch(r"[0-9]+", chapter_id) and chapter_id not in rows:
            rows[chapter_id] = {**chapter, "chapterId": chapter_id}
    return list(rows.values())


def course_file(workdir, key, name):
    return os.path.join(workdir, "courses", key, name)


def load_catalog(workdir, key):
    if not key:
        return []
    try:
        with open(course_file(workdir, key, "chapters.json"), encoding="utf-8") as file:
            return chapter_rows(json.load(file))
    except (OSError, ValueError):
        return []


def save_catalog(workdir, key, chapters):
    target = course_file(workdir, key, "chapters.json")
    folder = os.path.dirname(target)
    os.makedirs(folder, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as file:
            temp = file.name
            json.dump(chapters, file, ensure_ascii=False, indent=1)
        os.replace(temp, target)
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)


def completed_ids(state):
    return set().union(*(state.get(k) or [] for k in ("required_done", "elective_done", "other_done")))
