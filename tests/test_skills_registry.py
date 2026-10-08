"""The plugin system: the @skill decorator, discovery and safe execution."""

from __future__ import annotations

import sys
import textwrap
import uuid
from pathlib import Path
from typing import Any, Iterator

import pytest

from neon.skills import (
    Skill,
    SkillContext,
    SkillDefinitionError,
    SkillError,
    SkillRegistry,
    discover_skills,
    skill,
)
from neon.skills.registry import MAX_OUTPUT_CHARS, describe_parameters

BUILTIN_SKILLS = [
    "add_note",
    "battery_status",
    "brightness",
    "calculator",
    "cancel_reminder",
    "close_app",
    "convert_currency",
    "convert_units",
    "get_datetime",
    "get_distance",
    "get_weather",
    "list_notes",
    "list_reminders",
    "media_control",
    "open_app",
    "open_folder",
    "open_website",
    "power",
    "search_in_browser",
    "set_alarm",
    "set_reminder",
    "set_timer",
    "take_screenshot",
    "volume",
    "web_search",
    "wikipedia",
]


def make_registry(*funcs: Any) -> SkillRegistry:
    registry = SkillRegistry(context=SkillContext(data_dir=Path("unused")))
    for func in funcs:
        registry.register(func)
    return registry


# -- the decorator ------------------------------------------------------------


def test_decorator_attaches_metadata_and_keeps_the_function() -> None:
    @skill(
        name="greet",
        description="Greet someone.",
        parameters={
            "type": "object",
            "properties": {"who": {"type": "string", "description": "Name."}},
            "required": ["who"],
        },
    )
    def greet(who: str) -> str:
        return f"Hello, {who}!"

    assert greet("Ada") == "Hello, Ada!"
    meta = greet.__neon_skill__
    assert isinstance(meta, Skill)
    assert (meta.name, meta.description, meta.wants_context) == ("greet", "Greet someone.", False)
    assert meta.to_tool_schema() == {
        "type": "function",
        "function": {
            "name": "greet",
            "description": "Greet someone.",
            "parameters": {
                "type": "object",
                "properties": {"who": {"type": "string", "description": "Name."}},
                "required": ["who"],
            },
        },
    }


def test_bare_decorator_uses_function_name_and_docstring() -> None:
    @skill
    def ping() -> str:
        """Check that Neon is alive.

        Longer details that the model does not need.
        """
        return "pong"

    meta = ping.__neon_skill__
    assert meta.name == "ping"
    assert meta.description == "Check that Neon is alive."
    assert meta.parameters == {"type": "object", "properties": {}}


def test_context_parameter_is_detected() -> None:
    @skill(description="Uses context.")
    def needs_context(context: SkillContext) -> str:
        return str(context.data_dir)

    assert needs_context.__neon_skill__.wants_context is True
    assert make_registry(needs_context).execute("needs_context").output == "unused"


def _define(name: Any = None, description: Any = "d", parameters: Any = None, func: Any = None) -> None:
    def default(x: str = "") -> str:
        return x

    skill(name, description=description, parameters=parameters)(func or default)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"name": "1abc"}, "invalid skill name"),
        ({"name": "has space"}, "invalid skill name"),
        ({"name": "x" * 65}, "invalid skill name"),
        ({"description": "   "}, "needs a description"),
        ({"parameters": "nope"}, "JSON schema dict"),
        ({"parameters": {"type": "array"}}, "type 'object'"),
        ({"parameters": {"properties": []}}, "'properties' must be a dict"),
        ({"parameters": {"properties": {"x": "string"}}}, "must be a dict"),
        ({"parameters": {"properties": {"x": {"type": "text"}}}}, "unknown type"),
        ({"parameters": {"properties": {"x": {"type": "string"}}, "required": "x"}}, "list of names"),
        ({"parameters": {"properties": {}, "required": ["x"]}}, "not in 'properties'"),
        ({"parameters": {"properties": {"y": {"type": "string"}}}}, "not a parameter"),
        ({"parameters": {"properties": {"context": {"type": "string"}}}}, "reserved"),
    ],
)
def test_invalid_definitions_are_rejected(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(SkillDefinitionError, match=message):
        _define(**kwargs)


def test_required_function_argument_must_be_required_in_schema() -> None:
    def needs_x(x: str) -> str:
        return x

    with pytest.raises(SkillDefinitionError, match="must be listed in the schema's 'required'"):
        skill(description="d", parameters={"properties": {"x": {"type": "string"}}})(needs_x)


def test_positional_only_parameters_are_rejected() -> None:
    def positional(x: str, /) -> str:
        return x

    with pytest.raises(SkillDefinitionError, match="positional-only"):
        skill(
            description="d",
            parameters={"properties": {"x": {"type": "string"}}, "required": ["x"]},
        )(positional)


def test_function_without_docstring_needs_description() -> None:
    def undocumented() -> str:
        return ""

    with pytest.raises(SkillDefinitionError, match="needs a description"):
        skill(undocumented)


# -- registration and discovery ----------------------------------------------


def test_builtin_skills_are_discovered(registry: SkillRegistry) -> None:
    assert registry.names() == BUILTIN_SKILLS
    assert registry.load_errors == []
    assert [tool["function"]["name"] for tool in registry.tool_schemas()] == BUILTIN_SKILLS
    for tool in registry.tool_schemas():
        assert tool["type"] == "function"
        assert tool["function"]["description"]
        assert tool["function"]["parameters"]["type"] == "object"


def test_discovery_is_idempotent(registry: SkillRegistry) -> None:
    discover_skills(registry)
    assert registry.names() == BUILTIN_SKILLS
    assert registry.load_errors == []


def test_register_rejects_non_skills_and_duplicates() -> None:
    @skill(name="twin", description="First.")
    def first() -> str:
        return "1"

    @skill(name="twin", description="Second.")
    def second() -> str:
        return "2"

    registry = make_registry(first)
    registry.register(first)  # registering the same function again is fine
    with pytest.raises(SkillDefinitionError, match="duplicate skill name 'twin'"):
        registry.register(second)
    with pytest.raises(SkillDefinitionError, match="not a skill"):
        registry.register(lambda: None)
    assert len(registry) == 1
    assert "twin" in registry
    assert registry.get("twin") is first.__neon_skill__


@pytest.fixture
def plugin_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, Path]]:
    """A throwaway package on sys.path, standing in for neon/skills/."""
    name = f"neon_test_plugins_{uuid.uuid4().hex[:8]}"
    package_dir = tmp_path / name
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield name, package_dir
    for module in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
        del sys.modules[module]


