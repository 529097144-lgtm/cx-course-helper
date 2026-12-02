"""本机课程列表、运行状态和上一版数据导入。"""
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from chapter_catalog import course_file, course_key


COURSE_FIELDS = ("moocHost", "courseId", "clazzid", "enc", "cpi", "checkChapterId", "courseHomeUrl", "courseName")


def read_object(path):
    try:
        with Path(path).open(encoding="utf-8-sig") as file:
            result = json.load(file)
            return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def write_object(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            tmp = Path(file.name)
            json.dump(value, file, ensure_ascii=False, indent=2)
        for attempt in range(5):
            try:
                tmp.replace(path)
                break
            except PermissionError as exc:
                if os.name != "nt" or exc.winerror not in (5, 32) or attempt == 4:
                    raise
                # 另一个窗口正在读取目标文件时，Windows 可能暂时拒绝替换。
                time.sleep(0.025 * (attempt + 1))
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def course_records(workdir):
    records = read_object(Path(workdir) / "course-list.json")
    return {key: value for key, value in records.items() if isinstance(value, dict)
            and key == course_key(value.get("moocHost"), value.get("courseId"), value.get("clazzid"))}


def remember_course(cfg):
    key = course_key(cfg.get("moocHost"), cfg.get("courseId"), cfg.get("clazzid"))
    if key:
        records = course_records(cfg["workdir"])
        records[key] = {field: str(cfg.get(field) or "") for field in COURSE_FIELDS}
        write_object(Path(cfg["workdir"]) / "course-list.json", records)


def copy_previous_course(old_workdir, new_workdir, key):
    if not old_workdir or not key:
        return
    for name in ("chapters.json", "state.json"):
        original = Path(course_file(old_workdir, key, name))
        if not original.is_file():
            continue
        target = Path(course_file(new_workdir, key, name))
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with original.open("rb") as source, target.open("xb") as dest:
                try:
                    shutil.copyfileobj(source, dest)
                except OSError:
                    dest.close()
                    target.unlink(missing_ok=True)
                    raise
        except FileExistsError:
            pass
