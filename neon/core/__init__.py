"""The agent loop that ties the model, the skills and the memory together."""

from neon.core.agent import Agent, SkillCallRecord, TurnResult
from neon.core.builder import build_agent
from neon.core.prompts import DEFAULT_SYSTEM_PROMPT, VOICE_PROMPT_ADDITION

__all__ = [
    "Agent",
    "DEFAULT_SYSTEM_PROMPT",
    "VOICE_PROMPT_ADDITION",
    "SkillCallRecord",
    "TurnResult",
    "build_agent",
]
