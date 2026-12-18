"""EarLoop 内容无关 CLI：init / config / manifest / check。

本工具只处理结构与校验，不内置、不分发、不推荐任何教材。
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.hub import appconfig, store
from backend.hub.config import Config

EXTRA_MIME = {
    ".lrc": "text/plain",
    ".json": "application/json",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".wav": "audio/wav",
}


def _cfg(args) -> Config:
    data = Path(args.data).resolve() if getattr(args, "data", "") else ROOT / "data"
    return Config(data=data)


def cmd_init(args) -> int:
    target = Path(args.path).resolve() if args.path else ROOT / "lingua.config.json"
    try:
        written = appconfig.write_default(target, force=args.force)
    except FileExistsError:
        print(f"已存在，未覆盖：{target}（需要覆盖请加 --force）", file=sys.stderr)
        return 2
    print(f"已写入 {written}")
    return 0


def cmd_config(args) -> int:
    conf = appconfig.load(args.config, args.profile)
    errors = appconfig.validate(conf)
    if args.json:
        print(json.dumps(conf, ensure_ascii=False, indent=2))
    else:
        print(f"profile    : {conf['profile']}")
        print(f"resourceBase: {conf['site']['resourceBase']}")
        print(f"personalBase: {conf['site']['personalBase']}")
        print("features   : " + ", ".join(f"{k}={v}" for k, v in conf["features"].items()))
    for err in errors:
        print(f"错误：{err}", file=sys.stderr)
    return 1 if errors else 0


def build_manifest(cfg: Config, sid: str, version: str, resource_base: str,
                   namespace: str) -> dict:
    sd = store.series_dir(cfg, sid)
    try:
        series = store.load_series(cfg, sid)
    except FileNotFoundError as exc:
        raise ValueError(f"系列不存在：{sid}") from exc
    resource_base = str(resource_base or "").rstrip("/")
    namespace = str(namespace or "").rstrip("/")
    files = []
    total = 0
    for f in sorted(sd.rglob("*")):
        if not f.is_file() or f.name.endswith(".tmp"):
            continue
        rel = f.relative_to(sd).as_posix()
        size = f.stat().st_size
        total += size
        mime = EXTRA_MIME.get(f.suffix.lower()) or mimetypes.guess_type(rel)[0] or "application/octet-stream"
        files.append({"path": rel, "sha256": store.sha256_file(f), "size": size, "mime": mime})
    source = series.get("source") or {}
    return {
        "schemaVersion": 2,
        "kind": "lingua-resource",
        "id": sid,
        "title": str(series.get("title") or sid),
        "subtitle": str(series.get("subtitle") or ""),
        "unitCount": len(series.get("units") or []),
        "mediaKind": str(series.get("mediaKind") or ""),
        "namespace": namespace,
        "version": version,
        "rev": series.get("rev") or store.series_rev(series),
        "resourceBase": resource_base,
        "license": str(source.get("license") or ""),
        "derivedFrom": None,
        "bytes": total,
        "files": files,
    }


def cmd_manifest(args) -> int:
    cfg = _cfg(args)
    conf = appconfig.load(args.config, args.profile)
    errors = appconfig.validate(conf)
    if errors:
        for err in errors:
            print(f"错误：{err}", file=sys.stderr)
        return 1
    sids = [args.sid] if args.sid else [d.name for d in store.list_series_dirs(cfg)]
    if not sids:
        print("没有可发布的系列（资源库为空）", file=sys.stderr)
        return 1
    out = Path(args.out).resolve() if args.out else ROOT / "dist" / "site"
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    for sid in sids:
        manifest = build_manifest(cfg, sid, args.version,
                                  str(conf["site"]["resourceBase"]),
                                  str(conf["site"]["resourceBase"]))
        target = out / sid / "manifest.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        entries.append({"id": sid, "path": f"{sid}/manifest.json", "version": args.version,
                        "rev": manifest["rev"], "bytes": manifest["bytes"]})
        print(f"已生成 {target}（{len(manifest['files'])} 个文件）")
    index = {"schemaVersion": 1, "kind": "lingua-resource-index", "resources": entries}
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已生成 {out / 'index.json'}")
    return 0


def audio_errors(cfg: Config) -> list[str]:
    """发布红线：裸 MP3 必须有同 stem 的 .exact.m4a，否则禁止发布。"""
    errors: list[str] = []
    for d in store.list_series_dirs(cfg):
        sid = d.name
        series = store.load_series(cfg, sid)
        for u in series.get("units") or []:
            uid = str(u.get("id") or "")
            if not uid:
                continue
            unit = store.load_unit(cfg, sid, uid)
            for track in unit.get("audio") or []:
                url = str(track.get("url") or "")
                if url.lower().endswith(".mp3"):
                    exact = url[:-4] + ".exact.m4a"
                    if not (d / exact).is_file():
                        errors.append(f"{sid}/{uid}: 裸 MP3 且缺少 {exact}")
    return errors


def resource_card_html(manifest: dict, manifest_url: str, study_url: str) -> str:
    """静态资源卡：只展示元信息，不嵌入任何教材内容。"""
    from html import escape
    from urllib.parse import quote
    title = escape(str(manifest.get("title") or manifest.get("id") or ""))
    subtitle = escape(str(manifest.get("subtitle") or ""))
    license_text = escape(str(manifest.get("license") or ""))
    mb = (int(manifest.get("bytes") or 0) / 1048576)
    link = escape(study_url + "?manifest=" + quote(manifest_url, safe=""), quote=True)
    raw = escape(manifest_url, quote=True)
    return (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>资源卡 · " + title + "</title>"
        "<style>body{font-family:system-ui,sans-serif;margin:0;background:#f6f6fb;color:#1c2230}"
        ".card{max-width:640px;margin:48px auto;background:#fff;border-radius:14px;padding:28px;box-shadow:0 8px 28px #0001}"
        ".muted{color:#6b7280;font-size:14px}.row{display:flex;gap:12px;flex-wrap:wrap;margin-top:18px}"
        "a.btn,button{border:0;border-radius:10px;padding:10px 18px;background:#6365DA;color:#fff;text-decoration:none;cursor:pointer;font-size:14px}"
        "button{background:#e8e9f7;color:#3a3f66}code{display:block;word-break:break-all;background:#f3f4f8;padding:10px;border-radius:8px;font-size:12px}"
        "</style></head><body><div class=\"card\"><h1>" + title + "</h1>"
        "<p class=\"muted\">" + subtitle + "</p>"
        "<p class=\"muted\">" + str(manifest.get("unitCount") or 0) + " 期 · "
        + f"{mb:.1f}" + " MB · 版本 " + escape(str(manifest.get("version") or ""))
        + " · rev " + escape(str(manifest.get("rev") or "")) + "</p>"
        + ("<p class=\"muted\">许可：" + license_text + "</p>" if license_text else "")
        + "<div class=\"row\"><a class=\"btn\" href=\"" + link + "\">打开学习</a>"
        "<button type=\"button\" onclick=\"navigator.clipboard&&navigator.clipboard.writeText(document.querySelector('code').textContent)\">复制资源地址</button></div>"
        "<code>" + raw + "</code></div></body></html>"
    )


def cmd_publish(args) -> int:
    cfg = _cfg(args)
    conf = appconfig.load(args.config, args.profile)
    errors = appconfig.validate(conf) + audio_errors(cfg)
    if errors:
        for err in errors:
            print(f"错误：{err}", file=sys.stderr)
        return 1
    rc = cmd_manifest(args)
    if rc:
        return rc
    out = Path(args.out).resolve() if args.out else ROOT / "dist" / "site"
    base = str(conf["site"]["resourceBase"]).rstrip("/")
    entries = json.loads((out / "index.json").read_text(encoding="utf-8"))["resources"]
    for entry in entries:
        manifest = json.loads((out / entry["path"]).read_text(encoding="utf-8"))
        card_dir = out / "p" / entry["id"]
        card_dir.mkdir(parents=True, exist_ok=True)
        manifest_url = base + "/" + entry["path"]
        (card_dir / "index.html").write_text(
            resource_card_html(manifest, manifest_url, base + "/web/"), encoding="utf-8")
        print(f"已生成资源卡 {card_dir / 'index.html'}")
    (out / "_headers").write_text(
        "/index.json\n  Content-Type: application/json\n"
        "/*.json\n  Content-Type: application/json\n"
        "/media/*\n  Cache-Control: public, max-age=31536000, immutable\n"
        "  Accept-Ranges: bytes\n", encoding="utf-8")
    (out / "DEPLOY.txt").write_text(
        "EarLoop 静态资源站发布说明（与内容无关）\n"
        "1. 本目录只含清单与资源卡；媒体请另传对象存储（如 R2），不要放进 Pages\n"
        "   （Cloudflare Pages 单文件上限 25 MiB）。\n"
        "2. 媒体必须使用 .exact.m4a / MP4 / WAV；发布前已强制执行音频校验。\n"
        "3. 对象存储绑定自定义域名并开启 Range / 缓存；manifest 中 resourceBase\n"
        "   必须指向该公开地址。\n"
        "4. 本目录可整目录上传到 Cloudflare Pages 或 GitHub Pages。\n", encoding="utf-8")
    print(f"发布准备完成：{out}（未上传任何文件）")
    return 0


def cmd_check(args) -> int:
    cfg = _cfg(args)
    conf = appconfig.load(args.config, args.profile)
    errors = appconfig.validate(conf) + audio_errors(cfg)
    for err in errors:
        print(f"错误：{err}", file=sys.stderr)
    if not errors:
        print("配置与资源校验通过")
    return 1 if errors else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="EarLoop 内容无关工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="生成默认 lingua.config.json（不覆盖）")
    p.add_argument("--path", default="")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("config", help="查看生效配置")
    p.add_argument("--config", default="")
    p.add_argument("--profile", default="")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_config)

    p = sub.add_parser("manifest", help="生成资源包清单（不复制媒体）")
    p.add_argument("--data", default="")
    p.add_argument("--config", default="")
    p.add_argument("--profile", default="")
    p.add_argument("--sid", default="")
    p.add_argument("--out", default="")
    p.add_argument("--version", default="1.0.0")
    p.set_defaults(fn=cmd_manifest)

    p = sub.add_parser("publish", help="准备静态发布目录（清单 + 资源卡 + 站点配置）")
    p.add_argument("--data", default="")
    p.add_argument("--config", default="")
    p.add_argument("--profile", default="")
    p.add_argument("--sid", default="")
    p.add_argument("--out", default="")
    p.add_argument("--version", default="1.0.0")
    p.set_defaults(fn=cmd_publish)

    p = sub.add_parser("check", help="校验配置与音频精度红线")
    p.add_argument("--data", default="")
    p.add_argument("--config", default="")
    p.add_argument("--profile", default="")
    p.set_defaults(fn=cmd_check)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
