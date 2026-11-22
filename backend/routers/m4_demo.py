'''M4演示路由：书内问答、语音、流式识别、触控识别和会话历史。'''
from __future__ import annotations

import base64
import importlib
import json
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
FRAME_DIR = PACKAGE_ROOT / 'artifacts' / 'm4' / 'frames'
MEDIA_DIR = PACKAGE_ROOT / 'artifacts' / 'm4' / 'media'
ANNOTATION_DIR = REPO_ROOT / 'config' / 'touch_annotations'
#: 单帧图片 base64 上限（约 9MB 原图），防止误传整段视频
MAX_FRAME_BASE64 = 12 * 1024 * 1024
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


class CacheResetIn(BaseModel):
    clear_tts: bool = True
    clear_asr: bool = True


class TouchFrameIn(BaseModel):
    """视频某一帧上的点击：图片是浏览器当前暂停帧的截图。"""

    session_id: str = Field(default='demo', min_length=1, max_length=80)
    image_base64: str = Field(..., min_length=100)
    x: float = Field(..., ge=0)
    y: float = Field(..., ge=0)
    hit_radius: float = Field(default=44.0, ge=0, le=400)
    frame_ms: float | None = None
    page_no: int | None = None
    prev_bbox: list[float] | None = None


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


def _normalize_query(text: str) -> dict[str, Any]:
    """领域纠错（近音字/书名固定搭配），返回原文与纠错后文本。

    纠错表由算法侧维护（`backend.voice.normalization`，冯硕腾域内别名表）；
    这边只做“调用 + 记录”，没有该模块时原样返回，行为不变。
    """
    try:
        from backend.voice import normalization as norm

        return norm.normalize_voice_query(text).to_dict()
    except Exception:
        return {
            'original': text,
            'normalized': text,
            'changed': False,
            'corrections': [],
            'available': False,
        }


@router.post('/m4/ask', summary='书内文字问答与视频片段定位')
async def m4_ask(payload: AskTextIn) -> dict[str, Any]:
    normalization = _normalize_query(payload.question)
    effective = normalization.get('normalized') or payload.question
    try:
        result = await run_in_threadpool(_service().ask_text, payload.session_id, effective)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not isinstance(result, dict):
        result = {}
    result['original_question'] = payload.question
    result['normalized_query'] = effective
    result['normalization'] = normalization
    result.setdefault('qa_detail', {})
    if isinstance(result['qa_detail'], dict):
        result['qa_detail'].setdefault('normalized_query', effective)
    return result


@router.post('/m4/ask-audio', summary='语音提问（整段上传，兜底路径）')
async def m4_ask_audio(payload: AskAudioIn) -> dict[str, Any]:
    # 整段上传必然慢（Vosk 约 0.7 倍实时），只在流式不可用时才该出现。
    # 打一行日志，方便现场一眼看出“到底是流式没走，还是在测别的东西”。
    print(
        f"[m4] 整段上传兜底被调用（session={payload.session_id}），"
        "本次走的是慢路径，不应计入 2 秒达标率",
        flush=True,
    )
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
    except Exception as exc:
        # 分片失败在页面侧只会表现为“退回整段上传”，不把原因打出来就永远查不到根因
        print(
            f"[m4] asr-chunk 失败 run={payload.run_id} bytes={len(pcm)} "
            f"final={payload.final}: {type(exc).__name__}: {exc}",
            flush=True,
        )
        raise HTTPException(status_code=500, detail=f'流式识别分片处理失败：{type(exc).__name__}') from exc


@router.post('/m4/asr-reset', summary='丢弃一个流式识别会话')
async def m4_asr_reset(payload: AsrResetIn) -> dict[str, Any]:
    from backend.voice import asr_stream

    return {'run_id': payload.run_id, 'dropped': asr_stream.reset(payload.run_id)}


