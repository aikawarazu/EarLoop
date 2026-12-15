#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验随 APK 打包的课程包许可证。

规则见 lingua-android/app/asset-license-whitelist.json：
  1. 扫描 app/src/main/assets 下的 JSON（或 APK 内的 assets/*.json）；
  2. 只有含 units 数组的 JSON 才视为课程包，其他 JSON 跳过；
  3. 课程包必须声明 source.licenseId，且取值在白名单内；
  4. licenseId=AUTHORIZED 时还必须提供 source.authorization；
  5. 课程 id 命中 deniedCourseIds 时直接失败。

用法（仓库根目录）：
    python scripts/check_asset_licenses.py
    python scripts/check_asset_licenses.py --assets-dir path/to/assets
    python scripts/check_asset_licenses.py --apk path/to/app-release.apk
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path
from typing import Iterable, Iterator

REPO = Path(__file__).resolve().parent.parent
DEFAULT_ASSETS = REPO / "lingua-android" / "app" / "src" / "main" / "assets"
DEFAULT_WHITELIST = REPO / "lingua-android" / "app" / "asset-license-whitelist.json"


def load_whitelist(path: Path) -> tuple[set[str], set[str]]:
    data = json.loads(path.read_text("utf-8"))
    allowed = set((data.get("allowedLicenseIds") or {}).keys())
    denied = {str(x) for x in (data.get("deniedCourseIds") or [])}
    if not allowed:
        raise ValueError(f"{path} 的 allowedLicenseIds 为空")
    return allowed, denied


def iter_dir_docs(root: Path) -> Iterator[tuple[str, bytes]]:
    for path in sorted(root.rglob("*.json")):
        if path.is_file():
            yield str(path.relative_to(REPO)) if path.is_relative_to(REPO) else str(path), path.read_bytes()


def iter_apk_docs(apk: Path) -> Iterator[tuple[str, bytes]]:
    with zipfile.ZipFile(apk) as zf:
        for name in sorted(zf.namelist()):
            if name.startswith("assets/") and name.endswith(".json"):
                yield f"{apk.name}!/{name}", zf.read(name)


def check_docs(
    docs: Iterable[tuple[str, bytes]], allowed: set[str], denied: set[str]
) -> tuple[int, int, list[str]]:
    scanned = 0
    courses = 0
    errors: list[str] = []
    for label, raw in docs:
        scanned += 1
        try:
            doc = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"{label}: 不是合法 UTF-8 JSON（{exc}）")
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("units"), list):
            continue
        courses += 1
        course_id = str(doc.get("id") or "")
        if course_id in denied:
            errors.append(f"{label}: 课程 id '{course_id}' 在拒绝名单中，禁止随包发布")
        source = doc.get("source")
        source = source if isinstance(source, dict) else {}
        license_id = source.get("licenseId")
        if not isinstance(license_id, str) or not license_id.strip():
            errors.append(
                f"{label}: 缺少 source.licenseId（必须在白名单内：{', '.join(sorted(allowed))}）"
            )
            continue
        if license_id not in allowed:
            errors.append(f"{label}: source.licenseId='{license_id}' 不在白名单内")
            continue
        if license_id == "AUTHORIZED":
            authorization = source.get("authorization")
            if not isinstance(authorization, str) or not authorization.strip():
                errors.append(f"{label}: licenseId=AUTHORIZED 但缺少 source.authorization（授权方/范围/凭证）")
    return scanned, courses, errors


def main() -> int:
    ap = argparse.ArgumentParser(description="校验随 APK 打包的课程包许可证白名单")
    ap.add_argument("--assets-dir", type=Path, default=DEFAULT_ASSETS, help="assets 目录")
    ap.add_argument("--whitelist", type=Path, default=DEFAULT_WHITELIST, help="白名单 JSON")
    ap.add_argument("--apk", type=Path, help="改为校验 APK 内的 assets/*.json")
    args = ap.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        allowed, denied = load_whitelist(args.whitelist)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[失败] 无法读取许可证白名单 {args.whitelist}: {exc}", file=sys.stderr)
        return 2

    if args.apk:
        if not args.apk.is_file():
            print(f"[失败] APK 不存在：{args.apk}", file=sys.stderr)
            return 2
        docs = list(iter_apk_docs(args.apk))
        target = str(args.apk)
    else:
        if not args.assets_dir.is_dir():
            print(f"[提示] assets 目录不存在，视为无内置资产：{args.assets_dir}")
            docs = []
        else:
            docs = list(iter_dir_docs(args.assets_dir))
        target = str(args.assets_dir)

    scanned, courses, errors = check_docs(docs, allowed, denied)
    if errors:
        print(f"[失败] 许可证校验未通过（{target}）：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"[通过] 许可证校验：扫描 {scanned} 个 JSON，其中课程包 {courses} 个，0 违规（{target}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
