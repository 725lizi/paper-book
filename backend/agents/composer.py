"""自动合成 Agent：把逐镜视频片段与旁白合成一部完整成片 MP4。

大白话：视频环节交出一堆"半成品镜头"（每个镜头一段 MP4），这一棒当"剪辑师"——
把每个镜头统一成 1920x1080、30 帧的标准画面，给每个镜头配上朗读旁白（中文用
晓晓的声音、英文用 Jenny 的声音；旁白为空或朗读失败就补一段等长的静音），最后
用一次 ffmpeg 的 filter_complex 把全部镜头和声音按顺序拼成
work_dir/film/final_film.mp4。

容错原则：某个镜头片段缺失、还是 stub 没真正生成、或者 TTS 掉链子，都不会让
整条流水线失败——用纯色占位画面和静音顶上，并在成片资产里记录降级原因；只有
ffmpeg 本身跑挂（说明成片真的做不出来）才抛出异常。
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from .base import BaseAgent
from .context import PipelineState

#: 成片统一规格：1920x1080、30fps，输出到 work_dir/film/final_film.mp4
FILM_WIDTH = 1920
FILM_HEIGHT = 1080
FILM_FPS = 30
FILM_SUBDIR = "film"
FILM_FILENAME = "final_film.mp4"

#: 镜头没给时长时的默认秒数（与 video 环节的兜底保持一致）
DEFAULT_SHOT_SECONDS = 5.0

#: 静音旁白用 24kHz 16-bit 单声道 WAV，与 edge-tts 常见输出规格接近
SILENCE_RATE = 24000

#: 每种语言使用的 TTS 声音；没写语言或写的是别的都按中文处理
VOICE_BY_LANGUAGE = {
    "zh-CN": "zh-CN-XiaoxiaoNeural",
    "en-US": "en-US-JennyNeural",
}


def find_ffmpeg() -> str:
    """找 ffmpeg 可执行文件：先看系统 PATH，找不到再退回 imageio_ffmpeg 自带的。

    大白话：电脑上装了 ffmpeg 就用装好的；没装就用 Python 包 imageio_ffmpeg
    自带的那一个，两条路都走不通才报错。
    """
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001 - 兜底成一句人能看懂的报错
        raise RuntimeError(
            "找不到 ffmpeg：系统 PATH 中没有，imageio_ffmpeg 也未安装。"
            "请安装 ffmpeg，或 pip install imageio_ffmpeg。"
        ) from exc


def pick_voice(book_state: dict[str, Any]) -> tuple[str, str]:
    """根据 book_state 里的语言选 TTS 声音，返回 (voice, language)。

    大白话：先看 book_state 顶层或 book 小节里有没有 language 字段，
    以 en 开头的按英文用 Jenny 的声音，其余（包括没写）都按中文用晓晓。
    """
    raw = str(
        book_state.get("language")
        or (book_state.get("book") or {}).get("language")
        or ""
    )
    language = "en-US" if raw.strip().lower().startswith("en") else "zh-CN"
    return VOICE_BY_LANGUAGE[language], language


def shot_duration(shot: dict[str, Any]) -> float:
    """读镜头时长（秒）；没写或写错了按默认 5 秒算。"""
    try:
        seconds = float(shot.get("duration_seconds") or DEFAULT_SHOT_SECONDS)
    except (TypeError, ValueError):
        seconds = DEFAULT_SHOT_SECONDS
    return seconds if seconds > 0 else DEFAULT_SHOT_SECONDS


def write_silence_wav(path: Path, seconds: float, rate: int = SILENCE_RATE) -> Path:
    """生成一段指定时长的全零静音 WAV（16-bit 单声道）。

    大白话：没有旁白的镜头、或 TTS 失败时，用一段和镜头一样长的
    "没有声音的声音"顶上，让成片的音频轨不断、时长也对得上。
    """
    import wave

    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(round(max(0.0, seconds) * rate))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * frames)
    return path


def run_ffmpeg(cmd: list[str]) -> None:
    """执行一条 ffmpeg 命令；失败时把 stderr 末尾内容带进异常。

    大白话：ffmpeg 报错又长又密，真正有用的往往是最后几行。这里把 stderr
    的最后 2000 个字符塞进异常，日志里一眼就能看到病灶。
    """
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"找不到 ffmpeg 可执行文件：{cmd[0] if cmd else '?'}"
        ) from exc
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip()[-2000:]
        raise RuntimeError(
            f"ffmpeg 执行失败（退出码 {proc.returncode}）："
            f"{tail or '（没有 stderr 输出）'}"
        )


class ComposerAgent(BaseAgent):
    name = "composer"

    # ---- 静态工具：配对、滤镜链，方便单独测试 ----

    @staticmethod
    def _pair_shots_with_clips(
        shots: list[dict[str, Any]], assets: list[dict[str, Any]]
    ) -> list[tuple[dict[str, Any], Optional[dict[str, Any]]]]:
        """按 shot_id 把分镜与视频片段一一配对，保持分镜顺序，缺片段给 None。

        大白话：视频环节的资产顺序未必和分镜一致，不能按位置硬拼，得拿
        shot_id 当"对号牌"——对得上的用片段，对不上的后面用占位画面顶。
        """
        clips_by_shot: dict[str, dict[str, Any]] = {}
        for asset in assets:
            if asset.get("kind") == "video_clip" and asset.get("shot_id") is not None:
                clips_by_shot[str(asset["shot_id"])] = asset
        pairs: list[tuple[dict[str, Any], Optional[dict[str, Any]]]] = []
        for index, shot in enumerate(shots, start=1):
            shot_id = str(shot.get("shot_id") or f"shot_{index:03d}")
            pairs.append((shot, clips_by_shot.get(shot_id)))
        return pairs

    @staticmethod
    def _video_filter() -> str:
        """每个镜头画面的统一滤镜链：缩放进 1080p、居中补边、统一帧率与像素格式。"""
        return (
            f"scale={FILM_WIDTH}:{FILM_HEIGHT}:force_original_aspect_ratio=decrease,"
            f"pad={FILM_WIDTH}:{FILM_HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
            f"fps={FILM_FPS},format=yuv420p"
        )

    # ---- 素材准备：视频片段 / 旁白音频，失败全部降级不中断 ----

    def _make_placeholder_clip(
        self, ffmpeg: str, shot_id: str, duration: float, film_dir: Path
    ) -> Path:
        """生成一段与镜头等长的纯色占位画面，顶替缺失的视频片段。"""
        placeholder_dir = film_dir / "placeholder"
        placeholder_dir.mkdir(parents=True, exist_ok=True)
        path = placeholder_dir / f"{shot_id}.mp4"
        run_ffmpeg([
            ffmpeg, "-y",
            "-f", "lavfi", "-i",
            f"color=c=0x7a8b99:s={FILM_WIDTH}x{FILM_HEIGHT}:r={FILM_FPS}:d={duration}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p",
            str(path),
        ])
        return path

    def _prepare_video(
        self,
        ffmpeg: str,
        shot_id: str,
        duration: float,
        clip: Optional[dict[str, Any]],
        work_dir: Path,
        film_dir: Path,
    ) -> dict[str, Any]:
        """解析该镜头的视频文件；缺失、stub 或文件不在时用占位画面替代。"""
        if clip and clip.get("path"):
            video_path = Path(work_dir) / str(clip["path"])
            if video_path.is_file():
                return {"path": video_path, "reason": None}
            if clip.get("status") == "stub":
                reason = "片段仍是 stub（未真实生成），已用占位画面替代"
            else:
                reason = "片段文件不存在，已用占位画面替代"
        else:
            reason = "缺少该镜头的视频片段，已用占位画面替代"
        placeholder = self._make_placeholder_clip(ffmpeg, shot_id, duration, film_dir)
        return {"path": placeholder, "reason": reason}

    @staticmethod
    def _synthesize_narration(text: str, voice: str, out_path: Path) -> None:
        """调用 backend/voice/tts 的 synthesize_to_file 合成旁白 MP3。

        大白话：把旁白文字交给 TTS 念出来存成 MP3。TTS 模块延迟到用时才
        导入，这样没装 edge-tts 的环境也能先 import 本 Agent。
        """
        from backend.voice.tts import DEFAULT_RATE, synthesize_to_file

        synthesize_to_file(text, str(out_path), voice=voice, rate=DEFAULT_RATE)

    def _prepare_audio(
        self,
        shot: dict[str, Any],
        shot_id: str,
        duration: float,
        voice: str,
        film_dir: Path,
    ) -> dict[str, Any]:
        """准备该镜头的旁白音频：TTS 合成 MP3；旁白为空或失败就用等长静音。"""
        narration = str(shot.get("narration") or "").strip()
        audio_dir = film_dir / "audio"
        if not narration:
            silence = audio_dir / f"{shot_id}.wav"
            write_silence_wav(silence, duration)
            return {"path": silence, "reason": None}
        mp3_path = audio_dir / f"{shot_id}.mp3"
        try:
            self._synthesize_narration(narration, voice, mp3_path)
            if not mp3_path.is_file() or mp3_path.stat().st_size == 0:
                raise RuntimeError("TTS 没有产出有效的音频文件")
        except Exception as exc:  # noqa: BLE001 - 旁白失败降级为静音，不中断流水线
            silence = audio_dir / f"{shot_id}.wav"
            write_silence_wav(silence, duration)
            return {"path": silence, "reason": f"旁白合成失败，已用静音替代：{exc}"}
        return {"path": mp3_path, "reason": None}

    # ---- 合成：一次 filter_complex 完成全部拼接 ----

    def _build_compose_command(
        self, ffmpeg: str, media: list[dict[str, Any]], out_path: Path
    ) -> list[str]:
        """拼装一次成片命令：前 N 个输入是视频、后 N 个是音频，逐段规整后 concat。"""
        if not media:
            raise RuntimeError("没有任何镜头可合成，请先确认 shots 与片段。")
        cmd = [ffmpeg, "-y"]
        for item in media:
            cmd += ["-i", str(item["video"])]
        for item in media:
            cmd += ["-i", str(item["audio"])]

        count = len(media)
        parts: list[str] = []
        for index, item in enumerate(media):
            duration = item["duration"]
            parts.append(f"[{index}:v]{self._video_filter()}[v{index}]")
            parts.append(
                f"[{count + index}:a]atrim=duration={duration},"
                f"apad=whole_dur={duration},aresample=48000,"
                f"aformat=channel_layouts=stereo:sample_fmts=fltp[a{index}]"
            )
        links = "".join(f"[v{i}][a{i}]" for i in range(count))
        parts.append(f"{links}concat=n={count}:v=1:a=1[vout][aout]")

        cmd += [
            "-filter_complex", ";".join(parts),
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-movflags", "+faststart",
            str(out_path),
        ]
        return cmd

    def run(self, state: PipelineState) -> PipelineState:
        if not state.shots:
            raise RuntimeError("composer 环节需要先有 shots，请确认 story 已完成。")
        with state.stage(self.name):
            ffmpeg = find_ffmpeg()
            work_dir = Path(state.work_dir)
            film_dir = work_dir / FILM_SUBDIR
            film_dir.mkdir(parents=True, exist_ok=True)
            voice, language = pick_voice(state.book_state)
            pairs = self._pair_shots_with_clips(state.shots, state.assets)

            media: list[dict[str, Any]] = []
            degradations: list[dict[str, str]] = []
            for index, (shot, clip) in enumerate(pairs, start=1):
                shot_id = str(shot.get("shot_id") or f"shot_{index:03d}")
                duration = shot_duration(shot)
                video = self._prepare_video(
                    ffmpeg, shot_id, duration, clip, work_dir, film_dir
                )
                audio = self._prepare_audio(shot, shot_id, duration, voice, film_dir)
                for reason in (video["reason"], audio["reason"]):
                    if reason:
                        degradations.append({"shot_id": shot_id, "reason": reason})
                media.append({
                    "video": video["path"],
                    "audio": audio["path"],
                    "duration": duration,
                })

            out_path = film_dir / FILM_FILENAME
            run_ffmpeg(self._build_compose_command(ffmpeg, media, out_path))

            state.assets.append({
                "asset_id": "final_film",
                "kind": "final_film",
                "status": "degraded" if degradations else "success",
                "path": str(Path(FILM_SUBDIR) / FILM_FILENAME),
                "duration_seconds": round(sum(float(m["duration"]) for m in media), 3),
                "width": FILM_WIDTH,
                "height": FILM_HEIGHT,
                "fps": FILM_FPS,
                "language": language,
                "degradations": degradations,
            })
        return state
