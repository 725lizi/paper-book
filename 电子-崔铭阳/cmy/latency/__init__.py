"""延迟埋点：统一 span 定义、采集、统计、合成基线。"""

from .schema import (  # noqa: F401
    MARKER_STAGES,
    STAGES,
    STATUSES,
    TIERS,
    first_audio_at_ms,
    is_marker,
    make_span,
    new_run_id,
    validate_span,
)
