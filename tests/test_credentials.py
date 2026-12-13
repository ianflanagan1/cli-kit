import os
import platform
from collections.abc import Callable
from pathlib import Path

import pytest

from cli_kit.credentials import Credential, Token, keychain_account, secret_tool_username
from cli_kit.outcome import Precondition

KEYCHAIN_LISTING = """\
keychain: "/Users/me/Library/Keychains/login.keychain-db"
class: "genp"
attributes:
    0x00000007 <blob>="packagist-api-token"
    "acct"<blob>="someone"
    "svce"<blob>="packagist-api-token"
"""

KEYRING_LISTING = """\
[/org/freedesktop/secrets/collection/login/1]
label = Packagist main API token
attribute.service = packagist-api-token
attribute.username = someone
"""

PACKAGIST = Token(
    service="packagist-api-token",
    name="Packagist main API token",
    username="packagist-username",
    create="Copy the main API token from your profile at https://packagist.org/profile/.",
)

GITHUB_DELETE = Token(
    service="github-delete-repo-token",
    name="GitHub delete_repo token",
    username="github-username",
    create="Create a classic token with only the delete_repo scope.",
    confirm_each_read=True,
)


def test_reads_the_account_from_a_keychain_listing():
    assert keychain_account(KEYCHAIN_LISTING) == "someone"


def test_reads_the_username_from_a_secret_tool_listing():
    assert secret_tool_username(KEYRING_LISTING) == "someone"


def test_finds_no_user_in_an_empty_listing():
    assert keychain_account("") == ""
    assert secret_tool_username("") == ""


# What secret-tool 0.21 on Ubuntu 24.04 prints for `search --all service packagist-api-token`:
# the secret and its metadata on stdout, and its attributes on stderr.
KEYRING_SEARCH_STDOUT = """\
[/1]
label = Packagist main API token
secret = the-token
created = 2026-10-12 19:50:50
modified = 2026-10-12 19:50:50
schema = org.freedesktop.Secret.Generic
"""
KEYRING_SEARCH_STDERR = """\
attribute.service = packagist-api-token
attribute.username = someone
"""


type FakeProgram = Callable[[str, str], None]
"""Puts a program on the PATH, given its name and sh body."""


@pytest.fixture
def fake_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeProgram:
    """Puts a program on the PATH whose sh body is given, ahead of any real one."""
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    def install(name: str, body: str) -> None:
        script = tmp_path / name
        _ = script.write_text(f"#!/bin/sh\n{body}\n")
        script.chmod(0o755)

    return install


def on_system(monkeypatch: pytest.MonkeyPatch, system: str) -> None:
    """Makes platform.system() say system."""
    monkeypatch.setattr(platform, "system", lambda: system)


@pytest.fixture
def linux(monkeypatch: pytest.MonkeyPatch) -> None:
    on_system(monkeypatch, "Linux")


@pytest.fixture
def secret_tool(fake_program: FakeProgram, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A secret-tool that prints what the real one does, on the same streams."""
    on_system(monkeypatch, "Linux")
    _ = (tmp_path / "stdout").write_text(KEYRING_SEARCH_STDOUT)
    _ = (tmp_path / "stderr").write_text(KEYRING_SEARCH_STDERR)
    fake_program(
        "secret-tool",
        'case "$1" in\n'
        + f'  search) cat "{tmp_path}/stdout"; cat "{tmp_path}/stderr" >&2 ;;\n'
        + "  lookup) printf the-token ;;\n"
        + "esac",
    )


@pytest.fixture
def keychain(fake_program: FakeProgram, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A security that finds the token, printing its attributes, or with -w the token."""
    on_system(monkeypatch, "Darwin")
    _ = (tmp_path / "listing").write_text(KEYCHAIN_LISTING)
    fake_program(
        "security",
        f'case "$*" in\n  *-w*) echo the-token ;;\n  *) cat "{tmp_path}/listing" ;;\nesac',
    )


@pytest.fixture
def empty_secret_tool(fake_program: FakeProgram, monkeypatch: pytest.MonkeyPatch) -> None:
    """A secret-tool with nothing stored: it prints nothing and exits 1."""
    on_system(monkeypatch, "Linux")
    fake_program("secret-tool", "exit 1")


@pytest.fixture
def empty_keychain(fake_program: FakeProgram, monkeypatch: pytest.MonkeyPatch) -> None:
    """A security with nothing stored: like the real one, it exits 44."""
    on_system(monkeypatch, "Darwin")
    fake_program("security", "echo 'The specified item could not be found.' >&2; exit 44")


def missing(token: Token) -> list[str]:
    """The status line and details of the Precondition reading token raises."""
    with pytest.raises(Precondition) as raised:
        _ = token.read()
    return [raised.value.message, *raised.value.details]


@pytest.mark.usefixtures("secret_tool")
def test_on_linux_a_token_is_read_from_secret_tool():
    assert PACKAGIST.read() == Credential("someone", "the-token")


@pytest.mark.usefixtures("keychain")
def test_on_macos_a_token_is_read_from_the_keychain():
    assert PACKAGIST.read() == Credential("someone", "the-token")


@pytest.mark.usefixtures("empty_secret_tool")
def test_on_linux_a_missing_token_says_how_to_create_and_store_it():
    assert missing(PACKAGIST) == [
        "No Packagist main API token is stored.",
        "Copy the main API token from your profile at https://packagist.org/profile/.",
        "Then store it, pasting it at the prompt:",
        "  secret-tool store --label='Packagist main API token' service packagist-api-token"
        + " username <packagist-username>",
    ]


# On macOS the token is read at a hidden prompt and passed to `security -i` on stdin: the prompt
# of `security add-generic-password -w` keeps only 128 characters, and Atlassian's tokens have 192.


@pytest.mark.usefixtures("empty_keychain")
def test_on_macos_a_missing_token_says_how_to_create_and_store_it():
    assert missing(PACKAGIST) == [
        "No Packagist main API token is stored.",
        "Copy the main API token from your profile at https://packagist.org/profile/.",
        "Then store it, pasting it at the prompt:",
        "  printf 'Token: '; read -rs token; echo",
        "  printf 'add-generic-password -a <packagist-username> -s packagist-api-token -w %s\\n'"
        + ' "$token" | security -i; unset token',
    ]


@pytest.mark.usefixtures("empty_keychain")
def test_on_macos_a_token_confirmed_on_each_read_is_stored_trusting_no_app():
    assert missing(GITHUB_DELETE)[3:] == [
        "  printf 'Token: '; read -rs token; echo",
        "  printf 'add-generic-password -a <github-username> -s github-delete-repo-token"
        + ' -T "" -w %s\\n\' "$token" | security -i; unset token',
        "macOS will ask for your login password each time it's read: choose Allow, never"
        + " Always Allow.",
    ]


@pytest.mark.usefixtures("empty_secret_tool")
def test_on_linux_a_token_confirmed_on_each_read_is_stored_as_any_other():
    assert missing(GITHUB_DELETE)[3:] == [
        "  secret-tool store --label='GitHub delete_repo token' service github-delete-repo-token"
        + " username <github-username>",
    ]


@pytest.mark.usefixtures("linux")
def test_on_linux_without_secret_tool_it_says_to_install_it(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PATH", "")
    assert missing(PACKAGIST) == ["secret-tool is missing.", "Install libsecret-tools."]
