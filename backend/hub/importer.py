"""课程包导入：zip / course.json → 资源库。

HTTP 的 /api/v1/import 与旧站 /api/upload 共用这段逻辑，故独立成模块。
"""
from __future__ import annotations

import shutil
import uuid
import zipfile
from pathlib import Path

from . import store


def import_package(cfg, src: Path) -> dict:
    if not src.is_file():
        raise FileNotFoundError(str(src))
    if src.suffix.lower() == ".json":
        course = store.read_json(src)
        if not isinstance(course, dict):
            raise ValueError("JSON 不是课程包")
        return store.import_package(cfg, src.parent, course)

    if src.suffix.lower() != ".zip":
        raise ValueError("只支持 .zip 课程包")
    temp = cfg.inbox / (uuid.uuid4().hex + "-unzip")
    temp.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(src) as z:
            total = sum(i.file_size for i in z.infolist())
            if total > 8 * 1024 ** 3:
                raise ValueError("zip 解压后超过 8 GB")
            root = temp.resolve()
            for item in z.infolist():
                target = (temp / item.filename).resolve()
                try:
                    # 必须按路径判定；字符串前缀会把 ../<同级目录> 当成「在里面」
                    target.relative_to(root)
                except ValueError as exc:
                    raise ValueError("zip 包含越界路径") from exc
            z.extractall(temp)
        courses = sorted(temp.rglob("course.json"))
        if not courses:
            raise ValueError("zip 里没有 course.json")
        course = store.read_json(courses[0])
        if not isinstance(course, dict):
            raise ValueError("course.json 解析失败")
        return store.import_package(cfg, courses[0].parent, course)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
