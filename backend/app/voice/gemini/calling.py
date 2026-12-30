"""What a model gave a tool, made to fit it where what was meant is plain.

Every tool takes one argument, ``args``, holding the fields. A model now and then
sends the fields by themselves, a number where words go, or null for something it
left out. The SDK refuses all of these, and the tool does not run.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any, get_args

from pydantic import BaseModel, ValidationError


class MisusedToolError(Exception):
    """What was given does not fit. Says why to a model, and repeats none of it."""


def fitted(tool: Callable[..., Any], given: dict[str, Any] | None) -> dict[str, Any]:
    """The arguments to call ``tool`` with.

    Raises:
        MisusedToolError: if they do not fit it, however they are read.
    """
    parameters = list(inspect.signature(tool, eval_str=True).parameters.values())
    if not parameters:
        return {}
    [parameter] = parameters
    takes = parameter.annotation
    assert issubclass(takes, BaseModel)
    given = given or {}
    fields = given.get(parameter.name, given)
    if not fields and parameter.default is not inspect.Parameter.empty:
        return {}
    if isinstance(fields, dict):
        fields = {
            name: _worded(takes, name, value) for name, value in fields.items() if value is not None
        }
    try:
        takes.model_validate(fields)
    except ValidationError as error:
        wrong = "; ".join(
            f"{'.'.join(map(str, each['loc'])) or parameter.name}: {each['msg']}"
            for each in error.errors(include_input=False, include_url=False)
        )
        raise MisusedToolError(wrong) from None
    return {parameter.name: fields}


def _worded(takes: type[BaseModel], name: str, value: Any) -> Any:
    """A number as words, where words are what is taken: card 195 is "195"."""
    field = takes.model_fields.get(name)
    if field is None or isinstance(value, bool) or not isinstance(value, int | float):
        return value
    if str not in (field.annotation, *get_args(field.annotation)):
        return value
    return str(int(value) if float(value).is_integer() else value)
