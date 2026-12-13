"""The command line every tool shares: choosing a command, help, outcomes and exit statuses."""

import argparse
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import NoReturn, Protocol, TextIO, final

import pytest

from cli_kit import cli, devbox, outcome
from cli_kit.colour import BOLD, CYAN, GREY, RESET, YELLOW
from cli_kit.outcome import Done, Failure, NothingToDo, Precondition, Problem


@final
class Arguments(argparse.Namespace):
    """The arguments of every stand-in command, each under the name its parser adds it as."""

    dir: str | None = None
    optname: str | None = None
    thing: str | None = None
    level: str | None = None
    style: str | None = None
    message: str | None = None


type Does = Callable[[Arguments], object]


def made(_args: Arguments) -> object:
    return Done("Made.")


@final
class StandIn:
    """A stand-in command module. Its run records its arguments, then does `does`."""

    def __init__(self, name: str, summary: str, arguments: Sequence[str], does: Does) -> None:
        self.name = name
        self.summary = summary
        self.arguments = arguments
        self.does = does
        self.ran: list[Arguments] = []

    def register(self, subparsers: cli.Subparsers) -> None:
        parser = subparsers.add_command(
            self.name, self.summary, f"All about {self.name}.", Arguments, self.run
        )
        for argument in self.arguments:
            _ = parser.add_argument(argument, nargs="?" if argument.startswith("opt") else None)

    def run(self, args: Arguments) -> object:
        self.ran.append(args)
        return self.does(args)


@final
@dataclass(frozen=True)
class Registers:
    """A stand-in command module whose register is given."""

    register: "Register"


class Register(Protocol):
    def __call__(self, subparsers: cli.Subparsers) -> None: ...


def doing(does: Does) -> list[StandIn]:
    return [StandIn("make", "make a thing", [], does)]


def raising(problem: Exception) -> Does:
    def does(_args: Arguments) -> NoReturn:
        raise problem

    return does


@pytest.fixture
def commands() -> list[StandIn]:
    return [
        StandIn("make", "make a thing", ["dir", "optname"], made),
        StandIn("drop", "drop it", ["thing"], made),
    ]


def run(commands: Sequence[cli.Command], *argv: str) -> int:
    return cli.run("tool", "Do things.", commands, list(argv))


@pytest.mark.usefixtures("capsys")
def test_runs_the_chosen_command_with_its_arguments(commands: list[StandIn]):
    assert run(commands, "drop", "x") == 0
    assert commands[1].ran[0].thing == "x"


# Outcomes, shown as the status lines of the skill conventions


def test_done_prints_a_tick_line_then_its_details_and_exits_0(capsys: pytest.CaptureFixture[str]):
    assert run(doing(lambda _: Done("Archived.", "https://example.com/a")), "make") == 0
    assert capsys.readouterr().out == "✅ Archived.\nhttps://example.com/a\n"


def test_nothing_to_do_prints_a_dash_line_and_exits_0(capsys: pytest.CaptureFixture[str]):
    assert run(doing(lambda _: NothingToDo("Already archived.")), "make") == 0
    assert capsys.readouterr().out == "➖ Already archived.\n"


def test_an_unmet_precondition_prints_a_warning_line_and_details_on_stderr(
    capsys: pytest.CaptureFixture[str],
):
    problem = Precondition("Uncommitted changes in /a.", "Commit them first.")
    assert run(doing(raising(problem)), "make") == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "⚠️ Uncommitted changes in /a.\nCommit them first.\n"


def test_a_failure_prints_a_cross_line_naming_the_command_then_the_error(
    capsys: pytest.CaptureFixture[str],
):
    assert run(doing(raising(Failure("gh broke.", "log line"))), "make") == 1
    assert capsys.readouterr().err == "❌ Make failed.\ngh broke.\nlog line\n"


@pytest.mark.parametrize("problem", [Failure("Push failed."), Precondition("Origin is wrong.")])
def test_a_problem_after_a_change_stops_with_what_was_done_and_how_to_resume(
    problem: Problem, capsys: pytest.CaptureFixture[str]
):
    def does(_args: Arguments) -> NoReturn:
        outcome.changed("Created me/thing")
        outcome.changed("Added origin")
        raise problem

    assert run(doing(does), "make") == 1
    captured = capsys.readouterr()
    assert captured.out == "Created me/thing\nAdded origin\n"
    assert captured.err == (
        "🛑 Stopped.\n"
        + "Done before it stopped:\n"
        + "  Created me/thing\n"
        + "  Added origin\n"
        + f"{problem.message}\n"
        + "Fix the cause and run the command again; it skips what's done.\n"
    )


def test_changes_from_an_earlier_run_do_not_count(capsys: pytest.CaptureFixture[str]):
    def change(_args: Arguments) -> object:
        outcome.changed("Created me/thing")
        return Done("Made.")

    _ = run(doing(change), "make")
    assert run(doing(raising(Failure("gh broke."))), "make") == 1
    assert capsys.readouterr().err.startswith("❌ Make failed.")


def test_a_command_must_end_with_an_outcome():
    with pytest.raises(TypeError, match="returned None, not Done or NothingToDo"):
        _ = run(doing(lambda _: None), "make")


# Help


@pytest.mark.parametrize("argv", [["help"], ["--help"], ["-h"]])
def test_help_lists_every_command_with_its_arguments_and_summary(
    commands: list[StandIn], capsys: pytest.CaptureFixture[str], argv: list[str]
):
    assert run(commands, *argv) == 0
    out = capsys.readouterr().out
    assert "Do things." in out
    assert "make <dir> [<optname>]" in out
    assert "make a thing" in out
    assert "drop <thing>" in out
    assert "drop it" in out
    assert "help [<command>]" in out


