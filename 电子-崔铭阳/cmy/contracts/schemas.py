"""接口契约：用 JSON Schema 子集把「插头形状」定死，算法同学换真模型时照着实现。

只实现项目实际用到的关键字：type / properties / required / items / enum /
minimum / maximum / minLength / maxLength / additionalProperties。
"""

from __future__ import annotations

SCHEMAS: dict[str, dict] = {
    # 语音识别：multipart 字段 audio，或 JSON 内 base64 的 audio
    "asr.request": {
        "type": "object",
        "properties": {
            "format": {"enum": ["wav", "pcm", "webm", "mp3"]},
            "sample_rate": {"type": "integer", "minimum": 8000, "maximum": 96000},
            "language": {"enum": ["zh", "en"]},
            "audio": {"type": "string"},
        },
        "required": ["format"],
        "additionalProperties": True,
    },
    "asr.response": {
        "type": "object",
        "properties": {
            "success": {"type": "boolean"},
            "text": {"type": "string"},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "words": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "w": {"type": "string", "minLength": 1},
                        "start_ms": {"type": "number", "minimum": 0},
                        "end_ms": {"type": "number", "minimum": 0},
                    },
                    "required": ["w", "start_ms", "end_ms"],
                },
            },
            "model": {"type": "string"},
            "took_ms": {"type": "number", "minimum": 0},
        },
        "required": ["success", "text", "confidence"],
        "additionalProperties": True,
    },
    "tts.request": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 1, "maxLength": 1000},
            "voice_id": {"type": "string"},
            "format": {"enum": ["wav", "pcm"]},
            "sample_rate": {"type": "integer", "minimum": 8000, "maximum": 48000},
        },
        "required": ["text"],
        "additionalProperties": True,
    },
    "touch.request": {
        "type": "object",
        "properties": {
            "book_id": {"type": "string"},
            "page_index": {"type": "integer", "minimum": 0},
            "x": {"type": "number", "minimum": 0},
            "y": {"type": "number", "minimum": 0},
            "viewport": {
                "type": "object",
                "properties": {
                    "w": {"type": "number", "minimum": 1},
                    "h": {"type": "number", "minimum": 1},
                    "dpr": {"type": "number", "minimum": 0.5},
                },
                "required": ["w", "h"],
            },
            "image_size": {
                "type": "object",
                "properties": {
                    "w": {"type": "number", "minimum": 1},
                    "h": {"type": "number", "minimum": 1},
                },
                "required": ["w", "h"],
            },
        },
        "required": ["x", "y", "viewport", "image_size"],
        "additionalProperties": True,
    },
    "touch.response": {
        "type": "object",
        "properties": {
            "success": {"type": "boolean"},
            "objects": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "label": {"type": "string"},
                        "bbox": {
                            "type": "array",
                            "items": {"type": "number", "minimum": 0},
                            "minItems": 4,
                            "maxItems": 4,
                        },
                        "score": {"type": "number", "minimum": 0, "maximum": 1},
                    },
                    "required": ["id", "label", "bbox"],
                },
            },
            "hit": {"type": ["object", "null"]},
            "mapping": {"type": "object"},
            "took_ms": {"type": "number", "minimum": 0},
        },
        "required": ["success", "objects", "hit"],
        "additionalProperties": True,
    },
    "health.response": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "status": {"type": "string"},
            "version": {"type": "string"},
            "uptime_ms": {"type": "number", "minimum": 0},
            "server_time": {"type": "string"},
        },
        "required": ["ok", "version", "uptime_ms"],
        "additionalProperties": True,
    },
}

#: 合法样例：既可当联调请求体，也可当契约自测输入
SAMPLES: dict[str, dict] = {
    "asr.request": {"format": "wav", "sample_rate": 16000, "language": "zh", "duration_ms": 2100},
    "asr.response": {
        "success": True,
        "text": "这一页讲的是小兔子在森林里找到了一个大萝卜。",
        "confidence": 0.92,
        "words": [{"w": "小兔子", "start_ms": 0, "end_ms": 420}, {"w": "大萝卜", "start_ms": 1200, "end_ms": 1680}],
        "model": "mock-asr-v0",
        "took_ms": 210.5,
    },
    "tts.request": {"text": "小兔子把大萝卜分给了朋友们。", "voice_id": "xiaomei", "format": "wav", "sample_rate": 24000},
    "touch.request": {
        "book_id": "book01",
        "page_index": 2,
        "x": 420.5,
        "y": 310.0,
        "viewport": {"w": 1180, "h": 820, "dpr": 2},
        "image_size": {"w": 1240, "h": 930},
    },
    "touch.response": {
        "success": True,
        "objects": [
            {"id": "rabbit", "label": "小兔子", "bbox": [180, 240, 520, 720], "score": 0.93},
            {"id": "sun", "label": "太阳", "bbox": [980, 60, 1160, 240], "score": 0.88},
        ],
        "hit": {"id": "rabbit", "label": "小兔子"},
        "mapping": {"point": [442.0, 351.0], "margin_px": 12},
        "took_ms": 8.2,
    },
    "health.response": {
        "ok": True,
        "status": "ok",
        "version": "0.1.0",
        "uptime_ms": 1234.5,
        "server_time": "2026-11-11T20:40:00+08:00",
    },
}


def _type_ok(value, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _type_any_ok(value, expected) -> bool:
    if isinstance(expected, list):
        return any(_type_ok(value, t) for t in expected)
    return _type_ok(value, expected)


def validate(instance, schema: dict, path: str = "$") -> list[str]:
    errors: list[str] = []

    if "type" in schema and not _type_any_ok(instance, schema["type"]):
        return [f"{path}: 类型应为 {schema['type']}，实际 {type(instance).__name__}"]

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: 取值必须是 {schema['enum']} 之一，实际 {instance!r}")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: 长度不得小于 {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            errors.append(f"{path}: 长度不得大于 {schema['maxLength']}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: 不得小于 {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            errors.append(f"{path}: 不得大于 {schema['maximum']}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: 元素不得少于 {schema['minItems']} 个")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: 元素不得多于 {schema['maxItems']} 个")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for i, item in enumerate(instance):
                errors.extend(validate(item, item_schema, f"{path}[{i}]"))

    if isinstance(instance, dict):
        props = schema.get("properties") or {}
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: 缺少必填字段 {key}")
        for key, subschema in props.items():
            if key in instance:
                errors.extend(validate(instance[key], subschema, f"{path}.{key}"))
        if schema.get("additionalProperties") is False:
            for key in instance:
                if key not in props:
                    errors.append(f"{path}: 不允许的字段 {key}")

    return errors


def validate_named(name: str, payload) -> list[str]:
    schema = SCHEMAS.get(name)
    if not schema:
        return [f"未知契约名：{name}"]
    return validate(payload, schema, name)
