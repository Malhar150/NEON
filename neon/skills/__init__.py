"""Neon's skills (the tools the model can call).

Every module in this package is discovered automatically; each function
decorated with :func:`skill` becomes available to the model. See the README
section "Adding a new skill".
"""

from neon.skills.registry import (
    Confirmer,
    Skill,
    SkillContext,
    SkillDefinitionError,
    SkillError,
    SkillRegistry,
    SkillResult,
    discover_skills,
    skill,
)

__all__ = [
    "Confirmer",
    "Skill",
    "SkillContext",
    "SkillDefinitionError",
    "SkillError",
    "SkillRegistry",
    "SkillResult",
    "discover_skills",
    "skill",
]
