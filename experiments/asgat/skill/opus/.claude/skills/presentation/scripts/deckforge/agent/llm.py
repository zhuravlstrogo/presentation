"""Клиент шлюза LiteLLM для агентного цикла. Только stdlib (urllib).

Каждое семейство моделей идёт через свой родной API (см. research/harness/REPORT.md):
  anthropic/*        -> /v1/messages          thinking с подписью возвращается как есть, cache_control, image в tool_result
  openai/*           -> /v1/responses         store:false + reasoning.encrypted_content, все output items назад как есть
  прочие (gemini/*, geotech/*, …) -> /v1/chat/completions   tool_calls назад без изменений (подпись мысли в id)

Внутренний формат истории (общий для трёх адаптеров):
  {"role": "user", "content": [Part, ...]}
  {"role": "assistant", "api": "messages"|"responses"|"chat", "model": str, "text": str,
   "calls": [{"id", "name", "args"}], "raw": <непрозрачный ответ провайдера: блоки / items / message>}
  {"role": "tool", "results": [{"id", "name", "content": [Part, ...], "is_error": bool}], "note": [Part, ...]}
  Part = {"type": "text", "text": str} | {"type": "image", "path": str} | {"type": "image", "data": base64, "mime": str}

Ключ API живёт только в памяти процесса: в журналы и сообщения об ошибках он не попадает.
"""
from __future__ import annotations

import base64
import copy
import http.client
import json
import os
import random
import re
import socket
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API_MESSAGES, API_RESPONSES, API_CHAT = "messages", "responses", "chat"
EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 529}

# $ за 1M токенов: вход, выход, чтение кэша, запись кэша — только для оценки, если шлюз не вернул стоимость
PRICES = {
    "claude-opus": (4, 20, 0.2, 5), "claude-sonnet": (2, 10, 0.1, 2.5), "claude-haiku": (0.1, 0.5, 0.01, 0.125),
    "gpt-6.1-sol": (2, 10, 0.1, 2.5), "gpt-6.1-terra": (1, 5, 0.05, 1.25), "gpt-6-luna": (0.1, 0.5, 0.01, 0.1),
    "gemini-4-carbon": (4, 20, 0.2, 0), "gemini-4-argon": (4, 20, 0.2, 0), "gemini-4-hydrogen": (1.5, 7.5, 0.075, 0),
}


# ---------------------------------------------------------------- окружение

def load_env(path) -> dict:
    vals = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            if k.startswith("export "):
                k = k[7:].strip()
            vals[k] = v.strip().strip("\"'")
    return vals


def find_env(start=None) -> Path | None:
    """Ищет .env вверх от start (по умолчанию cwd)."""
    p = Path(start or os.getcwd()).resolve()
    for d in [p] + list(p.parents):
        f = d / ".env"
        if f.is_file():
            return f
    return None


def gateway_from_env(env_path=None, log_path=None, **kw) -> "Gateway":
    """Ключ и URL: из .env (API_KEY, URL), иначе из переменных окружения процесса."""
    vals = {}
    f = Path(env_path) if env_path else find_env()
    if f is None:
        f = find_env(Path(__file__).resolve().parent)
    if f and f.is_file():
        vals = load_env(f)
    key = vals.get("API_KEY") or os.environ.get("API_KEY") or os.environ.get("LITELLM_API_KEY")
    url = vals.get("URL") or os.environ.get("URL") or os.environ.get("LITELLM_BASE_URL")
    if not key or not url:
        raise RuntimeError(f"Не найдены API_KEY и URL шлюза (.env: {f or 'не найден'}; задайте --env или переменные окружения)")
    return Gateway(url, key, log_path=log_path, **kw)


# ---------------------------------------------------------------- модели

def api_for(model: str) -> str:
    m = model.lower()
    if m.startswith("anthropic/"):
        return API_MESSAGES
    if m.startswith("openai/"):
        return API_RESPONSES
    return API_CHAT


def family(model: str) -> str:
    m = model.lower()
    for name in ("anthropic", "claude"):
        if name in m:
            return "anthropic"
    if "gemini" in m:
        return "gemini"
    if "gpt" in m or m.startswith("openai/") or "/openai/" in m:
        return "openai"
    return m.split("/")[0]


def default_effort(model: str) -> str:
    """Effort по умолчанию: anthropic/* и openai/gpt-6.1-sol — high (xhigh у sol разрешён флагом --effort); gemini/* и прочие — medium."""
    m = model.lower()
    if m.startswith("anthropic/") or (m.startswith("openai/") and "gpt-6.1-sol" in m):
        return "high"
    return "medium"


