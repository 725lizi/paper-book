'''M4演示路由：书内问答、语音、流式识别、触控识别和会话历史。'''
from __future__ import annotations

import base64
import importlib
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool


router = APIRouter(tags=['m4-demo'])
REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = REPO_ROOT / '人工智能-冯硕腾'
PACKAGE_SRC = PACKAGE_ROOT / 'src'
TOUCH_DIR = PACKAGE_ROOT / 'artifacts' / 'm4' / 'touch'
if str(PACKAGE_SRC) not in sys.path:
    sys.path.insert(0, str(PACKAGE_SRC))


def _repair_asset_paths(service: Any) -> None:
    """把产物里写死的绝对路径改成本机真实路径。

    背景：story_state.json 是当初在另一台机器上生成的，里面记的是
    C:\\Users\\TIANSHEN\\... 这样的绝对路径。换机器后文件不存在，点触控
    直接 500。这里按文件名回到 artifacts 下找同名图片，找不到就保持原样
    （让错误信息仍然指向原始路径，便于排查），只做修复不做兜底造数据。
    """
    story = getattr(service, 'story_state', None) or {}
    search_dirs = [
        PACKAGE_ROOT / 'artifacts' / 'samples',
        PACKAGE_ROOT / 'artifacts' / 'm1',
        PACKAGE_ROOT / 'artifacts',
    ]
    for page in story.get('pages', []) or []:
        raw = str(page.get('image_path') or '')
        if raw and Path(raw).exists():
            continue
        name = Path(raw.replace('\\', '/')).name
        if not name:
            continue
        for base in search_dirs:
            candidate = base / name
            if candidate.exists():
                page['image_path'] = str(candidate)
                break


@lru_cache(maxsize=1)
def _service() -> Any:
    try:
        module = importlib.import_module('ai_book_engine.m4.service')
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f'M4算法模块加载失败：{type(exc).__name__}: {exc}') from exc
    service = module.M4DemoService(PACKAGE_ROOT)
    _repair_asset_paths(service)
    return service


class AskTextIn(BaseModel):
    session_id: str = Field(default='demo', min_length=1, max_length=80)
    question: str = Field(..., min_length=1, max_length=1000)


class AskAudioIn(BaseModel):
    session_id: str = Field(default='demo', min_length=1, max_length=80)
    audio_base64: str = Field(..., min_length=100)


class AsrChunkIn(BaseModel):
    run_id: str = Field(..., min_length=1, max_length=80)
    pcm_base64: str = Field(..., min_length=4)
    sample_rate: int = Field(default=16000, ge=8000, le=48000)
    final: bool = False


class AsrResetIn(BaseModel):
    run_id: str = Field(..., min_length=1, max_length=80)


class TouchIn(BaseModel):
    session_id: str = Field(default='demo', min_length=1, max_length=80)
    page_no: int = Field(default=1, ge=1)
    x: float = Field(..., ge=0)
    y: float = Field(..., ge=0)
    #: 触控容差（原图像素）。44px 是移动端最小触控目标，按图片缩放换算后可放宽
    hit_radius: float = Field(default=44.0, ge=0, le=400)


@router.get('/m4/demo', summary='M4能力与样例入口')
async def m4_demo() -> dict[str, Any]:
    return _service().info()


@router.post('/m4/ask', summary='书内文字问答与视频片段定位')
async def m4_ask(payload: AskTextIn) -> dict[str, Any]:
    try:
        return await run_in_threadpool(_service().ask_text, payload.session_id, payload.question)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/m4/ask-audio', summary='语音提问（整段上传，兜底路径）')
async def m4_ask_audio(payload: AskAudioIn) -> dict[str, Any]:
    try:
        return await run_in_threadpool(_service().ask_audio, payload.session_id, payload.audio_base64)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        if type(exc).__name__ == 'M4Unavailable':
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        raise


@router.post('/m4/asr-chunk', summary='流式识别分片（说话过程中上传，降低首音前耗时）')
async def m4_asr_chunk(payload: AsrChunkIn) -> dict[str, Any]:
    from backend.voice import asr_stream

    try:
        pcm = base64.b64decode(payload.pcm_base64, validate=True)
    except Exception as exc:
        raise HTTPException(status_code=422, detail='PCM base64 无效') from exc
    try:
        return await run_in_threadpool(
            asr_stream.feed,
            payload.run_id,
            pcm,
            payload.sample_rate,
            payload.final,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except asr_stream.StreamingASRUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post('/m4/asr-reset', summary='丢弃一个流式识别会话')
async def m4_asr_reset(payload: AsrResetIn) -> dict[str, Any]:
    from backend.voice import asr_stream

    return {'run_id': payload.run_id, 'dropped': asr_stream.reset(payload.run_id)}


def _hit_info(x: float, y: float, bbox: Any, radius: float) -> dict[str, Any]:
    """判定点击是否命中候选框：落在框内，或离框不超过容差都算命中。

    容差的意义：孩子手指点按有偏差（移动端最小触控目标 44px），前端会把
    44 CSS px 换算成原图像素再传进来，避免“明明点在角色身上却判成没点中”。
    """
    if not bbox or len(bbox) != 4:
        return {"hit": False, "distance_px": None, "hit_radius": radius}
    x1, y1, x2, y2 = (float(value) for value in bbox)
    dx = max(x1 - x, 0.0, x - x2)
    dy = max(y1 - y, 0.0, y - y2)
    distance = round((dx * dx + dy * dy) ** 0.5, 1)
    return {"hit": distance <= max(0.0, radius), "distance_px": distance, "hit_radius": radius}


@router.post('/m4/touch', summary='点击坐标到实例识别')
async def m4_touch(payload: TouchIn) -> dict[str, Any]:
    try:
        result = await run_in_threadpool(
            _service().touch,
            payload.session_id,
            payload.page_no,
            payload.x,
            payload.y,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f'页面图片缺失，无法做触控识别：{exc}',
        ) from exc

    # 命中判定：落在候选框内，或离候选框不超过容差，都算点中
    selected = result.get('selected') or {}
    hit = _hit_info(payload.x, payload.y, selected.get('bbox'), payload.hit_radius)
    if selected.get('contains_click'):
        hit['hit'] = True
    result.update(hit)
    result['hint'] = None if hit['hit'] else '没点中目标，请再点一下画面里的角色或物品。'

    overlay_path = result.get('overlay_path')
    if overlay_path:
        result['overlay_url'] = f"/api/m4/overlay/{Path(overlay_path).name}"
    return result


@router.get('/m4/overlay/{filename}', summary='触控标注图（服务端画好的候选框）')
async def m4_overlay(filename: str) -> FileResponse:
    name = Path(filename).name
    if not name.lower().endswith('.png'):
        raise HTTPException(status_code=404, detail='只提供 png 标注图')
    target = TOUCH_DIR / name
    if not target.exists():
        raise HTTPException(status_code=404, detail=f'标注图不存在：{name}')
    return FileResponse(target, media_type='image/png')


@router.get('/m4/history/{session_id}', summary='多模态会话历史')
async def m4_history(session_id: str) -> dict[str, Any]:
    return {'session_id': session_id, 'turns': _service().history(session_id)}