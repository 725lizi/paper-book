from __future__ import annotations

import argparse
import difflib
import json
import re
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .grounding import check_bbox_iou, click_grounding
from .io_utils import ensure_dir, write_json
from .ocr import recognize_with_rapidocr
from .providers import OpenAICompatibleClient
from .retrieval import (
    ConversationMemory,
    HybridPageIndex,
    answer_question,
)
from .sample_book import generate_sample_book
from .speech import mp3_to_vosk_wav, recognize_vosk, synthesize
from .story_state import build_story_state


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = PROJECT_ROOT / "artifacts"


def _project_paths() -> dict[str, Path]:
    return {
        "samples": ensure_dir(ARTIFACTS / "samples"),
        "structured": ensure_dir(ARTIFACTS / "structured"),
        "qa": ensure_dir(ARTIFACTS / "qa"),
        "grounding": ensure_dir(ARTIFACTS / "grounding"),
        "reports": ensure_dir(ARTIFACTS / "reports"),
        "audio": ensure_dir(ARTIFACTS / "audio"),
    }


def run_demo() -> dict[str, Any]:
    paths = _project_paths()
    started = time.perf_counter()
    manifest = generate_sample_book(paths["samples"])

    ocr_pages: dict[int, dict[str, Any]] = {}
    for page in manifest["pages"]:
        ocr_pages[int(page["page_no"])] = recognize_with_rapidocr(
            Path(page["image_path"])
        )
    write_json(paths["structured"] / "ocr_pages.json", ocr_pages)
    ocr_accuracy = sum(
        difflib.SequenceMatcher(
            None,
            page["text"],
            ocr_pages[int(page["page_no"])]["text"],
        ).ratio()
        for page in manifest["pages"]
    ) / len(manifest["pages"])

    vlm_client = OpenAICompatibleClient.from_env("VLM")
    story_state = build_story_state(manifest, ocr_pages, vlm_client=vlm_client)
    write_json(paths["structured"] / "story_state.json", story_state)

    index = HybridPageIndex(story_state)
    queries = [
        ("小兔朵朵为什么把雨伞分给小松鼠？", {1, 2}),
        ("小松鼠送给朵朵什么礼物？", {3}),
        ("雨停以后发生了什么？", {3}),
        ("她为什么笑了？", {3}),
    ]
    memory = ConversationMemory()
    qa_results = [
        answer_question(story_state, index, query, memory=memory)
        for query, _ in queries
    ]
    qa_hits = [
        bool(set(result["evidence_pages"]) & expected_pages)
        for result, (_, expected_pages) in zip(qa_results, queries)
    ]
    write_json(paths["qa"] / "qa_results.json", qa_results)

    click_case = manifest["click_case"]
    click_result = click_grounding(
        Path(manifest["pages"][click_case["page_no"] - 1]["image_path"]),
        click_case["x"],
        click_case["y"],
    )
    gt_iou = check_bbox_iou(click_result, click_case["expected_bbox"])
    overlay_path = paths["grounding"] / "click_result.png"
    ok, encoded = cv2.imencode(".png", click_result.pop("overlay"))
    if not ok:
        raise RuntimeError("触控可视化图编码失败")
    encoded.tofile(str(overlay_path))
    click_result["ground_truth"] = click_case
    click_result["ground_truth_iou"] = round(gt_iou, 4)
    click_result["overlay_path"] = str(overlay_path.resolve())
    write_json(paths["grounding"] / "click_result.json", click_result)

    narration = "".join(page["text"] for page in manifest["pages"])
    wav_path = paths["audio"] / "story_narration_16k.wav"
    vosk_model = PROJECT_ROOT / "models" / "vosk-model-small-cn-0.22"
    asr_result: dict[str, Any]
    try:
        tts_result = synthesize(narration, paths["audio"] / "story_narration.mp3")
        mp3_to_vosk_wav(Path(tts_result["path"]), wav_path)
    except Exception as exc:
        tts_result = {"engine": "edge-tts", "path": "", "bytes": 0}
        asr_result = {
            "status": "not_run",
            "message": f"TTS链路异常：{type(exc).__name__}: {exc}",
        }
    else:
        if vosk_model.exists():
            try:
                transcribed = recognize_vosk(wav_path, vosk_model)
                asr_result = {
                    "status": "ok",
                    **transcribed,
                    "char_similarity": round(
                        difflib.SequenceMatcher(
                            None,
                            re.sub(r"\s+", "", narration),
                            re.sub(r"\s+", "", transcribed["text"]),
                        ).ratio(),
                        4,
                    ),
                }
            except Exception as exc:
                asr_result = {
                    "status": "failed",
                    "message": f"ASR异常：{type(exc).__name__}: {exc}",
                }
        else:
            asr_result = {
                "status": "model_missing",
                "model_path": str(vosk_model),
                "message": "TTS和音频转换已通过；运行 models/download_models.py 后执行语音验收",
            }
    write_json(paths["audio"] / "speech_validation.json", {
        "tts": {**tts_result, "wav_path": str(wav_path.resolve())},
        "asr": asr_result,
    })

    elapsed = round(time.perf_counter() - started, 3)
    summary = {
        "status": "ok",
        "elapsed_seconds": elapsed,
        "sample_pages": len(manifest["pages"]),
        "ocr_pages": len(ocr_pages),
        "ocr_chars": sum(len(page["text"]) for page in ocr_pages.values()),
        "ocr_char_accuracy": round(ocr_accuracy, 4),
        "story_pages": len(story_state["pages"]),
        "qa_cases": len(qa_results),
        "qa_with_evidence": sum(qa_hits),
        "qa_evidence_hit_rate": round(sum(qa_hits) / len(qa_hits), 4),
        "grounding_iou": round(gt_iou, 4),
        "grounding_ambiguous": click_result["ambiguous"],
        "tts_status": "ok" if tts_result["path"] else "failed",
        "tts_audio": tts_result["path"],
        "asr_status": asr_result["status"],
        "asr_engine": asr_result.get("engine"),
        "asr_char_similarity": asr_result.get("char_similarity"),
        "understanding_modes": story_state["quality"],
        "artifacts_root": str(ARTIFACTS.resolve()),
    }
    write_json(paths["reports"] / "acceptance_summary.json", summary)
    (paths["reports"] / "acceptance_summary.md").write_text(
        "\n".join(
            [
                "# M0本地验收摘要",
                "",
                f"- 状态：**{summary['status']}**",
                f"- 总耗时：{summary['elapsed_seconds']} 秒",
                f"- 样图页数：{summary['sample_pages']}",
                f"- OCR页数：{summary['ocr_pages']}，字符数：{summary['ocr_chars']}",
                f"- OCR字符相似度：{summary['ocr_char_accuracy'] * 100:.2f}%",
                f"- 问答用例：{summary['qa_cases']}，含证据页：{summary['qa_with_evidence']}",
                f"- 问答证据命中率：{summary['qa_evidence_hit_rate'] * 100:.2f}%",
                f"- 小目标触控真值IoU：{summary['grounding_iou']}",
                f"- 是否需要澄清追问：{summary['grounding_ambiguous']}",
                f"- TTS：{summary['tts_status']}；ASR：{summary['asr_status']}",
                f"- TTS转ASR字符相似度：{summary['asr_char_similarity'] * 100:.2f}%"
                if summary["asr_char_similarity"] is not None
                else "- TTS转ASR字符相似度：未运行",
                f"- 页面理解模式：`{json.dumps(summary['understanding_modes'], ensure_ascii=False)}`",
                "",
                "注意：本轮是本地基线验证，不能把这些结果宣称为六本官方绘本的最终成绩。",
            ]
        ),
        encoding="utf-8",
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="纸书智伴M0算法验证")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("demo", help="运行完整的公开样图验证")
    subparsers.add_parser("samples", help="只生成公开样图")
    args = parser.parse_args()

    if args.command == "samples":
        path = _project_paths()["samples"]
        manifest = generate_sample_book(path)
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return
    summary = run_demo()
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

