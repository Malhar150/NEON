"""Wire settings, provider, skills and memory into a ready-to-use :class:`Agent`."""

from __future__ import annotations

from neon.config import Settings
from neon.core.agent import Agent
from neon.core.prompts import DEFAULT_SYSTEM_PROMPT
from neon.llm import LLMProvider, create_provider
from neon.memory.history import ConversationMemory
from neon.skills.registry import Confirmer, SkillContext, SkillRegistry, discover_skills


def build_agent(
    settings: Settings,
    provider: LLMProvider | None = None,
    *,
    system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    confirm: Confirmer | None = None,
) -> Agent:
    """Create an agent from settings. ``provider`` overrides ``settings.provider``.

    ``confirm`` is asked before any skill marked ``confirm=True`` runs; without
    it, such skills are refused.
    """
    registry = discover_skills(
        SkillRegistry(
            context=SkillContext(data_dir=settings.data_dir, settings=settings),
            confirm=confirm,
        )
    )
    memory = ConversationMemory(settings.history_file)
    return Agent(
        provider if provider is not None else create_provider(settings),
        registry,
        memory,
        max_steps=settings.max_steps,
        system_prompt=system_prompt,
    )
