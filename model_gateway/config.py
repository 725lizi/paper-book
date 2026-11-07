"""配置与密钥加载。

- 各 provider 的 base_url、模型名、能力开关写在 configs/providers.yaml（可入库）。
- 密钥只放 .env（不入库），通过环境变量名引用，代码里不写死任何 key。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # dotenv 未装时的降级，仍可直接读系统环境变量
    def load_dotenv(*_args: Any, **_kwargs: Any) -> bool:
        return False

# model_gateway 目录
GATEWAY_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = GATEWAY_DIR / "configs" / "providers.yaml"
# .env 优先取项目根目录（model_gateway 的上一级 paper-book/），其次网关目录
DEFAULT_ENV_PATHS = [GATEWAY_DIR.parent / ".env", GATEWAY_DIR / ".env"]


@dataclass
class ProviderConfig:
    """单个 provider 的配置。"""

    key: str
    provider_class: str
    base_url: str
    model: str
    api_key_env: str
    capabilities: dict[str, bool] = field(default_factory=dict)
    enabled: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    def resolve_api_key(self) -> Optional[str]:
        return os.getenv(self.api_key_env)


@dataclass
class GatewayConfig:
    """整个网关的配置。"""

    default_provider: str
    providers: dict[str, ProviderConfig]
    raw: dict[str, Any] = field(default_factory=dict)

    def provider_keys(self) -> list[str]:
        return [k for k, v in self.providers.items() if v.enabled]


def load_env() -> None:
    """加载 .env（找到第一个存在的即加载）。"""
    for env_path in DEFAULT_ENV_PATHS:
        if env_path.exists():
            load_dotenv(env_path)
            return


def load_gateway_config(
    config_path: Optional[Path | str] = None,
    load_env_file: bool = True,
) -> GatewayConfig:
    """读取 yaml 配置并解析为 GatewayConfig。"""
    if load_env_file:
        load_env()

    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    default_provider = raw.get("default_provider", "")
    providers: dict[str, ProviderConfig] = {}
    for key, item in (raw.get("providers") or {}).items():
        providers[key] = ProviderConfig(
            key=key,
            provider_class=item["provider_class"],
            base_url=item["base_url"],
            model=item["model"],
            api_key_env=item["api_key_env"],
            capabilities=item.get("capabilities", {}),
            enabled=item.get("enabled", True),
            extra=item.get("extra", {}),
        )

    if default_provider not in providers:
        # 默认值失效时退化为第一个启用的 provider
        enabled = [k for k, v in providers.items() if v.enabled]
        default_provider = enabled[0] if enabled else ""

    return GatewayConfig(
        default_provider=default_provider,
        providers=providers,
        raw=raw,
    )