def clamp_effort(model: str, effort: str | None) -> str | None:
    """Приводит effort к допустимому для модели (замеры шлюза: Carbon xhigh -> 400, Sol без effort с tools -> 400)."""
    e = (effort or default_effort(model)).lower()
    if e not in EFFORTS:
        e = default_effort(model)
    m = model.lower()
    fam = family(model)
    if fam == "openai":
        if e in ("none", "minimal"):
            e = "low"  # sol/terra с tools не принимают none
        if e == "max":
            e = "xhigh"
    elif fam == "anthropic":
        if e in ("none", "minimal"):
            e = "low"
    elif fam == "gemini":
        if "hydrogen" in m:
            e = "xhigh" if e == "max" else e
        elif e in ("xhigh", "max"):
            e = "high"  # carbon/argon/flash: xhigh не принимается
    else:
        if e in ("xhigh", "max"):
            e = "high"
    return e


def price_estimate(model: str, u: dict) -> float:
    m = model.lower()
    for k, (pi, po, pr, pw) in PRICES.items():
        if k in m:
            fresh = max(0, u.get("in", 0) - u.get("cached", 0) - u.get("cache_write", 0))
            return (fresh * pi + u.get("cached", 0) * pr + u.get("cache_write", 0) * (pw or pi) + u.get("out", 0) * po) / 1e6
    return 0.0


# ---------------------------------------------------------------- части сообщений

def text_part(t: str) -> dict:
    return {"type": "text", "text": t}


def image_part(path) -> dict:
    return {"type": "image", "path": str(path)}


_B64_CACHE: dict = {}
_B64_LOCK = threading.Lock()


def _b64(part: dict) -> tuple:
    """-> (mime, base64). Картинки рендеров пишутся в уникальные файлы, поэтому кэш по пути безопасен."""
    if part.get("data"):
        return part.get("mime") or "image/png", part["data"]
    p = str(part["path"])
    with _B64_LOCK:
        if p not in _B64_CACHE:
            data = Path(p).read_bytes()
            mime = "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png"
            _B64_CACHE[p] = (mime, base64.b64encode(data).decode("ascii"))
        return _B64_CACHE[p]


def _only_text(parts) -> bool:
    return all(p.get("type") == "text" for p in parts)


def _join_text(parts) -> str:
    return "\n".join(p.get("text", "") for p in parts if p.get("type") == "text")


# ---------------------------------------------------------------- адаптеры

class Adapter:
    api = ""
    path = ""

    def headers(self, key: str) -> dict:
        return {"Authorization": "Bearer " + key, "Content-Type": "application/json"}

    def build(self, model, system, history, tools, effort, max_tokens) -> dict:
        raise NotImplementedError

    def parse(self, j: dict, model: str) -> dict:
        raise NotImplementedError

    def degrade(self, body: dict, err: str) -> dict | None:
        """Тело запроса без проблемного параметра (после 400) или None."""
        return None


def _usage(inp=0, cached=0, write=0, out=0, reasoning=0) -> dict:
    return {"in": int(inp or 0), "cached": int(cached or 0), "cache_write": int(write or 0),
            "out": int(out or 0), "reasoning": int(reasoning or 0)}


