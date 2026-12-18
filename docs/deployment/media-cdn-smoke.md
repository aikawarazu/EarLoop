# 媒体经 CDN 公网播放 · 实测证据

> 自动生成于 2026-12-16 20:50:51，由 `python scripts/media-cdn-smoke.py` 执行。
> 链路：`上传脚本 → 假 S3（校验 SigV4）→ 桶目录 → 模拟 CDN`，`Hub（--public）` 把课程包里的媒体地址指向模拟 CDN。

- 结果：**33/33 通过**（全部通过）
- 示例课程：`cdn-smoke`；CDN 基地址 `http://127.0.0.1:31380/earloop`；对象键前缀 `earloop/`
- 浏览器：/opt/google/chrome/chrome
- 说明：本地模拟，不代表真实 bucket 已上线；真实 bucket 需要凭据后按 `docs/deployment/public-access.md` 的步骤执行。

## 命令

```bash
/usr/bin/python3 backend/run.py --data /tmp/earloop-cdn-4k6bexbt/data --bind 127.0.0.1 --port 31378 --public --public-base-url http://127.0.0.1:31378 --media-public-base-url http://127.0.0.1:31380/earloop/ --token media-smoke-token-not-a-real-secret --no-mdns --media-ttl 3600 --rate-limit 0
/usr/bin/python3 scripts/publish-media.py --data /tmp/earloop-cdn-4k6bexbt/data --course cdn-smoke --media-public-base-url http://127.0.0.1:31380/earloop/ --endpoint http://127.0.0.1:31379 --bucket earloop-media --region us-east-1 --jobs 4 --retries 3
```

| # | 检查项 | 期望 | 实际 | 结论 |
|---|---|---|---|---|
| 1 | 发布脚本上传成功 | 退出码 0 + 至少 4 个对象 | 退出码 0 + 4 个对象 | PASS |
| 2 | 裸 mp3 不外发 | 跳过并在输出里提示 check_audio.py | 已提示 | PASS |
| 3 | 重复发布会跳过（ETag 幂等） | 上传 0 + 跳过 N | 结果：上传 0 · 跳过 4 · 计划 0 · 失败 0 | PASS |
| 4 | Hub 以公网模式启动 | 200 + mode=public | 200 + public | PASS |
| 5 | 令牌换签名 Cookie | 302 + lingua_session | 302 + lingua_session | PASS |
| 6 | 读取课程包 | 200 + units | 200 + 2 期 | PASS |
| 7 | 课程包媒体地址指向 CDN | 全部以 http://127.0.0.1:31380/earloop/ 开头 | 5/5 | PASS |
| 8 | 签名 URL 路径与对象键一一对应 | 路径去掉 / 即对象键，且文件已在桶里 | 错位 0 · 缺失 0 | PASS |
| 9 | CDN 直接取 u001:audio | 200 + 正确类型 + 长缓存 + CORS + ETag | 200 · audio/mp4 · 66841 B | PASS |
| 10 | CDN 直接取 u001:lrc | 200 + 正确类型 + 长缓存 + CORS + ETag | 200 · text/plain; charset=utf-8 · 154 B | PASS |
| 11 | CDN 直接取 u001:subtitle | 200 + 正确类型 + 长缓存 + CORS + ETag | 200 · text/plain; charset=utf-8 · 154 B | PASS |
| 12 | CDN 直接取 u002:poster | 200 + 正确类型 + 长缓存 + CORS + ETag | 200 · image/jpeg · 8092 B | PASS |
| 13 | CDN 直接取 u002:video | 200 + 正确类型 + 长缓存 + CORS + ETag | 200 · video/mp4 · 248601 B | PASS |
| 14 | 音频 Range 206 | 206 + 100B + Content-Range | 206 + 100B + bytes 0-99/66841 | PASS |
| 15 | 音频 HEAD 元信息 | 200 + Content-Length=66841 + Accept-Ranges | 200 + 66841 | PASS |
| 16 | 音频 If-None-Match 304 | 304 | 304 · ETag="345dfa4142caec0fbbc567c8097834f1" | PASS |
| 17 | 视频 Range 206 | 206 + 100B + Content-Range | 206 + 100B + bytes 0-99/248601 | PASS |
| 18 | 视频 HEAD 元信息 | 200 + Content-Length=248601 + Accept-Ranges | 200 + 248601 | PASS |
| 19 | 视频 If-None-Match 304 | 304 | 304 · ETag="0bbeb48fa3c855c259c03a4204f48e19" | PASS |
| 20 | CORS 预检 204 | 204 + Allow-Headers 含 Range | 204 + Range, If-Range, If-None-Match | PASS |
| 21 | 篡改签名被拒 | 403 | 403 | PASS |
| 22 | 过期签名被拒 | 403 | 403 | PASS |
| 23 | /index.json 收录课程且 course 路径可达 | 200 + 含课程 + course.json 200 | 200 + 含 + 可达 | PASS |
| 24 | /api/v1/library 返回课程 | 200 + 含课程 | 200 + 含 | PASS |
| 25 | 页面加载测试页 | probe 返回结果 | ok | PASS |
| 26 | 视频可解码 | readyState≥2 + 有画面尺寸 | readyState=4 · 320x180 | PASS |
| 27 | 视频播放推进 | > 0.3s | 0.661419s | PASS |
| 28 | 视频拖动到 4s | ≈ 4.0s | 4.000806s | PASS |
| 29 | 音频可解码 | 时长 ≈ 8s | 8s | PASS |
| 30 | 音频播放推进 | > 0.3s | 0.616646s | PASS |
| 31 | 音频拖动到 5s | ≈ 5.0s | 5s | PASS |
| 32 | 跨域 Range fetch 可读 | 206 + 100B + Content-Range（CORS 暴露） | 206 + 100B + bytes 0-99/248601 | PASS |
| 33 | 播放无媒体错误 | 无 error | 无 | PASS |

## 这条链路固定下来的约定

1. **对象键 = 签名 URL 路径去掉开头的 `/`**。Hub 生成 `<媒体基地址>/media/<sid>/<rel>?exp=&sig=`，上传脚本写 `media/<sid>/<rel>`；基地址带路径前缀时两边都带同一前缀。
2. 键里的中文与空格按 UTF-8 百分号编码一次；S3 的规范 URI 与浏览器看到的路径是同一份编码，不允许二次编码。
3. CDN 必须支持 `Range`（206）、`HEAD`、`ETag`/`If-None-Match`（304），并回 `Access-Control-Allow-Origin` 与 `Access-Control-Expose-Headers: Content-Range, ETag`。
4. 签名过期或篡改一律 403：本模拟器在边缘按 Hub 的规则校验；只做静态回源的真实 CDN 由 Hub 回源时校验，安全模型不变。
