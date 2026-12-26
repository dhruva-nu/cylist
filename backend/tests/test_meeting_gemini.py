"""What becomes of Gemini's answers, good and bad. Nothing here goes near Google."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest
from google import genai
from google.genai import types

from app.voice.gemini.meeting import INSTRUCTIONS, GeminiReader
from app.voice.meeting.reading import Kind, Page, ReaderBusyError, ReaderFailedError

SECRET_WORDS = "purple rhinoceros"
PAGE = Page({"line": f"The {SECRET_WORDS} is late.", "cards": []})


def _answer(text: str) -> dict[str, Any]:
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}}]}


def _reader(status: int, body: Any, asked: list[dict[str, Any]] | None = None) -> GeminiReader:
    def respond(request: httpx.Request) -> httpx.Response:
        if asked is not None:
            asked.append(json.loads(request.content))
        if isinstance(body, Exception):
            raise body
        return httpx.Response(status, json=body)

    client = genai.Client(
        api_key="not-a-key",
        http_options=types.HttpOptions(
            async_client_args={"transport": httpx.MockTransport(respond)}
        ),
    )
    return GeminiReader(client, "gemini-2.5-flash")


async def test_an_answer_is_read_and_what_was_said_is_kept_apart_from_the_orders() -> None:
    asked: list[dict[str, Any]] = []
    said = {"kind": "new_task", "quote": "late", "text": "Look", "who": "Rahul"}

    reading = await _reader(200, _answer(json.dumps({"items": [said]})), asked).read(PAGE)

    assert [(item.kind, item.who, item.when) for item in reading.items] == [
        (Kind.NEW_TASK, "Rahul", "")
    ]
    [sent] = asked
    assert sent["systemInstruction"]["parts"][0]["text"] == INSTRUCTIONS
    assert SECRET_WORDS not in INSTRUCTIONS
    assert json.loads(sent["contents"][0]["parts"][0]["text"]) == PAGE.shown
    assert sent["generationConfig"]["responseMimeType"] == "application/json"
    assert "tools" not in sent


async def test_it_can_only_name_a_question_there_is_and_leaves_nothing_out() -> None:
    asked: list[dict[str, Any]] = []
    page = Page(
        {"line": "Yes.", "agent_questions": [{"id": "A1"}], "open_questions": [{"id": "Q1"}]}
    )

    for one in (PAGE, page):
        await _reader(200, _answer('{"items": []}'), asked).read(one)

    allowed = []
    for sent in asked:
        schema = sent["generationConfig"]["responseJsonSchema"]["$defs"]["Item"]
        assert set(schema["required"]) == set(schema["properties"])
        allowed.append(schema["properties"]["question"]["enum"])
    assert allowed == [[""], ["", "A1", "Q1"]]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Sure! Here you go.",
        "[]",
        '{"items": [{"kind": "delete_card", "quote": "late"}]}',
        '{"items": [{"kind": "comment", "quote": 7}]}',
        '{"items": [{"kind": "comment", "quote": "late", "person_id": "x"}]}',
    ],
)
async def test_an_answer_that_is_not_one_is_asked_for_again(text: str) -> None:
    with pytest.raises(ReaderBusyError) as caught:
        await _reader(200, _answer(text)).read(PAGE)

    assert str(caught.value) == "not an answer"
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_a_model_that_is_busy_says_so_and_for_how_long(status: int) -> None:
    body = {
        "error": {
            "code": status,
            "message": f"Quota exceeded reading {SECRET_WORDS}",
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {"@type": "type.googleapis.com/google.rpc.Help"},
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "31.5s"},
            ],
        }
    }

    with pytest.raises(ReaderBusyError) as caught:
        await _reader(status, body).read(PAGE)

    assert (str(caught.value), caught.value.retry_after) == (f"gemini {status}", 31.5)


async def test_one_that_refuses_is_not_busy() -> None:
    body = {"error": {"code": 400, "message": f"Bad {SECRET_WORDS}", "status": "INVALID"}}

    with pytest.raises(ReaderFailedError) as caught:
        await _reader(400, body).read(PAGE)

    assert not isinstance(caught.value, ReaderBusyError)
    assert str(caught.value) == "gemini 400"


async def test_one_that_cannot_be_reached(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG), pytest.raises(ReaderBusyError) as caught:
        await _reader(200, httpx.ConnectError(f"no {SECRET_WORDS}")).read(PAGE)

    assert str(caught.value) == "ConnectError"
    assert SECRET_WORDS not in caplog.text