@router.post('/m4/asr-redecode', summary='对刚说的一段话做整段重识别（提升准确率）')
async def m4_asr_redecode(payload: AsrResetIn) -> dict[str, Any]:
    """流式结果为空或置信度低时，用服务端留存的音频再整段识别一次。

    为什么不直接让浏览器重传 WAV：音频已经在服务端内存里，省一次往返；
    而且整段解码比逐片解码更准（Vosk 整段上下文更完整）。
    """
    from backend.voice import asr_stream

    try:
        return await run_in_threadpool(asr_stream.redecode, payload.run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except asr_stream.StreamingASRUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/m4/asr-metrics', summary='语音稳定性计数（空结果率/低置信度率）')
async def m4_asr_metrics() -> dict[str, Any]:
    from backend.voice import asr_stream

    return asr_stream.metrics()


def _hit_info(x: float, y: float, bbox: Any, radius: float) -> dict[str, Any]:
    """判定点击是否命中候选框：落在框内，或离框不超过容差都算命中。

    容差的意义：孩子手指点按有偏差（移动端最小触控目标 44px），前端会把
    44 CSS px 换算成原图像素再传进来，避免“明明点在角色身上却判成没点中”。

    bbox 不合法（None/不是 4 个数/含非数字）时一律返回未命中，**不抛异常**：
    触控是现场演示路径，宁可提示“再点一下”，也不能 500 白屏。
    """
    radius = max(0.0, float(radius or 0.0))
    try:
        if not bbox or len(bbox) != 4:
            raise TypeError("bbox 不是 4 个数")
        x1, y1, x2, y2 = (float(value) for value in bbox)
    except (TypeError, ValueError):
        return {"hit": False, "distance_px": None, "hit_radius": radius, "bbox": list(bbox or [])}
    # 允许前后两个角点顺序写反
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    dx = max(left - x, 0.0, x - right)
    dy = max(top - y, 0.0, y - bottom)
    distance = round((dx * dx + dy * dy) ** 0.5, 1)
    return {
        "hit": distance <= radius,
        "distance_px": distance,
        "hit_radius": radius,
        "bbox": [round(value, 1) for value in (x1, y1, x2, y2)],
    }


def _point_in_bbox(x: float, y: float, bbox: Any) -> bool:
    try:
        x1, y1, x2, y2 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return False
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    return left <= x <= right and top <= y <= bottom


def _bbox_area(bbox: Any) -> float:
    try:
        x1, y1, x2, y2 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return float('inf')
    return abs(x2 - x1) * abs(y2 - y1)


def _bbox_center_distance(x: float, y: float, bbox: Any) -> float:
    try:
        x1, y1, x2, y2 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return float('inf')
    return ((x - (x1 + x2) / 2) ** 2 + (y - (y1 + y2) / 2) ** 2) ** 0.5


def _refine_selection(
    result: dict[str, Any],
    targets: list[dict[str, Any]],
    x: float,
    y: float,
    radius: float,
) -> dict[str, Any]:
    """在 CV 结果上做一次“精度修正”，解决“点小物件却选中大背景”的老问题。

    三条规则，按优先级：
    1. 已知标注目标优先：点击落在已知目标框内/容差内 → 直接选中它（标注是准的）；
    2. 多个候选都包含点击时，**选面积最小的**（大背景轮廓往往面积巨大，会把小物件吃掉）；
    3. 都不包含点击时，选离点击最近的那个（而不是得分最高的那个）。
    """
    candidates = [dict(item) for item in (result.get('candidates') or []) if isinstance(item, dict)]
    reason = 'cv_score'

    # 1) 已知标注命中：以标注为准。多个标注同时命中时，
    #    先比“离框距离”，再比“框面积”（小目标优先），避免大树/彩虹这类大框抢选。
    matched: list[tuple[float, float, dict[str, Any]]] = []
    for target in targets:
        bbox = target.get('bbox')
        if not bbox:
            continue
        distance = _distance_to_bbox(x, y, bbox)
        tolerance = _target_tolerance(target, radius)
        if distance <= tolerance:
            matched.append((distance, _bbox_area(bbox), target))
    if matched:
        matched.sort(key=lambda item: (item[0], item[1]))
        distance, _area, best = matched[0]
        selected = {
            'bbox': [float(v) for v in best['bbox']],
            'score': 1.0,
            'contains_click': _point_in_bbox(x, y, best['bbox']),
            'source': best.get('source', 'annotation'),
            'name': best.get('name'),
        }
        result['selected'] = selected
        result['selection_reason'] = 'annotation'
        result['target_name'] = best.get('name')
        result['target_kind'] = best.get('kind')
        result['target_description'] = best.get('description') or ''
        result['target_match'] = {
            'iou': 1.0,
            'source': best.get('source', 'annotation'),
            'distance_px': round(distance, 1),
        }
        others = [
            {
                'name': item[2].get('name'),
                'kind': item[2].get('kind'),
                'distance_px': round(item[0], 1),
                'bbox': item[2].get('bbox'),
            }
            for item in matched[1:]
        ]
        result['annotation_candidates'] = others
        result['clarification'] = (
            '附近有几个目标，你指的是哪一个？' if others else None
        )
        return result

    if not candidates:
        return result

    # 2) 选“包含点击且面积最小”的候选
    containing = [item for item in candidates if _point_in_bbox(x, y, item.get('bbox'))]
    if containing:
        chosen = min(containing, key=lambda item: _bbox_area(item.get('bbox')))
        reason = 'smallest_containing'
    else:
        # 3) 都不包含时，取离点击最近的
        chosen = min(candidates, key=lambda item: _bbox_center_distance(x, y, item.get('bbox')))
        reason = 'nearest'

    result['selected'] = chosen
    result['selection_reason'] = reason
    # 候选按“是否包含点击 + 面积小 + 离得近”重新排序，前端展示更符合直觉
    result['candidates'] = sorted(
        candidates,
        key=lambda item: (
            0 if _point_in_bbox(x, y, item.get('bbox')) else 1,
            _bbox_area(item.get('bbox')),
            _bbox_center_distance(x, y, item.get('bbox')),
        ),
    )
    result['ambiguous'] = bool(result.get('ambiguous')) and len(result['candidates']) > 1
    return result


def _page_entry(service: Any, page_no: int) -> dict[str, Any] | None:
    """在 story_state 里找某一页（页码可能是字符串，统一转 int 比）。"""
    story = getattr(service, 'story_state', {}) or {}
    for page in story.get('pages', []) or []:
        try:
            if int(page.get('page_no', 0)) == int(page_no):
                return page
        except (TypeError, ValueError):
            continue
    return None


def _page_context(service: Any, page_no: int) -> dict[str, Any]:
    """这一页已知的内容：场景、情节、人物、物件、OCR 原文。

    作用：触控没点中时也有东西可展示，而不是只弹一句“无元素”。
    """
    page = _page_entry(service, page_no)
    if not page:
        return {}
    understanding = page.get('understanding') or {}
    ocr = page.get('ocr') or {}
    return {
        'scene': understanding.get('scene'),
        'summary': understanding.get('summary'),
        'action': understanding.get('action'),
        'emotion': understanding.get('emotion'),
        'characters': list(understanding.get('characters') or []),
        'objects': list(understanding.get('objects') or []),
        'ocr_text': ocr.get('text'),
        'understanding_mode': page.get('understanding_mode'),
        'confidence': understanding.get('confidence'),
    }


def _annotation_targets(page_no: int) -> list[dict[str, Any]]:
    """读取人工标注（config/touch_annotations/page_N.json）。

    标注是“准的真值”：有标注的页面，点击命中以标注为准，模型只负责没有标注时的候选。
    既提高准确率，也让“点哪识别哪”可解释。
    """
    path = ANNOTATION_DIR / f'page_{int(page_no)}.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    targets: list[dict[str, Any]] = []
    for item in data.get('targets') or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or '').strip()
        bbox = item.get('bbox')
        if not name or not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        try:
            box = [float(value) for value in bbox]
        except (TypeError, ValueError):
            continue
        targets.append(
            {
                'name': name,
                'bbox': box,
                'kind': str(item.get('kind') or 'object'),
                'description': str(item.get('description') or ''),
                'source': 'annotation',
            }
        )
    return targets


