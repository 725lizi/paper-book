"""模型接入层离线验证：不发真实网络请求，用 mock 验证全链路逻辑。

运行：pytest tests/test_model_gateway_offline.py 或直接 python tests/test_model_gateway_offline.py
"""
import base64
import os
import sys
import types
from pathlib import Path

# 把项目根目录加入 sys.path，便于直接运行
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def run_checks() -> list[str]:
    from model_gateway import (  # noqa: E402
        ChatRequest,
        Message,
        ToolSpec,
        get_provider,
        list_provider_keys,
    )
    from model_gateway.config import load_gateway_config  # noqa: E402
    from model_gateway.providers.openai_compatible import (  # noqa: E402
        _image_to_image_url,
        _message_to_openai,
        _tools_to_openai,
    )

    failures = []

    def check(label, cond):
        print(("PASS" if cond else "FAIL") + " - " + label)
        if not cond:
            failures.append(label)

    # 保存环境变量，退出时还原，避免污染同一 pytest 进程里的其它测试
    _env_keys = ("DEEPSEEK_API_KEY", "QWEN_API_KEY", "ZHIPU_API_KEY", "KIMI_API_KEY", "ARK_API_KEY")
    _orig_env = {k: os.environ.get(k) for k in _env_keys}

    # 1. 配置加载
    cfg = load_gateway_config()
    check("配置加载到 6 个 provider", len(cfg.providers) == 6)
    check("默认 provider 为 deepseek", cfg.default_provider == "deepseek")
    check("启用列表含 6 项", len(list_provider_keys()) == 6)

    # 2. 缺密钥应明确报错（屏蔽 .env 自动加载，模拟完全无密钥的环境）
    from model_gateway import config as gw_config  # noqa: E402

    _orig_load_env = gw_config.load_env
    gw_config.load_env = lambda: None
    for k in ("DEEPSEEK_API_KEY", "QWEN_API_KEY", "ZHIPU_API_KEY", "KIMI_API_KEY", "ARK_API_KEY"):
        os.environ.pop(k, None)
    try:
        get_provider("deepseek")
        check("缺密钥时抛出错误", False)
    except RuntimeError as e:
        check("缺密钥时抛出错误", "DEEPSEEK_API_KEY" in str(e))
    finally:
        gw_config.load_env = _orig_load_env

    # 3. 给假 key 后可实例化（构造 client 不发请求）
    os.environ["DEEPSEEK_API_KEY"] = "fake-test-key"
    provider = get_provider("deepseek")
    check("deepseek 实例化成功", provider.name == "deepseek")
    check("deepseek 无视觉能力", provider.supports("vision") is False)
    check("deepseek 支持工具调用", provider.supports("tool_calling") is True)

    # 4. 消息转换：纯文本
    m_text = _message_to_openai(Message.user("你好"))
    check("文本消息转换", m_text["role"] == "user" and m_text["content"] == "你好")

    # 5. 消息转换：多模态（本地图片转 base64）
    img_path = ROOT / "tests" / "_sample.png"
    img_path.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M8AAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
    ))
    m_img = _message_to_openai(Message.user("看图", images=[str(img_path)]))
    content = m_img["content"]
    check("多模态 content 为数组", isinstance(content, list) and len(content) == 2)
    check("本地图片转 base64 data URI", content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    # 6. 网络图片直接透传
    check("http 图片透传", _image_to_image_url("https://x.com/a.png")["url"] == "https://x.com/a.png")

    # 7. 工具规格转换
    tools = _tools_to_openai([ToolSpec("get_page", "取页", {"type": "object", "properties": {}})])
    check("工具转换", tools[0]["function"]["name"] == "get_page" and tools[0]["type"] == "function")

    # 8. mock 一次 chat 调用，验证响应解析
    class FakeMessage:
        def __init__(self):
            self.content = "你好，我是回答"
            self.tool_calls = None

    class FakeChoice:
        def __init__(self):
            self.message = FakeMessage()
            self.finish_reason = "stop"

    class FakeUsage:
        prompt_tokens = 10
        completion_tokens = 6
        total_tokens = 16

    class FakeResponse:
        def __init__(self):
            self.choices = [FakeChoice()]
            self.usage = FakeUsage()
            self.model = "deepseek-chat"

    class FakeCompletions:
        def create(self, **kwargs):
            return FakeResponse()

    class FakeChat:
        def __init__(self):
            self.completions = FakeCompletions()

    provider.client = types.SimpleNamespace(chat=FakeChat())
    resp = provider.chat(ChatRequest(messages=[Message.user("你好")]))
    check("chat 解析内容", resp.content == "你好，我是回答")
    check("chat 解析 token 用量", resp.usage.total_tokens == 16)

    # 9. mock 流式
    class FakeStreamCompletions:
        def create(self, **kwargs):
            chunks = ["你好", "，我是", "回答"]
            def gen():
                for c in chunks:
                    yield types.SimpleNamespace(
                        choices=[types.SimpleNamespace(
                            delta=types.SimpleNamespace(content=c))]
                    )
            return gen()

    provider.client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=FakeStreamCompletions())
    )
    streamed = "".join(provider.stream_chat(ChatRequest(messages=[Message.user("你好")])))
    check("流式拼接", streamed == "你好，我是回答")

    # 清理临时图片
    img_path.unlink(missing_ok=True)

    # 还原环境变量，避免影响同一进程里的后续测试
    for k, v in _orig_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

    return failures


def test_model_gateway_offline():
    failures = run_checks()
    assert not failures, "未通过的检查：" + "；".join(failures)


if __name__ == "__main__":
    _failures = run_checks()
    print(("全部通过" if not _failures else f"{len(_failures)} 项失败：{_failures}"))
    raise SystemExit(1 if _failures else 0)
