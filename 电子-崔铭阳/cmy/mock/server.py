"""本地 mock 服务（一个端口，零第三方依赖）。

同时干五件事：
1. 提供 ASR / TTS / 触控识别 的假实现，让设备侧联调今天就能开始；
2. 托管 web/ 探针页，避免跨域问题；
3. 接收浏览器上报的埋点 span（POST /api/spans），与 Python 侧落同一个 JSONL；
4. 提供 /api/mock-llm?mode=... 故障开关，用来手动复现"断网/限流/错 Key"；
5. 提供 /api/chat 完整问答入口（走主备路由与降级）与 /api/status 熔断状态，
   让前端能在同一条链路上演示"接口挂了也不白屏"。
"""

from __future__ import annotations

import argparse
import base64
import email
import json
import os
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import __version__, envfmt
from ..latency.collector import ingest
from ..latency.recorder import Recorder
from ..latency.schema import STAGES, new_run_id
from ..net.fallback import CANNED_TEXT, envelope
from ..net.router import Router
from ..voice import asr as voice_asr
from ..voice import availability as voice_availability
from ..voice import wav as voice_wav
from ..voice.asr import ASRUnavailable
from ..voice.service import RealVoiceService
from ..voice.tts import TTSUnavailable
from . import asr, touch, tts
from .faults import MODES, FaultState, simulate

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
}

_STARTED = time.monotonic()
_ACCESS_LOCK = threading.Lock()
_ACCESS = None
_FAULT = FaultState()
#: 流式 ASR 会话：run_id -> {rec, updated, sample_rate}
_ASR_SESSIONS: dict[str, dict] = {}
_ASR_LOCK = threading.Lock()

#: 真实语音模块构建标记；页面会显示，旧服务（重启前）能一眼看出来。
VOICE_BUILD = "2026-11-15-stream"

#: 全局路由（主 → 备 → 缓存 → 固定话术）。首次用到时才加载配置，
#: 避免 import 阶段就去读文件；加锁是因为 ThreadingHTTPServer 会并发调用，
#: Router 内部有熔断计数与缓存写入，不能裸奔。
_ROUTER: Router | None = None
_ROUTER_LOCK = threading.Lock()
_VOICE_ROUTER: Router | None = None
_VOICE_ROUTER_LOCK = threading.Lock()


def _voice_router() -> Router:
    """真实语音专用的 Router：不写 llm span，避免和页面派生 span 重复。

    `/api/voice-query` 的分环节 span 由浏览器按真实偏移统一写，服务端只返回
    timing_ms；如果这里再写一份，报表会把 asr/llm/tts 重复计数。
    """
    global _VOICE_ROUTER
    if _VOICE_ROUTER is None:
        with _VOICE_ROUTER_LOCK:
            if _VOICE_ROUTER is None:
                _VOICE_ROUTER = Router.from_config(recorder=None)
    return _VOICE_ROUTER



def _router() -> Router:
    global _ROUTER
    if _ROUTER is None:
        with _ROUTER_LOCK:
            if _ROUTER is None:
                _ROUTER = Router.from_config(recorder=Recorder())
    return _ROUTER


def _real_voice_config() -> dict:
    """读可选真实语音配置；文件缺失时按关闭处理。"""
    return envfmt.read_json(envfmt.path("configs", "real_voice.json"), {}) or {}


def _real_voice_state() -> dict:
    """给 /api/config 和页面用的真实语音状态（不初始化模型）。"""
    cfg = _real_voice_config()
    enabled = bool(cfg.get("enabled"))
    state = voice_availability(cfg)
    return {
        "enabled": enabled,
        "available": bool(state.get("available")),
        "reasons": state.get("reasons") or [],
        "asr": state.get("asr") or {},
        "tts": state.get("tts") or {},
        "tts_engine": state.get("tts_engine") or "edge-tts",
    }


