"""The agent loop: user input -> model -> (skill calls ->)* reply."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from neon.config import DEFAULT_MAX_STEPS
from neon.core.honesty import claims_action, honest_reply
from neon.core.prompts import DEFAULT_SYSTEM_PROMPT
from neon.core.router import Command
from neon.llm.base import LLMError, LLMProvider, Message, ToolCall
from neon.llm.parsing import strip_thinking
from neon.memory.history import ConversationMemory
from neon.skills.registry import SkillRegistry, SkillResult

log = logging.getLogger(__name__)

DEFAULT_HISTORY_WINDOW = 40
#: Skills whose results are news and facts about the world: after one of them, "The bridge has
#: been opened." is a fact from the results, not Neon claiming it did something.
NEWS_SKILLS = frozenset({"web_search", "wikipedia"})
EMPTY_REPLY = "Sorry, I didn't get an answer from the model. Please try again."

#: Finds plain commands that run without the model (see :func:`neon.core.router.route`).
Router = Callable[[str], "Command | None"]


@dataclass
class SkillCallRecord:
    """One skill call made while answering a message."""

    name: str
    arguments: Any
    result: SkillResult


@dataclass
class TurnResult:
    """The outcome of :meth:`Agent.chat`."""

    reply: str
    skill_calls: list[SkillCallRecord] = field(default_factory=list)
    steps: int = 0
    ok: bool = True
    #: The model claimed an action no skill had done, so its reply was replaced.
    corrected: bool = False
    #: A plain command ("open notepad") that ran straight away, without the model.
    routed: bool = False


class Agent:
    """Runs one conversation with a model and a set of skills.

    For each user message the model is called with the conversation and the
    skill schemas. If it asks for skills, they are run and their results are
    sent back; this repeats until the model replies with text, or until
    ``max_steps`` model calls have been made.

    A reply that claims an action ("File Explorer has been opened.") when no
    action skill succeeded in that turn is replaced with an honest one, so
    Neon never says it did something it did not do.

    With a ``router``, plain commands such as "open notepad" or "volume up"
    skip the model: the router names the skill, it runs at once, and its
    result is the reply. For a few commands ("search the web for ...") the
    model then turns the skill's result into the answer (``Command.explain``).
    """

    def __init__(
        self,
        provider: LLMProvider,
        skills: SkillRegistry,
        memory: ConversationMemory | None = None,
        *,
        max_steps: int = DEFAULT_MAX_STEPS,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        history_window: int = DEFAULT_HISTORY_WINDOW,
        router: Router | None = None,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1")
        if history_window < 1:
            raise ValueError("history_window must be at least 1")
        self.provider = provider
        self.skills = skills
        self.memory = memory if memory is not None else ConversationMemory()
        self.max_steps = max_steps
        self.system_prompt = system_prompt
        self.history_window = history_window
        self.router = router

    def chat(self, user_text: str) -> TurnResult:
        """Answer one user message. Model failures become a readable reply."""
        text = user_text.strip()
        if not text:
            return TurnResult(reply="Please type a message.", ok=False)
        command = self._route(text)
        if command is not None:
            return self._run_command(text, command)

        turn_start = len(self.memory)
        self.memory.add({"role": "user", "content": text})
        calls: list[SkillCallRecord] = []
        steps = 0
        tools = self.skills.tool_schemas()
        try:
            while steps < self.max_steps:
                steps += 1
                response = self.provider.chat(self._context(turn_start), tools)
                if not response.tool_calls:
                    reply = strip_thinking(response.content or "").strip() or EMPTY_REPLY
                    corrected = self._made_up_action(reply, calls)
                    if corrected:
                        log.info("Replaced a reply that claimed an action no skill did: %r", reply)
                        reply = honest_reply(self._failed_actions(calls))
                    self.memory.add({"role": "assistant", "content": reply})
                    self._save()
                    return TurnResult(reply=reply, skill_calls=calls, steps=steps, corrected=corrected)

                self.memory.add(
                    {
                        "role": "assistant",
                        "content": strip_thinking(response.content or "").strip(),
                        "tool_calls": [call.to_message() for call in response.tool_calls],
                    }
                )
                for call in response.tool_calls:
                    result = self.skills.execute(call.name, call.arguments)
                    log.debug("skill %s(%r) -> %r", call.name, call.arguments, result)
                    calls.append(SkillCallRecord(call.name, call.arguments, result))
                    self.memory.add(
                        {"role": "tool", "content": result.output, "tool_name": call.name}
                    )
        except LLMError as exc:
            # Forget the half-finished turn so the saved history stays consistent.
            self.memory.truncate(turn_start)
            return TurnResult(reply=str(exc), skill_calls=calls, steps=steps, ok=False)
        except BaseException:
            self.memory.truncate(turn_start)
            raise

        reply = (
            f"Sorry, I couldn't finish that within {self.max_steps} steps "
            "(the model kept calling skills). Please try rephrasing your request."
        )
        self.memory.add({"role": "assistant", "content": reply})
        self._save()
        return TurnResult(reply=reply, skill_calls=calls, steps=steps, ok=False)

    def _route(self, text: str) -> Command | None:
        """The plain command in ``text`` that one of the skills can run, if any."""
        if self.router is None:
            return None
        try:
            command = self.router(text)
        except Exception:  # noqa: BLE001 - a router bug must not stop the chat
            log.error("The command router failed on %r", text, exc_info=True)
            return None
        if command is None or command.skill not in self.skills:
            return None
        return command

    def _run_command(self, text: str, command: Command) -> TurnResult:
        """Run a plain command's skill straight away; its result is the reply."""
        turn_start = len(self.memory)
        call = ToolCall(command.skill, dict(command.arguments))
        self.memory.add({"role": "user", "content": text})
        # Recorded like a model's skill call, so the model knows what happened in later turns.
        self.memory.add({"role": "assistant", "content": "", "tool_calls": [call.to_message()]})
        try:
            result = self.skills.execute(call.name, call.arguments)
        except BaseException:  # Ctrl+C while a skill asks for a yes
            self.memory.truncate(turn_start)
            raise
        log.info("Command %r ran %s(%r): %s", text, call.name, call.arguments, "done" if result.ok else "failed")
        self.memory.add({"role": "tool", "content": result.output, "tool_name": call.name})
        record = SkillCallRecord(call.name, call.arguments, result)
        reply, steps, corrected = command_reply(result), 0, False
        if command.explain and result.ok:
            explained = self._explain(turn_start, record)
            if explained is not None:
                reply, corrected = explained
                steps = 1
        self.memory.add({"role": "assistant", "content": reply})
        self._save()
        return TurnResult(reply=reply, skill_calls=[record], steps=steps, corrected=corrected, routed=True)

    def _explain(self, turn_start: int, record: SkillCallRecord) -> tuple[str, bool] | None:
        """Ask the model to answer from a command's result. None when it can't (the result is the reply)."""
        try:
            # The skill schemas go along so the conversation looks as it does when the model calls
            # a skill itself; if it asks for another skill instead of answering, the result is shown.
            response = self.provider.chat(self._context(turn_start), self.skills.tool_schemas())
        except LLMError as exc:
            log.warning("The model could not explain the %s result: %s", record.name, exc)
            return None
        reply = strip_thinking(response.content or "").strip()
        if not reply or response.tool_calls:
            return None
        if self._made_up_action(reply, [record]):
            log.info("Replaced a reply that claimed an action no skill did: %r", reply)
            return honest_reply([]), True
        return reply, False

    def _made_up_action(self, reply: str, calls: list[SkillCallRecord]) -> bool:
        """True when ``reply`` claims an action but no action skill succeeded in this turn."""
        if any(call.result.ok and self._is_action(call.name) for call in calls):
            return False
        news = any(call.result.ok and call.name in NEWS_SKILLS for call in calls)
        return claims_action(reply, announcements=not news)

    def _failed_actions(self, calls: list[SkillCallRecord]) -> list[str]:
        return [call.result.output for call in calls if not call.result.ok and self._is_action(call.name)]

    def _is_action(self, name: object) -> bool:
        found = self.skills.get(name.strip()) if isinstance(name, str) else None
        return found is not None and found.action

    def reset(self) -> None:
        """Forget the conversation history (notes and other skill data are kept)."""
        self.memory.truncate(0)
        self._save()

    def _context(self, turn_start: int) -> list[Message]:
        """System prompt plus recent history, always including the current turn."""
        history = self.memory.messages
        begin = max(0, min(turn_start, len(history) - self.history_window))
        while begin < turn_start and history[begin].get("role") != "user":
            begin += 1
        return [{"role": "system", "content": self.system_prompt}, *history[begin:]]

    def _save(self) -> None:
        try:
            self.memory.save()
        except OSError as exc:
            log.warning("Could not save the conversation history: %s", exc)


def command_reply(result: SkillResult) -> str:
    """What Neon says after a plain command: the skill's own words (they are written for the user)."""
    output = result.output.strip()
    if not result.ok and output.lower().startswith("error:"):
        output = output[len("error:") :].strip()
    return output or ("Done." if result.ok else "Sorry, that didn't work.")
