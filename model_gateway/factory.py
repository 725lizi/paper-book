"""Provider 工厂与注册表。

上层统一通过 get_provider() 拿到模型实例，不关心具体是哪家；
传入不同名字或改配置即可热切换，业务代码零改动。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

from .base import BaseProvider, Capabilities
from .config import GatewayConfig, ProviderConfig, load_gateway_config
from .providers.deepseek import DeepSeekProvider
from .providers.doubao import DoubaoProvider
from .providers.kimi import KimiProvider
from .providers.qwen import QwenProvider
from .providers.zhipu import ZhipuProvider

# provider_class 字符串 -> 实现类
PROVIDER_REGISTRY = {
    "deepseek": DeepSeekProvider,
    "qwen": QwenProvider,
    "zhipu": ZhipuProvider,
    "kimi": KimiProvider,
    "doubao": DoubaoProvider,
}


def _build_capabilities(cfg: ProviderConfig) -> Capabilities:
    """以类默认能力为底，用 yaml 中的开关覆盖。"""
    cls = PROVIDER_REGISTRY[cfg.provider_class]
    base = Capabilities(**vars(cls._capabilities))
    for key, value in cfg.capabilities.items():
        if hasattr(base, key):
            setattr(base, key, bool(value))
    return base


def get_provider(
    name: Optional[str] = None,
    config_path: Optional[Union[str, Path]] = None,
) -> BaseProvider:
    """按名称获取 Provider；name 为空时用配置里的默认 provider。

    若对应密钥未配置，会抛出明确错误，提示去 .env 填写。
    """
    gateway_cfg: GatewayConfig = load_gateway_config(config_path)
    key = name or gateway_cfg.default_provider
    if key not in gateway_cfg.providers:
        raise KeyError(
            f"未知 provider：{key}，可选：{list(gateway_cfg.providers)}"
        )

    cfg = gateway_cfg.providers[key]
    if not cfg.enabled:
        raise RuntimeError(f"provider {key} 已被禁用（enabled=false）")

    cls = PROVIDER_REGISTRY.get(cfg.provider_class)
    if cls is None:
        raise KeyError(f"未注册的 provider_class：{cfg.provider_class}")

    api_key = cfg.resolve_api_key()
    if not api_key:
        raise RuntimeError(
            f"provider {key} 缺少密钥：请在 .env 中设置 {cfg.api_key_env}"
        )

    return cls(
        base_url=cfg.base_url,
        api_key=api_key,
        model=cfg.model,
        default_model=cfg.model,
        capabilities=_build_capabilities(cfg),
        **cfg.extra,
    )


def list_provider_keys(
    config_path: Optional[Union[str, Path]] = None,
) -> list[str]:
    """列出所有启用的 provider 名称。"""
    return load_gateway_config(config_path).provider_keys()