def _voice_service() -> RealVoiceService:
    return RealVoiceService(_real_voice_config())


def _llm_state() -> dict:
    """给页面看的真实 LLM 配置状态（不返回 Key 内容）。"""
    cfg = envfmt.read_json(envfmt.path("configs", "providers.json"), {}) or {}
    primary = next((p for p in cfg.get("providers", []) if p.get("name") == "primary"), {})
    key_env = str(primary.get("api_key_env") or "DEEPSEEK_API_KEY")
    key_present = bool(os.environ.get(key_env))
    primary_enabled = bool(primary.get("enabled")) or bool(primary.get("auto_enable_with_key") and key_present)
    return {
        "key_present": key_present,
        "key_env": key_env,
        "primary_enabled": primary_enabled,
        "model": primary.get("model") or "",
    }


def _warm_real_voice() -> None:
    """启动后后台预加载 Vosk 模型，避免第一次点击说话等 4~8 秒。"""
    try:
        cfg = _real_voice_config()
        if not cfg.get("enabled"):
            return
        from ..voice import asr as voice_asr

        model_path = (cfg.get("asr") or {}).get("model_path")
        voice_asr.get_model(model_path)
        print("[voice] Vosk 模型已预加载", flush=True)
    except Exception as exc:  # noqa: BLE001 - 预加载失败不阻塞 mock 演示
        print(f"[voice] Vosk 预加载失败（点击时还会重试）：{type(exc).__name__}: {exc}", flush=True)


def _access():
    global _ACCESS
    if _ACCESS is None:
        _ACCESS = envfmt.JsonlWriter(envfmt.path("logs", "server_access.jsonl"))
    return _ACCESS


