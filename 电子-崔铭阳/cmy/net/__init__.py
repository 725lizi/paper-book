"""网络韧性：主备路由、超时重试、熔断、降级兜底。"""

from .router import Router  # noqa: F401
from .retry import RetryPolicy, call_with_retry  # noqa: F401
