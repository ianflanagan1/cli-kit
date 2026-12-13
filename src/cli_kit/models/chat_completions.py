"""Models behind an OpenAI-style chat completions API, which OpenAI, Google's Gemini and
Mistral each offer, with an API key from the system credential store."""

import http.client
import json
import urllib.parse
from dataclasses import dataclass
from http import HTTPStatus
from typing import final

import msgspec

from cli_kit.credentials import Token
from cli_kit.models.agent import Announce


@final
@dataclass(frozen=True)
class _Message:
    content: str


@final
@dataclass(frozen=True)
class _Choice:
    message: _Message


@final
@dataclass(frozen=True)
class _Answer:
    """The part of a chat completion reply reads."""

    choices: list[_Choice]


@dataclass(frozen=True)
class ChatCompletions:
    url: str
    model: str
    key: Token
    timeout_seconds: float
    announce: Announce
    """Shows each call's purpose as it starts."""

    def reply(self, prompt: str, purpose: str) -> str | None:
        """Raises Precondition, saying how to store it, when the key isn't stored."""
        key = self.key.read().token
        self.announce(purpose)
        body = json.dumps(
            {"model": self.model, "messages": [{"role": "user", "content": prompt}]}
        ).encode()
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        url = urllib.parse.urlsplit(self.url)
        target = urllib.parse.urlunsplit(("", "", url.path, url.query, ""))
        connection = http.client.HTTPSConnection(url.netloc, timeout=self.timeout_seconds)
        try:
            connection.request("POST", target, body, headers)
            response = connection.getresponse()
            status = response.status
            answer = response.read()
        except (OSError, http.client.HTTPException):
            return None
        finally:
            connection.close()
        if not HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES:
            return None
        try:
            choices = msgspec.json.decode(answer, type=_Answer).choices
        except msgspec.DecodeError:
            return None
        return choices[0].message.content if choices else None
