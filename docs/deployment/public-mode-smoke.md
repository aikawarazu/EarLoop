# 公网访问模式实测证据

> 自动生成于 2026-12-16 00:22:23，由 `python scripts/public-proxy-smoke.py` 执行。
> 拓扑：`客户端 → 本地反代（注入 X-Forwarded-*）→ Hub 127.0.0.1:31366`，等价于 Cloudflare 命名隧道 / Caddy 反代。

- 结果：**17/17 通过**（全部通过）
- 公网地址：`https://learn.example.com`（模拟）
- 示例课程：`public-smoke`，媒体 `media/sample.wav`
- Hub 启动命令：

```bash
/usr/bin/python3 backend/run.py --data /tmp/earloop-smoke-2qvhdrbd/data --bind 127.0.0.1 --port 31366 --public --public-base-url https://learn.example.com --trust-proxy --token smoke-token-please-rotate --no-mdns --media-ttl 3600 --rate-limit 120 --rate-burst 40
```

| # | 检查项 | 期望 | 实际 | 结论 |
|---|---|---|---|---|
| 1 | 未登录读取课程库 | 401 | 401 | PASS |
| 2 | 健康检查开放并自述公网模式 | 200 + access.mode=public | 200 + access.mode=public | PASS |
| 3 | 令牌换签名 Cookie | 302 + lingua_session | 302 + lingua_session | PASS |
| 4 | Cookie 不是明文令牌 | 不含令牌明文 | 不含 | PASS |
| 5 | 登录后读取课程库 | 200 + 1 门课程 | 200 + 1 门 | PASS |
| 6 | course.json 使用 publicBaseUrl 的签名媒体 | https://learn.example.com/media/public-smoke/…?exp=&sig= | https://learn.example.com/media/public-smoke/media/sample.wav?exp=1797355342&sig=GkDuT8eFwqFMGybAhSQ8WQT5PGNPN0EHJFNZB3fsT-0 | PASS |
| 7 | 签名媒体直取 | 200 + 音频字节 | 200 + 16044 bytes | PASS |
| 8 | 媒体长缓存头 | Cache-Control: immutable | public, max-age=31536000, immutable | PASS |
| 9 | Range 请求返回 206 | 206 + Content-Range bytes 0-99/N | 206 + bytes 0-99/16044 | PASS |
| 10 | If-None-Match 命中 304 | 304 + ETag | 304 + ETag="3eac-18f179e31a2a356e" | PASS |
| 11 | If-Range 不匹配回整包 | 200 + 完整文件 | 200 + 16044 bytes | PASS |
| 12 | 篡改签名被拒 | 403 | 403 | PASS |
| 13 | 签名过期被拒 | 403 | 403 | PASS |
| 14 | 跨站 Origin 写请求被拒 | 403 | 403 | PASS |
| 15 | 同源 Origin 写请求放行 | 200 | 200 | PASS |
| 16 | Studio 公网默认关闭 | 404 | 404 | PASS |
| 17 | 超限返回 429 + Retry-After | 429 + Retry-After | 429 + 1 | PASS |

## 说明

- 401：公网模式下没有登录态时，`/api/v1/library` 与 `/library/*` 一律拒绝；
  `/api/v1/health`、`/web/` 外壳与 `/auth` 保持开放，便于登录页渲染。
- 403：媒体签名被篡改/过期、跨站 Origin 写请求、`/media/` 路径越界都返回 403。
- 206/304：签名媒体支持 Range 与 ETag 条件请求，供移动端拖动进度条与弱网重试。
- 429：按「客户端 IP + 令牌」令牌桶限流，超限带 `Retry-After`。
- Studio：公网模式默认 404，需要 `--enable-studio` 才开放。
