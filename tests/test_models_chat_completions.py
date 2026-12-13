"""Models behind a chat completions API, with the API replaced by a fake HTTPS connection."""

import http.client
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import assert_never, final

import msgspec
import pytest

from cli_kit.credentials import Credential, Token
from cli_kit.models.chat_completions import ChatCompletions
from cli_kit.outcome import Precondition

TOKEN = Token(service="test-api-key", name="Test API key", username="email", create="Make one.")

type Answer = dict[str, object] | str | int | Exception
"""What the fake API answers: a dict as JSON, a str as it is, an int as that HTTP status with no
body, or an exception raised."""


@final
@dataclass(frozen=True)
class Request:
    """A request the fake API was sent."""

    url: str
    method: str
    headers: Mapping[str, str]
    body: bytes
    timeout: float


@final
@dataclass(frozen=True)
class Response:
    status: int
    body: bytes

    def read(self) -> bytes:
        return self.body


@final
class Server:
    """Answers each request with answer, and records each request."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answer: Answer = RuntimeError("The test set no answer.")
        self.requests: list[Request] = []
        monkeypatch.setattr(http.client, "HTTPSConnection", self.connect)

    def connect(self, host: str, timeout: float) -> "Connection":
        return Connection(self, host, timeout)


@final
class Connection:
    """A connection to the fake API, standing in for http.client.HTTPSConnection."""

    def __init__(self, server: Server, host: str, timeout: float) -> None:
        self.server = server
        self.host = host
        self.timeout = timeout

    def request(self, method: str, url: str, body: bytes, headers: Mapping[str, str]) -> None:
        self.server.requests.append(
            Request(f"https://{self.host}{url}", method, headers, body, self.timeout)
        )
        if isinstance(self.server.answer, Exception):
            raise self.server.answer

    def getresponse(self) -> Response:
        answer = self.server.answer
        match answer:
            case Exception():
                raise answer
            case int():
                return Response(answer, b"")
            case str():
                return Response(200, answer.encode())
            case dict():
                return Response(200, json.dumps(answer).encode())
            case _:
                assert_never(answer)

    def close(self) -> None:
        """Nothing to close."""


def stored(_token: Token) -> Credential:
    return Credential("me@example.com", "secret")


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    monkeypatch.setattr(Token, "read", stored)
    return Server(monkeypatch)


@pytest.fixture
def announced() -> list[str]:
    """What the model was told to announce."""
    return []


@pytest.fixture
def model(announced: list[str]) -> ChatCompletions:
    return ChatCompletions(
        "https://api.example.com/v1/chat/completions", "small", TOKEN, 30, announced.append
    )


def reply_of(text: object) -> dict[str, object]:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def test_the_prompt_is_posted_as_a_user_message_with_the_key_as_bearer(
    server: Server, model: ChatCompletions
):
    server.answer = reply_of("Sorts socks.")
    assert model.reply("Describe it.", "Asking") == "Sorts socks."
    [request] = server.requests
    assert request.url == "https://api.example.com/v1/chat/completions"
    assert request.method == "POST"
    assert request.headers["Authorization"] == "Bearer secret"
    assert msgspec.json.decode(request.body, type=dict[str, object]) == {
        "model": "small",
        "messages": [{"role": "user", "content": "Describe it."}],
    }
    assert request.timeout == 30


def test_an_http_error_is_no_reply(server: Server, model: ChatCompletions):
    server.answer = 429
    assert model.reply("Describe it.", "Asking") is None


def test_an_unreachable_api_is_no_reply(server: Server, model: ChatCompletions):
    server.answer = OSError(65, "No route to host")
    assert model.reply("Describe it.", "Asking") is None


def test_a_timeout_is_no_reply(server: Server, model: ChatCompletions):
    server.answer = TimeoutError()
    assert model.reply("Describe it.", "Asking") is None


def test_an_answer_that_is_not_json_is_no_reply(server: Server, model: ChatCompletions):
    server.answer = "<html>"
    assert model.reply("Describe it.", "Asking") is None


def test_an_answer_without_text_is_no_reply(server: Server, model: ChatCompletions):
    server.answer = {"choices": []}
    assert model.reply("Describe it.", "Asking") is None
    server.answer = reply_of(None)
    assert model.reply("Describe it.", "Asking") is None


def test_a_missing_key_stops_before_anything_is_sent(
    monkeypatch: pytest.MonkeyPatch, model: ChatCompletions
):
    def missing(_token: Token) -> Credential:
        raise Precondition("No Test API key is stored.")

    monkeypatch.setattr(Token, "read", missing)
    server = Server(monkeypatch)
    with pytest.raises(Precondition, match="No Test API key"):
        _ = model.reply("Describe it.", "Asking")
    assert server.requests == []


def test_a_reply_says_its_purpose_before_the_request(
    server: Server, model: ChatCompletions, announced: list[str]
):
    server.answer = reply_of("Sorts socks.")
    _ = model.reply("Describe it.", "Writing a description for me/thing")
    assert announced == ["Writing a description for me/thing"]
