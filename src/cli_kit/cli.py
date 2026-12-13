"""What every service's command line has in common."""

import argparse
import re
import sys
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Protocol, TextIO, final, override

from cli_kit import devbox, outcome
from cli_kit.colour import BOLD, CYAN, GREY, YELLOW, Style, wants_colour
from cli_kit.outcome import Done, NothingToDo, Precondition, Problem

if TYPE_CHECKING:
    from _typeshed import SupportsWrite


class Command(Protocol):
    """A command module, one of those cli.run is given: its register adds its command."""

    def register(self, subparsers: "Subparsers") -> None: ...


class HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Help that tells what you type from what you fill in: `release <dir> patch|minor|major`.

    Placeholders are in angle brackets, so they don't read as command words, and a fixed set of
    values is written as alternatives. Descriptions keep their line breaks.
    """

    @override
    def _metavar_formatter(
        self, action: argparse.Action, default_metavar: str
    ) -> Callable[[int], tuple[str, ...]]:
        if action.metavar is None and action.choices is not None:
            alternatives = "|".join(map(str, action.choices))
            return lambda size: (alternatives,) * size
        name = action.metavar if action.metavar is not None else default_metavar
        if not isinstance(name, str):  # add_argument's check that nargs and metavar agree
            return super()._metavar_formatter(action, default_metavar)
        placeholder = name if name.startswith("<") else f"<{name}>"
        return lambda size: (placeholder,) * size

    @override
    def _get_default_metavar_for_optional(self, action: argparse.Action) -> str:
        return action.dest


class ArgumentParser(argparse.ArgumentParser):
    """A parser whose help is laid out by HelpFormatter, and coloured on a terminal.

    cli.run gives every command one. A standalone command, with no subcommands, uses it directly.
    Colour is added as the help is printed, once it's laid out, so it never shifts a column, and
    only when the stream it goes to wants colour.
    """

    def __init__(self, prog: str, description: str | None, *, add_help: bool) -> None:
        super().__init__(
            prog=prog, description=description, formatter_class=HelpFormatter, add_help=add_help
        )

    def print_coloured(self, message: str, file: TextIO) -> None:
        """Prints message to file, coloured as help is when file wants colour."""
        if message and wants_colour(file):
            message = _colour_help(message, Style(enabled=True))
        _ = file.write(message)

    @override
    def _print_message(self, message: str, file: "SupportsWrite[str] | None" = None) -> None:
        if file is None or file is sys.stderr:
            self.print_coloured(message, sys.stderr)
        elif file is sys.stdout:
            self.print_coloured(message, sys.stdout)
        else:
            super()._print_message(message, file)


@final
class Subparsers:
    """What each command module's register(subparsers) is given, to add its command with.

    A command's arguments are parsed into an instance of its arguments class: a subclass of
    argparse.Namespace that declares, as a class attribute, the type of each argument its parser
    adds, under the argument's dest.
    """

    def __init__(self, parser: ArgumentParser, prog: str) -> None:
        self._action = parser.add_subparsers(
            dest="command",
            metavar="<command>",
            prog=prog,
            parser_class=_CommandParser,
        )
        self._runs: dict[str, Callable[[argparse.Namespace], object]] = {}
        self.listed: list[tuple[str, str]] = []
        """Each command listed in the overview, with its summary, in the order added."""
        self.parsers: dict[str, ArgumentParser] = {}
        """Each command's parser, by name."""

    def add_command[A: argparse.Namespace](
        self,
        name: str,
        summary: str,
        description: str,
        arguments: type[A],
        run: Callable[[A], object],
    ) -> ArgumentParser:
        """Adds a command, listed with its summary, and returns its parser, to add its arguments
        to. run is given them, parsed into an arguments, and returns an outcome or raises a
        Problem (see outcome)."""
        parser = self._action.add_parser(name, help=summary, description=description)
        self.listed.append((name, summary))
        return self._add(name, parser, arguments, run)

    def add_unlisted_command[A: argparse.Namespace](
        self,
        name: str,
        description: str,
        arguments: type[A],
        run: Callable[[A], object],
    ) -> ArgumentParser:
        """Adds a command as add_command does, but left out of the overview, such as an old name
        kept working; argparse warns that it's deprecated when it's used."""
        parser = self._action.add_parser(name, description=description, deprecated=True)
        return self._add(name, parser, arguments, run)

    def runner(self, name: str, parsed: argparse.Namespace) -> Callable[[], object]:
        """The run of the command called name, given the arguments parsed for it."""
        run = self._runs[name]
        return lambda: run(parsed)

    def _add[A: argparse.Namespace](
        self,
        name: str,
        parser: ArgumentParser,
        arguments: type[A],
        run: Callable[[A], object],
    ) -> ArgumentParser:
        self.parsers[name] = parser
        self._runs[name] = lambda parsed: run(_parsed_as(parsed, arguments))
        return parser


@final
class _CommandParser(ArgumentParser):
    """The parser argparse makes for each command, passing it these by keyword."""

    def __init__(self, prog: str, description: str | None) -> None:
        super().__init__(prog, description, add_help=True)