class MessagesAdapter(Adapter):
    """Anthropic /v1/messages."""
    api = API_MESSAGES
    path = "/v1/messages"

    def headers(self, key):
        h = super().headers(key)
        h.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        return h

    @staticmethod
    def _blocks(parts) -> list:
        out = []
        for p in parts:
            if p.get("type") == "image":
                mime, data = _b64(p)
                out.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
            else:
                out.append({"type": "text", "text": p.get("text") or " "})
        return out

    def build(self, model, system, history, tools, effort, max_tokens):
        msgs = []

        def push(role, content):
            if msgs and msgs[-1]["role"] == role and role == "user":
                msgs[-1]["content"].extend(content)  # подряд идущие user-сообщения склеиваем
            else:
                msgs.append({"role": role, "content": content})

        for h in history:
            role = h["role"]
            if role == "user":
                push("user", self._blocks(h["content"]))
            elif role == "assistant":
                if h.get("api") == self.api and h.get("raw") is not None:
                    content = copy.deepcopy(h["raw"])
                else:
                    content = ([{"type": "text", "text": h["text"]}] if h.get("text") else []) + [
                        {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c.get("args") or {}} for c in h.get("calls") or []]
                if not any(b.get("type") in ("text", "tool_use") for b in content):
                    content.append({"type": "text", "text": "…"})
                msgs.append({"role": "assistant", "content": content})
            elif role == "tool":
                blocks = []
                for r in h["results"]:
                    b = {"type": "tool_result", "tool_use_id": r["id"], "content": self._blocks(r["content"] or [text_part("ok")])}
                    if r.get("is_error"):
                        b["is_error"] = True
                    blocks.append(b)
                blocks += self._blocks(h.get("note") or [])
                push("user", blocks)
        # кэш: системный промпт + последние блоки двух последних user-сообщений (точка кэша движется с историей)
        marked = 0
        for m in reversed(msgs):
            if m["role"] == "user" and m["content"] and marked < 2:
                m["content"][-1]["cache_control"] = {"type": "ephemeral"}
                marked += 1
        body = {"model": model, "max_tokens": max_tokens or 48000,
                "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                "messages": msgs}
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["schema"], "strict": True}
                             for t in tools]
        if effort:
            body["thinking"] = {"type": "adaptive"}
            body["output_config"] = {"effort": effort}
        return body

    def degrade(self, body, err):
        e = err.lower()
        b = dict(body)
        if "output_config" in b and ("effort" in e or "output_config" in e):
            b.pop("output_config")
            return b
        if "thinking" in b and "thinking" in e:
            b.pop("thinking")
            b.pop("output_config", None)
            return b
        if b.get("tools") and "strict" in e:
            b["tools"] = [{k: v for k, v in t.items() if k != "strict"} for t in b["tools"]]
            return b
        return None

    def parse(self, j, model):
        content = j.get("content") or []
        calls, texts, thoughts = [], [], []
        for c in content:
            t = c.get("type")
            if t == "tool_use":
                calls.append({"id": c["id"], "name": c.get("name", ""), "args": c.get("input") if isinstance(c.get("input"), dict) else {}})
            elif t == "text":
                texts.append(c.get("text") or "")
            elif t == "thinking" and c.get("thinking"):
                thoughts.append(c["thinking"])
        u = j.get("usage") or {}
        usage = _usage((u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0),
                       u.get("cache_read_input_tokens"), u.get("cache_creation_input_tokens"), u.get("output_tokens"),
                       (u.get("output_tokens_details") or {}).get("thinking_tokens"))
        stop = j.get("stop_reason") or ""
        text = "".join(texts)
        return {"text": text, "calls": calls, "stop": stop, "truncated": stop == "max_tokens", "refusal": stop == "refusal",
                "usage": usage, "reasoning": "\n".join(thoughts), "cost_body": None,
                "assistant": {"role": "assistant", "api": self.api, "model": model, "text": text, "calls": calls, "raw": content}}


