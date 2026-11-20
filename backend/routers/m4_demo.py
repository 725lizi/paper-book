'''M4演示路由：书内问答、语音、视频片段定位、点击识别和会话历史。'''
from __future__ import annotations

import importlib
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool


router = APIRouter(tags=['m4-demo'])
REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = REPO_ROOT / '人工智能-冯硕腾'
PACKAGE_SRC = PACKAGE_ROOT / 'src'
if str(PACKAGE_SRC) not in sys.path:
    sys.path.insert(0, str(PACKAGE_SRC))


@lru_cache(maxsize=1)
def _service() -> Any:
    try:
        module = importlib.import_module('ai_book_engine.m4.service')
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f'M4算法模块加载失败：{type(exc).__name__}: {exc}') from exc
    return module.M4DemoService(PACKAGE_ROOT)


class AskTextIn(BaseModel):
    session_id: str = Field(default='demo', min_length=1, max_length=80)
    question: str = Field(..., min_length=1, max_length=1000)
    book_id: str | None = None


class AskAudioIn(BaseModel):
    session_id: str = Field(default='demo', min_length=1, max_length=80)
    audio_base64: str = Field(..., min_length=100)
    book_id: str | None = None


class TouchIn(BaseModel):
    session_id: str = Field(default='demo', min_length=1, max_length=80)
    page_no: int = Field(default=1, ge=1)
    x: float = Field(..., ge=0)
    y: float = Field(..., ge=0)
    book_id: str | None = None


@router.get('/m4/demo', summary='M4能力与样例入口')
async def m4_demo() -> dict[str, Any]:
    return _service().info()


@router.post('/m4/ask', summary='书内文字问答与视频片段定位')
async def m4_ask(payload: AskTextIn) -> dict[str, Any]:
    try:
        return await run_in_threadpool(_service().ask_text, payload.session_id, payload.question, payload.book_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/m4/command')
async def m4_command(payload: AskTextIn) -> dict[str, Any]:
    try:
        return await run_in_threadpool(
            _service().ask_text,
            payload.session_id,
            payload.question,
            payload.book_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/m4/ask-audio', summary='语音提问')
async def m4_ask_audio(payload: AskAudioIn) -> dict[str, Any]:
    try:
        return await run_in_threadpool(_service().ask_audio, payload.session_id, payload.audio_base64, payload.book_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        if type(exc).__name__ == 'M4Unavailable':
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        raise


@router.post('/m4/ask-voice-full', summary='ASR、证据问答与服务端TTS完整语音链路')
async def m4_ask_voice_full(payload: AskAudioIn) -> dict[str, Any]:
    try:
        return await run_in_threadpool(
            _service().ask_audio_full,
            payload.session_id,
            payload.audio_base64,
            payload.book_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        if type(exc).__name__ in {'M4Unavailable', 'TTSUnavailable', 'AudioFormatError'}:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        raise


@router.post('/m4/touch', summary='点击坐标到实例识别')
async def m4_touch(payload: TouchIn) -> dict[str, Any]:
    try:
        return await run_in_threadpool(_service().touch, payload.session_id, payload.page_no, payload.x, payload.y, payload.book_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/m4/history/{session_id}', summary='多模态会话历史')
async def m4_history(session_id: str) -> dict[str, Any]:
    return {'session_id': session_id, 'turns': _service().history(session_id)}