def write_module(package_dir: Path, filename: str, source: str) -> None:
    (package_dir / filename).write_text(textwrap.dedent(source), encoding="utf-8")


def test_new_skill_module_is_registered_automatically(plugin_package: tuple[str, Path]) -> None:
    name, package_dir = plugin_package
    write_module(
        package_dir,
        "greeting.py",
        '''
        from neon.skills import skill

        @skill(
            name="greet",
            description="Greet someone by name.",
            parameters={
                "type": "object",
                "properties": {"who": {"type": "string"}},
                "required": ["who"],
            },
        )
        def greet(who: str) -> str:
            return f"Hello, {who}!"

        def helper() -> str:
            return "not a skill"
        ''',
    )
    registry = discover_skills(packages=[name])
    assert registry.names() == ["greet"]
    assert registry.execute("greet", {"who": "Ada"}).output == "Hello, Ada!"


def test_discovery_skips_private_modules_and_reexports(plugin_package: tuple[str, Path]) -> None:
    name, package_dir = plugin_package
    write_module(
        package_dir,
        "_private.py",
        '''
        from neon.skills import skill

        @skill(description="Hidden.")
        def hidden() -> str:
            return ""
        ''',
    )
    write_module(package_dir, "reexport.py", "from neon.skills.calculator import calculator\n")
    registry = discover_skills(packages=[name])
    assert registry.names() == []
    assert registry.load_errors == []


def test_broken_skill_modules_are_reported_not_fatal(
    plugin_package: tuple[str, Path], caplog: pytest.LogCaptureFixture
) -> None:
    name, package_dir = plugin_package
    write_module(package_dir, "a_broken.py", "raise RuntimeError('oops')\n")
    write_module(
        package_dir,
        "b_bad_definition.py",
        '''
        from neon.skills import skill

        @skill(name="bad name", description="d")
        def bad() -> str:
            return ""
        ''',
    )
    write_module(
        package_dir,
        "c_good.py",
        '''
        from neon.skills import skill

        @skill(name="calculator", description="Clashes with the built-in calculator.")
        def calculator_clash() -> str:
            return ""

        @skill(description="Works fine.")
        def works() -> str:
            return "ok"
        ''',
    )
    registry = discover_skills(packages=["neon.skills", name, "no_such_package_xyz"])
    assert "works" in registry
    assert registry.execute("calculator", {"expression": "1+1"}).output == "1+1 = 2"
    errors = "\n".join(registry.load_errors)
    assert "a_broken: RuntimeError: oops" in errors
    assert "b_bad_definition: SkillDefinitionError" in errors
    assert "duplicate skill name 'calculator'" in errors
    assert "no_such_package_xyz: ModuleNotFoundError" in errors
    assert "Skipped a skill" in caplog.text


# -- execution ------------------------------------------------------------------


@skill(
    name="typed",
    description="Echo typed arguments.",
    parameters={
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "count": {"type": "integer"},
            "ratio": {"type": "number"},
            "flag": {"type": "boolean"},
            "mode": {"type": "string", "enum": ["fast", "slow"]},
            "items": {"type": "array"},
            "options": {"type": "object"},
            "anything": {"description": "No declared type."},
        },
        "required": ["text"],
    },
)
def typed(text: str, **extra: Any) -> dict[str, Any]:
    return {"text": text, **extra}


@pytest.fixture
def typed_registry() -> SkillRegistry:
    return make_registry(typed)