class ResponsesAdapter(Adapter):
    """OpenAI /v1/responses (store:false, зашифрованные рассуждения возвращаются как есть)."""
    api = API_RESPONSES
    path = "/v1/responses"

    @staticmethod
    def _parts(parts) -> list:
        out = []
        for p in parts:
            if p.get("type") == "image":
                mime, data = _b64(p)
                out.append({"type": "input_image", "image_url": f"data:{mime};base64,{data}"})
            else:
                out.append({"type": "input_text", "text": p.get("text") or " "})
        return out

    def build(self, model, system, history, tools, effort, max_tokens):
        items = []
        for h in history:
            role = h["role"]
            if role == "user":
                items.append({"role": "user", "content": self._parts(h["content"])})
            elif role == "assistant":
                if h.get("api") == self.api and h.get("raw") is not None:
                    items += copy.deepcopy(h["raw"])
                else:
                    if h.get("text"):
                        items.append({"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": h["text"]}]})
                    for c in h.get("calls") or []:
                        items.append({"type": "function_call", "call_id": c["id"], "name": c["name"],
                                      "arguments": json.dumps(c.get("args") or {}, ensure_ascii=False)})
            elif role == "tool":
                for r in h["results"]:
                    parts = r["content"] or [text_part("ok")]
                    out = _join_text(parts) if _only_text(parts) else self._parts(parts)
                    items.append({"type": "function_call_output", "call_id": r["id"], "output": out})
                if h.get("note"):
                    items.append({"role": "user", "content": self._parts(h["note"])})
        body = {"model": model, "instructions": system, "input": items, "store": False,
                "include": ["reasoning.encrypted_content"], "max_output_tokens": max_tokens or 64000}
        if tools:
            body["tools"] = [{"type": "function", "name": t["name"], "description": t["description"],
                              "parameters": t["schema"], "strict": True} for t in tools]
            body["parallel_tool_calls"] = True
        if effort:
            body["reasoning"] = {"effort": effort, "summary": "auto"}
        return body

    def degrade(self, body, err):
        e = err.lower()
        b = dict(body)
        if "summary" in e and b.get("reasoning", {}).get("summary"):
            b["reasoning"] = {"effort": b["reasoning"]["effort"]}
            return b
        if "include" in e and "include" in b:
            b.pop("include")
            return b
        return None

    def parse(self, j, model):
        out = j.get("output") or []
        calls, texts, thoughts = [], [], []
        for o in out:
            t = o.get("type")
            if t == "function_call":
                args, err = _loads_args(o.get("arguments"))
                c = {"id": o.get("call_id") or o.get("id"), "name": o.get("name", ""), "args": args}
                if err:
                    c["args_error"] = err
                calls.append(c)
            elif t == "message":
                for c in o.get("content") or []:
                    if c.get("type") in ("output_text", "text"):
                        texts.append(c.get("text") or "")
                    elif c.get("type") == "refusal":
                        texts.append(c.get("refusal") or "")
            elif t == "reasoning":
                for s in o.get("summary") or []:
                    if s.get("text"):
                        thoughts.append(s["text"])
        u = j.get("usage") or {}
        itd = u.get("input_tokens_details") or {}
        usage = _usage(u.get("input_tokens"), itd.get("cached_tokens"), itd.get("cache_write_tokens"), u.get("output_tokens"),
                       (u.get("output_tokens_details") or {}).get("reasoning_tokens"))
        status = j.get("status") or ""
        reason = (j.get("incomplete_details") or {}).get("reason") or ""
        text = "".join(texts)
        return {"text": text, "calls": calls, "stop": reason or status, "truncated": status == "incomplete" and "token" in reason,
                "refusal": any(c.get("type") == "refusal" for o in out if o.get("type") == "message" for c in o.get("content") or []),
                "usage": usage, "reasoning": "\n".join(thoughts), "cost_body": u.get("cost"),
                "assistant": {"role": "assistant", "api": self.api, "model": model, "text": text, "calls": calls, "raw": out}}


class ChatAdapter(Adapter):
    """/v1/chat/completions (Gemini и прочие). tool_calls возвращаются в историю без изменений."""
    api = API_CHAT
    path = "/v1/chat/completions"

    @staticmethod
    def _content(parts):
        if _only_text(parts):
            return _join_text(parts)
        out = []
        for p in parts:
            if p.get("type") == "image":
                mime, data = _b64(p)
                out.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}})
            else:
                out.append({"type": "text", "text": p.get("text") or " "})
        return out

    def build(self, model, system, history, tools, effort, max_tokens):
        msgs = [{"role": "system", "content": system}]
        for h in history:
            role = h["role"]
            if role == "user":
                msgs.append({"role": "user", "content": self._content(h["content"])})
            elif role == "assistant":
                if h.get("api") == self.api and h.get("raw") is not None:
                    msgs.append(copy.deepcopy(h["raw"]))
                else:
                    m = {"role": "assistant", "content": h.get("text") or None}
                    if h.get("calls"):
                        m["tool_calls"] = [{"id": c["id"], "type": "function",
                                            "function": {"name": c["name"], "arguments": json.dumps(c.get("args") or {}, ensure_ascii=False)}}
                                           for c in h["calls"]]
                    msgs.append(m)
            elif role == "tool":
                for r in h["results"]:
                    msgs.append({"role": "tool", "tool_call_id": r["id"], "content": self._content(r["content"] or [text_part("ok")])})
                if h.get("note"):
                    msgs.append({"role": "user", "content": self._content(h["note"])})
        body = {"model": model, "messages": msgs, "max_tokens": max_tokens or 64000}
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                               "parameters": t["schema"], "strict": True}} for t in tools]
        if effort:
            body["reasoning_effort"] = effort
        return body

    def degrade(self, body, err):
        e = err.lower()
        b = dict(body)
        if "reasoning_effort" in b and ("reasoning" in e or "effort" in e):
            b.pop("reasoning_effort")
            return b
        if b.get("tools") and "strict" in e:
            b["tools"] = [{"type": "function", "function": {k: v for k, v in t["function"].items() if k != "strict"}} for t in b["tools"]]
            return b
        if "max_tokens" in e and b.get("max_tokens", 0) > 32000:
            b["max_tokens"] = 32000
            return b
        return None

    def parse(self, j, model):
        ch = (j.get("choices") or [{}])[0]
        m = ch.get("message") or {}
        tcs = m.get("tool_calls") or []
        calls = []
        for c in tcs:
            fn = c.get("function") or {}
            args, err = _loads_args(fn.get("arguments"))
            cc = {"id": c.get("id"), "name": fn.get("name", ""), "args": args}
            if err:
                cc["args_error"] = err
            calls.append(cc)
        u = j.get("usage") or {}
        usage = _usage(u.get("prompt_tokens"), (u.get("prompt_tokens_details") or {}).get("cached_tokens"),
                       (u.get("prompt_tokens_details") or {}).get("cache_creation_tokens"), u.get("completion_tokens"),
                       (u.get("completion_tokens_details") or {}).get("reasoning_tokens"))
        raw = {"role": "assistant", "content": m.get("content")}
        if tcs:
            raw["tool_calls"] = tcs  # без изменений: в id и provider_specific_fields едет подпись мысли Gemini
        stop = ch.get("finish_reason") or ""
        text = m.get("content") or ""
        if isinstance(text, list):
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        return {"text": text, "calls": calls, "stop": stop, "truncated": stop == "length", "refusal": stop == "content_filter",
                "usage": usage, "reasoning": m.get("reasoning_content") or "", "cost_body": None,
                "assistant": {"role": "assistant", "api": self.api, "model": model, "text": text, "calls": calls, "raw": raw}}


