"""Safe variable extraction and rendering for per-call prompt templates."""

import re


VARIABLE_PATTERN = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
MAX_VARIABLES = 50
MAX_VALUE_LENGTH = 4000


def prompt_variables(*prompts: str | None) -> tuple[str, ...]:
    names: list[str] = []
    seen: set[str] = set()
    for prompt in prompts:
        for match in VARIABLE_PATTERN.finditer(prompt or ""):
            name = match.group(1)
            if name not in seen:
                seen.add(name)
                names.append(name)
    if len(names) > MAX_VARIABLES:
        raise ValueError(f"Prompt templates support at most {MAX_VARIABLES} variables")
    return tuple(names)


def validate_prompt_values(live_prompt: str, post_call_prompt: str, values: object) -> dict[str, str]:
    if not isinstance(values, dict):
        raise ValueError("Prompt variables must be an object of text values")
    expected = set(prompt_variables(live_prompt, post_call_prompt))
    unknown = set(values) - expected
    if unknown:
        raise ValueError("Unknown prompt variable: " + ", ".join(sorted(str(key) for key in unknown)))
    normalized: dict[str, str] = {}
    for name in expected:
        value = values.get(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Enter a value for prompt variable '{name}'")
        if len(value) > MAX_VALUE_LENGTH:
            raise ValueError(f"Prompt variable '{name}' must be {MAX_VALUE_LENGTH} characters or fewer")
        normalized[name] = value.strip()
    return normalized


def render_prompt(prompt: str | None, values: dict[str, str] | None) -> str:
    values = values or {}
    return VARIABLE_PATTERN.sub(lambda match: values.get(match.group(1), ""), prompt or "")