def test_help_writes_arguments_as_placeholders_so_they_differ_from_commands(
    commands: list[StandIn], capsys: pytest.CaptureFixture[str]
):
    assert run(commands, "help", "make") == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: tool make [-h] <dir> [<optname>]")
    assert "  <dir>" in out


def test_help_writes_a_fixed_set_of_values_as_alternatives(capsys: pytest.CaptureFixture[str]):
    def register(subparsers: cli.Subparsers) -> None:
        parser = subparsers.add_command(
            "bump", "bump the version", "Bump the version.", Arguments, made
        )
        _ = parser.add_argument("level", choices=["patch", "minor", "major"])
        _ = parser.add_argument("--style", choices=["v", "bare"])

    _ = cli.run("tool", "Do things.", [Registers(register)], ["help"])
    assert "bump [--style v|bare] patch|minor|major" in capsys.readouterr().out


def test_help_names_an_options_value_in_lower_case(capsys: pytest.CaptureFixture[str]):
    def register(subparsers: cli.Subparsers) -> None:
        parser = subparsers.add_command("tag", "tag it", "Tag it.", Arguments, made)
        _ = parser.add_argument("--message")

    _ = cli.run("tool", "Do things.", [Registers(register)], ["help"])
    assert "tag [--message <message>]" in capsys.readouterr().out


def test_a_commands_description_keeps_its_line_breaks(capsys: pytest.CaptureFixture[str]):
    def register(subparsers: cli.Subparsers) -> None:
        _ = subparsers.add_command("list", "list", "Steps:\n  1. one\n  2. two", Arguments, made)

    _ = cli.run("tool", "Do things.", [Registers(register)], ["help", "list"])
    assert "Steps:\n  1. one\n  2. two" in capsys.readouterr().out


def plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_help_on_a_terminal_colours_headings_commands_summaries_options_and_placeholders(
    commands: list[StandIn], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("FORCE_COLOR", "1")
    _ = run(commands, "help")
    out = capsys.readouterr().out
    assert f"{BOLD}commands:{RESET}" in out
    assert f"  {BOLD}make{RESET} {YELLOW}<dir>{RESET} [{YELLOW}<optname>{RESET}]" in out
    assert f"      {GREY}make a thing{RESET}" in out

    _ = run(commands, "help", "make")
    out = capsys.readouterr().out
    assert out.startswith(f"{BOLD}usage:{RESET} tool make [{CYAN}-h{RESET}]")
    assert f"{BOLD}positional arguments:{RESET}\n  {YELLOW}<dir>{RESET}" in out
    assert f"{CYAN}-h{RESET}, {CYAN}--help{RESET}" in out


@pytest.mark.parametrize("argv", [["help"], ["help", "make"]])
def test_coloured_help_is_laid_out_exactly_as_plain_help(
    commands: list[StandIn],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
):
    _ = run(commands, *argv)
    uncoloured = capsys.readouterr().out
    monkeypatch.setenv("FORCE_COLOR", "1")
    _ = run(commands, *argv)
    coloured = capsys.readouterr().out
    assert coloured != uncoloured
    assert plain(coloured) == uncoloured


def test_help_that_is_piped_has_no_colour(
    commands: list[StandIn], capsys: pytest.CaptureFixture[str]
):
    _ = run(commands, "help")
    _ = run(commands, "help", "make")
    assert "\x1b" not in capsys.readouterr().out


def test_the_command_list_shown_for_a_missing_command_is_coloured_for_stderr(
    commands: list[StandIn], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    def stderr_only(stream: TextIO) -> bool:
        return stream is sys.stderr

    monkeypatch.setattr(cli, "wants_colour", stderr_only)
    assert cli.run("tool", "Do things.", commands, []) == 2
    assert f"{BOLD}commands:{RESET}" in capsys.readouterr().err


def test_a_standalone_command_gets_the_same_help(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    parser = cli.ArgumentParser("tidy", "Tidies:\n  1. one", add_help=True)
    _ = parser.add_argument("root", nargs="?")
    _ = parser.add_argument("--level", choices=["low", "high"])
    parser.print_help()
    out = capsys.readouterr().out
    assert out.startswith("usage: tidy [-h] [--level low|high] [<root>]")
    assert "Tidies:\n  1. one" in out

    monkeypatch.setenv("FORCE_COLOR", "1")
    parser.print_help()
    assert f"{BOLD}usage:{RESET}" in capsys.readouterr().out


def test_help_for_a_command_shows_that_commands_own_help(
    commands: list[StandIn], capsys: pytest.CaptureFixture[str]
):
    assert run(commands, "help", "make") == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: tool make")
    assert "All about make." in out


@pytest.mark.usefixtures("capsys")
def test_help_for_an_unknown_command_is_a_usage_error(commands: list[StandIn]):
    with pytest.raises(SystemExit) as exited:
        _ = run(commands, "help", "nope")
    assert exited.value.code == 2


def test_without_a_command_the_command_list_goes_to_stderr_with_exit_status_2(
    commands: list[StandIn], capsys: pytest.CaptureFixture[str]
):
    assert run(commands) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "make <dir> [<optname>]" in captured.err


@pytest.mark.usefixtures("capsys")
def test_an_unknown_command_is_a_usage_error(commands: list[StandIn]):
    with pytest.raises(SystemExit) as exited:
        _ = run(commands, "nope")
    assert exited.value.code == 2


def test_commands_run_with_the_tools_devbox_packages_on_the_path(
    commands: list[StandIn], monkeypatch: pytest.MonkeyPatch
):
    calls: list[str] = []
    monkeypatch.setattr(devbox, "use_tools", lambda: calls.append("use_tools"))
    _ = run(commands, "drop", "x")
    assert calls == ["use_tools"]
