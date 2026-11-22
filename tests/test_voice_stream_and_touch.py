"""语音流式识别与触控命中的离线测试（不联网、不加载模型）。

运行：
    python -m pytest tests/test_voice_stream_and_touch.py -q
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.voice import asr_stream  # noqa: E402
from backend.routers.m4_demo import _hit_info  # noqa: E402


class FakeRecognizer:
    """假识别器：只按输入长度吐固定文本，用来验证会话管理而不加载模型。"""

    def __init__(self, *args, **kwargs) -> None:
        self.fed = 0
        self.finalized = False

    def AcceptWaveform(self, data: bytes) -> bool:
        self.fed += len(data)
        return False

    def PartialResult(self) -> str:
        return '{"partial": "你在"}'

    def Result(self) -> str:
        return '{"text": "在说"}'

    def FinalResult(self) -> str:
        self.finalized = True
        return '{"text": " 你在 说什么 "}'


@pytest.fixture(autouse=True)
def fake_recognizer(monkeypatch):
    monkeypatch.setattr(asr_stream, "_new_recognizer", lambda rate, path: FakeRecognizer())
    asr_stream._SESSIONS.clear()
    yield
    asr_stream._SESSIONS.clear()


def test_streaming_session_accumulates_and_finalizes():
    # 上传是“入队即返回”，解码在后台线程；所以分片数要在收尾时才有最终值
    asr_stream.feed("run-1", b"\x00\x00" * 160, final=False)
    asr_stream.feed("run-1", b"\x00\x00" * 160, final=False)
    last = asr_stream.feed("run-1", b"\x00\x00" * 160, final=True)

    assert last["final"] is True
    assert last["ok"] is True
    assert last["chunks"] == 3
    assert last["timed_out"] is False
    assert last["audio_ms"] == pytest.approx(30.0, rel=0.01)
    # 中文结果去空格
    assert last["text"] == "你在说什么"
    # 收尾后会话必须被丢弃，避免内存泄漏
    assert asr_stream.active_sessions() == 0


def test_partial_text_is_normalized():
    asr_stream.feed("run-2", b"\x00\x00" * 8)
    # 后台解码有极短延迟，轮询一下等它写出 partial
    deadline = time.time() + 2.0
    partial = None
    while time.time() < deadline:
        partial = asr_stream._SESSIONS["run-2"].partial
        if partial:
            break
        time.sleep(0.01)
    assert partial == "你在"
    asr_stream.reset("run-2")


def test_rejects_bad_payload():
    with pytest.raises(ValueError):
        asr_stream.feed("", b"\x00\x00")
    with pytest.raises(ValueError):
        asr_stream.feed("run", b"")
    with pytest.raises(ValueError):
        asr_stream.feed("run", b"\x00")  # 奇数字节
    with pytest.raises(ValueError):
        asr_stream.feed("run", b"\x00\x00" * (asr_stream.MAX_CHUNK_BYTES // 2 + 1))


def test_reset_drops_session():
    asr_stream.feed("run-3", b"\x00\x00" * 8)
    assert asr_stream.active_sessions() == 1
    assert asr_stream.reset("run-3") is True
    assert asr_stream.reset("run-3") is False
    assert asr_stream.active_sessions() == 0


def test_expired_sessions_are_cleaned(monkeypatch):
    asr_stream.feed("run-4", b"\x00\x00" * 8)
    session = asr_stream._SESSIONS["run-4"]
    session.touched_at -= asr_stream.SESSION_TTL_SECONDS + 1
    assert asr_stream.active_sessions() == 0


def test_hit_inside_box_and_within_radius():
    bbox = [100, 100, 140, 140]
    inside = _hit_info(120, 120, bbox, 44)
    assert inside["hit"] is True and inside["distance_px"] == 0.0

    near = _hit_info(160, 120, bbox, 44)  # 距离 20，在容差内
    assert near["hit"] is True and near["distance_px"] == 20.0

    far = _hit_info(200, 120, bbox, 44)  # 距离 60，超出容差
    assert far["hit"] is False and far["distance_px"] == 60.0

    diagonal = _hit_info(144, 144, bbox, 44)  # 斜向 4√2 ≈ 5.66
    assert diagonal["hit"] is True and diagonal["distance_px"] == pytest.approx(5.7, abs=0.1)


def test_hit_without_bbox_is_false():
    result = _hit_info(10, 10, None, 44)
    assert result["hit"] is False
    assert result["distance_px"] is None
    assert result["hit_radius"] == 44


def test_hit_info_tolerates_bad_bbox():
    """bbox 脏数据（长度不对/含非数字）只判未命中，不能抛异常把接口打成 500。"""
    for bad in ([], [1, 2, 3], ["a", "b", "c", "d"], None):
        result = _hit_info(10, 10, bad, 44)
        assert result["hit"] is False
        assert result["distance_px"] is None


def test_hit_info_accepts_reversed_corners():
    """有的标注文件会把两个角点写反，判定要照样成立。"""
    normal = _hit_info(120, 120, [100, 100, 140, 140], 0)
    reversed_box = _hit_info(120, 120, [140, 140, 100, 100], 0)
    assert normal["hit"] is True and reversed_box["hit"] is True
    assert normal["distance_px"] == reversed_box["distance_px"] == 0.0


def test_session_count_is_capped(monkeypatch):
    """会话有上限：超了淘汰最久没被喂的那个，避免内存无限增长。"""
    monkeypatch.setattr(asr_stream, "MAX_SESSIONS", 3)
    for index in range(3):
        asr_stream.feed(f"cap-{index}", b"\x00\x00" * 8)
        # 拉开 touched_at，保证淘汰顺序可预期
        asr_stream._SESSIONS[f"cap-{index}"].touched_at -= 10 - index
    assert asr_stream.active_sessions() == 3

    asr_stream.feed("cap-new", b"\x00\x00" * 8)
    assert asr_stream.active_sessions() == 3
    assert "cap-0" not in asr_stream._SESSIONS  # 最久没动的被淘汰
    assert "cap-new" in asr_stream._SESSIONS


def test_failed_decode_drops_session(monkeypatch):
    """解码抛异常时不能假装成功：要报 ok=False、带错误原因，并清掉会话。"""

    class BrokenRecognizer(FakeRecognizer):
        def AcceptWaveform(self, data: bytes) -> bool:
            raise RuntimeError("boom")

    monkeypatch.setattr(asr_stream, "_new_recognizer", lambda rate, path: BrokenRecognizer())
    result = asr_stream.feed("run-broken", b"\x00\x00" * 8, final=True)

    assert result["ok"] is False
    assert "boom" in (result.get("error") or "")
    assert asr_stream.active_sessions() == 0


def test_snapshot_reports_limits():
    asr_stream.feed("run-snap", b"\x00\x00" * 8)
    snap = asr_stream.snapshot()
    assert snap["active_sessions"] == 1
    assert snap["max_sessions"] == asr_stream.MAX_SESSIONS
    assert snap["max_chunk_bytes"] == asr_stream.MAX_CHUNK_BYTES
    asr_stream.reset("run-snap")


# ===== 接口层：触控返回的形状契约（不加载模型，用假 service）=====


class FakeM4Service:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def touch(self, *args, **kwargs):
        return dict(self.payload)


def _m4_client(monkeypatch, payload: dict):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routers import m4_demo

    app = FastAPI()
    app.include_router(m4_demo.router, prefix="/api")
    monkeypatch.setattr(m4_demo, "_service", lambda: FakeM4Service(payload))
    return TestClient(app)


def test_touch_without_candidates_returns_hint(monkeypatch):
    """没有候选对象时：selected 为 null、candidates 为空数组、给提示，绝不 500。"""
    client = _m4_client(monkeypatch, {"selected": None})

    response = client.post(
        "/api/m4/touch",
        json={"session_id": "t", "page_no": 1, "x": 10, "y": 10, "hit_radius": 44},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["selected"] is None
    assert body["candidates"] == []
    assert body["hit"] is False
    assert body["hint"]
    assert body["overlay_url"] is None


def test_touch_hit_and_overlay_url(monkeypatch):
    payload = {
        "target_name": "小蘑菇",
        "selected": {"bbox": [100, 100, 140, 140], "score": 87.5, "contains_click": False},
        "candidates": [{"bbox": [100, 100, 140, 140]}],
        "overlay_path": "overlay_demo.png",
    }
    client = _m4_client(monkeypatch, payload)

    response = client.post(
        "/api/m4/touch",
        json={"session_id": "t", "page_no": 2, "x": 160, "y": 120, "hit_radius": 44},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["hit"] is True  # 离框 20px，在 44px 容差内
    assert body["distance_px"] == 20.0
    assert body["hint"] is None
    assert body["page_no"] == 2
    assert body["overlay_url"] == "/api/m4/overlay/overlay_demo.png"
    assert body["elapsed_ms"] >= 0


def test_overlay_rejects_non_png_and_missing():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routers import m4_demo

    app = FastAPI()
    app.include_router(m4_demo.router, prefix="/api")
    client = TestClient(app)
    assert client.get("/api/m4/overlay/whatever.txt").status_code == 404
    assert client.get("/api/m4/overlay/nope.png").status_code == 404


# ===== 二次整段识别（提升准确率）与稳定性计数 =====


def test_redecode_uses_saved_audio(monkeypatch):
    """收尾时留存的音频能再整段识别一次；识别函数被替换，不加载真模型。"""
    calls = {}

    def fake_recognize(pcm, sample_rate=16000, model_path=None):
        calls['bytes'] = len(pcm) * 2  # np.int16 元素数 → 字节数
        calls['rate'] = sample_rate
        return {'engine': 'fake', 'text': '小松鼠送给朵朵什么礼物'}

    monkeypatch.setattr(asr_stream.asr_tools, 'recognize_pcm', fake_recognize)
    asr_stream.feed('re-1', b'\x00\x00' * 160)
    last = asr_stream.feed('re-1', b'\x00\x00' * 160, final=True)
    assert last['final'] is True

    result = asr_stream.redecode('re-1')
    assert result['text'] == '小松鼠送给朵朵什么礼物'
    assert calls['rate'] == 16000
    assert calls['bytes'] == 640  # 2 片 × 320 字节


def test_redecode_without_cache_reports_clear_error():
    with pytest.raises(ValueError):
        asr_stream.redecode('never-said')


def test_metrics_track_finalize_and_empty(monkeypatch):
    before = asr_stream.metrics()

    asr_stream.feed('m-ok', b'\x00\x00' * 160, final=True)  # FakeRecognizer 有文本
    asr_stream.reset('m-ok')

    after = asr_stream.metrics()
    assert after['finalize'] == before['finalize'] + 1
    assert after['recent_cached'] >= 1


# ===== 触控：本页信息的完整性（没点中也要有东西可看）=====


class FakeServiceWithCatalog(FakeM4Service):
    story_state = {
        'pages': [
            {
                'page_no': 1,
                'ocr': {'text': '清晨，小兔朵朵撑着红雨伞走进森林。'},
                'understanding': {
                    'scene': '雨天森林入口',
                    'summary': '朵朵看见淋雨的小松鼠。',
                    'action': '朵朵撑着伞走过去。',
                    'characters': ['小兔朵朵', '小松鼠'],
                    'objects': ['红雨伞', '小蘑菇'],
                },
            }
        ]
    }
    manifest = {'click_case': {'page_no': 1, 'target': '小蘑菇', 'expected_bbox': [836, 552, 880, 596]}}


def _touch_client(monkeypatch, service):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routers import m4_demo

    app = FastAPI()
    app.include_router(m4_demo.router, prefix="/api")
    monkeypatch.setattr(m4_demo, '_service', lambda: service)
    return TestClient(app)


def test_touch_returns_page_context_even_without_selection(monkeypatch):
    service = FakeServiceWithCatalog({'selected': None, 'candidates': []})
    client = _touch_client(monkeypatch, service)

    body = client.post(
        '/api/m4/touch',
        json={'session_id': 't', 'page_no': 1, 'x': 10, 'y': 10, 'hit_radius': 44},
    ).json()

    assert body['selected'] is None
    assert body['page_context']['scene'] == '雨天森林入口'
    assert '小松鼠' in body['page_context']['characters']
    known_names = [item['name'] for item in body['known_targets']]
    assert '小蘑菇' in known_names and '小兔朵朵' in known_names
    # 没点中，但这一页有已知目标信息可展示（可能给“你可能想点的是…”，也可能列本页内容）
    assert body['hint']


def test_touch_suggests_nearest_known_target(monkeypatch):
    service = FakeServiceWithCatalog({'selected': None, 'candidates': []})
    client = _touch_client(monkeypatch, service)

    # 点在小蘑菇框外 60px（超出 44px 容差，但在建议范围内）：应提示“你可能想点的是小蘑菇”
    body = client.post(
        '/api/m4/touch',
        json={'session_id': 't', 'page_no': 1, 'x': 940, 'y': 574, 'hit_radius': 44},
    ).json()

    assert body['hit'] is False
    assert body['nearest_target']['name'] == '小蘑菇'
    assert body['suggested_target'] == '小蘑菇'
    assert '小蘑菇' in body['hint']


def test_touch_snaps_to_annotation_within_radius(monkeypatch):
    """点在标注目标容差内：直接以标注为准（CV 选错大背景也不影响）。"""
    service = FakeServiceWithCatalog(
        {
            'selected': {'bbox': [0, 0, 1000, 1000], 'score': 0.9, 'contains_click': True},
            'candidates': [{'bbox': [0, 0, 1000, 1000], 'score': 0.9}],
        }
    )
    client = _touch_client(monkeypatch, service)

    body = client.post(
        '/api/m4/touch',
        json={'session_id': 't', 'page_no': 1, 'x': 900, 'y': 574, 'hit_radius': 44},
    ).json()

    assert body['hit'] is True
    assert body['target_name'] == '小蘑菇'
    assert body['selected']['source'] == 'annotation'


def test_touch_names_cv_box_by_known_annotation(monkeypatch):
    service = FakeServiceWithCatalog(
        {
            'selected': {'bbox': [838, 554, 882, 598], 'score': 91.0, 'contains_click': True},
            'candidates': [{'bbox': [838, 554, 882, 598]}],
        }
    )
    client = _touch_client(monkeypatch, service)

    body = client.post(
        '/api/m4/touch',
        json={'session_id': 't', 'page_no': 1, 'x': 858, 'y': 574, 'hit_radius': 44},
    ).json()

    assert body['hit'] is True
    assert body['target_name'] == '小蘑菇'
    assert body['target_match']['iou'] > 0.8


# ===== 新增接口：缓存重置 / 归一化适配 / 会话全清 =====


def test_reset_all_clears_sessions():
    asr_stream.feed("bulk-1", b"\x00\x00" * 8)
    asr_stream.feed("bulk-2", b"\x00\x00" * 8)
    cleared = asr_stream.reset_all()
    assert cleared >= 2
    assert asr_stream.active_sessions() == 0


def test_cache_reset_endpoint_returns_counts():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routers import m4_demo

    app = FastAPI()
    app.include_router(m4_demo.router, prefix="/api")
    client = TestClient(app)

    body = client.post("/api/m4/cache/reset", json={}).json()
    assert "tts_cleared" in body
    assert "asr_cleared" in body


def test_normalize_query_adapter_contract():
    """纠错适配层必须返回固定字段；没有 normalization 模块时原样返回。"""
    from backend.routers.m4_demo import _normalize_query

    result = _normalize_query("与卿以后发生了什么")
    for key in ("original", "normalized", "changed", "corrections"):
        assert key in result
    assert isinstance(result["normalized"], str) and result["normalized"]


# ===== 触控精度修正：点小物件不该选中大背景 =====


def test_refine_prefers_annotation_over_cv():
    from backend.routers.m4_demo import _refine_selection

    result = {"selected": {"bbox": [0, 0, 1000, 1000], "score": 0.9, "contains_click": True}, "candidates": []}
    targets = [{"name": "小蘑菇", "bbox": [836, 552, 880, 596], "source": "manifest"}]
    refined = _refine_selection(result, targets, 858, 574, 44)
    assert refined["selected"]["bbox"] == [836.0, 552.0, 880.0, 596.0]
    assert refined["selected"]["source"] in ("annotation", "manifest")
    assert refined["target_name"] == "小蘑菇"
    assert refined["selection_reason"] == "annotation"


def test_refine_picks_smallest_containing_candidate():
    from backend.routers.m4_demo import _refine_selection

    result = {
        "selected": {"bbox": [0, 0, 900, 900], "score": 0.95, "contains_click": True},
        "candidates": [
            {"bbox": [0, 0, 900, 900], "score": 0.95, "contains_click": True, "mask_area": 810000},
            {"bbox": [840, 560, 880, 600], "score": 0.80, "contains_click": True, "mask_area": 1600},
        ],
    }
    refined = _refine_selection(result, [], 858, 574, 44)
    assert refined["selected"]["bbox"] == [840, 560, 880, 600]
    assert refined["selection_reason"] == "smallest_containing"
    # 重排后小目标排第一
    assert refined["candidates"][0]["bbox"] == [840, 560, 880, 600]


def test_refine_falls_back_to_nearest_when_none_contains():
    from backend.routers.m4_demo import _refine_selection

    result = {
        "selected": {"bbox": [0, 0, 100, 100], "score": 0.9, "contains_click": False},
        "candidates": [
            {"bbox": [0, 0, 100, 100], "score": 0.9},
            {"bbox": [400, 400, 500, 500], "score": 0.5},
        ],
    }
    refined = _refine_selection(result, [], 600, 600, 44)
    assert refined["selected"]["bbox"] == [400, 400, 500, 500]
    assert refined["selection_reason"] == "nearest"


# ===== 视频帧识别接口：传一帧图片 + 点击坐标，返回命中与标注图 =====


def test_touch_frame_endpoint_recognizes_uploaded_frame():
    import base64

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routers import m4_demo

    page = ROOT / "人工智能-冯硕腾" / "artifacts" / "samples" / "page_01.png"
    if not page.exists():
        pytest.skip("样图不存在，跳过帧识别接口测试")
    encoded = base64.b64encode(page.read_bytes()).decode("ascii")

    app = FastAPI()
    app.include_router(m4_demo.router, prefix="/api")
    client = TestClient(app)

    body = client.post(
        "/api/m4/touch-frame",
        json={
            "session_id": "t",
            "image_base64": encoded,
            "x": 858,
            "y": 574,
            "hit_radius": 44,
            "frame_ms": 500,
        },
    ).json()

    assert body["hit"] is True
    assert body["frame_ms"] == 500
    assert body["selected"]["bbox"]
    assert body["overlay_url"]


def test_touch_frame_rejects_bad_base64():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routers import m4_demo

    app = FastAPI()
    app.include_router(m4_demo.router, prefix="/api")
    client = TestClient(app)
    response = client.post(
        "/api/m4/touch-frame",
        json={"session_id": "t", "image_base64": "!!!not-base64!!!", "x": 1, "y": 1},
    )
    assert response.status_code == 422


# ===== 标注驱动的高精度触控 =====


def test_annotation_targets_load_from_config():
    from backend.routers.m4_demo import _annotation_targets

    targets = _annotation_targets(1)
    names = [item["name"] for item in targets]
    assert "小蘑菇" in names and "小兔朵朵" in names
    mushroom = next(item for item in targets if item["name"] == "小蘑菇")
    assert all(isinstance(value, float) for value in mushroom["bbox"])
    assert mushroom["description"]


def test_refine_prefers_smaller_annotation_when_both_contain_click():
    """第 3 页：彩虹是大场景框，点松果时必须选松果，不能被大框抢走。"""
    from backend.routers.m4_demo import _annotation_targets, _refine_selection

    targets = _annotation_targets(3)
    refined = _refine_selection({"selected": None, "candidates": []}, targets, 560, 420, 44)
    assert refined["target_name"] == "松果"
    assert refined["selection_reason"] == "annotation"
    others = [item["name"] for item in refined.get("annotation_candidates") or []]
    assert "彩虹" in others


def test_target_tolerance_expands_for_small_objects():
    from backend.routers.m4_demo import _target_tolerance

    small = {"bbox": [0, 0, 40, 40]}
    medium = {"bbox": [0, 0, 200, 200]}
    assert _target_tolerance(small, 44) == 44
    assert 44 < _target_tolerance(medium, 44) <= 66


def test_page_size_comes_from_annotation():
    from backend.routers.m4_demo import _page_size

    assert _page_size(1) == (960.0, 720.0)