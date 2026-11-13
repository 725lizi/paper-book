"""豆包（火山方舟 Ark）视觉接口冒烟测试：验证视觉链路端到端可用。

会真实调用一次多模态模型（消耗极少量 token），用样例绘本页让它看图说话。
运行：python scripts/smoke_test_ark_vision.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from model_gateway import ChatRequest, Message, get_provider  # noqa: E402

IMAGE = ROOT / "人工智能-冯硕腾" / "artifacts" / "samples" / "page_01.png"


def main() -> int:
    if not IMAGE.exists():
        print(f"找不到样例图片：{IMAGE}")
        return 1

    print("正在通过模型接入层获取 doubao ...")
    provider = get_provider("doubao")
    print(f"provider={provider.name}  model(接入点)={provider.model}")
    print(f"支持视觉：{provider.supports('vision')}")

    request = ChatRequest(
        messages=[
            Message.system("你是面向儿童的绘本伴读助手，用简短亲切的中文回答。"),
            Message.user(
                "看这张绘本图，用一两句话告诉我画面里有谁、在做什么。",
                images=[str(IMAGE)],
            ),
        ],
        temperature=0.3,
        max_tokens=200,
    )

    t0 = time.perf_counter()
    resp = provider.chat(request)
    elapsed = (time.perf_counter() - t0) * 1000

    print("\n=== 视觉理解结果 ===")
    print("回答：", resp.content)
    print(f"模型：{resp.model}  结束原因：{resp.finish_reason}")
    print(
        f"token：提示 {resp.usage.prompt_tokens} / 生成 {resp.usage.completion_tokens} "
        f"/ 共 {resp.usage.total_tokens}"
    )
    print(f"耗时：{elapsed:.0f} ms")

    provider.close()
    if resp.content.strip():
        print("\n冒烟测试通过：豆包视觉链路端到端调用正常。")
        return 0
    print("\n冒烟测试未通过：返回内容为空。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
