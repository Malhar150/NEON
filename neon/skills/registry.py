"""The skill plugin system: the ``@skill`` decorator, the registry, and discovery.

A skill is a plain function decorated with :func:`skill`. Any module placed in
the ``neon/skills`` package is imported by :func:`discover_skills`, and every
decorated function in it is registered automatically.
"""

from __future__ import annotations

import copy
import importlib
import inspect
import json
import logging
import pkgutil
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Iterable, Iterator

log = logging.getLogger(__name__)

SKILL_ATTR = "__neon_skill__"
CONTEXT_PARAM = "context"
DEFAULT_PACKAGES = ("neon.skills",)
MAX_OUTPUT_CHARS = 8000

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_JSON_TYPES = {"string", "number", "integer", "boolean", "array", "object", "null"}

#: Asks the user a yes/no question; returns True only if they agreed.
Confirmer = Callable[[str], bool]
#: Builds the confirmation question from a skill's (validated) arguments.
QuestionBuilder = Callable[[dict[str, Any]], str]


class SkillError(Exception):
    """Raise inside a skill to report a problem. The message is shown to the model."""


class SkillDefinitionError(ValueError):
    """A skill was declared incorrectly (a developer mistake, caught at import time)."""


@dataclass
class SkillContext:
    """Shared resources handed to skills that declare a ``context`` parameter."""

    data_dir: Path = field(default_factory=lambda: Path("data"))
    settings: Any = None


@dataclass(frozen=True)
class SkillResult:
    """The outcome of running a skill. ``output`` is what the model sees."""

    ok: bool
    output: str


