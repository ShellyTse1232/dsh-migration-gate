#!/usr/bin/env python3
"""model_router —— 双厂商模型路由：DeepSeek（OpenAI 兼容）+ MiniMax（Anthropic 兼容）。

为什么要自己写：dsh-model-router 在本机 DSH 0.2.2-rc.3 上会打断子代理委派，且不提供
MiniMax 路由（见 README 5.4）。这里只做一件事——把"哪个角色用哪家模型"变成可复现的
代码，而不是一段承诺。

三条纪律：
  1. 模型不算物理题。本模块只负责文字/代码往返；任何频率、时序、体积都必须来自 tools/。
  2. 每次调用都落盘：请求、响应、用量、耗时、HTTP 状态。密钥永不入库。
  3. 记录里带 prompt / messages 的 SHA-256，改一个字就能看出来。

两种调用形态：
  * ask()       —— 单轮问答（两个厂商都支持）
  * converse()  —— 多轮 + 工具调用（工具循环目前只走 MiniMax 的 Anthropic 接口，
                   这正是 runner 角色的职责；DeepSeek 侧遇到工具块会明确拒绝，
                   而不是悄悄降级。）

用法：
    python tools/model_router.py --check
    python tools/model_router.py --role architect --prompt "..." --run runs/_scratch
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parent.parent

# ------------------------------------------------------------------ 角色 → 厂商

#: 角色表是唯一的路由真相。加角色就加在这里，别在调用点写 provider 名字。
ROLES: dict[str, dict[str, str]] = {
    # 结构化判断与方案：DeepSeek 负责读约束与判定，产出迁移方案（严格 JSON）。
    "architect": {"provider": "deepseek", "model": "deepseek-flash"},
    # 长链路：MiniMax 强在长程工具调用，负责按步骤执行核算并把结果组织成报告。
    "runner": {"provider": "minimax", "model": "MiniMax-M4"},
}

ENDPOINTS = {
    "deepseek": "https://api.deepseek.com/chat/completions",
    "minimax": "https://api.minimaxi.com/anthropic/v1/messages",
}

KEY_ENV = {
    "deepseek": "DEEPSEEK_API_KEY",
    "minimax": "MINIMAX_CN_API_KEY",
}

CREDENTIALS = Path.home() / ".dsh" / ".credentials.yaml"


class LlmError(RuntimeError):
    """一次调用失败。带上状态码与响应体，便于复现时定位到底是哪一侧的问题。"""

    def __init__(self, provider: str, message: str, status: int | None = None, body: str | None = None):
        super().__init__(f"[{provider}] {message}")
        self.provider = provider
        self.status = status
        self.body = body


# ------------------------------------------------------------------ 密钥

def load_api_key(provider: str) -> str:
    """环境变量优先，其次 DSH 凭据库（只读 refs 段，不碰其它记录）。"""
    env_name = KEY_ENV[provider]
    value = os.environ.get(env_name)
    if value:
        return value.strip()

    if CREDENTIALS.is_file():
        # 只解析形如 "  KEY: value" 的 refs 行；不引入 YAML 依赖，也不读其它段。
        for line in CREDENTIALS.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if stripped.startswith(env_name + ":"):
                candidate = stripped.split(":", 1)[1].strip()
                if candidate:
                    return candidate
    raise LlmError(provider, f"缺少密钥：环境变量 {env_name} 未设置，且 {CREDENTIALS} 的 refs 段里没有它")


# ------------------------------------------------------------------ 传输层

Transport = Callable[[str, dict[str, str], dict[str, Any], float], tuple[int, dict[str, Any]]]


def http_transport(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: float) -> tuple[int, dict[str, Any]]:
    """默认传输：urllib，不引第三方依赖。测试里换成假传输即可离线跑。"""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, {"_raw_error": body}
    except urllib.error.URLError as exc:
        raise LlmError("transport", f"网络不可达：{exc.reason}") from exc


# ------------------------------------------------------------------ 运行记录

@dataclass
class RunRecorder:
    """一次运行的落盘目录。llm/ 放模型往返，events.jsonl 放工具与判定事件。"""

    root: Path
    label: str
    run_dir: Path = field(init=False)
    _seq: int = field(init=False, default=0)

    @classmethod
    def create(cls, root: Path, label: str, extra: dict[str, Any] | None = None) -> "RunRecorder":
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        safe_label = "".join(c if c.isalnum() or c in "-_" else "-" for c in label)[:40] or "run"
        run_dir = root / f"{stamp}-{safe_label}"
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "llm").mkdir(exist_ok=True)
        rec = cls(root=root, label=label)
        rec.run_dir = run_dir
        rec.write_meta(extra or {})
        return rec

    @property
    def llm_dir(self) -> Path:
        return self.run_dir / "llm"

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def write_meta(self, extra: dict[str, Any]) -> None:
        meta = {
            "label": self.label,
            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "cwd": str(REPO),
            "python": platform.python_version(),
            "platform": platform.platform(),
            "argv": sys.argv,
            **extra,
        }
        (self.run_dir / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    def record_llm(self, record: dict[str, Any]) -> Path:
        seq = self._next_seq()
        path = self.llm_dir / f"{seq:04d}-{record['provider']}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        return path

    def record_event(self, kind: str, data: dict[str, Any]) -> None:
        line = {
            "time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "kind": kind,
            "data": data,
        }
        with (self.run_dir / "events.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")

    def write_artifact(self, name: str, obj: Any) -> Path:
        path = self.run_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
        path.write_text(text, encoding="utf-8", newline="\n")
        return path


# ------------------------------------------------------------------ 结果

@dataclass
class LlmResult:
    text: str
    provider: str
    model: str
    usage: dict[str, Any]
    latency_ms: int
    record_path: Path | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ConverseResult:
    """多轮调用的返回值。blocks 保留原始内容块，供工具循环解析。"""

    text: str
    blocks: list[dict[str, Any]]
    stop_reason: str | None
    provider: str
    model: str
    usage: dict[str, Any]
    latency_ms: int
    record_path: Path | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


def _sha256(parts: list[str]) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


class ModelRouter:
    """按角色路由到不同厂商。没有记录器时照常调用，只是不留痕。"""

    def __init__(self, recorder: RunRecorder | None = None, transport: Transport | None = None,
                 timeout: float = 120.0):
        self.recorder = recorder
        self.transport = transport or http_transport
        self.timeout = timeout

    # ---- 单轮

    def ask(self, role: str, prompt: str, *, system: str | None = None,
            max_tokens: int = 2048, temperature: float = 0.2) -> LlmResult:
        payload = self._build_ask_payload(role, prompt, system, max_tokens, temperature)
        result = self._dispatch(role, payload, record_extra={"prompt": prompt, "system": system,
                                                             "prompt_sha256": _sha256([system or "", prompt])})
        text, usage = self._parse_text(result["provider"], result["body"])
        self._augment_record(result["record_path"], {"response_text": text})
        return LlmResult(text=text, provider=result["provider"], model=result["body"].get("model", result["model"]),
                         usage=usage, latency_ms=result["latency_ms"], record_path=result["record_path"],
                         raw=result["body"])

    # ---- 多轮 + 工具

    def converse(self, role: str, messages: list[dict[str, Any]], *, system: str | None = None,
                 tools: list[dict[str, Any]] | None = None, max_tokens: int = 4096,
                 temperature: float = 0.2) -> ConverseResult:
        provider = self._provider_of(role)
        if provider != "minimax":
            raise LlmError(provider, "工具循环目前只支持 MiniMax（Anthropic messages 接口）；"
                                     "DeepSeek 侧请用 ask()，不要静默降级")
        payload: dict[str, Any] = {
            "model": self._model_of(role),
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": messages,
        }
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = tools

        result = self._dispatch(role, payload,
                                record_extra={"messages": messages, "system": system, "tools": tools,
                                              "messages_sha256": _sha256(
                                                  [system or "", json.dumps(messages, ensure_ascii=False, sort_keys=True),
                                                   json.dumps(tools or [], ensure_ascii=False, sort_keys=True)])})
        body = result["body"]
        blocks = body.get("content") or []
        if not isinstance(blocks, list):
            raise LlmError(provider, "响应里没有 content 数组", body=json.dumps(body)[:800])
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        self._augment_record(result["record_path"], {"response_text": text, "stop_reason": body.get("stop_reason")})
        return ConverseResult(text=text, blocks=[b for b in blocks if isinstance(b, dict)],
                              stop_reason=body.get("stop_reason"), provider=provider,
                              model=body.get("model", result["model"]), usage=body.get("usage", {}),
                              latency_ms=result["latency_ms"], record_path=result["record_path"])

    def converse_openai(self, role: str, messages: list[dict[str, Any]], *, system: str | None = None,
                        tools: list[dict[str, Any]] | None = None, max_tokens: int = 4096,
                        temperature: float = 0.2) -> ConverseResult:
        """OpenAI 兼容接口的多轮调用（DeepSeek 侧用）。工具用 OpenAI 的 function 格式。

        和 converse() 分开是因为两家的工具协议不同：Anthropic 用 content blocks，
        OpenAI 用 message.tool_calls + role=tool。硬揉成一个函数只会两边都别扭。
        """
        provider = self._provider_of(role)
        if provider != "deepseek":
            raise LlmError(provider, "converse_openai 只用于 OpenAI 兼容厂商；MiniMax 请用 converse()")

        full_messages: list[dict[str, Any]] = []
        if system:
            full_messages.append({"role": "system", "content": system})
        full_messages.extend(messages)

        payload: dict[str, Any] = {
            "model": self._model_of(role),
            "messages": full_messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools

        result = self._dispatch(role, payload,
                                record_extra={"messages": messages, "system": system, "tools": tools,
                                              "messages_sha256": _sha256(
                                                  [system or "", json.dumps(messages, ensure_ascii=False, sort_keys=True),
                                                   json.dumps(tools or [], ensure_ascii=False, sort_keys=True)])})
        body = result["body"]
        try:
            message = body["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LlmError(provider, f"响应结构异常：{exc}", body=json.dumps(body)[:800]) from exc

        text = message.get("content") or ""
        calls = message.get("tool_calls") or []
        self._augment_record(result["record_path"], {"response_text": text, "tool_calls": calls})
        return ConverseResult(text=text, blocks=[], stop_reason=message.get("finish_reason"),
                              provider=provider, model=body.get("model", result["model"]),
                              usage=body.get("usage", {}), latency_ms=result["latency_ms"],
                              record_path=result["record_path"], tool_calls=calls)

    def check(self) -> dict[str, Any]:
        """两家各发一句，确认密钥、网络、模型名都对。不写记录。"""
        out: dict[str, Any] = {}
        for role, spec in ROLES.items():
            provider = spec["provider"]
            try:
                r = self.ask(role, "Reply with exactly: PONG", max_tokens=16, temperature=0.0)
                out[provider] = {"ok": True, "model": r.model, "text": r.text.strip()[:40],
                                 "latency_ms": r.latency_ms, "usage": r.usage}
            except LlmError as exc:
                out[provider] = {"ok": False, "error": str(exc)}
        return out

    # ---- 内部

    def _provider_of(self, role: str) -> str:
        if role not in ROLES:
            raise ValueError(f"未知角色 {role}，可选：{', '.join(ROLES)}")
        return ROLES[role]["provider"]

    def _model_of(self, role: str) -> str:
        provider = self._provider_of(role)
        return os.environ.get(f"DSH_MG_{provider.upper()}_MODEL", ROLES[role]["model"])

    def _build_ask_payload(self, role: str, prompt: str, system: str | None,
                           max_tokens: int, temperature: float) -> dict[str, Any]:
        provider = self._provider_of(role)
        model = self._model_of(role)
        if provider == "deepseek":
            messages: list[dict[str, str]] = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": prompt})
            return {"model": model, "messages": messages, "max_tokens": max_tokens,
                    "temperature": temperature, "stream": False}
        if provider == "minimax":
            payload: dict[str, Any] = {
                "model": model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": [{"role": "user", "content": prompt}],
            }
            if system:
                payload["system"] = system
            return payload
        raise LlmError(provider, "未实现的 provider")

    def _dispatch(self, role: str, payload: dict[str, Any], record_extra: dict[str, Any]) -> dict[str, Any]:
        provider = self._provider_of(role)
        model = self._model_of(role)
        key = load_api_key(provider)
        headers = self._headers(provider, key)

        started = time.time()
        status, body = self.transport(ENDPOINTS[provider], headers, payload, self.timeout)
        latency_ms = int((time.time() - started) * 1000)
        if status >= 400:
            raise LlmError(provider, f"HTTP {status}", status=status,
                           body=json.dumps(body, ensure_ascii=False)[:2000])

        record_path = None
        if self.recorder is not None:
            record = {
                "provider": provider,
                "role": role,
                "model_requested": model,
                "model_returned": body.get("model"),
                "endpoint": ENDPOINTS[provider],
                "response_raw": body,
                "usage": body.get("usage", {}),
                "latency_ms": latency_ms,
                "http_status": status,
                "started_at": dt.datetime.fromtimestamp(started, dt.timezone.utc).isoformat(timespec="seconds"),
                **record_extra,
            }
            record_path = self.recorder.record_llm(record)
            self.recorder.record_event("llm", {
                "role": role, "provider": provider, "model": body.get("model"),
                "usage": body.get("usage", {}), "latency_ms": latency_ms,
                "record": record_path.name,
            })

        return {"provider": provider, "model": model, "body": body, "latency_ms": latency_ms,
                "record_path": record_path}

    @staticmethod
    def _augment_record(path: Path | None, extra: dict[str, Any]) -> None:
        """把解析后的文本补进已写的记录。解析失败时记录仍保留原始响应，便于排查。"""
        if path is None or not path.is_file():
            return
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        record.update(extra)
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    @staticmethod
    def _headers(provider: str, key: str) -> dict[str, str]:
        if provider == "deepseek":
            return {"Authorization": f"Bearer {key}"}
        if provider == "minimax":
            return {"x-api-key": key, "anthropic-version": "2023-06-01"}
        raise LlmError(provider, "未实现的 provider")

    @staticmethod
    def _parse_text(provider: str, body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if provider == "deepseek":
            try:
                text = body["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError) as exc:
                raise LlmError(provider, f"响应结构异常：{exc}", body=json.dumps(body)[:800]) from exc
            return text, body.get("usage", {})

        if provider == "minimax":
            blocks = body.get("content")
            if not isinstance(blocks, list):
                raise LlmError(provider, "响应里没有 content 数组", body=json.dumps(body)[:800])
            text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
            return text, body.get("usage", {})

        raise LlmError(provider, "未实现的 provider")


# ------------------------------------------------------------------ 命令行

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="双厂商模型路由：DeepSeek + MiniMax")
    ap.add_argument("--check", action="store_true", help="两家各发一句，确认可用")
    ap.add_argument("--role", choices=sorted(ROLES), help="按角色调用")
    ap.add_argument("--prompt", help="用户消息")
    ap.add_argument("--system", default=None)
    ap.add_argument("--max-tokens", type=int, default=512)
    ap.add_argument("--run", default=None, help="运行记录根目录；给了就落盘")
    args = ap.parse_args(argv)

    recorder = None
    if args.run:
        recorder = RunRecorder.create(Path(args.run), label="model-router-cli")
        print(f"记录目录：{recorder.run_dir}")
    router = ModelRouter(recorder=recorder)

    if args.check:
        report = router.check()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if all(v.get("ok") for v in report.values()) else 1

    if not args.role or not args.prompt:
        ap.error("要么 --check，要么同时给 --role 和 --prompt")

    result = router.ask(args.role, args.prompt, system=args.system, max_tokens=args.max_tokens)
    print(result.text)
    print(f"\n--- {result.provider}/{result.model}  {result.latency_ms}ms  "
          f"usage={json.dumps(result.usage, ensure_ascii=False)}", file=sys.stderr)
    if result.record_path:
        print(f"--- 记录：{result.record_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
