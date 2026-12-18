"""AI 文本解析：调用本地 OpenAI 兼容服务，对字幕句子做清洗、纠错、重新分段。

只用标准库，不引入第三方依赖。配置存在程序目录的 ai_config.json，
提示词内置默认值，可在界面里改，改完存回配置文件。

两种模式：
  fix   逐句修正：句数、时间轴完全不动，只清洗文字、纠错、补译。
  reseg 重新分段：模型按语义重排断句，时间按字符权重在原有区间内重新分配。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from lrcstudio import APP_ROOT

from .lrc import Sentence, clean_text

ROOT = APP_ROOT
CONFIG_FILE = ROOT / "ai_config.json"


def local_base_url() -> str:
    """本地网关地址只从环境变量读取，不写进仓库（可在 .env 中配置）。"""
    return str(os.environ.get("LINGUA_AI_BASE_URL") or "").strip().rstrip("/")


# 默认走火山方舟 Agent Plan；本地网关保留在服务商列表里，但不再作为默认。
DEFAULT_PROVIDER = "ark-plan"
DEFAULT_MODEL = "deepseek-v4.1-flash"
# 火山方舟 Agent Plan：专属 OpenAI 兼容地址， chat 路径是 /chat/completions（不带 /v1）
ARK_PLAN_BASE_URL = "https://ark.cn-beijing.volces.com/api/plan/v3"
ARK_PLAN_MODELS = ("deepseek-v4.1-flash", "deepseek-v4.1-flash-economy")
DEFAULT_BATCH = 2000
ARK_FIX_BATCH = 2000
DEFAULT_TIMEOUT = 3600
MAX_TOKENS = 8192
# 去广告默认剪掉的类型；selfpromo 也默认包含（自家课程/视频/速查表推广）
DEFAULT_ADS_KINDS = ("sponsor", "promo", "selfpromo", "intro", "outro", "ad")

# 用户口头简称 → 服务上的真实模型名
MODEL_ALIASES = {
    "dsv4flash": "deepseek-v4.1-flash",
    "dsv4": "deepseek-v4.1-flash",
    "dsv41": "deepseek-v4.1-flash",
    "dsv41flash": "deepseek-v4.1-flash",
    "dsv4pro": "deepseek-v4-pro",
    # 免费模型不会出现在 /v1/models 列表里，必须按别名直接放行
    "hy4flashfree": "hy4flash-free",
    "hy4flash": "hy4flash-free",
    "hy4": "hy4flash-free",
    # 火山方舟 Agent Plan 的模型不走 /v1/models 模糊匹配，登记后原样放行
    "arkdsv4flash": "deepseek-v4.1-flash",
    "arkdsv41economy": "deepseek-v4.1-flash-economy",
    "dsv4economy": "deepseek-v4.1-flash-economy",
}

PROMPT_FIX = """你是一名专业的字幕编辑，负责把语音识别出来的逐句文本整理成可直接发布的双语字幕。

对输入的每一句，依次做四件事：
1. 清洗：删除 uh、um、you know、I mean 这类口头禅和无意义重复；删除 ASR 幻觉、以及重复出现的整句。
   如果整句都是非语音标注（如 [Music]、[Applause]、[Laughter]），把 en 和 zh 都返回空字符串，程序会自动删除该句。
2. 纠错：修正拼写错误、大小写、标点；改正常见的同音误识（如 there/their、could of/could have）；数字统一写成阿拉伯数字；保留专有名词和人名的正确写法。
3. 补译：中文为空时，给出准确、口语化、与英文一一对应的中文；中文已有但与英文明显不符时，按英文修正。
4. 保真：不合并、不拆分句子，不增删意思，不润色改写，不添加原文没有的信息。

硬性要求：
- 输出句数必须与输入完全相同，每句的 i 原样带回。
- 只输出 JSON 数组，不要 Markdown 代码块，不要任何解释文字。
- 格式：[{"i":0,"en":"清洗后的英文","zh":"中文"}]"""

PROMPT_RESEG = """你是一名专业的字幕断句编辑，负责把一整段歌词或台词整理成适合逐行显示的字幕。

依次完成：
1. 清洗：删除口头禅、语气词、无意义重复、ASR 幻觉和 [Music] 这类非语音标注。
2. 纠错：修正拼写、大小写、标点，数字统一为阿拉伯数字，保留专有名词。
3. 分段：按语义完整性和自然停顿断句。英文一行 4-14 个单词，中文一行 6-24 字；每个段落是一个完整意群，不要从一句话中间硬切；段落之间不要重复。
4. 补译：每段配一句准确、口语化的中文译文。