def parse_multipart(content_type: str, raw: bytes) -> tuple[dict, dict]:
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8", "replace")
    msg = email.message_from_bytes(header + raw)
    fields: dict[str, str] = {}
    files: dict[str, dict] = {}
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            cd = part.get("Content-Disposition") or ""
            if "form-data" not in cd:
                continue
            name = part.get_param("name", header="content-disposition") or ""
            payload = part.get_payload(decode=True) or b""
            filename = part.get_filename()
            if filename:
                files[name] = {"filename": filename, "size": len(payload), "data": payload}
            else:
                fields[name] = payload.decode(part.get_content_charset() or "utf-8", "replace")
    return fields, files


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"cmy-mock/{__version__}"

    # ---------- 基础 ----------
    def log_message(self, fmt, *args):  # noqa: A003
        if getattr(self.server, "quiet", True):
            return
        sys.stderr.write("[mock] " + (fmt % args) + "\n")

    def _read_body(self) -> bytes:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        return self.rfile.read(n) if n > 0 else b""

    def _send(self, status: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass
        self._log_access(status, len(body))

    def _log_access(self, status: int, nbytes: int) -> None:
        try:
            with _ACCESS_LOCK:
                _access().append(
                    {
                        "ts": envfmt.iso(),
                        "method": self.command,
                        "path": urllib.parse.urlparse(self.path).path,
                        "status": status,
                        "bytes": nbytes,
                        "ms": round(envfmt.perf_ms() - getattr(self, "_req_start", envfmt.perf_ms()), 2),
                    }
                )
        except Exception:  # noqa: BLE001 - 访问日志不能影响主流程
            pass

    def _json(self, status: int, obj, extra: dict | None = None):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), extra=extra)

    def _err(self, status: int, message: str):
        self._json(status, {"ok": False, "error": message})

    def _json_body(self):
        raw = self._read_body()
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            return None

    # ---------- 路由 ----------
    def do_OPTIONS(self):  # noqa: N802
        self._send(204, b"")

    def do_HEAD(self):  # noqa: N802
        self.do_GET()

    def do_GET(self):  # noqa: N802
        self._req_start = envfmt.perf_ms()
        try:
            path = urllib.parse.urlparse(self.path).path
            if path in ("/health", "/api/health"):
                return self._health()
            if path == "/api/config":
                return self._config()
            if path == "/api/version":
                return self._json(200, {"ok": True, "version": __version__, "name": "cmy-mock"})
            if path == "/api/status":
                return self._status()
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path.startswith("/web/"):
                return self._static(path[len("/web/") :])
            return self._static(path.lstrip("/"))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return self._err(500, "服务内部错误（已记录到控制台）")

    def do_POST(self):  # noqa: N802
        self._req_start = envfmt.perf_ms()
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/asr":
                return self._asr()
            if path == "/api/tts":
                return self._tts()
            if path == "/api/voice-query":
                return self._voice_query()
            if path == "/api/asr-chunk":
                return self._asr_chunk()
            if path == "/api/touch-detect":
                return self._touch()
            if path == "/api/spans":
                return self._spans()
            if path == "/api/chat":
                return self._chat(urllib.parse.parse_qs(parsed.query))
            if path == "/api/autotest":
                return self._autotest()
            if path == "/api/mock-llm":
                return self._mock_llm(urllib.parse.parse_qs(parsed.query))
            if path == "/api/echo":
                body = self._json_body()
                return self._json(200, {"ok": True, "echo": body})
            return self._err(404, f"未知接口 {path}")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return self._err(500, "服务内部错误（已记录到控制台）")

    # ---------- 具体处理 ----------
    def _health(self):
        self._json(
            200,
            {
                "ok": True,
                "status": "ok",
                "version": __version__,
                "uptime_ms": round((time.monotonic() - _STARTED) * 1000.0, 1),
                "server_time": envfmt.iso(),
            },
        )

    def _config(self):
        budget = envfmt.read_json(envfmt.path("configs", "latency_budget.json"), {})
        self._json(
            200,
            {
                "ok": True,
                "version": __version__,
                # 官方 FAQ 2026-11-12：后端与网页演示在同一台设备，不做跨设备局域网依赖。
                "mode": "single-machine",
                "stages": list(STAGES),
                "budget": budget,
                "warmup": (budget or {}).get("warmup") or {},
                "real_voice": _real_voice_state(),
                "llm": _llm_state(),
                "voice_build": VOICE_BUILD,
                "device_targets": envfmt.read_json(envfmt.path("configs", "device_targets.json"), {}),
                "image_size": touch.DEFAULT_IMAGE,
                "server_time": envfmt.iso(),
            },
        )

    def _static(self, relpath: str):
        rel = os.path.normpath(urllib.parse.unquote(relpath)).replace("\\", "/")
        if rel.startswith("..") or os.path.isabs(rel) or rel in ("", "."):
            return self._err(404, "路径不合法")
        full = os.path.join(envfmt.WEB, rel)
        if not os.path.isfile(full):
            return self._err(404, f"文件不存在：web/{rel}")
        ext = os.path.splitext(full)[1].lower()
        ctype = STATIC_TYPES.get(ext, "application/octet-stream")
        with open(full, "rb") as f:
            data = f.read()
        self._send(200, data, ctype)

    def _asr(self):
        ctype = self.headers.get("Content-Type", "")
        fields, files = {}, {}
        if "multipart/form-data" in ctype:
            fields, files = parse_multipart(ctype, self._read_body())
            payload = {
                "format": (fields.get("format") or "wav"),
                "sample_rate": int(fields.get("sample_rate") or 16000),
                "language": fields.get("language") or "zh",
                "duration_ms": (files.get("audio", {}).get("size", 0) // 32),
                "audio": "x" * min(64, files.get("audio", {}).get("size", 0)),
            }
        else:
            payload = self._json_body()
            if payload is None:
                return self._err(400, "请求体不是合法 JSON")
        result = asr.recognize(payload)
        result["received"] = {"fields": list(fields), "files": {k: v["size"] for k, v in files.items()}}
        self._json(200, result)

    def _tts(self):
        payload = self._json_body()
        if payload is None:
            return self._err(400, "请求体不是合法 JSON")
        text = str(payload.get("text") or "").strip()
        if not text:
            return self._err(400, "text 不能为空")
        if len(text) > 1000:
            return self._err(400, "text 超过 1000 字，请分段")
        t0 = envfmt.perf_ms()
        sample_rate = int(payload.get("sample_rate") or 24000)
        data = tts.synth_wav(text, sample_rate=sample_rate)
        first_byte_ms = envfmt.perf_ms() - t0
        self._send(
            200,
            data,
            "audio/wav",
            {
                "X-TTS-First-Byte-Ms": round(first_byte_ms, 1),
                "X-TTS-Sample-Rate": sample_rate,
                "X-TTS-Voice-Id": payload.get("voice_id") or "xiaomei",
                "X-TTS-Bytes": len(data),
            },
        )

    def _asr_chunk(self):
        """流式 ASR：页面边说边送 16k PCM；final=true 时返回整句文字。

        这样识别发生在“话音结束”之前，官方 2 秒计时里只剩最后一段解码。
        """
        payload = self._json_body()
        if payload is None:
            return self._err(400, "请求体不是合法 JSON")
        run_id = str(payload.get("run_id") or self.headers.get("X-Run-Id") or "").strip()
        if not run_id:
            return self._err(400, "缺少 run_id")
        final = bool(payload.get("final"))
        try:
            pcm = base64.b64decode(str(payload.get("pcm_base64") or ""), validate=True)
        except Exception:
            return self._err(400, "pcm_base64 无效")
        if len(pcm) > 2 * 1024 * 1024:
            return self._err(413, "单块音频太大")

        cfg = _real_voice_config()
        if not cfg.get("enabled"):
            return self._json(503, {"ok": False, "error": "真实语音未启用"})
        state = voice_availability(cfg)
        if not state.get("available"):
            return self._json(503, {"ok": False, "error": "真实语音依赖未就绪", "reasons": state.get("reasons") or []})

        asr_cfg = cfg.get("asr") or {}
        sample_rate = int(asr_cfg.get("sample_rate") or 16000)
        now = time.monotonic()
        try:
            with _ASR_LOCK:
                # 超时会话清理，避免浏览器异常关闭后长期占内存。
                for key in [k for k, v in _ASR_SESSIONS.items() if now - v["updated"] > 120]:
                    _ASR_SESSIONS.pop(key, None)
                session = _ASR_SESSIONS.get(run_id)
                if session is None:
                    if not pcm:
                        return self._err(400, "没有可识别的音频")
                    session = {
                        "rec": voice_asr.create_recognizer(sample_rate=sample_rate, model_path=asr_cfg.get("model_path")),
                        "updated": now,
                        "sample_rate": sample_rate,
                    }
                    _ASR_SESSIONS[run_id] = session
                session["updated"] = now
                partial = voice_asr.accept_chunk(session["rec"], pcm) if pcm else ""
                if not final:
                    return self._json(200, {"ok": True, "partial": partial})
                _ASR_SESSIONS.pop(run_id, None)
                result = voice_asr.finalize_recognizer(
                    session["rec"], sample_rate=session["sample_rate"], model_path=asr_cfg.get("model_path")
                )
            return self._json(200, {"ok": True, "text": result["text"], "partial": partial})
        except ASRUnavailable as exc:
            with _ASR_LOCK:
                _ASR_SESSIONS.pop(run_id, None)
            return self._json(503, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            with _ASR_LOCK:
                _ASR_SESSIONS.pop(run_id, None)
            return self._json(503, {"ok": False, "error": f"流式识别失败：{type(exc).__name__}: {exc}"})

    def _voice_query(self):
        """可选真实语音：一次请求完成 ASR → 回答 → TTS，返回 MP3 与分环节耗时。

        关闭或缺少 vosk/edge-tts/模型时返回 503，前端回退 mock；绝不假装 real。
        """
        payload = self._json_body()
        if payload is None:
            return self._err(400, "请求体不是合法 JSON")
        question = str(payload.get("question") or "").strip()
        audio = payload.get("audio_base64")
        if not question:
            if not isinstance(audio, str) or not audio.strip():
                return self._err(400, "audio_base64 或 question 至少填一个")
            if len(audio) > 16 * 1024 * 1024:
                return self._err(413, "录音太大（超过 16MB），请缩短说话时间")
        run_id = (self.headers.get("X-Run-Id") or payload.get("run_id") or new_run_id()).strip()

        state = _real_voice_state()
        if not state["enabled"]:
            return self._json(
                503,
                {
                    "ok": False,
                    "error": "真实语音未启用",
                    "reasons": ["把 configs/real_voice.json 的 enabled 改成 true 后重启服务"],
                },
            )
        if not state["available"]:
            return self._json(
                503,
                {"ok": False, "error": "真实语音依赖未就绪", "reasons": state.get("reasons") or []},
            )

        def answer_fn(question: str) -> dict:
            # 语音场景优先低延迟：限制回答长度，减少生成与播报时间。
            prompt = f"请用不超过40个字、简单友好地回答：{question}"
            env = _voice_router().complete(prompt, run_id=run_id)
            return {
                "text": env.get("text", ""),
                "provider": env.get("provider") or "unknown",
                "degraded": bool(env.get("degraded")),
            }

        try:
            if question:
                result = _voice_service().handle_question(question, answer_fn, run_id=run_id)
            else:
                result = _voice_service().handle_voice(audio, answer_fn, run_id=run_id)
        except voice_wav.AudioFormatError as exc:
            return self._err(400, str(exc))
        except (ASRUnavailable, TTSUnavailable) as exc:
            return self._json(503, {"ok": False, "error": str(exc), "reasons": [str(exc)]})
        except Exception as exc:  # noqa: BLE001
            return self._json(
                503,
                {
                    "ok": False,
                    "error": f"真实语音处理失败：{type(exc).__name__}: {exc}",
                    "reasons": [str(exc)[:200]],
                },
            )

        # 分环节 span 由浏览器按真实偏移写（含 server 耗时、derived=true），
        # 服务端不再重复写，避免报表把 asr/tts 计两次。
        self._json(200, {**result, "ok": True})

    def _touch(self):
        payload = self._json_body()
        if payload is None:
            return self._err(400, "请求体不是合法 JSON")
        for key in ("x", "y"):
            if key not in payload:
                return self._err(400, f"缺少 {key}")
        if "viewport" not in payload or "image_size" not in payload:
            return self._err(400, "缺少 viewport 或 image_size")
        self._json(200, touch.detect(payload))

    def _spans(self):
        payload = self._json_body()
        if payload is None:
            return self._err(400, "请求体不是合法 JSON")
        try:
            result = ingest(payload)
        except Exception as exc:  # noqa: BLE001
            return self._err(400, f"埋点写入失败：{exc}")
        self._json(200, {"ok": result["ok"], **result})

    def _autotest(self):
        """接收浏览器自动测试结果，落盘供命令行读取（无头环境用）。"""
        payload = self._json_body()
        if payload is None:
            return self._err(400, "请求体不是合法 JSON")
        out = envfmt.path("logs", "autotest_result.json")
        envfmt.write_json(out, payload)
        self._json(200, {"ok": True, "saved": envfmt.rel(out)})

    def _chat(self, qs: dict):
        """完整问答入口：主服务 → 备服务 → 缓存 → 固定话术。

        请求：POST /api/chat  {"prompt": "...", "run_id": "..."}
              推荐用请求头 X-Run-Id 透传，响应会原样带回。
        响应：统一信封（见 cmy/net/fallback.py），前端只看 ok/degraded/message。

        `?mode=http500` 等参数用于现场演示"上游挂了"：走故障模拟，但仍返回 200
        和可播的兜底文本，让前端能继续 TTS，而不是弹一个红色报错。
        """
        payload = self._json_body()
        if payload is None:
            return self._err(400, "请求体不是合法 JSON")
        prompt = str(payload.get("prompt") or "").strip() or "请讲一讲这一页的故事"
        run_id = (self.headers.get("X-Run-Id") or payload.get("run_id") or new_run_id()).strip()
        mode = (qs.get("mode") or ["ok"])[0]
        if mode not in MODES:
            return self._err(400, f"未知模式 {mode}，可选：{', '.join(MODES)}")
        t0 = envfmt.perf_ms()

        if mode != "ok":
            outcome = simulate(mode, _FAULT)
            delay = float(outcome.get("delay_s") or 0.0)
            if delay:
                time.sleep(min(delay, 6.0))
            body = outcome.get("body") or {}
            text = str(body.get("text") or "").strip()
            ok = int(outcome.get("status", 200)) == 200 and bool(text)
            if ok:
                env = envelope(
                    text=text,
                    degraded=False,
                    provider="forced",
                    attempts=[{"provider": "forced", "ok": True}],
                    took_ms=envfmt.perf_ms() - t0,
                    trace_id=run_id,
                )
            else:
                env = envelope(
                    text=CANNED_TEXT,
                    degraded=True,
                    provider=None,
                    attempts=[{"provider": "forced", "ok": False, "reason": mode}],
                    took_ms=envfmt.perf_ms() - t0,
                    trace_id=run_id,
                    fallback="static",
                    message="网络有点不稳定，先用备用内容继续。",
                    errors=[f"forced:{mode}"],
                )
        else:
            # Router 的熔断计数与缓存写入不是线程安全的，串行调用最省心；
            # 本地演示并发很低，这个锁不会成为瓶颈。
            # 注意：先取到 router 再加锁，避免在 _router() 内部重复获取同一把非重入锁。
            router = _router()
            with _ROUTER_LOCK:
                env = router.complete(prompt, run_id=run_id)

        if not str(env.get("text") or "").strip():
            env["text"] = CANNED_TEXT  # 保证前端永远有可播文本
        self._json(
            200,
            env,
            extra={
                "X-Run-Id": run_id,
                "X-Provider": str(env.get("provider") or "-"),
                "X-Degraded": "1" if env.get("degraded") else "0",
                "X-Chat-Took-Ms": env.get("took_ms", 0),
            },
        )

    def _status(self):
        """给探针页显示"网络状态"：哪些线路被熔断、当前是否降级。"""
        cfg = envfmt.read_json(envfmt.path("configs", "providers.json"), {}) or {}
        providers = [
            {"name": p.get("name"), "kind": p.get("kind"), "enabled": bool(p.get("enabled"))}
            for p in (cfg.get("providers") or [])
            if isinstance(p, dict)
        ]
        try:
            breakers = _router().health()
        except Exception as exc:  # noqa: BLE001 - 状态接口不能把服务拖垮
            breakers = [{"provider": "-", "state": "unknown", "error": str(exc)[:160]}]
        self._json(
            200,
            {
                "ok": True,
                "degraded": any(b.get("state") == "open" for b in breakers),
                "providers": providers,
                "breakers": breakers,
                "time": envfmt.iso(),
            },
        )

    def _mock_llm(self, qs: dict):
        mode = (qs.get("mode") or ["ok"])[0]
        if mode not in MODES:
            return self._err(400, f"未知模式 {mode}，可选：{', '.join(MODES)}")
        outcome = simulate(mode, _FAULT)
        delay = float(outcome.get("delay_s") or 0.0)
        if delay:
            time.sleep(delay)
        if "raw" in outcome:
            body = str(outcome["raw"]).encode("utf-8")
            return self._send(int(outcome.get("status", 200)), body, outcome.get("content_type", "text/html; charset=utf-8"))
        self._json(int(outcome.get("status", 200)), outcome.get("body", {}))


def redirect_to_log_dir(log_dir: str) -> None:
    """把本进程的 stdout/stderr 重定向到日志文件。

    这样启动脚本可以用 WMI 以"完全脱离父进程"的方式拉起服务（不继承控制台句柄），
    既不会拖住启动脚本，也保证日志不丢。
    """
    envfmt.ensure_dir(log_dir)
    out = open(os.path.join(log_dir, "server.out.log"), "a", encoding="utf-8", buffering=1)
    err = open(os.path.join(log_dir, "server.err.log"), "a", encoding="utf-8", buffering=1)
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    os.dup2(out.fileno(), 1)
    os.dup2(err.fileno(), 2)
    sys.stdout = out
    sys.stderr = err


def make_server(host: str = "127.0.0.1", port: int = 8765, quiet: bool = True) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    srv.block_on_close = False  # type: ignore[attr-defined]
    srv.quiet = quiet  # type: ignore[attr-defined]
    return srv


def serve_in_thread(host: str = "127.0.0.1", port: int = 0, quiet: bool = True):
    """测试用：后台起服务，返回 (server, thread, url)。"""
    srv = make_server(host, port, quiet)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, t, f"http://{host}:{srv.server_address[1]}"


def run(host: str = "127.0.0.1", port: int = 8765, quiet: bool = False, log_dir: str | None = None) -> int:
    if log_dir:
        redirect_to_log_dir(log_dir)
    srv = make_server(host, port, quiet)
    real_host, real_port = srv.server_address[0], srv.server_address[1]
    base = f"http://{real_host}:{real_port}"
    print("=" * 68)
    print(f"  纸书智伴 M4 · 本地 mock 服务  v{__version__}")
    print("=" * 68)
    print(f"  运行形态   : 单机（后端与网页同源，浏览器直接打开下面的地址）")
    print(f"  设备探针页 : {base}/")
    print(f"  健康检查   : {base}/health")
    print(f"  配置/门槛  : {base}/api/config")
    print(f"  埋点上报   : POST {base}/api/spans")
    print(f"  假模型回答 : POST {base}/api/mock-llm?mode={MODES[0]}")
    print(f"  故障开关   : mode = {', '.join(MODES)}")
    print("-" * 68)
    if real_host in ("127.0.0.1", "localhost", "::1"):
        print("  按 Ctrl+C 停止。官方演示形态是单机：浏览器用上面的 127.0.0.1 地址。")
    else:
        print("  注意：当前不在回环地址，浏览器会禁用麦克风；官方演示请用 127.0.0.1。")
    print("=" * 68, flush=True)
    # 真实语音开启时后台预加载模型；失败只打日志，不影响 mock 演示。
    threading.Thread(target=_warm_real_voice, name="voice-warmup", daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[mock] 已停止")
    finally:
        try:
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass
    return 0


def healthcheck(base_url: str, timeout_s: float = 3.0) -> int:
    import urllib.error
    import urllib.request

    base = base_url.rstrip("/")
    t0 = envfmt.perf_ms()
    try:
        with urllib.request.urlopen(base + "/health", timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            ms = envfmt.perf_ms() - t0
            print(f"[health] OK {base}/health  {ms:.0f}ms  version={data.get('version')}  uptime={data.get('uptime_ms')}ms")
            return 0
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        print(f"[health] FAIL {base}/health  {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="本地 mock 服务")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--log-dir", default=None, help="把 stdout/stderr 重定向到该目录（脱离父进程启动时用）")
    args = ap.parse_args(argv)
    return run(args.host, args.port, args.quiet, args.log_dir)


if __name__ == "__main__":
    sys.exit(main())
