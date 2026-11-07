"""DeepSeek 真实接口冒烟测试：验证模型接入层端到端可用。

运行：python scripts/smoke_test_deepseek.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from model_gateway import ChatRequest, Message, get_provider  # noqa: E402


def main() -> int:
    print("正在通过模型接入层获取 DeepSeek ...")
    provider = get_provider("deepseek")
    print(f"provider={provider.name}  model={provider.model}")

    # 1) 普通一次性对话
    request = ChatRequest(
        messages=[
            Message.system("你是面向儿童的绘本伴读助手，用简短亲切的中文回答。"),
            Message.user("你好呀，你是谁？用一句话介绍自己。"),
        ],
        temperature=0.5,
    )

    t0 = time.perf_counter()
    resp = provider.chat(request)
    elapsed = (time.perf_counter() - t0) * 1000

    print("\n=== 普通对话 ===")
    print("回答：", resp.content)
    print(f"模型：{resp.model}  结束原因：{resp.finish_reason}")
    print(f"token：提示 {resp.usage.prompt_tokens} / 生成 {resp.usage.completion_tokens} / 共 {resp.usage.total_tokens}")
    print(f"耗时：{elapsed:.0f} ms")

    # 2) 流式对话
    print("\n=== 流式输出（逐段）===")
    stream_req = ChatRequest(
        messages=[Message.user("用三个词夸夸爱读书的小朋友")],
        temperature=0.5,
    )
    t0 = time.perf_counter()
    pieces = []
    for piece in provider.stream_chat(stream_req):
        pieces.append(piece)
        print(piece, end="", flush=True)
    print()
    print(f"流式拼接：{''.join(pieces)}  耗时：{(time.perf_counter()-t0)*1000:.0f} ms")

    provider.close()
    print("\n冒烟测试通过：接入层端到端调用正常。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