def test_execute_success_returns_json_for_non_strings(typed_registry: SkillRegistry) -> None:
    result = typed_registry.execute("typed", {"text": "hi", "count": 2})
    assert result.ok
    assert result.output == '{"text": "hi", "count": 2}'


def test_unknown_skill(typed_registry: SkillRegistry) -> None:
    result = typed_registry.execute("teleport", {})
    assert not result.ok
    assert result.output == "Error: unknown skill 'teleport'. Available skills: typed."


@pytest.mark.parametrize("name", ["", "   ", None, 42])
def test_missing_skill_name(typed_registry: SkillRegistry, name: Any) -> None:
    result = typed_registry.execute(name, {})
    assert not result.ok
    assert "did not include a skill name" in result.output


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({}, "missing required argument(s): text"),
        ({"text": None}, "missing required argument(s): text"),
        ({"text": ["a"]}, "'text' should be string, not an array"),
        ({"text": "a", "count": "many"}, "'count' should be integer, not a string"),
        ({"text": "a", "count": 1.5}, "'count' should be integer"),
        ({"text": "a", "count": True}, "'count' should be integer, not a boolean"),
        ({"text": "a", "ratio": "x"}, "'ratio' should be number"),
        ({"text": "a", "flag": "maybe"}, "'flag' should be boolean"),
        ({"text": "a", "mode": "medium"}, "'mode' must be one of: fast, slow"),
        ({"text": "a", "items": "a,b"}, "'items' should be array"),
        ({"text": "a", "options": [1]}, "'options' should be object"),
        ("not json", "arguments must be a JSON object"),
        ("[1, 2]", "arguments must be a JSON object"),
        ([1, 2], "arguments must be a JSON object"),
    ],
)
def test_bad_arguments_are_reported(typed_registry: SkillRegistry, arguments: Any, message: str) -> None:
    result = typed_registry.execute("typed", arguments)
    assert not result.ok
    assert result.output.startswith("Error: invalid arguments for typed: ")
    assert message in result.output
    assert "Expected: text (string, required)" in result.output


def test_arguments_are_gently_coerced(typed_registry: SkillRegistry) -> None:
    result = typed_registry.execute(
        "typed",
        '{"text": 5, "count": "3", "ratio": "2.5", "flag": "yes", "mode": "fast", '
        '"items": [1], "options": {"a": 1}, "anything": [true], "unexpected": "dropped", "count2": null}',
    )
    assert result.ok, result.output
    assert result.output == (
        '{"text": "5", "count": 3, "ratio": 2.5, "flag": true, "mode": "fast", '
        '"items": [1], "options": {"a": 1}, "anything": [true]}'
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [("3.0", 3), (4.0, 4), ("no", False), (0, 0), (True, True), ("hello", "hello")],
)
def test_more_coercions(value: Any, expected: Any) -> None:
    @skill(
        name="one",
        description="One argument.",
        parameters={
            "type": "object",
            "properties": {"v": {"type": ["integer", "boolean", "string"]}},
            "required": ["v"],
        },
    )
    def one(v: Any) -> str:
        return repr(v)

    assert make_registry(one).execute("one", {"v": value}).output == repr(expected)


def test_empty_arguments_are_accepted_for_skills_without_parameters() -> None:
    @skill(description="No args.")
    def noargs() -> None:
        return None

    registry = make_registry(noargs)
    for arguments in (None, "", {}, "{}"):
        result = registry.execute("noargs", arguments)
        assert result.ok
        assert result.output == "Done."


def test_skill_errors_and_crashes_become_error_results() -> None:
    @skill(description="Fails politely.")
    def polite() -> str:
        raise SkillError("the printer is out of paper")

    @skill(description="Crashes.")
    def crashes() -> str:
        raise RuntimeError("boom")

    registry = make_registry(polite, crashes)
    assert registry.execute("polite").output == "Error: the printer is out of paper"
    crashed = registry.execute("crashes")
    assert not crashed.ok
    assert crashed.output == "Error: the crashes skill failed (RuntimeError: boom)."


def test_long_output_is_truncated() -> None:
    @skill(description="Talks a lot.")
    def chatty() -> str:
        return "x" * (MAX_OUTPUT_CHARS + 100)

    output = make_registry(chatty).execute("chatty").output
    assert output.endswith("... (output truncated)")
    assert len(output) < MAX_OUTPUT_CHARS + 50


def test_describe_parameters() -> None:
    assert describe_parameters({"properties": {}}) == "no arguments"
    assert (
        describe_parameters(
            {"properties": {"a": {"type": "string"}, "b": {"type": ["integer", "null"]}, "c": {}}, "required": ["a"]}
        )
        == "a (string, required), b (integer or null, optional), c (any, optional)"
    )


def test_action_flag() -> None:
    @skill(description="Change something.", action=True)
    def change() -> str:
        return "changed"

    @skill(description="Read something.")
    def read() -> str:
        return "read"

    assert change.__neon_skill__.action  # type: ignore[attr-defined]
    assert not read.__neon_skill__.action  # type: ignore[attr-defined]
