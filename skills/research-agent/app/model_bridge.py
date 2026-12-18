#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模型桥接层（零依赖）。

让科研智能体可以"真正调用大模型做判断"，而不是只靠关键词规则。
支持两类后端：

1. OpenAI 兼容 API（通义/DeepSeek/智谱/Moonshot/SiliconFlow/本地 vLLM/中转 等）
   POST {base_url}/chat/completions, Authorization: Bearer {api_key}
   例：base_url = https://api.deepseek.com/v1, model = deepseek-chat
2. Ollama 本地模型（原生 /api/chat）

配置存于 data/model.json：
    {"backend": "auto|openai|ollama|none",
     "base_url": "", "api_key": "", "model": ""}

backend=auto 时：优先用已保存的 openai 配置；否则自动探测本机 Ollama/LM Studio；
都没有 → none（AI 功能禁用，但规则引擎照常工作）。

隐私说明：选择 openai 类远端后端会把问题文本（含画像资料）发送到该服务；
本地 ollama 则完全不出本机。调用方应在界面上向用户披露这一点。
"""

import json
import os
import time
import urllib.request
import urllib.error

_DATA_DIR = (os.environ.get("POXIAO_DATA_DIR") or os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")))  # 云沙箱部署时指向项目外持久目录，避免每次发布覆盖运行数据
_MODEL_FILE = os.path.join(_DATA_DIR, "model.json")
_TIMEOUT = 90  # AI 判断允许长一点

# 预设后端：默认腾讯混元（OpenAI 兼容接口，需自备 API Key；新用户通常有免费额度）
PRESETS = {
    "hunyuan": {"label": "腾讯混元（默认 · 免费额度）", "backend": "openai",
                "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
                "model": "hunyuan-turbos-latest"},
    "deepseek": {"label": "DeepSeek", "backend": "openai",
                 "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat"},
    "ollama": {"label": "本地 Ollama", "backend": "ollama",
               "base_url": "http://127.0.0.1:11434", "model": "qwen2.5:7b"},
    # 以下为有免费额度/免费模型的 OpenAI 兼容端点，注册后领 Key 即可
    "siliconflow": {"label": "SiliconFlow（Qwen 免费模型）", "backend": "openai",
                    "base_url": "https://api.siliconflow.cn/v1",
                    "model": "Qwen/Qwen2.5-7B-Instruct"},
    "zhipu": {"label": "智谱 GLM（Flash 免费）", "backend": "openai",
              "base_url": "https://open.bigmodel.cn/api/paas/v4",
              "model": "glm-4-flash"},
    "modelscope": {"label": "魔搭 ModelScope（每日免费额度）", "backend": "openai",
                   "base_url": "https://api-inference.modelscope.cn/v1",
                   "model": "Qwen/Qwen2.5-7B-Instruct"},
    "custom": {"label": "自定义 OpenAI 兼容", "backend": "openai", "base_url": "", "model": ""},
}


# ---------------------------------------------------------------- 配置读写
def _default_cfg():
    # 默认即混元：base_url/模型预置好，用户只需在设置里填 API Key
    p = PRESETS["hunyuan"]
    return {"preset": "hunyuan", "backend": p["backend"],
            "base_url": p["base_url"], "api_key": "", "model": p["model"],
            "profiles": [], "active_id": "", "fallback_id": "", "degrade": {}}


def _write_raw(cfg):
    os.makedirs(_DATA_DIR, exist_ok=True)
    tmp = _MODEL_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _MODEL_FILE)


def load_cfg():
    if os.path.isfile(_MODEL_FILE):
        try:
            with open(_MODEL_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            d = _default_cfg()
            d.update({k: v for k, v in cfg.items() if k in d})
            profiles = d.get("profiles") or []
            if profiles:
                aid = d.get("active_id") or profiles[0].get("id") or ""
                cur = next((p for p in profiles if p.get("id") == aid), profiles[0])
                d.update({k: cur.get(k, "") for k in
                          ("backend", "base_url", "api_key", "model")})
                d["preset"] = cur.get("preset") or "custom"
                d["active_id"] = cur.get("id") or ""
                return d
            # 旧版单槽配置 → 一次性迁移为档案（有内容才迁，空默认不迁）
            if d.get("api_key") or (d.get("base_url") and d.get("model")):
                prof = {"id": "p%d" % int(time.time() * 1000),
                        "name": PRESETS.get(d.get("preset"), {}).get("label", "默认配置"),
                        "preset": d.get("preset") or "custom",
                        "backend": d.get("backend") or "openai",
                        "base_url": d.get("base_url") or "",
                        "api_key": d.get("api_key") or "",
                        "model": d.get("model") or ""}
                d["profiles"] = [prof]
                d["active_id"] = prof["id"]
                try:
                    _write_raw(d)
                except Exception:
                    pass
            return d
        except Exception:
            pass
    return _default_cfg()


def apply_preset(name):
    """切到某个预设：返回该预设对应的 base_url/model（不落盘，由 save_cfg 落盘）。"""
    p = PRESETS.get(name)
    if not p:
        return {}
    return {"preset": name, "backend": p["backend"],
            "base_url": p["base_url"], "model": p["model"]}


def _read_raw():
    if os.path.isfile(_MODEL_FILE):
        try:
            with open(_MODEL_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def cfg_for_preset(name):
    """按预设或**已保存配置**派生一份临时配置（不落盘）。name 支持：
    - ""（空）→ None：用全局配置
    - 预设名（如 deepseek）：沿用已存 Key，切 base_url/model/backend
    - "profile:<id>" 或直接给配置 id：整套使用该已保存配置（Key/base_url/model）"""
    if not name:
        return None
    name = str(name).strip()
    if name.startswith("profile:"):
        name = name.split(":", 1)[1]
    if name in PRESETS:
        cfg = load_cfg()
        cfg.update(apply_preset(name))
        return cfg
    for p in (_read_raw().get("profiles") or []):
        if p.get("id") == name:
            cfg = load_cfg()
            for k in ("backend", "base_url", "api_key", "model"):
                if p.get(k):
                    cfg[k] = p[k]
            cfg["preset"] = p.get("preset") or "custom"
            cfg["profile_name"] = p.get("name") or ""
            return cfg
    return None


def save_cfg(cfg):
    cur = load_cfg()
    preset = (cfg.get("preset") or "").strip()
    if preset and preset in PRESETS:
        # 切预设时，未手填的字段用预设值补全（api_key 由用户自己填）
        cur.update(apply_preset(preset))
    for k in ("backend", "base_url", "api_key", "model", "preset"):
        if cfg.get(k) not in (None, ""):
            cur[k] = str(cfg[k]).strip()
    # 写回当前激活档案（profiles 为空则创建首个），并同步平铺镜像
    profiles = list(cur.get("profiles") or [])
    aid = cur.get("active_id") or ""
    prof = next((p for p in profiles if p.get("id") == aid), None)
    if prof is None:
        prof = {"id": "p%d" % int(time.time() * 1000),
                "name": PRESETS.get(cur.get("preset"), {}).get("label", "配置 1")}
        profiles.append(prof)
        cur["active_id"] = prof["id"]
    for k in ("preset", "backend", "base_url", "api_key", "model"):
        if cur.get(k) not in (None, ""):
            prof[k] = cur[k]
    prof["name"] = prof.get("name") or (cfg.get("name") or PRESETS.get(cur.get("preset"), {}).get("label", "配置"))
    _write_raw({**cur, "profiles": profiles, "active_id": cur.get("active_id") or ""})
    return load_cfg()


# ---------------------------------------------------------------- 多配置档案
def _profile_id():
    return "p%d" % int(time.time() * 1000)


def list_profiles():
    cfg = load_cfg()
    out = []
    for p in (cfg.get("profiles") or []):
        out.append({**p, "key_tail": ("…" + p["api_key"][-4:]) if p.get("api_key") else "",
                    "active": p.get("id") == cfg.get("active_id")})
    return out, cfg.get("active_id") or ""


def upsert_profile(data):
    """按名称保存配置档案：同名覆盖，否则新建并激活。"""
    name = (data.get("name") or "").strip()
    if not name:
        return False, "请先填写配置名称"
    cur = load_cfg()
    profiles = list(cur.get("profiles") or [])
    prof = next((p for p in profiles if (p.get("name") or "") == name), None)
    if prof is None:
        prof = {"id": _profile_id(), "name": name}
        profiles.append(prof)
    for k in ("preset", "backend", "base_url", "api_key", "model"):
        v = (data.get(k) or "").strip() if isinstance(data.get(k), str) else data.get(k)
        if v not in (None, ""):
            prof[k] = v
    prof.setdefault("backend", "openai")
    cur["profiles"] = profiles
    cur["active_id"] = prof["id"]
    _write_raw(cur)
    return True, load_cfg()


def del_profile(pid):
    cur = load_cfg()
    profiles = [p for p in (cur.get("profiles") or []) if p.get("id") != pid]
    if len(profiles) == len(cur.get("profiles") or []):
        return False, "配置不存在"
    cur["profiles"] = profiles
    if cur.get("active_id") == pid:
        cur["active_id"] = profiles[0]["id"] if profiles else ""
    _write_raw(cur)
    return True, load_cfg()


def activate_profile(pid):
    cur = load_cfg()
    if not any(p.get("id") == pid for p in (cur.get("profiles") or [])):
        return False, "配置不存在"
    cur["active_id"] = pid
    # 用户手动切换 → 视为主动选择，清除自动降级标记
    if cur.get("degrade"):
        cur.pop("degrade", None)
    _write_raw(cur)
    return True, load_cfg()


# ------------------------------------------------- 额度耗尽自动降级
# 目标：主模型（如 GLM-4-Flash 免费档）每日额度用完后，自动切到备用模型（如 qwen3:8b）
# 继续把任务跑完，而不是直接失败。切回由用户手动操作，或次日首次调用时自动尝试恢复。
DEGRADE_HINTS = ("429", "限流", "rate limit", "额度", "余额", "quota", "insufficient",
                 "capacity", "exceed", "balance", "欠费", "arrear", "次数已用完", "已达上限")


def is_quota_error(msg):
    """判断错误信息是否属于"额度/限流耗尽"类（可触发降级）。"""
    m = (msg or "").lower()
    return any(h.lower() in m for h in DEGRADE_HINTS)


def _cfg_of_profile(raw, pid):
    for p in (raw.get("profiles") or []):
        if p.get("id") == pid:
            cfg = load_cfg()
            for k in ("backend", "base_url", "api_key", "model"):
                if p.get(k):
                    cfg[k] = p[k]
            cfg["preset"] = p.get("preset") or "custom"
            cfg["profile_name"] = p.get("name") or ""
            return cfg
    return None


def set_fallback(pid):
    """设置自动降级目标档案（pid 为空则取消降级）。"""
    cur = load_cfg()
    if pid and not any(p.get("id") == pid for p in (cur.get("profiles") or [])):
        return False, "配置不存在"
    cur["fallback_id"] = pid or ""
    _write_raw(cur)
    return True, load_cfg()


def degrade_info():
    """给前端展示的降级状态。"""
    raw = _read_raw()
    fid = raw.get("fallback_id") or ""
    dg = raw.get("degrade") or {}
    name = ""
    for p in (raw.get("profiles") or []):
        if p.get("id") == fid:
            name = p.get("name") or ""
    return {"fallback_id": fid, "fallback_name": name,
            "degraded": bool(dg), "degrade": dg}


def degrade_now(reason=""):
    """把激活档案切到降级目标，并记录本次降级。返回 (ok, info)。"""
    raw = _read_raw()
    fid = raw.get("fallback_id") or ""
    cur_id = raw.get("active_id") or ""
    if not fid or fid == cur_id:
        return False, {"msg": "未配置降级模型或当前已在降级模型"}
    cfg = _cfg_of_profile(raw, fid)
    if not cfg:
        return False, {"msg": "降级模型档案已不存在"}
    raw["active_id"] = fid
    raw["degrade"] = {"from_id": cur_id, "to_id": fid,
                      "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                      "reason": (reason or "")[:200]}
    _write_raw(raw)
    return True, {"from_id": cur_id, "to_id": fid,
                  "profile": cfg.get("profile_name") or cfg.get("model"), "cfg": cfg}


def restore_if_new_day():
    """若发生过自动降级，且已跨天（主模型额度通常按自然日重置），
    则在下次调用前自动把激活档案切回原主模型，尝试恢复。返回是否恢复。"""
    try:
        raw = _read_raw()
        dg = raw.get("degrade") or {}
        if not dg:
            return False
        from_id = dg.get("from_id") or ""
        # 只有"主模型降到备用"这种降级才值得尝试恢复（from 必须存在且不同于 fallback）
        if not from_id or from_id == (raw.get("fallback_id") or ""):
            return False
        if (dg.get("at") or "")[:10] == time.strftime("%Y-%m-%d"):
            return False  # 同一天内不反复恢复，避免死循环
        if not any(p.get("id") == from_id for p in (raw.get("profiles") or [])):
            return False
        raw["active_id"] = from_id
        raw.pop("degrade", None)
        _write_raw(raw)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 探测
def _probe(url, timeout=1.5):
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def probe_ollama():
    return _probe("http://127.0.0.1:11434/api/tags")


def probe_lmstudio():
    return _probe("http://127.0.0.1:1234/v1/models")


def resolve(cfg=None):
    """返回实际生效的后端：{"backend","base_url","api_key","model","reason"}"""
    cfg = cfg or load_cfg()
    backend = cfg.get("backend", "auto")
    if backend == "auto":
        if cfg.get("api_key") or cfg.get("base_url"):
            return {"backend": "openai", "base_url": cfg.get("base_url", ""),
                    "api_key": cfg.get("api_key", ""), "model": cfg.get("model", ""),
                    "reason": "使用已保存的 OpenAI 兼容配置"}
        if probe_ollama():
            return {"backend": "ollama", "base_url": "http://127.0.0.1:11434",
                    "api_key": "", "model": cfg.get("model") or "", "reason": "检测到本地 Ollama"}
        if probe_lmstudio():
            return {"backend": "openai", "base_url": "http://127.0.0.1:1234/v1",
                    "api_key": "", "model": cfg.get("model") or "", "reason": "检测到本地 LM Studio"}
        return {"backend": "none", "reason": "未配置 API 也未检测到本地模型"}
    return {"backend": backend, "base_url": cfg.get("base_url", ""),
            "api_key": cfg.get("api_key", ""), "model": cfg.get("model", ""),
            "reason": "手动指定 %s" % backend}


def mark_ok(model_name=""):
    """记录一次成功调用（供界面显示"已验证可用"）。"""
    try:
        cur = load_cfg()
        cur["last_ok"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if model_name:
            cur["last_ok_model"] = model_name
        cur["last_error"] = ""
        _write_cfg(cur)
    except Exception:
        pass
    return True


def mark_error(msg):
    try:
        cur = load_cfg()
        cur["last_error"] = "%s（%s）" % (msg, time.strftime("%Y-%m-%d %H:%M:%S"))
        _write_cfg(cur)
    except Exception:
        pass
    return True


def _write_cfg(cur):
    os.makedirs(_DATA_DIR, exist_ok=True)
    with open(_MODEL_FILE, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=1)


def status():
    """给前端的模型可用性状态。"""
    cfg = load_cfg()
    preset = cfg.get("preset", "")

    cfg = load_cfg()
    preset = cfg.get("preset", "")
    _prof = next((p for p in (cfg.get("profiles") or []) if p.get("id") == cfg.get("active_id")), None)

    def _base():
        return {"preset": preset, "backend_cfg": cfg.get("backend", ""),
                "base_url": cfg.get("base_url", ""), "model": cfg.get("model", ""),
                "has_key": bool(cfg.get("api_key")),
                # 界面"当前已保存模型"指示所需字段
                "preset_label": PRESETS.get(preset, {}).get("label", preset or "自定义"),
                "profile_name": (_prof or {}).get("name", ""),
                "n_profiles": len(cfg.get("profiles") or []),
                "key_tail": ("…" + cfg["api_key"][-4:]) if cfg.get("api_key") else "",
                "last_ok": cfg.get("last_ok", ""),
                "last_ok_model": cfg.get("last_ok_model", ""),
                "last_error": cfg.get("last_error", "")}

    r = resolve(cfg)
    ok = r["backend"] in ("openai", "ollama")
    if not ok:
        d = _base()
        d.update({"ok": False, "backend": "none",
                  "reason": r.get("reason", "模型未配置") + "。去「设置 → 模型设置」选预设（默认腾讯混元）并填入 OpenAI 兼容 API 或安装 Ollama。",
                  "tips": ["openai 兼容：选预设后填 api_key + 模型名（base_url 自动填好）",
                           "本地：安装 Ollama 后运行 `ollama pull qwen2.5:7b`，切到「本地 Ollama」预设即可免 Key"]})
        return d
    if r["backend"] == "openai" and (not r.get("base_url") or not r.get("model")):
        d = _base()
        d.update({"ok": False, "backend": "openai",
                  "reason": "OpenAI 兼容配置不完整：需要 base_url + model（本地网关可不填 api_key）。",
                  "tips": []})
        return d
    if r["backend"] == "openai" and not r.get("api_key"):
        local = ("127.0.0.1" in (r.get("base_url") or "")) or ("localhost" in (r.get("base_url") or ""))
        if not local:
            d = _base()
            d.update({"ok": False, "backend": "openai",
                      "reason": "模型后端已就绪（%s），但还没填 API Key。去「设置 → 模型设置」粘贴 Key 后点测试连接。"
                                % PRESETS.get(preset, {}).get("label", r.get("base_url", "")),
                      "tips": ["腾讯混元：控制台 → API Key 管理 → 创建，新用户通常有免费额度",
                               "本地 Ollama：安装后 `ollama pull qwen2.5:7b`，切到「本地 Ollama」预设即可免 Key"]})
            return d
    d = _base()
    d.update({"ok": True, "backend": r["backend"], "model": r.get("model") or "（自动）",
              "reason": r.get("reason", "")})
    return d


# ---------------------------------------------------------------- 调用
def _make_opener(use_proxy):
    """use_proxy=False 时构造"忽略一切代理配置"的直连 opener。

    必要性：本进程可能从带 HTTP_PROXY/HTTPS_PROXY 的会话里启动（如被其他工具拉起），
    urllib 默认会读环境变量与注册表代理；若本地代理（如 127.0.0.1:7877）未运行，
    就会报 WinError 10061 连接被拒，表现为"模型连不上"。
    """
    if use_proxy:
        return urllib.request.build_opener()
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(url, payload, headers=None, timeout=_TIMEOUT):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    last_err = None
    # 先直连；直连不通且确实配置了代理时，再走代理重试（兼容需要代理访问境外端点的场景）
    for use_proxy in (False, True):
        try:
            with _make_opener(use_proxy).open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError) as e:
            last_err = e
            if use_proxy or not urllib.request.getproxies():
                break
    raise last_err


def _http_get_json(url, headers=None, timeout=20):
    """GET 一个 JSON 接口（同样默认直连、失败且有代理时再走代理）。"""
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", "DawnResearchAgent/1.0 (+https://github.com/B-Dawn)")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    last_err = None
    for use_proxy in (False, True):
        try:
            with _make_opener(use_proxy).open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError) as e:
            last_err = e
            if use_proxy or not urllib.request.getproxies():
                break
    raise last_err


def _friendly_http_error(code, raw):
    """把网关返回的错误体翻译成用户能看懂的中文提示。"""
    msg_zh, msg_en, rtype = "", "", ""
    try:
        o = json.loads(raw)
        err = o.get("error") or o
        msg_zh = err.get("message_zh") or ""
        msg_en = err.get("message") or ""
        rtype = err.get("type") or ""
        rid = err.get("request_id") or o.get("request_id") or ""
    except Exception:
        rid = ""
    if code == 429:
        base = "模型服务繁忙或已达容量上限（429 限流）"
    elif code == 401:
        base = "API Key 无效或未授权（401），请检查设置里的 Key"
    elif code == 403:
        base = "无权限访问该模型（403），可能 Key 未开通此模型"
    elif code == 404:
        base = "接口或模型不存在（404），请检查 Base URL 与模型名"
    elif code in (500, 502, 503, 504):
        base = "模型服务端故障（%s），稍后重试" % code
    else:
        base = "模型 API HTTP %s" % code
    extra = msg_zh or msg_en
    if extra:
        base += "：" + extra[:200]
    if rtype and "rate_limit" in rtype and "限流" not in base:
        base += "（限流）"
    if rid:
        base += "  [request_id: %s]" % rid
    return base


def _chat_once(messages, cfg=None, max_tokens=1200, temperature=0.4, timeout=_TIMEOUT):
    """单次调用（不含降级逻辑）。"""
    r = resolve(cfg)
    if r["backend"] == "none":
        raise RuntimeError("模型不可用：" + r.get("reason", ""))
    if r["backend"] == "ollama":
        payload = {"model": r.get("model") or "llama3", "messages": messages,
                   "stream": False, "options": {"temperature": temperature,
                                                "num_predict": max_tokens}}
        try:
            out = _http_json(r["base_url"] + "/api/chat", payload)
            mark_ok(r.get("model") or "")
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8")[:200]
            except Exception:
                pass
            raise RuntimeError("Ollama HTTP %s：%s（模型是否已 `ollama pull %s`？）"
                               % (e.code, detail or e.reason, r.get("model") or "llama3"))
        except (urllib.error.URLError, OSError) as e:
            raise RuntimeError("无法连接 Ollama（%s）：请确认已启动 `ollama serve`" % e)
        text = (out.get("message") or {}).get("content", "").strip()
        if not text and out.get("error"):
            raise RuntimeError("Ollama 返回错误：%s" % out["error"])
        return text
    # openai 兼容
    url = r["base_url"].rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    headers = {"Authorization": "Bearer " + (r.get("api_key") or "")}
    payload = {"model": r.get("model"), "messages": messages,
               "temperature": temperature, "max_tokens": max_tokens}
    # 429/503 属瞬时限流，自动退避重试（共 3 次尝试：0s / 2s / 6s 后）
    out, last = None, None
    for attempt, wait in enumerate((0, 2, 6)):
        if wait:
            time.sleep(wait)
        try:
            out = _http_json(url, payload, headers=headers, timeout=timeout)
            mark_ok(r.get("model") or "")
            break
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and attempt < 2:
                last = e
                continue
            # 非重试类错误（401/403/404/4xx/5xx）→ 直接翻译成中文提示
            detail = ""
            try:
                detail = e.read().decode("utf-8", "ignore")[:600]
            except Exception:
                pass
            raise RuntimeError(_friendly_http_error(e.code, detail or str(e.reason)))
        except (urllib.error.URLError, OSError) as e:
            raise RuntimeError("无法连接模型服务：%s（请检查 Base URL 与网络）" % e)
    if out is None:
        if isinstance(last, urllib.error.HTTPError):
            detail = ""
            try:
                detail = last.read().decode("utf-8", "ignore")[:600]
            except Exception:
                pass
            raise RuntimeError(_friendly_http_error(last.code, detail or str(last.reason)))
        raise last
    try:
        ch = out.get("choices")
        if not ch:
            # 限流、余额不足、模型名错误等情况不会带 choices，直接暴露后端给的原因
            raise RuntimeError("模型返回异常：%s"
                               % (out.get("error", {}).get("message")
                                  or out.get("message") or json.dumps(out, ensure_ascii=False)[:200]))
        return ((ch[0].get("message") or {}).get("content") or "").strip()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "ignore")[:600]
        except Exception:
            pass
        raise RuntimeError(_friendly_http_error(e.code, detail or str(e.reason)))
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError("无法连接模型服务：%s" % e)


def chat(messages, cfg=None, max_tokens=1200, temperature=0.4, timeout=_TIMEOUT):
    """调模型（带额度耗尽自动降级）。

    messages: [{"role": "user"/"system"/"assistant", "content": str}]
    返回纯文本；出错抛异常（由调用方转成友好提示）。

    降级策略：主模型返回 429/额度耗尽/余额不足 类错误时，若配置了 fallback_id
    且当前不在该备用模型上，则自动切换激活档案并重试一次，让任务继续跑完。
    """
    # 跨天后先尝试从降级状态恢复到主模型（额度按自然日重置）
    try:
        if cfg is None and restore_if_new_day():
            mark_error("（已跨天，自动从备用模型恢复到主模型）")
    except Exception:
        pass
    try:
        return _chat_once(messages, cfg=cfg, max_tokens=max_tokens,
                          temperature=temperature, timeout=timeout)
    except RuntimeError as e:
        # 仅在"用全局配置"且错误属于额度类时降级；显式指定 cfg 的调用不降级
        if cfg is not None or not is_quota_error(str(e)):
            raise
        ok, info = degrade_now("自动降级：%s" % str(e)[:160])
        if not ok:
            raise
        try:
            text = _chat_once(messages, cfg=info.get("cfg"), max_tokens=max_tokens,
                              temperature=temperature, timeout=timeout)
            mark_error("主模型额度耗尽，已自动降级到「%s」继续运行" % (info.get("profile") or "备用模型"))
            return text
        except Exception as e2:
            raise RuntimeError("主模型额度耗尽且备用模型调用失败：%s" % e2)


def test(cfg=None):
    """测试连接：发一条极短消息。返回 {"ok": bool, "reply"?, "error"?}"""
    try:
        reply = chat([{"role": "user", "content": "请只回复：连接成功"}],
                     cfg=cfg, max_tokens=20, temperature=0)
        mark_ok((cfg or load_cfg()).get("model", ""))
        return {"ok": True, "reply": reply}
    except Exception as e:
        msg = str(e)
        mark_error(msg)
        return {"ok": False, "error": msg}


def quick_ask(question, system=None, cfg=None, max_tokens=900, temperature=None, timeout=_TIMEOUT):
  msgs = []
  if system:
    msgs.append({"role": "system", "content": system})
  msgs.append({"role": "user", "content": question})
  kwargs = {"cfg": cfg, "max_tokens": max_tokens, "timeout": timeout}
  if temperature is not None:
    kwargs["temperature"] = temperature
  return chat(msgs, **kwargs)