def _page_size(page_no: int) -> tuple[float, float]:
    """页面尺寸：优先用标注文件里记录的 size（保证与坐标同一坐标系）。"""
    path = ANNOTATION_DIR / f'page_{int(page_no)}.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        size = data.get('size') or []
        if len(size) == 2:
            return float(size[0]), float(size[1])
    except (OSError, ValueError):
        pass
    return 960.0, 720.0


def _target_tolerance(target: dict[str, Any], radius: float) -> float:
    """小目标给一点额外宽容：否则 44px 对孩子的手指来说还是太苛刻。"""
    x1, y1, x2, y2 = (float(v) for v in target['bbox'])
    short_side = min(abs(x2 - x1), abs(y2 - y1))
    return max(radius, min(short_side * 0.5, radius * 1.5))


def _known_targets(service: Any, page_no: int) -> list[dict[str, Any]]:
    """本页已知的、带坐标的目标：人工标注优先，其次 manifest 真值，最后页面自带 targets。"""
    targets: list[dict[str, Any]] = list(_annotation_targets(page_no))

    manifest = getattr(service, 'manifest', {}) or {}
    case = manifest.get('click_case') or {}
    try:
        matches = int(case.get('page_no', 0) or 0) == int(page_no)
    except (TypeError, ValueError):
        matches = False
    if case and matches and case.get('target'):
        if not any(item['name'] == case.get('target') for item in targets):
            try:
                box = [float(v) for v in (case.get('expected_bbox') or [])]
            except (TypeError, ValueError):
                box = []
            if len(box) == 4:
                targets.append(
                    {
                        'name': case.get('target'),
                        'bbox': box,
                        'source': 'manifest',
                        'kind': 'object',
                        'description': '',
                    }
                )

    page = _page_entry(service, page_no) or {}
    for item in page.get('targets') or []:
        if isinstance(item, dict) and item.get('name') and item.get('bbox'):
            targets.append(
                {
                    'name': item.get('name'),
                    'bbox': item.get('bbox'),
                    'source': 'page_targets',
                    'kind': item.get('kind', 'object'),
                    'description': str(item.get('description') or ''),
                }
            )

    valid: list[dict[str, Any]] = []
    for target in targets:
        bbox = target.get('bbox')
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            valid.append(target)
    return valid


