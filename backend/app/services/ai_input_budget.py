MAX_ANALYSIS_INPUT_CHARS = 32_000

_BLANK_ANALYSIS_INPUT_MESSAGE = "没有可分析的内容"
_ANALYSIS_INPUT_TOO_LARGE_MESSAGE = (
    "文档超过单次完整分析上限（32,000 个字符），本次未调用 AI；"
    "请将文档拆分为较小章节后重试。"
)


class AIInputTooLarge(ValueError):
    """Reject analysis that cannot cover the complete input in one request."""

    def __init__(self) -> None:
        super().__init__(_ANALYSIS_INPUT_TOO_LARGE_MESSAGE)


def validate_analysis_input(content: str) -> str:
    """Return complete supported input or reject it before model inference."""

    if not isinstance(content, str) or not content.strip():
        raise ValueError(_BLANK_ANALYSIS_INPUT_MESSAGE)
    if len(content) > MAX_ANALYSIS_INPUT_CHARS:
        raise AIInputTooLarge()
    return content
