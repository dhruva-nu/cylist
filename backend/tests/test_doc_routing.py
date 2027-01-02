"""The hurried router against the plain one, over jev-docs' lexical mock of jev."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest
from jev import Jev, JevError
from jevdocs import Corpus, Router
from jevdocs.corpus import load
from jevdocs.mock import MockJev

from app.services import doc_routing
from app.services.doc_routing import HurriedRouter

DOCS = {
    "product/parcels/pickup": {
        "How long a parcel is kept": "A parcel stays in its locker for 72 hours. They were full.",
        "Pickup code rules": "A pickup code works once, because people forward codes in chats.",
    },
    "product/parcels/pricing": {
        "What buildings pay": "A building pays 4 dollars a month for each locker door.",
        "What residents pay": "Extending a pickup costs 1 dollar.",
    },
    "product/people/support": {"Hours": "Support answers from nine to five."},
    "engineering/lockers/pickup": {
        "Checking a code": "The keypad sends the pickup code to redeem_code, which opens the door.",
        "Stopping a second use": "redeem_code marks the code used in one transaction.",
    },
    "engineering/lockers/offline": {
        "Opening doors offline": "The controller keeps hashes of live codes for its doors.",
        "Offline alerts": "The on-call engineer is paged after ten minutes of silence.",
    },
}

QUESTIONS = [
    "How long is a parcel kept in a locker?",
    "Why does a pickup code work once, and how is a second use stopped?",
    "What does a building pay for a locker door?",
    "When is the on-call engineer paged about a locker offline?",
    "When does support answer?",
    "What is the weather in Paris?",
]


@pytest.fixture
def corpus(tmp_path: Path) -> Corpus:
    for ref, sections in DOCS.items():
        file = tmp_path / f"{ref}.md"
        file.parent.mkdir(parents=True, exist_ok=True)
        (file.parent / "README.md").write_text(f"Questions about {file.parent.name}.")
        index = "\n".join(f"{n}. {t} — {b}" for n, (t, b) in enumerate(sections.items(), 1))
        bodies = "\n\n".join(f"## {title}\n\n{body}" for title, body in sections.items())
        title = file.stem.capitalize()
        file.write_text(f"# {title}\n\nAbout {title}.\n\n## Index\n\n{index}\n\n{bodies}\n")
    return load(tmp_path)


def jev_for(corpus: Corpus, *, takes: float = 0.0, fails: bool = False) -> tuple[Jev, MockJev]:
    mock = MockJev(corpus.vocabulary())

    def answer(request: httpx.Request) -> httpx.Response:
        time.sleep(takes)
        return httpx.Response(400, json={"error": "no"}) if fails else mock(request)

    http = httpx.Client(transport=httpx.MockTransport(answer))
    return Jev("key", http_client=http, max_retries=0), mock


@pytest.mark.parametrize("question", QUESTIONS)
def test_it_decides_what_the_plain_one_does(corpus: Corpus, question: str) -> None:
    plain = Router(corpus, jev_for(corpus)[0]).route(question).to_dict()
    hurried = HurriedRouter(corpus, jev_for(corpus)[0]).route(question).to_dict()

    for counted in ("requests", "input_tokens"):
        for route in (plain, hurried, plain["also"], hurried["also"]):
            if route:
                route.pop(counted)
    assert hurried == plain


def test_it_waits_for_far_fewer_answers_in_turn(corpus: Corpus) -> None:
    both_sides = QUESTIONS[1]

    def took(router: type[Router]) -> float:
        began = time.monotonic()
        assert router(corpus, jev_for(corpus, takes=0.2)[0]).route(both_sides).also is not None
        return time.monotonic() - began

    assert took(HurriedRouter) < took(Router) * 0.7


def test_many_docs_are_gone_through_step_by_step(
    corpus: Corpus, monkeypatch: pytest.MonkeyPatch
) -> None:
    jev, mock = jev_for(corpus)
    plain, plain_mock = jev_for(corpus)
    monkeypatch.setattr(doc_routing, "FEW", 2)

    HurriedRouter(corpus, jev).route(QUESTIONS[0])
    Router(corpus, plain).route(QUESTIONS[0])

    assert len(mock.requests) == len(plain_mock.requests)


def test_jev_refusing_is_told_as_it_would_have_been(corpus: Corpus) -> None:
    with pytest.raises(JevError):
        HurriedRouter(corpus, jev_for(corpus, fails=True)[0]).route(QUESTIONS[0])
