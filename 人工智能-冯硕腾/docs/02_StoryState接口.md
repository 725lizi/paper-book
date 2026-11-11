# StoryState 与模块接口

## 顶层结构

```json
{
  "schema_version": "0.1",
  "book": {},
  "characters": [],
  "pages": [],
  "events": [],
  "shots": [],
  "assets": [],
  "quality": {}
}
```

## 关键字段

### book

- `book_id`：稳定且不含路径的书籍ID。
- `title`：原书名。
- `style`：全局画风描述。
- `page_count` 或页面数组：用于完整性检查。

### characters

- `character_id`：跨页稳定ID。
- `canonical_name`：标准角色名。
- `aliases`：小名、同音字和OCR误识别。
- `appearance_hint`：供视频提示词使用的外观约束。

### pages

- `page_no`：从1开始。
- `image_path`：原页位置。
- `ocr`：原文、文字框、识别分数。
- `understanding`：摘要、场景、人物、动作、关系、情绪、物体。
- `understanding_mode`：`vlm` 或 `fallback`，前端和报告不得混淆。

### events

- `event_id`：稳定事件ID。
- `page_no`：证据页。
- `characters`、`objects`：参与实体。
- `summary`、`action`、`scene`、`emotion`：事件字段。
- `causes`：前因事件ID。

### shots

- `shot_id`：稳定分镜ID。
- `page_no`：分镜对应页。
- `start`、`end`：视频内秒数。
- `start_state`、`end_state`：用于跨页一致性。
- `visual_prompt`、`negative_prompt`：生成模型输入。
- `narration`：TTS旁白。

## 交互返回

问答必须返回：

```json
{
  "answer": "面向儿童的回答",
  "evidence_pages": [1, 2],
  "video_clips": [
    {"page_no": 1, "start": 0.0, "end": 6.0}
  ],
  "confidence": 0.8
}
```

触控必须返回：

```json
{
  "selected": {
    "candidate_id": "obj_1",
    "bbox": [10, 20, 100, 160],
    "score": 0.9
  },
  "candidates": [],
  "ambiguous": false,
  "clarification_prompt": null
}
```

点击坐标必须映射到原图，不要直接使用屏幕像素。页面缩放后应使用比例坐标或先做
仿射映射。

## 给黎姿接入时需要确认

1. 前端传原图、页码、点击坐标和最近对话，而不是只传文字。
2. 视频分镜ID与 `StoryState.shots` 一致。
3. 页面切换时更新 `ConversationMemory.current_page`。
4. 低置信度问答必须展示证据页，不能只显示生成答案。
5. 触控歧义时展示候选，不要直接猜。
6. 所有模型输出保留 `generator` 和版本信息，方便复现实验。

