"""LLM 后端：上层只认 base.LLMBackend，不知道背后是谁（04 §6.2）。"""

from .base import ChatResult, Diagnosis, LLMBackend, LLMError
from .demo_static import DemoStaticBackend

__all__ = ["ChatResult", "Diagnosis", "LLMBackend", "LLMError", "DemoStaticBackend"]