def _parsed_as[A: argparse.Namespace](parsed: argparse.Namespace, arguments: type[A]) -> A:
    """The arguments parsed, as an instance of the command's arguments class."""
    return arguments(**vars(parsed))


@final
class _Choice(argparse.Namespace):
    """What the top-level parser reads: which command, and whether help was asked for."""

    command: str | None = None
    help: bool = False
    topic: str | None = None


@final
class _Topic(argparse.Namespace):
    topic: str | None = None


def _colour_help(text: str, colour: Style) -> str:
    """Headings bold, options cyan and placeholders yellow."""
    text = re.sub(r"<[\w-]+>", lambda m: colour(YELLOW, m[0]), text)
    text = re.sub(r"(?<![\w-])--?[A-Za-z][\w-]*", lambda m: colour(CYAN, m[0]), text)
    return re.sub(
        r"^(usage:|[a-z][a-z ]*:$)", lambda m: colour(BOLD, m[0]), text, flags=re.MULTILINE
    )


def run(prog: str, description: str, commands: Sequence[Command], argv: list[str] | None) -> int:
    """Parses argv and runs the chosen command, one of the modules in commands.

    Each command module has register(subparsers), which adds its command (see Subparsers). Its
    run returns an outcome or raises a Problem, which is shown as a status line (see outcome).
    `help`, `-h` and `--help` list the commands with their arguments; `help <command>` shows one.
    Returns the exit status: 0 done or nothing to do, 1 a problem, 2 no command. argparse exits 2
    itself on other usage errors.
    """
    parser = ArgumentParser(prog, description, add_help=False)
    parser.usage = f"{prog} <command> [args]"
    _ = parser.add_argument("-h", "--help", action="store_true")
    subparsers = Subparsers(parser, prog)
    for command in commands:
        command.register(subparsers)
    help_parser = subparsers.add_command(
        "help",
        "list the commands, or show one command's arguments",
        "List the commands, or show one command's arguments.",
        _Topic,
        lambda _: None,
    )
    _ = help_parser.add_argument(
        "topic", nargs="?", metavar="command", choices=list(subparsers.parsers)
    )
    choice = parser.parse_args(argv, namespace=_Choice())

    if choice.command is None:
        _print_commands(parser, subparsers, sys.stdout if choice.help else sys.stderr)
        return 0 if choice.help else 2
    if choice.help or (choice.command == "help" and choice.topic is None):
        _print_commands(parser, subparsers, sys.stdout)
        return 0
    if choice.command == "help" and choice.topic is not None:
        subparsers.parsers[choice.topic].print_help()
        return 0

    devbox.use_tools()
    return finish(f"{prog} {choice.command}", subparsers.runner(choice.command, choice))


def finish(command: str, run: Callable[[], object]) -> int:
    """Runs a command and shows how it ended as one status line (see outcome).

    command names it, such as "github publish"; its last word starts a ❌ line. cli.run ends each
    command with this; a standalone command calls it itself. Returns the exit status: 0 done or
    nothing to do, 1 a problem.
    """
    outcome.reset()
    try:
        result = run()
    except Problem as problem:
        print("\n".join(_problem_lines(command.rsplit(maxsplit=1)[-1], problem)), file=sys.stderr)
        return 1
    if isinstance(result, Done):
        print("\n".join([f"✅ {result.summary}", *result.details]))
    elif isinstance(result, NothingToDo):
        print(f"➖ {result.summary}")
    else:
        msg = f"{command} returned {result!r}, not Done or NothingToDo"
        raise TypeError(msg)
    return 0


def _problem_lines(command: str, problem: Problem) -> list[str]:
    """🛑 after a change, otherwise ⚠️ for a precondition or ❌ for a failure."""
    if changes := outcome.changes():
        return [
            "🛑 Stopped.",
            "Done before it stopped:",
            *(f"  {change}" for change in changes),
            problem.message,
            *problem.details,
            "Fix the cause and run the command again; it skips what's done.",
        ]
    if isinstance(problem, Precondition):
        return [f"⚠️ {problem.message}", *problem.details]
    return [f"❌ {command.capitalize()} failed.", problem.message, *problem.details]


def _print_commands(parser: ArgumentParser, subparsers: Subparsers, file: TextIO) -> None:
    """The overview: usage, description, then each command's arguments and summary.

    On a terminal each command's name is bold and its summary grey, and the rest is coloured as
    any help is.
    """
    colour = Style(enabled=wants_colour(file))
    lines = [parser.format_usage().rstrip(), "", parser.description or "", "", "commands:"]
    for name, summary in subparsers.listed:
        usage = subparsers.parsers[name].format_usage()
        arguments = usage.removeprefix(f"usage: {parser.prog} {name}").replace("[-h]", "")
        synopsis = " ".join([colour(BOLD, name), *arguments.split()])
        lines += [f"  {synopsis}", f"      {colour(GREY, summary)}"]
    lines += ["", f"Run `{parser.prog} help <command>` for a command's details."]
    parser.print_coloured("\n".join(lines) + "\n", file)
