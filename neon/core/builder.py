"""Wire settings, provider, skills and memory into a ready-to-use :class:`Agent`."""

from __future__ import annotations

from neon.config import Settings
from neon.core.agent import Agent
from neon.core.prompts import DEFAULT_SYSTEM_PROMPT, VOICE_PROMPT_ADDITION
from neon.core.router import route
from neon.llm import LLMProvider, create_provider
from neon.memory.history import ConversationMemory
from neon.skills.registry import SkillContext, SkillRegistry, discover_skills


def build_agent(
    settings: Settings, provider: LLMProvider | None = None, *, voice: bool = False
) -> Agent:
    """Create an agent from settings. ``provider`` overrides ``settings.provider``.

    With ``voice=True`` the system prompt asks for short replies that sound
    right when read aloud. Plain PC commands ("open notepad", "volume up") run
    straight away, without the model (see :mod:`neon.core.router`).
    """
    registry = discover_skills(
        SkillRegistry(context=SkillContext(data_dir=settings.data_dir, settings=settings))
    )
    memory = ConversationMemory(settings.history_file)
    return Agent(
        provider if provider is not None else create_provider(settings),
        registry,
        memory,
        max_steps=settings.max_steps,
        system_prompt=(
            f"{DEFAULT_SYSTEM_PROMPT}\n\n{VOICE_PROMPT_ADDITION}" if voice else DEFAULT_SYSTEM_PROMPT
        ),
        router=route,
    )
