"""日志接入示例：用假 provider 演示 log_call、with、装饰器，并校验 JSONL 字段。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from model_gateway import ChatRequest, ChatResponse, Message, Usage  # noqa: E402
from model_gateway.logger import CallLogger, log_call  # noqa: E402


class FakeProvider:
    """假 provider：不联网、不读密钥，只用来演示日志字段。"""

    name = "fake"
    model = "fake-model-v1"
    # 故意放一个“假 Key”属性，验证 logger 不会读取/落盘 provider 的密钥。
    api_key = "FAKE-KEY-FOR-LOGGER-DEMO"

    def chat(self, request: ChatRequest) -> ChatResponse:
        return ChatResponse(
            content="你好呀，我是绘本里的小熊，今天想听什么故事？",
            model=self.model,
            finish_reason="stop",
            usage=Usage(prompt_tokens=18, completion_tokens=24, total_tokens=42),
        )


class BrokenProvider:
    """故意抛错的 provider：验证失败调用也会记录。"""

    name = "broken"

    def chat(self, request: ChatRequest) -> ChatResponse:
        raise RuntimeError("模拟失败：provider 暂时不可用")


def main() -> int:
    logger = CallLogger(max_chars=500)
    request = ChatRequest(
        messages=[
            Message.system("你是面向儿童的绘本伴读助手。"),
            Message.user("你好，你是谁？"),
        ],
        temperature=0.6,
    )
    provider = FakeProvider()

    # 1）便捷函数：最简用法，使用模块默认 logger（也可传 logger= 定制）
    response = log_call(provider, request)
    print("log_call 返回：", response.content)

    # 2）with 上下文管理器：把响应放进 state
    with logger.track(provider, request) as state:
        state.response = provider.chat(request)
    print("with 返回：", state.response.content)

    # 3）装饰器：被装饰函数需要 provider / request 参数
    @logger.tracked
    def ask(provider, request):
        return provider.chat(request)

    decorated = ask(provider, request)
    print("装饰器返回：", decorated.content)

    # 4）失败调用：异常原样抛出，同时记录 success=false
    try:
        log_call(BrokenProvider(), request, logger=logger)
    except RuntimeError as exc:
        print("预期失败：", exc)

    path = logger.path_for()
    print("\n日志文件：", path)

    if not path.exists():
        print("日志文件不存在，请检查目录权限。")
        return 1

    text = path.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if line.strip()]
    records = [json.loads(line) for line in lines]
    print("当前文件行数：", len(records))

    required = {
        "timestamp",
        "provider",
        "model",
        "messages",
        "content",
        "usage",
        "latency_ms",
        "success",
        "error",
    }
    for index, record in enumerate(records, 1):
        missing = required - set(record)
        if missing:
            print(f"第 {index} 条缺少字段：{missing}")
            return 1

    print("字段检查：通过")
    print("字段列表：", ", ".join(sorted(records[0])))
    print(
        "示例记录：model=",
        records[0]["model"],
        "success=",
        records[0]["success"],
        "tokens=",
        records[0]["usage"]["total_tokens"],
    )

    if "FAKE-KEY-FOR-LOGGER-DEMO" in text:
        print("发现假 Key 落盘，脱敏检查失败。")
        return 1
    print("脱敏检查：通过")

    # 真实调用示例（需要 .env 中已有 Key）：
    # from model_gateway import get_provider
    # real = log_call(get_provider("deepseek"), ChatRequest(messages=[Message.user("你好")]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