@dataclass(frozen=True)
class Skill:
    """A registered skill: metadata for the model plus the function to run."""

    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[..., Any]
    wants_context: bool = False
    #: None, or a function that builds the yes/no question asked before running.
    confirm: QuestionBuilder | None = None

    @property
    def needs_confirmation(self) -> bool:
        return self.confirm is not None

    def confirmation_question(self, arguments: dict[str, Any]) -> str:
        if self.confirm is None:
            return ""
        try:
            question = str(self.confirm(arguments)).strip()
        except Exception:  # noqa: BLE001 - fall back to a generic question
            question = ""
        if question:
            return question
        shown = ", ".join(f"{key}={value!r}" for key, value in arguments.items())
        return f"Run {self.name}({shown})?"

    def to_tool_schema(self) -> dict[str, Any]:
        """The OpenAI/Ollama-style tool definition passed to the model."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": copy.deepcopy(self.parameters),
            },
        }


def skill(
    name: str | Callable[..., Any] | None = None,
    *,
    description: str | None = None,
    parameters: dict[str, Any] | None = None,
    confirm: bool | str | QuestionBuilder = False,
) -> Any:
    """Mark a function as a Neon skill.

    Usage::

        @skill(
            name="greet",
            description="Greet someone by name.",
            parameters={
                "type": "object",
                "properties": {"who": {"type": "string", "description": "Name to greet."}},
                "required": ["who"],
            },
        )
        def greet(who: str) -> str:
            return f"Hello, {who}!"

    ``name`` defaults to the function name and ``description`` to its docstring.
    ``parameters`` is a JSON schema for the arguments (no arguments if omitted).
    Add a ``context`` parameter to receive the :class:`SkillContext`.
    ``confirm`` makes Neon ask the user before the skill runs: ``True`` for a
    generic question, a string, or a function of the arguments returning the
    question (for example ``lambda args: f"Shut down in {args['delay']}s?"``).
    The function returns a string (or any JSON-serializable value) for the
    model, and raises :class:`SkillError` to report a problem.
    """
    if callable(name):  # used as a bare @skill
        func = name
        setattr(func, SKILL_ATTR, _build_skill(func, None, None, None))
        return func

    question = _question_builder(confirm)

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        setattr(func, SKILL_ATTR, _build_skill(func, name, description, parameters, question))
        return func

    return decorator


def _build_skill(
    func: Callable[..., Any],
    name: str | None,
    description: str | None,
    parameters: dict[str, Any] | None,
    confirm: QuestionBuilder | None = None,
) -> Skill:
    if not callable(func):
        raise SkillDefinitionError(f"@skill must decorate a function, not {func!r}")
    skill_name = name or getattr(func, "__name__", "")
    if not isinstance(skill_name, str) or not _NAME_RE.match(skill_name):
        raise SkillDefinitionError(
            f"invalid skill name {skill_name!r}: start with a letter and use only letters, "
            "digits, '_' or '-' (at most 64 characters)"
        )
    text = description if description is not None else (inspect.getdoc(func) or "")
    # A docstring may be long; the model only needs the first paragraph.
    summary = text.strip().split("\n\n")[0].strip() if description is None else text.strip()
    if not summary:
        raise SkillDefinitionError(f"skill {skill_name!r} needs a description or a docstring")

    schema = _check_schema(skill_name, parameters)
    properties: dict[str, Any] = schema["properties"]
    required: list[str] = schema.get("required", [])

    signature = inspect.signature(func)
    params = signature.parameters
    accepts_kwargs = any(p.kind is p.VAR_KEYWORD for p in params.values())
    if CONTEXT_PARAM in properties:
        raise SkillDefinitionError(
            f"skill {skill_name!r}: '{CONTEXT_PARAM}' is reserved and cannot be a schema property"
        )
    for prop in properties:
        param = params.get(prop)
        if param is None and not accepts_kwargs:
            raise SkillDefinitionError(
                f"skill {skill_name!r}: schema property {prop!r} is not a parameter of "
                f"{func.__name__}()"
            )
        if param is not None and param.kind is param.POSITIONAL_ONLY:
            raise SkillDefinitionError(
                f"skill {skill_name!r}: parameter {prop!r} must not be positional-only"
            )
    for pname, param in params.items():
        if pname == CONTEXT_PARAM or param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if param.default is param.empty and pname not in required:
            raise SkillDefinitionError(
                f"skill {skill_name!r}: parameter {pname!r} has no default value, so it must "
                "be listed in the schema's 'required'"
            )
    return Skill(
        name=skill_name,
        description=summary,
        parameters=schema,
        func=func,
        wants_context=CONTEXT_PARAM in params,
        confirm=confirm,
    )


def _question_builder(confirm: Any) -> QuestionBuilder | None:
    if confirm is None or confirm is False:
        return None
    if confirm is True:
        return lambda arguments: ""
    if isinstance(confirm, str):
        text = confirm.strip()
        if not text:
            raise SkillDefinitionError("confirm must not be an empty string")
        return lambda arguments: text
    if callable(confirm):
        return confirm
    raise SkillDefinitionError(f"confirm must be a bool, a string or a function, not {confirm!r}")


def _check_schema(skill_name: str, parameters: dict[str, Any] | None) -> dict[str, Any]:
    if parameters is None:
        return {"type": "object", "properties": {}}
    if not isinstance(parameters, dict):
        raise SkillDefinitionError(f"skill {skill_name!r}: parameters must be a JSON schema dict")
    schema = copy.deepcopy(parameters)
    if schema.setdefault("type", "object") != "object":
        raise SkillDefinitionError(f"skill {skill_name!r}: parameters must have type 'object'")
    properties = schema.setdefault("properties", {})
    if not isinstance(properties, dict):
        raise SkillDefinitionError(f"skill {skill_name!r}: 'properties' must be a dict")
    for prop, spec in properties.items():
        if not isinstance(spec, dict):
            raise SkillDefinitionError(f"skill {skill_name!r}: property {prop!r} must be a dict")
        declared = spec.get("type")
        kinds = declared if isinstance(declared, list) else [declared] if declared else []
        unknown = [kind for kind in kinds if kind not in _JSON_TYPES]
        if unknown:
            raise SkillDefinitionError(
                f"skill {skill_name!r}: property {prop!r} has unknown type {unknown[0]!r}"
            )
    required = schema.get("required", [])
    if not isinstance(required, list) or not all(isinstance(r, str) for r in required):
        raise SkillDefinitionError(f"skill {skill_name!r}: 'required' must be a list of names")
    missing = [r for r in required if r not in properties]
    if missing:
        raise SkillDefinitionError(
            f"skill {skill_name!r}: required {missing[0]!r} is not in 'properties'"
        )
    return schema


class SkillRegistry:
    """Holds the available skills and runs them safely."""

    def __init__(
        self, context: SkillContext | None = None, *, confirm: Confirmer | None = None
    ) -> None:
        self.context = context or SkillContext()
        #: Asked before skills declared with ``confirm=...`` run. None refuses them.
        self.confirm = confirm
        self._skills: dict[str, Skill] = {}
        #: Problems met while discovering skills (shown as warnings, never fatal).
        self.load_errors: list[str] = []

    # -- registration -------------------------------------------------------

    def register(self, item: Skill | Callable[..., Any]) -> Skill:
        """Register a :class:`Skill` or a function decorated with ``@skill``."""
        found = item if isinstance(item, Skill) else getattr(item, SKILL_ATTR, None)
        if not isinstance(found, Skill):
            raise SkillDefinitionError(f"{item!r} is not a skill; decorate it with @skill")
        existing = self._skills.get(found.name)
        if existing is not None and existing.func is not found.func:
            raise SkillDefinitionError(
                f"duplicate skill name {found.name!r} "
                f"(in {_origin(existing.func)} and {_origin(found.func)})"
            )
        self._skills[found.name] = found
        return found

    def register_module(self, module: ModuleType) -> list[Skill]:
        """Register every ``@skill`` function defined in ``module``."""
        registered = []
        for found in skills_in_module(module):
            try:
                registered.append(self.register(found))
            except SkillDefinitionError as exc:
                self._load_error(f"{module.__name__}: {exc}")
        return registered

    def discover(self, packages: Iterable[str] = DEFAULT_PACKAGES) -> list[Skill]:
        """Import every module in ``packages`` and register the skills found.

        A module that fails to import is reported in :attr:`load_errors` and
        skipped, so one broken skill cannot stop Neon from starting.
        """
        registered: list[Skill] = []
        for package_name in packages:
            try:
                package = importlib.import_module(package_name)
            except Exception as exc:  # noqa: BLE001 - report, never crash
                self._load_error(f"{package_name}: {type(exc).__name__}: {exc}")
                continue
            registered.extend(self.register_module(package))
            search_path = getattr(package, "__path__", None)
            if search_path is None:
                continue
            for info in sorted(pkgutil.iter_modules(search_path), key=lambda i: i.name):
                if info.name.startswith("_"):
                    continue
                module_name = f"{package_name}.{info.name}"
                try:
                    module = importlib.import_module(module_name)
                except Exception as exc:  # noqa: BLE001 - report, never crash
                    self._load_error(f"{module_name}: {type(exc).__name__}: {exc}")
                    continue
                registered.extend(self.register_module(module))
        return registered

    def _load_error(self, message: str) -> None:
        log.warning("Skipped a skill: %s", message)
        self.load_errors.append(message)

    # -- lookup -------------------------------------------------------------

    def get(self, name: str) -> Skill | None:
        return self._skills.get(name)

    def names(self) -> list[str]:
        return sorted(self._skills)

    def __contains__(self, name: object) -> bool:
        return name in self._skills

    def __len__(self) -> int:
        return len(self._skills)

    def __iter__(self) -> Iterator[Skill]:
        return iter([self._skills[name] for name in self.names()])

    def tool_schemas(self) -> list[dict[str, Any]]:
        """Tool definitions for every skill, in name order, for the model."""
        return [found.to_tool_schema() for found in self]

    # -- execution ----------------------------------------------------------

    def execute(self, name: Any, arguments: Any = None) -> SkillResult:
        """Run a skill. Never raises: every problem becomes an error result."""
        if not isinstance(name, str) or not name.strip():
            return SkillResult(False, "Error: the skill call did not include a skill name.")
        found = self._skills.get(name.strip())
        if found is None:
            available = ", ".join(self.names()) or "none"
            return SkillResult(
                False, f"Error: unknown skill '{name}'. Available skills: {available}."
            )
        try:
            kwargs = validate_arguments(found.parameters, arguments)
        except SkillError as exc:
            return SkillResult(
                False,
                f"Error: invalid arguments for {found.name}: {exc}. "
                f"Expected: {describe_parameters(found.parameters)}.",
            )
        if found.needs_confirmation:
            refusal = self._check_confirmation(found, kwargs)
            if refusal is not None:
                return refusal
        if found.wants_context:
            kwargs[CONTEXT_PARAM] = self.context
        try:
            value = found.func(**kwargs)
        except SkillError as exc:
            return SkillResult(False, f"Error: {exc}")
        except Exception as exc:  # noqa: BLE001 - a buggy skill must not crash Neon
            log.debug("Skill %s raised", found.name, exc_info=True)
            return SkillResult(
                False, f"Error: the {found.name} skill failed ({type(exc).__name__}: {exc})."
            )
        return SkillResult(True, _to_text(value))


    def _check_confirmation(self, found: Skill, kwargs: dict[str, Any]) -> SkillResult | None:
        """None if the user agreed; otherwise the result to report to the model."""
        if self.confirm is None:
            return SkillResult(
                False,
                f"Error: {found.name} needs the user's confirmation, and there is no way to "
                "ask for it here, so it was not run.",
            )
        question = found.confirmation_question(dict(kwargs))
        try:
            agreed = bool(self.confirm(question))
        except Exception as exc:  # noqa: BLE001 - asking failed: treat as "no"
            log.debug("Confirmation for %s failed", found.name, exc_info=True)
            return SkillResult(
                False, f"Error: could not ask the user to confirm {found.name} ({exc}); not run."
            )
        if not agreed:
            return SkillResult(False, f"The user declined, so {found.name} was not run.")
        return None


def discover_skills(
    registry: SkillRegistry | None = None,
    packages: Iterable[str] = DEFAULT_PACKAGES,
) -> SkillRegistry:
    """Create (or fill) a registry with every skill found in ``packages``."""
    registry = registry if registry is not None else SkillRegistry()
    registry.discover(packages)
    return registry


def skills_in_module(module: ModuleType) -> list[Skill]:
    """The ``@skill`` functions defined in ``module`` (not ones it imported)."""
    found = []
    for obj in list(vars(module).values()):
        try:
            marker = getattr(obj, SKILL_ATTR, None)
        except Exception:  # noqa: BLE001 - odd objects with a custom __getattr__
            continue
        if isinstance(marker, Skill) and getattr(obj, "__module__", None) == module.__name__:
            found.append(marker)
    return found


def validate_arguments(schema: dict[str, Any], arguments: Any) -> dict[str, Any]:
    """Check (and gently coerce) model-supplied arguments against ``schema``.

    Unknown arguments and ``null`` values are dropped, simple type mix-ups such
    as ``"3"`` for a number are fixed, and anything else raises :class:`SkillError`.
    """
    if arguments is None or arguments == "":
        arguments = {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            raise SkillError("arguments must be a JSON object") from None
    if not isinstance(arguments, dict):
        raise SkillError("arguments must be a JSON object")
    properties: dict[str, Any] = schema.get("properties", {})
    clean: dict[str, Any] = {}
    for key, value in arguments.items():
        if key not in properties or value is None:
            continue
        clean[key] = _coerce(key, value, properties[key])
    missing = [key for key in schema.get("required", []) if key not in clean]
    if missing:
        raise SkillError("missing required argument(s): " + ", ".join(missing))
    return clean


def describe_parameters(schema: dict[str, Any]) -> str:
    """A short human-readable summary of a parameter schema."""
    properties = schema.get("properties", {})
    if not properties:
        return "no arguments"
    required = set(schema.get("required", []))
    parts = []
    for key, spec in properties.items():
        kind = spec.get("type", "any")
        kind = " or ".join(kind) if isinstance(kind, list) else kind
        parts.append(f"{key} ({kind}, {'required' if key in required else 'optional'})")
    return ", ".join(parts)


def _coerce(key: str, value: Any, spec: dict[str, Any]) -> Any:
    declared = spec.get("type")
    kinds = declared if isinstance(declared, list) else [declared] if declared else []
    result = value
    if kinds:
        for kind in kinds:
            ok, converted = _convert(value, kind)
            if ok:
                result = converted
                break
        else:
            raise SkillError(f"'{key}' should be {' or '.join(kinds)}, not {_json_type(value)}")
    allowed = spec.get("enum")
    if isinstance(allowed, list) and result not in allowed:
        raise SkillError(f"'{key}' must be one of: {', '.join(map(str, allowed))}")
    return result


def _convert(value: Any, kind: str) -> tuple[bool, Any]:
    if kind == "string":
        if isinstance(value, str):
            return True, value
        if isinstance(value, bool):
            return True, "true" if value else "false"
        if isinstance(value, (int, float)):
            return True, str(value)
        return False, None
    if kind == "integer":
        if isinstance(value, bool):
            return False, None
        if isinstance(value, int):
            return True, value
        if isinstance(value, float) and value.is_integer():
            return True, int(value)
        if isinstance(value, str):
            try:
                number = float(value.strip())
            except ValueError:
                return False, None
            if number.is_integer():
                return True, int(number)
        return False, None
    if kind == "number":
        if isinstance(value, bool):
            return False, None
        if isinstance(value, (int, float)):
            return True, value
        if isinstance(value, str):
            try:
                return True, float(value.strip())
            except ValueError:
                return False, None
        return False, None
    if kind == "boolean":
        if isinstance(value, bool):
            return True, value
        if isinstance(value, str) and value.strip().lower() in ("true", "yes", "1", "on"):
            return True, True
        if isinstance(value, str) and value.strip().lower() in ("false", "no", "0", "off"):
            return True, False
        if isinstance(value, int) and value in (0, 1):
            return True, bool(value)
        return False, None
    if kind == "array":
        return (True, value) if isinstance(value, list) else (False, None)
    if kind == "object":
        return (True, value) if isinstance(value, dict) else (False, None)
    if kind == "null":
        return (True, None) if value is None else (False, None)
    return True, value


def _json_type(value: Any) -> str:
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, list):
        return "an array"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


def _to_text(value: Any) -> str:
    if value is None:
        text = "Done."
    elif isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(value)
    if len(text) > MAX_OUTPUT_CHARS:
        text = text[:MAX_OUTPUT_CHARS] + "\n... (output truncated)"
    return text


def _origin(func: Callable[..., Any]) -> str:
    return f"{getattr(func, '__module__', '?')}.{getattr(func, '__qualname__', '?')}"
