"""豆包（火山方舟 Ark）文生图 + 文生视频冒烟测试：验证生成链路端到端可用。

会真实调用 Seedream（文生图）与 Seedance（图生视频，异步），按用量计费：
- 文生图 1 张；以该图为首帧图生视频 1 段（5 秒），产物下载到 artifacts/generation_smoke/。
运行前请确认账号已在火山方舟开通这两个模型、且有余额。
运行：python scripts/smoke_test_ark_generation.py
"""
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from model_gateway import ImageGenerationRequest, get_provider  # noqa: E402

OUT_DIR = ROOT / "artifacts" / "generation_smoke"
PROMPT = "温暖治愈的儿童绘本插画风格，一只可爱的小白兔在草地上看彩虹，柔和色彩，手绘质感"
RATIO = "16:9"
DURATION = 5


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=60) as resp:
        dest.write_bytes(resp.read())


def main() -> int:
    print("正在通过模型接入层获取 doubao ...")
    provider = get_provider("doubao")
    print(
        f"provider={provider.name}  image_model={provider.image_model}  "
        f"video_model={provider.video_model}"
    )

    # 1) 文生图
    print("\n[1/3] 文生图（Seedream）...")
    t0 = time.perf_counter()
    image = provider.generate_image(ImageGenerationRequest(
        prompt=PROMPT, response_format="url", output_format="png", size=RATIO
    ))
    img_elapsed = time.perf_counter() - t0
    if not image.url:
        print("文生图未返回 URL")
        return 1
    image_path = OUT_DIR / "keyframe.png"
    _download(image.url, image_path)
    print(f"图片 URL：{image.url}")
    print(
        f"已下载关键帧：{image_path}（{image_path.stat().st_size} 字节，"
        f"耗时 {img_elapsed:.1f}s）"
    )

    # 2) 图生视频（异步任务 + 轮询）
    print("\n[2/3] 创建图生视频任务（Seedance）...")
    t0 = time.perf_counter()
    task_id = provider.create_video_task(
        prompt=PROMPT, ratio=RATIO, duration=DURATION, first_frame_url=image.url
    )
    print(f"任务已创建：{task_id}，开始轮询 ...")
    task = provider.wait_for_video(task_id, poll_interval=10, timeout=600)
    video_url = provider.extract_video_url(task)
    video_elapsed = time.perf_counter() - t0

    # 3) 下载视频
    print("\n[3/3] 下载视频 ...")
    video_path = OUT_DIR / "clip.mp4"
    _download(video_url, video_path)
    print(f"视频 URL：{video_url}")
    print(
        f"已下载视频：{video_path}（{video_path.stat().st_size} 字节，"
        f"生成耗时 {video_elapsed:.1f}s）"
    )

    provider.close()
    if image_path.exists() and video_path.exists():
        print("\n冒烟测试通过：文生图 + 图生视频链路端到端正常。")
        return 0
    print("\n冒烟测试未通过：产物缺失。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