def _iou(box_a: Any, box_b: Any) -> float:
    try:
        ax1, ay1, ax2, ay2 = (float(v) for v in box_a)
        bx1, by1, bx2, by2 = (float(v) for v in box_b)
    except (TypeError, ValueError):
        return 0.0
    inter_w = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    inter_h = max(0.0, min(ay2, by2) - max(ay1, by1))
    intersection = inter_w * inter_h
    union = max(1e-6, (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - intersection)
    return intersection / union


def _name_selected(selected: dict[str, Any], targets: list[dict[str, Any]]):
    """CV 只给出一个框，用已知标注把名字对上去（IoU ≥ 0.3 视为同一个目标）。"""
    best = None
    for target in targets:
        score = _iou(selected.get('bbox'), target.get('bbox'))
        if score >= 0.3 and (best is None or score > best[0]):
            best = (score, target)
    return best


def _distance_to_bbox(x: float, y: float, bbox: Any) -> float:
    try:
        x1, y1, x2, y2 = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return float('inf')
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    dx = max(left - x, 0.0, x - right)
    dy = max(top - y, 0.0, y - bottom)
    return (dx * dx + dy * dy) ** 0.5


def _nearest_target(x: float, y: float, targets: list[dict[str, Any]]):
    best = None
    for target in targets:
        distance = _distance_to_bbox(x, y, target.get('bbox'))
        if best is None or distance < best[1]:
            best = (target, distance)
    return best


@router.post('/m4/touch', summary='点击坐标到实例识别')
async def m4_touch(payload: TouchIn) -> dict[str, Any]:
    import time as _time

    started = _time.perf_counter()
    service = _service()
    try:
        result = await run_in_threadpool(
            service.touch,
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

    if not isinstance(result, dict):
        result = {}

    # 候选对象统一成 dict 或 None：前端可以直接判空，不会因为 selected 为 null 崩页面
    selected = result.get('selected')
    if not isinstance(selected, dict):
        selected = None
        result['selected'] = None
    else:
        result['selected'] = selected
    if not isinstance(result.get('candidates'), list):
        result['candidates'] = []

    # 本页“已知信息”：即使没点中，也要让人看见这一页有什么人物/物件/场景，
    # 而不是只显示一句“无元素”。
    context = _page_context(service, payload.page_no)
    targets = _known_targets(service, payload.page_no)
    result['page_context'] = context
    result['known_targets'] = targets

    # 精度修正：标注优先 → 包含点击里选面积最小的 → 否则取最近的；修掉“点小物件选中大背景”
    result = _refine_selection(result, targets, payload.x, payload.y, payload.hit_radius)
    selected = result.get('selected') if isinstance(result.get('selected'), dict) else None

    hit = _hit_info(payload.x, payload.y, (selected or {}).get('bbox'), payload.hit_radius)
    if selected and selected.get('contains_click'):
        hit['hit'] = True

    # 模型兜底候选如果是一大片区域（草地/天空/整页），不能算“点中物体”：
    # 否则在空白处一点就“命中”，现场会显得很不准。
    if hit['hit'] and (result.get('selection_reason') or 'cv_score') != 'annotation' and selected:
        page_width, page_height = _page_size(payload.page_no)
        area_ratio = _bbox_area(selected.get('bbox')) / max(1.0, page_width * page_height)
        if area_ratio > 0.2 or str(selected.get('candidate_id') or '') == 'fallback_local':
            hit['hit'] = False
            result['weak_candidate'] = True
    result.update(hit)
    if selected and not result.get('target_name'):
        named = _name_selected(selected, targets)
        if named:
            result['target_name'] = named[1]['name']
            result['target_kind'] = named[1].get('kind')
            result['target_description'] = named[1].get('description') or ''
            result['target_match'] = {'iou': round(named[0], 3), 'source': named[1]['source']}
    nearest = _nearest_target(payload.x, payload.y, targets)
    if nearest:
        target, distance = nearest
        result['nearest_target'] = {
            'name': target['name'],
            'bbox': target['bbox'],
            'distance_px': round(distance, 1),
        }
        # 点偏了但离某个已知目标很近：明确告诉用户“你可能想点的是 X”
        if not hit['hit'] and distance <= max(payload.hit_radius * 3, 150):
            result['suggested_target'] = target['name']

    if hit['hit']:
        result['hint'] = None
    elif result.get('suggested_target'):
        result['hint'] = f'没点中具体目标，你可能想点的是「{result["suggested_target"]}」，可以再点准一点。'
    elif selected:
        result['hint'] = '没点中目标，请再点一下画面里的角色或物品。'
    elif context.get('objects') or context.get('characters'):
        names = '、'.join((context.get('characters') or []) + (context.get('objects') or []))
        result['hint'] = f'这一页没有识别到可点击的轮廓；本页出现的内容有：{names}。'
    else:
        result['hint'] = '这一页没有找到可点击的目标，换个位置或换一页再点。'

    # 回显请求参数，方便现场对着屏幕核对“点的是哪一页、哪个坐标”
    result['page_no'] = payload.page_no
    result['tap'] = {'x': round(float(payload.x), 1), 'y': round(float(payload.y), 1)}
    result['elapsed_ms'] = round((_time.perf_counter() - started) * 1000, 2)

    overlay_path = result.get('overlay_path')
    result['overlay_url'] = f"/api/m4/overlay/{Path(overlay_path).name}" if overlay_path else None
    return result


@router.get('/m4/voice-status', summary='流式识别会话与模型状态')
async def m4_voice_status() -> dict[str, Any]:
    from backend.voice import asr as asr_tools
    from backend.voice import asr_stream

    available = False
    detail = ''
    try:
        available = bool(asr_tools.model_available())
    except Exception as exc:  # 模型探测本身不能把健康检查打挂
        detail = f'{type(exc).__name__}: {exc}'
    return {
        'asr_available': available,
        'detail': detail,
        **asr_stream.snapshot(),
    }


@router.post('/m4/cache/reset', summary='清空本地语音缓存（冷启动基准测试用）')
async def m4_cache_reset(payload: CacheResetIn | None = None) -> dict[str, Any]:
    """把 TTS 音频缓存与流式识别会话清干净，得到可复现的“冷启动”状态。

    为什么需要它：TTS 命中本地缓存时首音接近 0ms，命中率不同会得出完全不同的
    “达标成绩”。基准测试必须先显式清缓存，再把冷启动 / 缓存未命中 / 缓存命中
    分开统计，不能混在一起报一个平均数。
    """
    from backend.voice import asr_stream

    clear_tts = True if payload is None else payload.clear_tts
    clear_asr = True if payload is None else payload.clear_asr
    result: dict[str, Any] = {'tts_cleared': 0, 'asr_cleared': 0, 'tts_cache_supported': False}
    if clear_tts:
        try:
            from backend.voice import tts as tts_tools

            cache = getattr(tts_tools, '_TTS_CACHE', None)
            if cache is None:
                result['tts_note'] = '当前版本没有 TTS 缓存（浏览器播报或未启用 edge-tts 缓存）'
            else:
                with getattr(tts_tools, '_TTS_CACHE_LOCK', None) or _NullLock():
                    result['tts_cleared'] = len(cache)
                    cache.clear()
                result['tts_cache_supported'] = True
        except Exception as exc:  # pragma: no cover - 防御性
            result['tts_error'] = f'{type(exc).__name__}: {exc}'
    if clear_asr:
        result['asr_cleared'] = asr_stream.reset_all()
    return result


class _NullLock:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@router.post('/m4/touch-frame', summary='暂停帧点击：识别视频画面上的物体')
async def m4_touch_frame(payload: TouchFrameIn) -> dict[str, Any]:
    """浏览器把视频暂停在某一帧、把该帧截成图片传上来，再给点击坐标。

    为什么要走“传帧”而不是服务端抽帧：现场视频可能来自吴宇婷的本地产物，
    服务端不一定有同一个文件；传帧能保证“看到哪一帧就识别哪一帧”，
    也便于以后接平板截屏/投屏画面。
    """
    import base64 as _b64
    import time as _time

    started = _time.perf_counter()
    if len(payload.image_base64) > MAX_FRAME_BASE64:
        raise HTTPException(status_code=413, detail='帧图片过大（超过约 9MB）')
    try:
        data = _b64.b64decode(payload.image_base64, validate=True)
    except Exception as exc:
        raise HTTPException(status_code=422, detail='帧图片 base64 无效') from exc

    FRAME_DIR.mkdir(parents=True, exist_ok=True)
    stamp = int(_time.time() * 1000)
    frame_path = FRAME_DIR / f'frame_{stamp}.png'
    frame_path.write_bytes(data)

    def _ground() -> dict[str, Any]:
        from ai_book_engine.grounding import click_grounding

        return click_grounding(frame_path, payload.x, payload.y)

    try:
        result = await run_in_threadpool(_ground)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=f'帧图片不可用：{exc}') from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f'帧识别失败：{type(exc).__name__}: {exc}') from exc
    if not isinstance(result, dict):
        result = {}

    overlay = result.pop('overlay', None)
    overlay_url = None
    if overlay is not None:
        import cv2

        TOUCH_DIR.mkdir(parents=True, exist_ok=True)
        overlay_path = TOUCH_DIR / f'frame_{stamp}.png'
        ok, encoded = cv2.imencode('.png', overlay)
        if ok:
            encoded.tofile(str(overlay_path))
            overlay_url = f'/api/m4/overlay/{overlay_path.name}'

    selected = result.get('selected') if isinstance(result.get('selected'), dict) else None
    result['selected'] = selected
    if not isinstance(result.get('candidates'), list):
        result['candidates'] = []

    # 跨帧一致性：上一帧选过同一个物体时，优先沿用（避免逐帧微调时“名字跳来跳去”）
    if payload.prev_bbox and selected:
        overlap = _iou(selected.get('bbox'), payload.prev_bbox)
        if overlap < 0.3:
            for candidate in result['candidates']:
                if _iou(candidate.get('bbox'), payload.prev_bbox) >= 0.5:
                    candidate = dict(candidate)
                    candidate['score'] = max(float(candidate.get('score') or 0.0), 0.9)
                    result['selected'] = candidate
                    selected = candidate
                    result['selection_reason'] = 'continuity'
                    result['continuity'] = True
                    hit = _hit_info(payload.x, payload.y, candidate.get('bbox'), payload.hit_radius)
                    if candidate.get('contains_click'):
                        hit['hit'] = True
                    result.update(hit)
                    break
        else:
            result['continuity'] = True

    hit = _hit_info(payload.x, payload.y, (selected or {}).get('bbox'), payload.hit_radius)
    if selected and selected.get('contains_click'):
        hit['hit'] = True
    result.update(hit)
    result['hint'] = None if hit['hit'] else '这一帧没点中目标，可以按帧微调后再点一次。'
    result['input_modality'] = 'touch_frame'
    result['frame_ms'] = payload.frame_ms
    result['tap'] = {'x': round(float(payload.x), 1), 'y': round(float(payload.y), 1)}
    result['elapsed_ms'] = round((_time.perf_counter() - started) * 1000, 2)
    result['overlay_url'] = overlay_url
    if payload.page_no:
        result['page_no'] = payload.page_no
        result['page_context'] = _page_context(_service(), payload.page_no)
    else:
        result['page_no'] = None
    return result


@router.get('/m4/media/{filename}', summary='演示视频/媒体文件')
async def m4_media(filename: str) -> FileResponse:
    name = Path(filename).name
    if not name.lower().endswith(('.mp4', '.webm', '.png', '.jpg')):
        raise HTTPException(status_code=404, detail='只提供 mp4/webm/png/jpg')
    target = MEDIA_DIR / name
    if not target.exists():
        raise HTTPException(status_code=404, detail=f'媒体文件不存在：{name}')
    return FileResponse(target)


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