ADAPTERS = {API_MESSAGES: MessagesAdapter(), API_RESPONSES: ResponsesAdapter(), API_CHAT: ChatAdapter()}


def adapter_for(model: str) -> Adapter:
    return ADAPTERS[api_for(model)]


def _loads_args(s):
    if isinstance(s, dict):
        return s, None
    try:
        v = json.loads(s or "{}")
        return (v, None) if isinstance(v, dict) else ({}, "аргументы — не JSON-объект")
    except (json.JSONDecodeError, TypeError) as e:
        return {}, f"аргументы не разобраны как JSON: {e}"


def extract_json(text: str):
    """Первый JSON-объект или массив из текста (допускает ```json …```)."""
    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    starts = [i for i in (t.find("{"), t.find("[")) if i >= 0]
    if not starts:
        raise ValueError("в ответе нет JSON")
    obj, _ = json.JSONDecoder().raw_decode(t[min(starts):])
    return obj


# ---------------------------------------------------------------- шлюз

_SECRETS = re.compile(r"Key Hash \(Token\)\s*=\s*[^\s\"\\,]+|Key\s*=\s*[^\s\"\\,]+(?:[^\S\n]+[^\s\"\\,(]+)*(?:\s*\(sk-[^)]*\))?"
                      r"|(?<![A-Za-z0-9])sk-[A-Za-z0-9_.-]{4,}|[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")


def redact(text: str) -> str:
    """Убирает из сообщений шлюза владельца ключа, адреса почты и ключи (они попадают в журналы и отчёты)."""
    return _SECRETS.sub("<скрыто>", str(text))


class GatewayError(RuntimeError):
    def __init__(self, msg, status=None):
        super().__init__(redact(msg))
        self.status = status