硬性要求：
- 只输出 JSON 数组，不要 Markdown 代码块，不要任何解释文字。
- 格式：[{"en":"英文","zh":"中文"}]"""

PROMPT_MERGE = """你是字幕句子合并编辑。输入是 ASR 切开的相邻字幕行，每行有全局索引 i。
只判断哪些相邻行原本属于同一个完整句子或不可拆分的意群，禁止改写、删除、拆分、补充文字，禁止调整顺序。
只输出 JSON 数组，每个元素是一个连续整数索引数组；所有索引必须按原顺序恰好覆盖一次。
例如：[[0,1,2],[3],[4,5]]。不要输出 Markdown 或解释。"""

PROMPT_CHAPTERS = """你是长课程章节编辑。输入是带全局索引 i、起止秒数的连续字幕行。
请把整课按语义话题划成若干大章，每章约 {minutes} 分钟：优先在话题、场景、论证阶段转折处切；没有明显转折时按时间就近切。章节要足够大，不要逐句切碎。
只输出 JSON 数组，每个元素 {"label":"简洁中文章标题","start":起始句号,"end":结束句号（不含）}。
所有索引必须按原顺序恰好覆盖一次，从 0 到末尾；不要改写文本，不要输出 Markdown 或解释。"""

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
_MODELS_CACHE = {"at": 0.0, "url": "", "key": "", "models": []}

# 两档分片：(每批句数, 每批字符数)。切到 40k 更稳，80k 请求更少。
CHUNK_TIERS = {"80k": (2000, 80000), "40k": (1000, 40000)}


def chunk_params(cfg: dict) -> tuple[int, int]:
    tier = str((cfg or {}).get("chunkTier") or "80k").strip().lower()
    return CHUNK_TIERS.get(tier, CHUNK_TIERS["80k"])


def with_context(system: str, rows, start: int, end: int, context_chars: int) -> str:
    """把当前块前后的句子塞进 system，明确标注为只读上下文，不污染输出 JSON。"""
    context_chars = max(0, int(context_chars or 0))
    if context_chars <= 0 or not rows:
        return system
    before: list[str] = []
    used = 0
    i = start - 1
    while i >= 0 and used < context_chars:
        line = f"[{i}] {(rows[i].en or '').strip()} || {(rows[i].zh or '').strip()}\n"
        before.append(line)
        used += len(line)
        i -= 1
    after: list[str] = []
    used = 0
    j = end
    while j < len(rows) and used < context_chars:
        line = f"[{j}] {(rows[j].en or '').strip()} || {(rows[j].zh or '').strip()}\n"
        after.append(line)
        used += len(line)
        j += 1
    if not before and not after:
        return system
    parts = [str(system or "").rstrip(),
             "【全局上下文：以下句子仅供理解前后文，绝对不要处理、改写、输出或计入结果】"]
    if before:
        parts.append("【上文】\n" + "".join(reversed(before)).rstrip())
    if after:
        parts.append("【下文】\n" + "".join(after).rstrip())
    return "\n".join(parts)


# ---------------------------------------------------------------- 配置

def default_config() -> dict:
    return {
        "baseUrl": ARK_PLAN_BASE_URL,
        "model": DEFAULT_MODEL,
        "apiKey": "",
        "provider": DEFAULT_PROVIDER,
        "providers": {
            "local": {
                "label": "本地网关",
                "baseUrl": local_base_url(),
                "apiKey": "",
                "models": ["hy4flash-free", "deepseek-v4.1-flash",
                           "deepseek-v4-pro"],
            },
            "ark-plan": {
                "label": "火山方舟 Agent Plan",
                "baseUrl": ARK_PLAN_BASE_URL,
                "apiKey": "",
                "models": list(ARK_PLAN_MODELS),
            },
        },
        "mode": "fix",
        "promptFix": PROMPT_FIX,
        "promptReseg": PROMPT_RESEG,
        "batchSize": DEFAULT_BATCH,
        "temperature": 0.2,
        "timeout": DEFAULT_TIMEOUT,
        "maxTokens": 393216,
        "reasoningEffort": "max",
        "thinking": "enabled",
        "chunkTier": "80k",
        "contextChars": 80000,
        "orchestrator": True,
        "genStrategy": "global_plan",
        "genLevel": "ALL",
        "genBatchPages": 4,
        "genConcurrency": 2,
        "genChunkSentences": 2000,
        "genChunkChars": 80000,
        "chapterMinutes": 5,
        "genWorkerModel": "deepseek-v4.1-flash",
        "genReviewModel": "deepseek-v4.1-flash",
        "adsKinds": list(DEFAULT_ADS_KINDS),
    }


def load_config() -> dict:
    cfg = default_config()
    if CONFIG_FILE.is_file():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            raw = None
        if isinstance(raw, dict):
            for key, default in cfg.items():
                if key not in raw:
                    continue
                val = raw[key]
                if val is None:
                    continue
                if isinstance(default, str) and not str(val).strip():
                    continue  # 空提示词一律退回内置默认，避免把功能弄哑
                if key == "providers" and isinstance(val, dict) and isinstance(default, dict):
                    # 逐项合并：旧版写出的配置可能丢掉 apiKey/models，不能把这些弄丢
                    merged = {}
                    for pid, builtin in default.items():
                        item = dict(builtin)
                        for k, v in (val.get(pid) or {}).items():
                            if v is not None and v != "":
                                item[k] = v
                        merged[pid] = item
                    for pid, extra in val.items():
                        if pid not in merged:
                            merged[pid] = extra
                    cfg[key] = merged
                    continue
                cfg[key] = val
    env_base = local_base_url()
    if env_base:
        providers = cfg.get("providers")
        if not isinstance(providers, dict):
            providers = {}
            cfg["providers"] = providers
        local = providers.get("local")
        if not isinstance(local, dict):
            local = {"label": "本地网关", "baseUrl": "", "apiKey": "",
                     "models": ["hy4flash-free", "deepseek-v4.1-flash",
                                "deepseek-v4-pro"]}
            providers["local"] = local
        local["baseUrl"] = env_base
        if str(cfg.get("provider") or "").strip() == "local":
            cfg["baseUrl"] = env_base
    return cfg


def save_config(patch: dict) -> dict:
    cfg = load_config()
    patch = patch or {}
    # 切换服务商：把该服务商的地址 / Key / 默认模型一次性带入当前配置
    provider = str(patch.get("provider") or "").strip()
    profile = (cfg.get("providers") or {}).get(provider) or {}
    if profile:
        cfg["provider"] = provider
        if not str(patch.get("baseUrl") or "").strip():
            cfg["baseUrl"] = profile.get("baseUrl") or local_base_url()
        if patch.get("apiKey") is None:
            cfg["apiKey"] = str(profile.get("apiKey") or "")
        if not str(patch.get("model") or "").strip():
            models = profile.get("models") or []
            cfg["model"] = models[0] if models else DEFAULT_MODEL
    for key, val in patch.items():
        if key in cfg and val is not None:
            if key == "providers" and isinstance(val, dict):
                merged = dict(cfg.get("providers") or {})
                for pid, prof in val.items():
                    if isinstance(prof, dict):
                        merged[pid] = dict(merged.get(pid) or {}, **prof)
                    else:
                        merged[pid] = prof
                cfg[key] = merged
            else:
                cfg[key] = val
    try:
        cfg["batchSize"] = max(1, min(2000, int(cfg.get("batchSize") or DEFAULT_BATCH)))
    except (TypeError, ValueError):
        cfg["batchSize"] = DEFAULT_BATCH
    try:
        cfg["timeout"] = max(10, min(3600, int(cfg.get("timeout") or DEFAULT_TIMEOUT)))
    except (TypeError, ValueError):
        cfg["timeout"] = DEFAULT_TIMEOUT
    try:
        cfg["temperature"] = max(0.0, min(1.5, float(cfg.get("temperature") or 0.2)))
    except (TypeError, ValueError):
        cfg["temperature"] = 0.2
    cfg["baseUrl"] = (str(cfg.get("baseUrl") or local_base_url())).strip().rstrip("/")
    cfg["model"] = (str(cfg.get("model") or DEFAULT_MODEL)).strip()
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def reset_prompts() -> dict:
    return save_config({"promptFix": PROMPT_FIX, "promptReseg": PROMPT_RESEG})


# ---------------------------------------------------------------- HTTP

def _headers(cfg: dict) -> dict:
    head = {"Content-Type": "application/json", "Accept": "application/json"}
    key = str(cfg.get("apiKey") or "").strip()
    if key:
        head["Authorization"] = "Bearer " + key
    return head


def _base_of(url: str) -> str:
    m = re.match(r"^(https?://[^/]+)", url or "")
    return m.group(1) if m else (url or "")


def _pretty_error(raw: str) -> str:
    """把服务返回的 error 对象摘出来，别把整段 JSON 甩给用户。"""
    text = (raw or "").strip()
    try:
        data = json.loads(text)
    except Exception:
        return text[:200]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or text)[:200]
    if isinstance(err, str):
        return err[:200]
    return text[:200]


def _request(url: str, cfg: dict, payload: dict | None, timeout: int) -> dict:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=_headers(cfg),
                                 method="GET" if data is None else "POST")
    base = _base_of(url)
    body = ""
    for attempt in range(len(NETWORK_BACKOFF) + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as exc:
            detail = _pretty_error(exc.read().decode("utf-8", "replace"))
            if exc.code in (401, 403):
                raise RuntimeError("认证失败：API Key 不对或没有权限") from None
            if exc.code == 404:
                raise RuntimeError(f"服务返回 404：{base} 上没有这个接口，检查地址结尾要不要 /v1") from None
            if exc.code in (400, 422):
                known = _MODELS_CACHE.get("models") or []
                hint = f"。可用模型：{', '.join(known[:10])}" if known else ""
                raise RuntimeError(f"服务返回 {exc.code}：{detail}{hint}") from None
            raise RuntimeError(f"服务返回 {exc.code}：{detail}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt < len(NETWORK_BACKOFF):
                time.sleep(NETWORK_BACKOFF[attempt])
                continue
            reason = str(getattr(exc, "reason", exc))
            low = reason.lower()
            if "refused" in low or "10061" in low:
                raise RuntimeError(f"连不上 {base}：服务没在运行，或者端口不对") from None
            if "timed out" in low or "timeout" in low:
                raise RuntimeError(f"连接 {base} 超时：地址能通但没有响应") from None
            if "getaddrinfo" in low or "name or service" in low:
                raise RuntimeError(f"解析不了主机名：{base}") from None
            raise RuntimeError(f"连不上 {base}：{reason}") from None
    try:
        return json.loads(body)
    except Exception:
        raise RuntimeError(f"服务返回的不是 JSON：{body[:200]}") from None


def api_path(base_url: str, name: str) -> str:
    """不同服务端的 OpenAI 兼容路径不同：/v3 结尾直接接 /chat/completions，其余按 /v1/... 拼接。"""
    base = (base_url or local_base_url()).strip().rstrip("/")
    return (base if re.search(r"/v\d+$", base) else base + "/v1") + "/" + name


def list_models(base_url: str, api_key: str = "", force: bool = False) -> list[str]:
    url = api_path(base_url, "models")
    now = time.time()
    if (not force and _MODELS_CACHE["url"] == url
            and _MODELS_CACHE.get("key") == api_key
            and now - _MODELS_CACHE["at"] < 60):
        return list(_MODELS_CACHE["models"])
    models: list[str] = []
    try:
        data = _request(url, {"apiKey": api_key}, None, 15)
        for item in data.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))
    except Exception:
        models = []
    _MODELS_CACHE.update({"at": now, "url": url, "key": api_key, "models": models})
    return list(models)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _is_subsequence(short: str, long: str) -> bool:
    if not short:
        return False
    it = iter(long)
    return all(ch in it for ch in short)


def resolve_model(cfg: dict) -> str:
    """把用户填的简称对上服务里的真实模型名；对不上就原样返回，让服务自己报错。"""
    name = str(cfg.get("model") or DEFAULT_MODEL).strip()
    alias = MODEL_ALIASES.get(_norm(name))
    if alias:
        name = alias
    if name in MODEL_ALIASES.values():
        # 显式登记的模型（如 hy4flash-free）可能不出现 /v1/models 里，
        # 这里直接放行，别让模糊匹配改成别的模型。
        return name
    models = list_models(str(cfg.get("baseUrl") or local_base_url()), str(cfg.get("apiKey") or ""))
    if not models:
        return name
    if name in models:
        return name
    target = _norm(name)
    for m in models:
        if _norm(m) == target:
            return m
    guesses = [m for m in models if _is_subsequence(target, _norm(m))]
    if guesses:
        guesses.sort(key=lambda m: (len(_norm(m)), m))
        return guesses[0]
    return name


def chat_messages(cfg: dict, messages: list[dict], timeout: int | None = None) -> str:
    url = api_path(str(cfg.get("baseUrl") or local_base_url()), "chat/completions")
    limit = int(timeout or cfg.get("timeout") or DEFAULT_TIMEOUT)
    model = resolve_model(cfg)
    # 不再用 /v1/models 的结果硬拦：hy4flash-free 这类免费模型不会出现在列表里，
    # 只要服务端认这个模型名就能用；真不存在时服务端会返回 400，错误信息里带可用列表。
    is_ark = "ark.cn-beijing.volces.com" in str(cfg.get("baseUrl") or "").lower()
    payload = {
        "model": model,
        "messages": messages,
        "temperature": float(cfg.get("temperature") or 0.2),
        "max_tokens": max(int(cfg.get("maxTokens") or MAX_TOKENS),
                          393216 if is_ark else 0),
        "stream": False,
    }
    if is_ark:
        # 火山方舟 Chat Completions 把思考开关和推理强度放在顶层参数里。
        payload["thinking"] = {"type": str(cfg.get("thinking") or "enabled")}
        payload["reasoning_effort"] = str(cfg.get("reasoningEffort") or "max")
    data = _request(url, cfg, payload, limit)
    try:
        choice = data["choices"][0]
        message = choice.get("message") or {}
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("服务返回格式不认识：" + json.dumps(data, ensure_ascii=False)[:300]) from None
    content = str(message.get("content") or "").strip()
    if not content:
        reason = choice.get("finish_reason")
        if reason == "length":
            raise RuntimeError("模型输出被截断，把批次调小再试")
        thinking = str(message.get("reasoning_content") or "").strip()
        if thinking:
            raise RuntimeError(
                f"模型只输出了思考过程（finish_reason={reason}），没有给出正文；"
                "请把批次调小或换一个非推理模型")
        raise RuntimeError(f"模型没有返回内容（finish_reason={reason}）")
    _MODELS_CACHE["at"] = time.time()  # 一次成功调用就说明地址和模型是通的
    return content


def chat(cfg: dict, system: str, user: str, timeout: int | None = None) -> str:
    return chat_messages(cfg, [{"role": "system", "content": system},
                               {"role": "user", "content": user}], timeout)


# ---------------------------------------------------------------- JSON 容错

def extract_json_array(text: str) -> list:
    raw = (text or "").strip()
    fenced = _FENCE.search(raw)
    if fenced:
        raw = fenced.group(1).strip()
    start, end = raw.find("["), raw.rfind("]")
    if start >= 0 and end > start:
        raw = raw[start:end + 1]
    try:
        data = json.loads(raw)
    except Exception:
        # 模型输出被 max_tokens 截断时，尽量保留已完整生成的数组元素
        decoder = json.JSONDecoder()
        cursor = raw.find("[")
        s = raw[cursor + 1:] if cursor >= 0 else raw
        pos = 0
        rows = []
        while pos < len(s):
            while pos < len(s) and s[pos] in " \n\r\t,":
                pos += 1
            if pos >= len(s) or s[pos] != "{":
                break
            try:
                obj, pos = decoder.raw_decode(s, pos)
            except ValueError:
                break
            rows.append(obj)
        if not rows:
            for line in (text or "").splitlines():
                line = line.strip().rstrip(",")
                if line.startswith("{") and line.endswith("}"):
                    try:
                        rows.append(json.loads(line))
                    except Exception:
                        pass
        if rows:
            return rows
        raise RuntimeError("模型返回的不是 JSON：" + (text or "")[:200].replace("\n", " ")) from None
    if isinstance(data, dict):
        for key in ("items", "sentences", "data", "result", "lines"):
            if isinstance(data.get(key), list):
                return data[key]
        return [data]
    if not isinstance(data, list):
        raise RuntimeError("模型返回的不是数组")
    return data


def _text_of(item: dict) -> tuple[str, str]:
    en = clean_text(str(item.get("en") or item.get("text") or item.get("english") or ""))
    zh = clean_text(str(item.get("zh") or item.get("cn") or item.get("chinese") or ""))
    return en, zh


def _group_chunks(rows: list[Sentence], chunk_sentences: int, chunk_chars: int,
                  overlap: int):
    total = len(rows)
    start = 0
    overlap = max(1, int(overlap or 0))
    while start < total:
        end = start
        size = 0
        while end < total and end - start < chunk_sentences:
            length = len(rows[end].en) + len(rows[end].zh) + 8
            if end > start and size + length > chunk_chars:
                break
            size += length
            end += 1
        if end <= start:
            end = start + 1
        yield start, end
        if end >= total:
            break
        start = max(start + 1, end - overlap)


# 连接失败/读超时不代表请求一定失败，按 1/2/4/8/16 秒退避重试。
NETWORK_BACKOFF = (1, 2, 4, 8, 16)


def _is_truncation_error(exc: Exception) -> bool:
    text = str(exc)
    return ("输出被截断" in text or "finish_reason=length" in text
            or "只输出了思考过程" in text or "未完整覆盖字幕" in text)


def _shrink_plan(chunk_sentences: int, chunk_chars: int) -> list[tuple[int, int]]:
    """截断后逐档减半输入，最多 5 档；输入变小，批次自然变多。"""
    plan: list[tuple[int, int]] = []
    cs, cc = chunk_sentences, chunk_chars
    for _ in range(5):
        plan.append((cs, cc))
        if cs <= 2 or cc <= 200:
            break
        cs = max(2, cs // 2)
        cc = max(200, cc // 2)
    return plan


def _run_chunked(rows, cfg, system, chunk_sentences, chunk_chars, overlap,
                 consume, *, on_progress=None, cancel=None) -> list:
    """按块调用并校验模型输出；某一块截断时整轮改用更小的块重试。"""
    plan = _shrink_plan(chunk_sentences, chunk_chars)
    context_chars = int(cfg.get("contextChars") or 0)
    last: RuntimeError | None = None
    for attempt, (cs, cc) in enumerate(plan):
        chunks = list(_group_chunks(rows, cs, cc, overlap))
        results: list = []
        try:
            for number, (start, end) in enumerate(chunks, 1):
                if cancel is not None and cancel.is_set():
                    raise RuntimeError("已取消")
                note = f"第 {number} / {len(chunks)} 段"
                if attempt:
                    note += f"（缩小重试 {attempt}）"
                if on_progress:
                    on_progress((number - 1) / len(chunks) * 100, note)
                chunk_system = with_context(system, rows, start, end, context_chars)
                items = extract_json_array(
                    chat(cfg, chunk_system, _group_payload(rows, start, end)))
                results.append(consume(start, end, items))
            return results
        except RuntimeError as exc:
            last = exc
            if not _is_truncation_error(exc) or attempt >= len(plan) - 1:
                raise
    raise last  # type: ignore[misc]


def _group_payload(rows: list[Sentence], start: int, end: int) -> str:
    payload = [
        {"i": i, "en": rows[i].en, "zh": rows[i].zh,
         "start": rows[i].start, "end": rows[i].end}
        for i in range(start, end)
    ]
    return json.dumps(payload, ensure_ascii=False)


def _parse_merge_groups(items, start: int, end: int) -> list[list[int]]:
    groups: list[list[int]] = []
    for item in items:
        if isinstance(item, dict):
            try:
                first, last = int(item.get("start")), int(item.get("end"))
            except (TypeError, ValueError):
                raise RuntimeError("模型返回了无效的合并范围") from None
            if last <= first:
                raise RuntimeError("模型返回了空的合并范围")
            group = list(range(first, last))
        elif isinstance(item, list) and item:
            try:
                group = [int(x) for x in item]
            except (TypeError, ValueError):
                raise RuntimeError("模型返回了无效的合并索引") from None
        else:
            raise RuntimeError("模型返回了无效的合并分组")
        if group[0] < start or group[-1] >= end:
            raise RuntimeError("模型返回的合并索引超出当前范围")
        if any(b != a + 1 for a, b in zip(group, group[1:])):
            raise RuntimeError("模型返回的合并分组不连续")
        groups.append(group)
    flat = [i for group in groups for i in group]
    if flat != list(range(start, end)):
        raise RuntimeError("模型返回的合并分组未完整覆盖字幕")
    return groups


def _join_group_text(values, *, chinese: bool = False) -> str:
    parts = [str(value or "").strip() for value in values]
    parts = [value for value in parts if value]
    if not parts:
        return ""
    if chinese:
        return "".join(parts)
    out = parts[0]
    for value in parts[1:]:
        out = out + value if out.endswith("-") else out + " " + value
    return out


def merge_sentences(sentences: list[Sentence], cfg: dict, *, on_progress=None,
                    cancel=None, chunk_sentences: int | None = None,
                    chunk_chars: int | None = None, overlap: int = 12) -> dict:
    rows = [Sentence(s.start, s.end, s.en, s.zh) for s in sentences if not s.is_empty()]
    if not rows:
        raise RuntimeError("没有句子可合并")
    tier_seg, tier_chars = chunk_params(cfg)
    chunk_sentences = max(2, int(chunk_sentences if chunk_sentences is not None else tier_seg))
    chunk_chars = max(200, int(chunk_chars if chunk_chars is not None else tier_chars))
    system = str(cfg.get("promptMerge") or PROMPT_MERGE)

    def consume(start: int, end: int, items) -> list[list[int]]:
        return _parse_merge_groups(items, start, end)

    results = _run_chunked(rows, cfg, system, chunk_sentences, chunk_chars,
                           overlap, consume, on_progress=on_progress, cancel=cancel)
    edges: set[tuple[int, int]] = set()
    for groups in results:
        for group in groups:
            edges.update(zip(group, group[1:]))
    groups: list[list[int]] = []
    current = [0]
    for index in range(1, len(rows)):
        if (index - 1, index) in edges:
            current.append(index)
        else:
            groups.append(current)
            current = [index]
    groups.append(current)
    merged: list[Sentence] = []
    for group in groups:
        part = [rows[index] for index in group]
        merged.append(Sentence(
            part[0].start, part[-1].end,
            _join_group_text([s.en for s in part]),
            _join_group_text([s.zh for s in part], chinese=True),
        ))
    if on_progress:
        on_progress(100, "完成")
    return {
        "mode": "merge",
        "groups": groups,
        "sentences": [s.to_dict() for s in merged],
        "before": len(rows),
        "after": len(merged),
        "merged": len(rows) - len(merged),
        "model": resolve_model(cfg),
    }


def chapter_sentences(sentences: list[Sentence], cfg: dict, *, on_progress=None,
                      cancel=None, chunk_sentences: int | None = None,
                      chunk_chars: int | None = None, overlap: int = 1) -> dict:
    """按语义把整课划成约 chapterMinutes 一分钟的大章，并给每章起标题。"""
    rows = [Sentence(s.start, s.end, s.en, s.zh) for s in sentences if not s.is_empty()]
    if not rows:
        raise RuntimeError("没有句子可生成章节")
    tier_seg, tier_chars = chunk_params(cfg)
    chunk_sentences = max(2, int(chunk_sentences if chunk_sentences is not None else tier_seg))
    chunk_chars = max(200, int(chunk_chars if chunk_chars is not None else tier_chars))
    try:
        minutes = max(1, min(60, int(cfg.get("chapterMinutes") or 5)))
    except (TypeError, ValueError):
        minutes = 5
    template = str(cfg.get("promptChapters") or PROMPT_CHAPTERS)
    system = template.replace("{minutes}", str(minutes))

    def consume(start: int, end: int, items) -> list[dict]:
        chapters: list[dict] = []
        cursor = start
        for item in items:
            if not isinstance(item, dict):
                raise RuntimeError("模型返回了无效的章节")
            try:
                first, last = int(item.get("start")), int(item.get("end"))
            except (TypeError, ValueError):
                raise RuntimeError("模型返回了无效的章节索引") from None
            label = str(item.get("label") or "").strip()[:60]
            if last <= first or first != cursor or last > end or not label:
                raise RuntimeError("模型返回的章节范围无效")
            chapters.append({"label": label, "start": first, "end": last})
            cursor = last
        if cursor != end:
            raise RuntimeError("模型返回的章节未完整覆盖字幕")
        return chapters

    results = _run_chunked(rows, cfg, system, chunk_sentences, chunk_chars,
                           overlap, consume, on_progress=on_progress, cancel=cancel)
    labels: dict[int, str] = {}
    boundaries: set[int] = {0, len(rows)}
    for chunk_results in results:
        for chapter in chunk_results:
            boundaries.add(chapter["start"])
            boundaries.add(chapter["end"])
            labels.setdefault(chapter["start"], chapter["label"])
    ordered = sorted(boundaries)
    chapters: list[dict] = []
    for number, (first, last) in enumerate(zip(ordered, ordered[1:]), 1):
        if last <= first:
            continue
        chapters.append({"label": labels.get(first) or f"第 {number} 章",
                         "start": first, "end": last})
    if on_progress:
        on_progress(100, "完成")
    return {
        "mode": "chapters",
        "chapters": chapters,
        "before": len(rows),
        "after": len(chapters),
        "targetMinutes": minutes,
        "model": resolve_model(cfg),
    }


# ---------------------------------------------------------------- 主流程

def _redistribute(new_rows: list[Sentence], old_rows: list[Sentence]) -> list[Sentence]:
    """把新句子按字符权重铺回原时间区间；没有任何时间信息时按 2 秒递增。"""
    t0 = min(s.start for s in old_rows)
    t1 = max(s.end for s in old_rows)
    span = max(0.0, t1 - t0)
    if span <= 0.05:
        cur = max(0.0, t0)
        for row in new_rows:
            row.start, row.end = round(cur, 3), round(cur + 2.0, 3)
            cur += 2.0
        return new_rows
    weights = [max(1.0, len(s.en) * 1.0 + len(s.zh) * 0.7) for s in new_rows]
    total = sum(weights)
    cur = t0
    for row, weight in zip(new_rows, weights):
        row.start = round(cur, 3)
        cur += span * weight / total
        row.end = round(cur, 3)
    new_rows[-1].end = round(t1, 3)
    for i, row in enumerate(new_rows):
        if row.end <= row.start + 0.05:
            row.end = round(row.start + 0.05, 3)
        if i + 1 < len(new_rows) and row.end > new_rows[i + 1].start:
            row.end = new_rows[i + 1].start
    return new_rows


def _chunks_by_chars(rows: list[Sentence], limit: int = 3000) -> list[list[str]]:
    chunks: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for row in rows:
        line = row.en.strip()
        if row.zh.strip():
            line = f"{line} | {row.zh.strip()}" if line else row.zh.strip()
        if not line:
            continue
        cur.append(line)
        size += len(line)
        if size >= limit:
            chunks.append(cur)
            cur, size = [], 0
    if cur:
        chunks.append(cur)
    return chunks


def process(sentences: list[Sentence], cfg: dict, mode: str = "fix",
            on_progress=None, cancel=None, *, allow_drop: bool = True) -> dict:
    mode = "reseg" if str(mode).lower() == "reseg" else "fix"
    # 复制一份再改，解析失败时调用方手里的句子不受影响。
    # fix 模式保留空句，避免模型/解析阶段的空行导致句数变化；reseg 模式仍忽略空句。
    source = list(sentences or ())
    if mode == "reseg":
        source = [s for s in source if not s.is_empty()]
    rows = [Sentence(s.start, s.end, s.en, s.zh) for s in source]
    if not rows:
        raise RuntimeError("没有句子可解析")
    system = str(cfg.get("promptReseg" if mode == "reseg" else "promptFix")
                 or (PROMPT_RESEG if mode == "reseg" else PROMPT_FIX))
    try:
        batch = max(1, min(2000, int(cfg.get("batchSize") or DEFAULT_BATCH)))
    except (TypeError, ValueError):
        batch = DEFAULT_BATCH
    if "ark.cn-beijing.volces.com" in str(cfg.get("baseUrl") or "").lower():
        batch = min(batch, ARK_FIX_BATCH)

    def progress(value, note=""):
        if on_progress:
            on_progress(max(0.0, min(100.0, value)), note)

    if mode == "fix":
        total = len(rows)
        groups = max(1, (total + batch - 1) // batch)
        changed = 0
        dropped: set[int] = set()
        missing: set[int] = set()
        duplicates: set[int] = set()

        def fix_batch(start: int, size: int, depth: int = 0) -> None:
            nonlocal changed
            part = rows[start:start + size]
            payload = [{"i": start + k, "en": x.en, "zh": x.zh}
                       for k, x in enumerate(part)]
            chunk_system = with_context(system, rows, start, start + size,
                                        int(cfg.get("contextChars") or 0))
            got = extract_json_array(
                chat(cfg, chunk_system, json.dumps(payload, ensure_ascii=False)))
            seen: dict[int, dict] = {}
            for item in got:
                if not isinstance(item, dict):
                    continue
                try:
                    idx = int(item.get("i"))
                except (TypeError, ValueError):
                    continue
                if not start <= idx < start + size:
                    continue
                if idx in seen:
                    duplicates.add(idx)
                    continue
                seen[idx] = item
            absent = {i for i in range(start, start + size) if i not in seen}
            if absent and size > 1 and depth < 2:
                mid = size // 2
                fix_batch(start, mid, depth + 1)
                if size - mid:
                    fix_batch(start + mid, size - mid, depth + 1)
                return
            missing.update(absent)
            for idx, item in seen.items():
                en, zh = _text_of(item)
                if not (en or zh):
                    if allow_drop:
                        dropped.add(idx)  # 独立纠错流程仍允许删除非语音标注
                        changed += 1
                    continue
                if en == rows[idx].en and zh == rows[idx].zh:
                    continue
                rows[idx].en, rows[idx].zh = en, zh
                changed += 1

        for n, start in enumerate(range(0, total, batch), 1):
            if cancel is not None and cancel.is_set():
                raise RuntimeError("已取消")
            progress((n - 1) / groups * 100, f"第 {n} / {groups} 批")
            fix_batch(start, min(batch, total - start))
        out = [s for i, s in enumerate(rows) if i not in dropped]
        progress(100, "完成")
        return {
            "mode": mode,
            "sentences": [s.to_dict() for s in out],
            "before": total,
            "after": len(out),
            "changed": changed,
            "dropped": len(dropped),
            "missing": len(missing),
            "duplicates": len(duplicates),
            "droppedIndices": sorted(dropped),
            "missingIndices": sorted(missing),
            "duplicateIndices": sorted(duplicates),
            "model": resolve_model(cfg),
        }

    chunks = _chunks_by_chars(rows)
    collected: list[Sentence] = []
    for n, chunk in enumerate(chunks, 1):
        if cancel is not None and cancel.is_set():
            raise RuntimeError("已取消")
        progress((n - 1) / max(1, len(chunks)) * 100, f"第 {n} / {len(chunks)} 段")
        got = extract_json_array(chat(cfg, system, "\n".join(chunk)))
        for item in got:
            if not isinstance(item, dict):
                continue
            en, zh = _text_of(item)
            if en or zh:
                collected.append(Sentence(0.0, 0.0, en, zh))
    if not collected:
        raise RuntimeError("模型没有返回可用的句子")
    merged: list[Sentence] = []
    for row in collected:  # 跨批次去重：相邻完全相同的句子只留一句
        if merged and merged[-1].en == row.en and merged[-1].zh == row.zh:
            continue
        merged.append(row)
    out = _redistribute(merged, rows)
    progress(100, "完成")
    return {
        "mode": mode,
        "sentences": [s.to_dict() for s in out],
        "before": len(rows),
        "after": len(out),
        "changed": len(out),
        "model": resolve_model(cfg),
    }


def test_connection(cfg: dict) -> dict:
    """探一次模型列表，再发一句最小请求，确认模型真的能出话。"""
    cfg = dict(cfg or {})
    url = str(cfg.get("baseUrl") or local_base_url()).strip().rstrip("/")
    models = list_models(url, str(cfg.get("apiKey") or ""), force=True)
    reply = chat(cfg, "你是连通性测试助手，回答极简。", "只回复两个字：可用",
                 timeout=min(60, int(cfg.get("timeout") or DEFAULT_TIMEOUT)))
    return {
        "ok": True,
        "baseUrl": url,
        "model": resolve_model(cfg),
        "models": models,
        "reply": reply.strip()[:40],
    }
