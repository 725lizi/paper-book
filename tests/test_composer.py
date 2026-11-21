"""ComposerAgent 离线验证：桩片段 + mock TTS，验证成片合成与容错降级。

大白话：不联网、不耗模型——镜头素材用 ffmpeg 现生成的纯色小片段，旁白用
会写假音频的 mock 顶替 edge-tts，把"自动合成"这一棒从头到尾验一遍：
命令参数对不对、成片出不出来、镜头对不对得上、缺片段或 TTS 失败会不会崩。

运行：python tests/test_composer.py
找不到 ffmpeg（系统 PATH 和 imageio_ffmpeg 都没有）时整体跳过，不计失败。
"""
from __future__ import annotations

import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.agents import composer as composer_mod  # noqa: E402
from backend.agents.context import new_state  # noqa: E402
from backend.agents.video import VideoAgent  # noqa: E402
import backend.voice.tts as tts_mod  # noqa: E402

failures: list[str] = []


def check(label: str, ok: bool) -> None:
    print(("PASS" if ok else "FAIL") + " - " + label)
    if not ok:
        failures.append(label)




def run_checks() -> list[str]:
    """跑完整套合成检查；返回失败项列表（空=全部通过）。"""
    try:
        FFMPEG = composer_mod.find_ffmpeg()
    except RuntimeError:
        print("SKIP - 找不到 ffmpeg（PATH 与 imageio_ffmpeg 都没有），无法离线验证合成。")
        return []

    # 工作目录：直接建在系统临时区。个别受限环境里 tempfile.mkdtemp 生成的
    # 目录权限过窄、无法在其下建子目录，这里用 pathlib 直接建目录绕开。
    WORK = Path(tempfile.gettempdir()) / f"composer-test-{os.getpid()}"
    WORK.mkdir(parents=True, exist_ok=True)


    def run_ff(cmd: list[str]) -> None:
        """跑一条测试用 ffmpeg 命令，失败就把 stderr 末尾带出来。"""
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or "")[-800:])


    def make_clip(path: Path, seconds: float) -> None:
        """用 ffmpeg 生成一段小分辨率的纯色镜头素材，模拟真实 MP4 片段。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        run_ff([
            FFMPEG, "-y", "-f", "lavfi", "-i",
            f"color=c=0x8a6f4d:s=640x360:r=25:d={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
        ])


    def probe_text(path: Path) -> str:
        """用 ffmpeg -i 读媒体信息（这些信息打印在 stderr 上）。"""
        proc = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True)
        return (proc.stderr or "") + (proc.stdout or "")


    def media_duration(path: Path) -> float:
        """从 ffmpeg -i 的信息里解析出时长（秒）。"""
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", probe_text(path))
        if not match:
            raise RuntimeError("解析不出时长：" + probe_text(path)[-500:])
        hours, minutes, seconds = match.groups()
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


    # ---- mock TTS：记录调用、按标记抛错、写一段短正弦波 WAV 冒充 MP3 ----
    TTS_CALLS: list[dict] = []
    TTS_FAIL_MARK = "旁白故障"


    def fake_tts(text: str, output_path: str, voice: str = "zh-CN-XiaoxiaoNeural",
                 rate: str = "-5%") -> dict:
        TTS_CALLS.append({"text": text, "voice": voice})
        if TTS_FAIL_MARK in text:
            raise RuntimeError("模拟 TTS 网络故障")
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        rate_hz = 22050
        frames = int(rate_hz * 0.4)
        samples = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate_hz)))
            for i in range(frames)
        )
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate_hz)
            handle.writeframes(samples)
        return {"engine": "mock", "path": str(path)}


    tts_mod.synthesize_to_file = fake_tts

    # 同时记录 composer 内部发出的每条 ffmpeg 命令，用来核对合成参数
    captured_cmds: list[list[str]] = []
    _orig_run_ffmpeg = composer_mod.run_ffmpeg


    def capture_run(cmd: list[str]) -> None:
        captured_cmds.append(list(cmd))
        _orig_run_ffmpeg(cmd)


    composer_mod.run_ffmpeg = capture_run

    # ---- 1. 完整合成：真实片段 + mock TTS，验证产物与参数 ----
    state_a = new_state(WORK / "book.pdf", WORK / "job_a")
    state_a.book_state = {"schema_version": "m1.0", "book": {"title": "小兔的雨伞"}}
    state_a.shots = [
        {"shot_id": "shot_001", "narration": "清晨，小兔朵朵撑着红雨伞走进森林。", "duration_seconds": 1.5},
        {"shot_id": "shot_002", "narration": "", "duration_seconds": 2.0},
        {"shot_id": "shot_003", "narration": "朵朵把雨伞移到小松鼠头顶。", "duration_seconds": 2.5},
    ]
    VideoAgent(use_real=False).run(state_a)
    # 桩资产本来没有文件，这里给每个桩路径写上真实小片段，验证"按 shot_id 正确配对"
    make_clip(Path(state_a.work_dir) / state_a.assets[0]["path"], 1.5)
    make_clip(Path(state_a.work_dir) / state_a.assets[1]["path"], 2.0)
    make_clip(Path(state_a.work_dir) / state_a.assets[2]["path"], 2.5)

    TTS_CALLS.clear()
    captured_cmds.clear()
    composer_mod.ComposerAgent().run(state_a)

    final_a = state_a.assets[-1]
    check("追加 final_film 资产记录", final_a["kind"] == "final_film")
    check("成片路径相对 work_dir", Path(final_a["path"]) == Path("film") / "final_film.mp4")
    film_a = Path(state_a.work_dir) / final_a["path"]
    check("成片文件确实存在", film_a.is_file())
    check("成片文件非空", film_a.stat().st_size > 0)
    check("记录尺寸与帧率正确",
          final_a["width"] == 1920 and final_a["height"] == 1080 and final_a["fps"] == 30)
    check("记录语言为中文", final_a["language"] == "zh-CN")
    check("记录总时长为镜头之和", final_a["duration_seconds"] == 6.0)
    check("完整合成无降级信息", final_a["degradations"] == [])
    check("composer 埋点成功",
          any(r.stage == "composer" and r.status == "success" for r in state_a.timeline))
    check("composer 埋点记录耗时",
          any(r.stage == "composer" and r.elapsed_seconds is not None
              and r.elapsed_seconds >= 0 for r in state_a.timeline))

    # 镜头配对：按 shot_id 对号入座，且顺序与分镜一致
    pairs = composer_mod.ComposerAgent._pair_shots_with_clips(state_a.shots, state_a.assets)
    check("按 shot_id 配对且顺序保持",
          [p[0]["shot_id"] for p in pairs] == ["shot_001", "shot_002", "shot_003"])
    check("每个镜头都配到自己的片段",
          all(p[1] is not None and p[1]["shot_id"] == p[0]["shot_id"] for p in pairs))

    # TTS：只有两个有旁白的镜头调用，中文绘本用晓晓的声音，空旁白生成等长静音
    check("只为有旁白的镜头调 TTS", len(TTS_CALLS) == 2)
    check("中文绘本使用晓晓声音", all(c["voice"] == "zh-CN-XiaoxiaoNeural" for c in TTS_CALLS))
    check("空旁白镜头生成等长静音",
          (Path(state_a.work_dir) / "film" / "audio" / "shot_002.wav").is_file())
    check("旁白 MP3 已生成",
          (Path(state_a.work_dir) / "film" / "audio" / "shot_001.mp3").is_file())

    # 成片实际规格：用 ffmpeg 读回验证分辨率、帧率、编码与时长
    out_info = probe_text(film_a)
    check("输出视频流为 h264 1920x1080", "h264" in out_info and "1920x1080" in out_info)
    check("输出帧率为 30fps", "30 fps" in out_info)
    check("输出音频为 aac", "aac" in out_info)
    check("输出时长约等于镜头之和", abs(media_duration(film_a) - 6.0) < 0.3)

    # 合成命令：一次 filter_complex，参数与规格完全一致
    compose_cmds = [c for c in captured_cmds if "-filter_complex" in c]
    check("只跑了一次 filter_complex 合成", len(compose_cmds) == 1)
    cmd = compose_cmds[0]
    full = " ".join(cmd)
    fc = cmd[cmd.index("-filter_complex") + 1]
    check("视频滤镜链符合规格",
          "[0:v]scale=1920:1080:force_original_aspect_ratio=decrease,"
          "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p[v0]" in fc)
    check("音频按镜头时长 atrim/apad",
          "[3:a]atrim=duration=1.5,apad=whole_dur=1.5" in fc
          and "[4:a]atrim=duration=2.0,apad=whole_dur=2.0" in fc)
    check("一次 concat 拼接 3 路视频+音频",
          "[v0][a0][v1][a1][v2][a2]concat=n=3:v=1:a=1[vout][aout]" in fc)
    check("视频编码参数正确", "-c:v libx264 -preset veryfast -crf 19" in full)
    check("像素格式与音频编码正确", "-pix_fmt yuv420p" in full and "-c:a aac" in full)
    check("faststart 参数正确", "-movflags +faststart" in full)

    # ---- 2. 缺片段 / stub 无文件：占位画面 + 降级原因，流水线不中断 ----
    state_b = new_state(WORK / "book.pdf", WORK / "job_b")
    state_b.book_state = {"book": {"title": "测试绘本"}}
    state_b.shots = [
        {"shot_id": "shot_001", "narration": "第一句旁白。", "duration_seconds": 1.0},
        {"shot_id": "shot_002", "narration": "第二句旁白。", "duration_seconds": 1.0},
    ]
    VideoAgent(use_real=False).run(state_b)
    # 只保留第一个桩资产且不写文件（stub 无文件）；第二个镜头干脆没有资产
    state_b.assets = state_b.assets[:1]
    composer_mod.ComposerAgent().run(state_b)

    final_b = state_b.assets[-1]
    check("缺片段场景仍产出成片", (Path(state_b.work_dir) / final_b["path"]).is_file())
    check("缺片段场景状态为 degraded", final_b["status"] == "degraded")
    check("stub 无文件记录降级原因",
          any(d["shot_id"] == "shot_001" and "stub" in d["reason"]
              for d in final_b["degradations"]))
    check("缺片段记录降级原因",
          any(d["shot_id"] == "shot_002" and "缺少" in d["reason"]
              for d in final_b["degradations"]))
    check("占位画面已生成",
          (Path(state_b.work_dir) / "film" / "placeholder" / "shot_001.mp4").is_file()
          and (Path(state_b.work_dir) / "film" / "placeholder" / "shot_002.mp4").is_file())
    check("占位场景成片时长正确",
          abs(media_duration(Path(state_b.work_dir) / final_b["path"]) - 2.0) < 0.3)

    # ---- 3. TTS 失败：静音顶上 + 降级原因，不中断；英文绘本选 Jenny 声音 ----
    state_c = new_state(WORK / "book.pdf", WORK / "job_c")
    state_c.book_state = {"language": "en-US"}
    state_c.shots = [
        {"shot_id": "shot_001", "narration": f"Hello rabbit.{TTS_FAIL_MARK}", "duration_seconds": 1.0},
        {"shot_id": "shot_002", "narration": "Good morning.", "duration_seconds": 1.0},
    ]
    VideoAgent(use_real=False).run(state_c)
    make_clip(Path(state_c.work_dir) / state_c.assets[0]["path"], 1.0)
    make_clip(Path(state_c.work_dir) / state_c.assets[1]["path"], 1.0)
    TTS_CALLS.clear()
    composer_mod.ComposerAgent().run(state_c)

    final_c = state_c.assets[-1]
    check("TTS 失败仍产出成片", (Path(state_c.work_dir) / final_c["path"]).is_file())
    check("TTS 失败记录降级原因",
          any(d["shot_id"] == "shot_001" and "旁白合成失败" in d["reason"]
              and "模拟 TTS 网络故障" in d["reason"] for d in final_c["degradations"]))
    check("TTS 失败用静音文件顶上",
          (Path(state_c.work_dir) / "film" / "audio" / "shot_001.wav").is_file())
    check("英文绘本使用 Jenny 声音",
          all(c["voice"] == "en-US-JennyNeural" for c in TTS_CALLS))
    check("英文绘本记录语言 en-US", final_c["language"] == "en-US")

    # ---- 4. ffmpeg 本身失败：必须抛出带 stderr 末尾内容的异常 ----
    try:
        composer_mod.run_ffmpeg(
            [FFMPEG, "-i", str(WORK / "no_such_file.mp4"), str(WORK / "x.mp4")]
        )
        check("ffmpeg 失败必须抛异常", False)
    except RuntimeError as exc:
        check("ffmpeg 失败抛出带 stderr 末尾的异常",
              "ffmpeg 执行失败" in str(exc) and "No such file" in str(exc))

    # ---- 5. 小工具单元校验：语言选声、时长兜底、静音与缺 shots 报错 ----
    check("无语言信息默认中文晓晓",
          composer_mod.pick_voice({}) == ("zh-CN-XiaoxiaoNeural", "zh-CN"))
    check("顶层 language=en-US 选 Jenny",
          composer_mod.pick_voice({"language": "en-US"}) == ("en-US-JennyNeural", "en-US"))
    check("book.language=en 选 Jenny",
          composer_mod.pick_voice({"book": {"language": "en"}}) == ("en-US-JennyNeural", "en-US"))
    check("时长正常读取", composer_mod.shot_duration({"duration_seconds": "2.5"}) == 2.5)
    check("时长缺失按默认 5 秒", composer_mod.shot_duration({}) == 5.0)
    check("时长非法按默认 5 秒", composer_mod.shot_duration({"duration_seconds": "abc"}) == 5.0)
    silence = composer_mod.write_silence_wav(WORK / "unit_silence.wav", 0.25)
    check("静音 WAV 可生成", silence.is_file() and silence.stat().st_size > 0)

    state_empty = new_state(WORK / "book.pdf", WORK / "job_empty")
    try:
        composer_mod.ComposerAgent().run(state_empty)
        check("缺 shots 友好报错", False)
    except RuntimeError as exc:
        check("缺 shots 友好报错", "shots" in str(exc))

    # 清理临时目录
    shutil.rmtree(WORK, ignore_errors=True)

    print()
    print("全部通过" if not failures else f"{len(failures)} 项失败：{failures}")
    return failures


def test_composer_offline():
    failures = run_checks()
    assert not failures, "；".join(failures)


if __name__ == "__main__":
    _failures = run_checks()
    print("全部通过" if not _failures else f"{len(_failures)} 项失败：{_failures}")
    raise SystemExit(1 if _failures else 0)