class Gateway:
    def __init__(self, url: str, key: str, log_path=None, timeout: int = 900, max_attempts: int = 6,
                 sleep=time.sleep, opener=None):
        self.base = url.rstrip("/")
        if self.base.endswith("/v1"):
            self.base = self.base[:-3]
        self._key = key
        self.log_path = Path(log_path) if log_path else None
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.sleep = sleep
        self.opener = opener or urlopen
        self.lock = threading.Lock()
        self.totals = {"calls": 0, "cost": 0.0, "in": 0, "cached": 0, "cache_write": 0, "out": 0, "reasoning": 0, "seconds": 0.0}
        self.by_stage: dict = {}

    def redact(self, s) -> str:
        """Ключ, владелец ключа и почта — вон из всего, что пишется в журналы и исключения."""
        s = s if isinstance(s, str) else json.dumps(s, ensure_ascii=False)
        return redact(s.replace(self._key, "[KEY]") if self._key else s)

    def _log(self, rec: dict):
        if not self.log_path:
            return
        line = self.redact(json.dumps(rec, ensure_ascii=False))
        with self.lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    def _account(self, stage: str, usage: dict, cost: float, dt: float):
        group = stage.split("#")[0] or "other"
        with self.lock:
            for tgt in (self.totals, self.by_stage.setdefault(group, {"calls": 0, "cost": 0.0, "in": 0, "cached": 0,
                                                                        "cache_write": 0, "out": 0, "reasoning": 0, "seconds": 0.0})):
                tgt["calls"] += 1
                tgt["cost"] += cost
                tgt["seconds"] += dt
                for k in ("in", "cached", "cache_write", "out", "reasoning"):
                    tgt[k] += usage.get(k, 0)

    def post(self, path: str, body: dict, headers: dict) -> tuple:
        """-> (status, json, response_headers, seconds). Повторы на 429/5xx/таймаут с экспоненциальной паузой."""
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        last = ""
        for attempt in range(self.max_attempts):
            t0 = time.time()
            req = Request(self.base + path, data=data, headers=headers, method="POST")
            wait = None
            try:
                with self.opener(req, timeout=self.timeout) as r:
                    raw = r.read()
                    hdrs = dict(r.headers.items()) if hasattr(r, "headers") else {}
                    return 200, json.loads(raw.decode("utf-8")), hdrs, time.time() - t0
            except HTTPError as e:
                txt = e.read().decode("utf-8", "replace") if hasattr(e, "read") else str(e)
                last = f"HTTP {e.code}: {self.redact(txt)[:800]}"
                if e.code not in RETRY_STATUS:
                    try:
                        j = json.loads(txt)
                    except Exception:
                        j = {"error": {"message": self.redact(txt)[:2000]}}
                    return e.code, j, dict(e.headers.items()) if e.headers else {}, time.time() - t0
                ra = e.headers.get("Retry-After") if e.headers else None
                if ra and str(ra).strip().isdigit():
                    wait = min(120, int(ra))
            except (URLError, TimeoutError, socket.timeout, ConnectionError, http.client.HTTPException, OSError) as e:
                last = self.redact(f"{type(e).__name__}: {e}")[:500]
            except json.JSONDecodeError as e:
                last = f"ответ не JSON: {e}"
            self._log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "path": path, "model": body.get("model"),
                       "retry": attempt + 1, "error": last, "seconds": round(time.time() - t0, 1)})
            if attempt < self.max_attempts - 1:
                self.sleep(wait if wait is not None else min(90, 4 * 2 ** attempt) + random.uniform(0, 2))
        raise GatewayError(f"запрос не удался после {self.max_attempts} попыток: {last}")

    def complete(self, model: str, system: str, history: list, tools: list | None = None, effort: str | None = None,
                 max_tokens: int | None = None, stage: str = "") -> dict:
        """Один ход модели. -> {text, calls, stop, truncated, refusal, usage, cost, seconds, reasoning, assistant}."""
        ad = adapter_for(model)
        eff = clamp_effort(model, effort) if effort != "none" else None
        body = ad.build(model, system, history, tools, eff, max_tokens)
        headers = ad.headers(self._key)
        degraded = []
        t_all = time.time()
        while True:
            status, j, hdrs, dt = self.post(ad.path, body, headers)
            if status == 200:
                break
            err = json.dumps(j, ensure_ascii=False)
            nb = ad.degrade(body, err) if status == 400 else None
            self._log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "stage": stage, "model": model, "api": ad.api,
                       "status": status, "error": self.redact(err)[:800], "seconds": round(dt, 1)})
            if nb is None or len(degraded) >= 3:
                raise GatewayError(f"[{stage}] {model}: HTTP {status}: {self.redact(err)[:600]}", status)
            degraded.append([k for k in body if k not in nb] or ["tools.strict/max_tokens"])
            body = nb
        res = ad.parse(j, model)
        cost_hdr = {k.lower(): v for k, v in (hdrs or {}).items()}.get("x-litellm-response-cost")
        cost, src = 0.0, "gateway"
        try:
            cost = float(cost_hdr) if cost_hdr not in (None, "", "None") else float(res.get("cost_body") or 0)
        except (TypeError, ValueError):
            cost = 0.0
        if not cost:
            cost, src = price_estimate(model, res["usage"]), "estimate"
        res.update({"cost": cost, "cost_src": src, "seconds": time.time() - t_all, "api": ad.api, "effort": eff,
                    "degraded": degraded})
        self._account(stage, res["usage"], cost, res["seconds"])
        self._log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "stage": stage, "model": model, "api": ad.api, "effort": eff,
                   "status": 200, **res["usage"], "cost": round(cost, 6), "cost_src": src, "seconds": round(res["seconds"], 1),
                   "stop": res["stop"], "calls": [c["name"] for c in res["calls"]], "degraded": degraded or None})
        return res
