#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EarLoop Android 打包投放的唯一固定入口。

用法（在仓库根目录）：
    python pack-app.py --notes "本次更新说明"
    python pack-app.py --notes "本次更新说明" --version-name 1.6.0
    python pack-app.py --notes "..." --no-hub-check   # 仅离线调试时用

固定执行以下步骤，任何一步失败立即退出：
  1. 读取当前「Hub 正在投放」的版本（release/version.json，回退 output-metadata.json）
  2. 校验随包课程资产许可证白名单（源码侧，见 scripts/check_asset_licenses.py）
  3. versionCode = 投放版本 + 1；versionName 默认 patch + 1；写回 build.gradle.kts
  4. gradlew assembleRelease testReleaseUnitTest -PupdateNotes=...
  5. 校验 APK 内 assets/*.json 的许可证白名单（成品侧）
  6. 用 Python 重算 APK 的 sha256/size，按 UTF-8 重写 version.json（中文说明不会丢）
  7. 本地校验：APK 存在、元数据与 APK 逐项一致、版本号严格递增
  8. 查询 Hub /api/app/version，确认投放版本已生效（Hub 每次请求都读文件，无需重启）

绝不允许「源码改了但安装包没更新」再次发生。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO = Path(__file__).resolve().parent
ANDROID = REPO / "lingua-android"
GRADLE_FILE = ANDROID / "app" / "build.gradle.kts"
RELEASE = ANDROID / "app" / "build" / "outputs" / "apk" / "release"
APK = RELEASE / "app-release.apk"
META = RELEASE / "version.json"
OUTPUT_META = RELEASE / "output-metadata.json"
HUB_URLS = (
    "http://127.0.0.1:31366/api/app/version",
    "http://langsync.local:31366/api/app/version",
)


def fail(msg: str) -> None:
    print(f"\n[失败] {msg}", file=sys.stderr)
    raise SystemExit(2)


def step(n: int, msg: str) -> None:
    print(f"\n[{n}/8] {msg}", flush=True)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_gradle_version() -> tuple[int, str]:
    text = GRADLE_FILE.read_text("utf-8")
    code = re.search(r"\bversionCode\s*=\s*(\d+)", text)
    name = re.search(r'\bversionName\s*=\s*"([^"]+)"', text)
    if not code or not name:
        fail(f"无法从 {GRADLE_FILE} 解析 versionCode/versionName")
    return int(code.group(1)), name.group(1)


def read_served_version() -> tuple[int, str, str]:
    """返回 Hub 当前实际投放的版本；没有元数据时回退到构建产物/build.gradle。"""
    if META.is_file():
        try:
            data = json.loads(META.read_text("utf-8"))
            code = int(data["versionCode"])
            name = str(data["versionName"])
            return code, name, str(META.relative_to(REPO))
        except (KeyError, ValueError, TypeError, json.JSONDecodeError) as exc:
            print(f"[提示] version.json 无法解析（{exc}），尝试 output-metadata.json")
    if OUTPUT_META.is_file():
        try:
            elements = json.loads(OUTPUT_META.read_text("utf-8")).get("elements") or []
            code = int(elements[0]["versionCode"])
            name = str(elements[0].get("versionName") or code)
            return code, name, str(OUTPUT_META.relative_to(REPO))
        except (KeyError, IndexError, ValueError, TypeError, json.JSONDecodeError) as exc:
            print(f"[提示] output-metadata.json 无法解析（{exc}），回退 build.gradle.kts")
    code, name = read_gradle_version()
    return code, name, str(GRADLE_FILE.relative_to(REPO))


def bump_version_name(name: str) -> str:
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)(.*)$", name)
    if not m:
        return name
    return f"{m.group(1)}.{m.group(2)}.{int(m.group(3)) + 1}{m.group(4)}"


def write_gradle_version(code: int, name: str) -> None:
    text = GRADLE_FILE.read_text("utf-8")
    text, n1 = re.subn(r"(\bversionCode\s*=\s*)\d+", rf"\g<1>{code}", text, count=1)
    text, n2 = re.subn(
        r'(\bversionName\s*=\s*")[^"]+(")', rf"\g<1>{name}\g<2>", text, count=1
    )
    if n1 != 1 or n2 != 1:
        fail(f"写回版本号失败：versionCode 命中 {n1} 次，versionName 命中 {n2} 次")
    GRADLE_FILE.write_text(text, encoding="utf-8")


def write_meta(code: int, name: str, notes: str) -> dict:
    payload = {
        "schemaVersion": 1,
        "kind": "lingua-app-update",
        "packageName": "com.lingua.app",
        "versionCode": code,
        "versionName": name,
        "apk": APK.name,
        "size": APK.stat().st_size,
        "sha256": sha256_file(APK),
        "notes": notes,
        "mandatory": False,
    }
    META.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return payload


def verify_local(code: int, name: str, notes: str) -> dict:
    if not APK.is_file():
        fail(f"APK 不存在：{APK}")
    if not META.is_file():
        fail(f"version.json 不存在：{META}")
    try:
        data = json.loads(META.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        fail(f"version.json 不是合法 JSON：{exc}")
    checks = (
        ("versionCode", data.get("versionCode"), code),
        ("versionName", data.get("versionName"), name),
        ("notes", data.get("notes"), notes),
        ("apk", data.get("apk"), APK.name),
        ("size", data.get("size"), APK.stat().st_size),
        ("sha256", data.get("sha256"), sha256_file(APK)),
    )
    for field, actual, expected in checks:
        if actual != expected:
            fail(f"version.json 的 {field} 不一致：实际 {actual!r}，应为 {expected!r}")
        print(f"    OK {field} = {actual}")
    if int(data["versionCode"]) <= 0:
        fail("versionCode 非法")
    return data


def check_hub(expected_code: int) -> None:
    errors = []
    for url in HUB_URLS:
        try:
            with urllib.request.urlopen(url, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"{url}: {exc}")
            continue
        served = data.get("versionCode")
        if served != expected_code:
            fail(
                f"Hub 仍投放 versionCode={served}（期望 {expected_code}）。"
                f"检查 Hub 的 --app 目录是否指向 {RELEASE}，以及 assembleRelease 是否成功。"
            )
        print(f"    OK Hub {url} 返回 versionCode={served}, versionName={data.get('versionName')}")
        return
    print("[警告] 无法连接 Hub，跳过线上校验（构建产物已就绪）。")
    for err in errors:
        print(f"    {err}")
    print("    启动 Hub 后无需重启即可生效；请手动复查 /api/app/version。")


def check_asset_licenses(apk: Path | None = None) -> None:
    """只允许公共领域或已授权内容随包发布；源码与成品各校验一次。"""
    cmd = [sys.executable, str(REPO / "scripts" / "check_asset_licenses.py")]
    if apk is not None:
        cmd += ["--apk", str(apk)]
    proc = subprocess.run(cmd, cwd=REPO, check=False)
    if proc.returncode != 0:
        fail(f"许可证白名单校验未通过（退出码 {proc.returncode}），未投放新版本")


def main() -> None:
    ap = argparse.ArgumentParser(description="EarLoop Android 打包投放唯一入口")
    ap.add_argument("--notes", required=True, help="更新说明，会写进 version.json 并展示给用户")
    ap.add_argument("--version-name", help="覆盖 versionName；默认在当前投放版本上递增 patch")
    ap.add_argument(
        "--no-hub-check", action="store_true", help="仅离线调试时跳过 Hub 线上校验"
    )
    args = ap.parse_args()
    notes = args.notes.strip()
    if not notes:
        fail("--notes 不能为空：每次发版必须写明更新内容")

    step(1, "读取当前 Hub 投放版本")
    served_code, served_name, source = read_served_version()
    gradle_code, gradle_name = read_gradle_version()
    print(f"    投放版本: versionCode={served_code}, versionName={served_name}（来源 {source}）")
    print(f"    工程版本: versionCode={gradle_code}, versionName={gradle_name}")

    new_code = served_code + 1
    new_name = args.version_name.strip() if args.version_name else bump_version_name(served_name)
    if new_code <= served_code:
        fail("versionCode 没有递增")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9A-Za-z.-]+)*", new_name):
        fail(f"versionName 格式不合法：{new_name}")

    step(2, "校验随包课程资产许可证白名单（源码侧）")
    check_asset_licenses()

    step(3, f"提升版本为 versionCode={new_code}, versionName={new_name} 并写回 build.gradle.kts")
    write_gradle_version(new_code, new_name)

    step(4, "执行 gradlew assembleRelease testReleaseUnitTest")
    if os.name == "nt":
        gradlew = ANDROID / "gradlew.bat"
    else:
        gradlew = ANDROID / "gradlew"
    if not gradlew.is_file():
        fail(f"找不到 Gradle 包装器：{gradlew}")
    proc = subprocess.run(
        [str(gradlew), "assembleRelease", "testReleaseUnitTest", f"-PupdateNotes={notes}"],
        cwd=ANDROID,
        check=False,
    )
    if proc.returncode != 0:
        fail(f"Gradle 构建失败（退出码 {proc.returncode}），未投放新版本")

    step(5, "校验 APK 内资产许可证白名单（成品侧）")
    check_asset_licenses(APK)

    step(6, "按实际 APK 重算 sha256/size，UTF-8 重写 version.json")
    meta = write_meta(new_code, new_name, notes)
    print(f"    sha256 = {meta['sha256']}")
    print(f"    size   = {meta['size']}")

    step(7, "本地一致性校验")
    verify_local(new_code, new_name, notes)

    step(8, "查询 Hub /api/app/version 确认投放")
    if args.no_hub_check:
        print("    [跳过] --no-hub-check")
    else:
        check_hub(new_code)

    print(
        f"""
打包投放完成：{new_name} (versionCode {new_code})
请向用户说明：
1. 手机完全退出 EarLoop 再打开（或在「关于」页点检查更新），应弹出 {new_name} 更新。
2. 若未弹出，用手机浏览器打开 http://langsync.local:31366/app/app-release.apk 手动覆盖安装（数据保留）。
"""
    )


if __name__ == "__main__":
    main()
