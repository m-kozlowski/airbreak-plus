"""Interactive command input for the Air11 CLI tools."""

import argparse
import atexit
from pathlib import Path
import shlex
import sys


SESSION_META_COMMANDS = ("quit", "exit", "q", "help")


def _setup_readline(commands, completions, history: Path | None) -> None:
    if not sys.stdin.isatty():
        return
    try:
        import readline  # type: ignore
    except ImportError:
        return

    if history is not None:
        try:
            history.parent.mkdir(parents=True, exist_ok=True)
            readline.read_history_file(str(history))
        except OSError:
            pass

        def save_history() -> None:
            try:
                readline.write_history_file(str(history))
            except OSError:
                pass

        atexit.register(save_history)

    try:
        readline.set_history_length(1000)
    except AttributeError:
        pass

    command_names = commands + SESSION_META_COMMANDS
    completion_words = sorted(set(command_names).union(completions))

    def completer(text: str, state: int) -> str | None:
        line = readline.get_line_buffer()
        begidx = readline.get_begidx()
        stripped = line.lstrip()
        if begidx == len(line) - len(stripped):
            matches = [word + " " for word in command_names
                       if word.startswith(text)]
        else:
            matches = [word for word in completion_words
                       if word.startswith(text)]
        if state < len(matches):
            return matches[state]
        return None

    try:
        readline.set_completer(completer)
        readline.set_completer_delims(" \t\n")
        readline.parse_and_bind("tab: complete")
    except (AttributeError, OSError):
        pass


def session_commands(parser, prompt: str, *, history: Path | None = None,
                     completions=(), fail_fast: bool = False):
    """Yield shell-split arguments, handling help and exit at the prompt."""
    commands = next((tuple(action.choices) for action in parser._actions
                     if isinstance(action, argparse._SubParsersAction)), ())
    _setup_readline(commands, completions, history)

    while True:
        if sys.stdin.isatty():
            try:
                line = input(prompt)
            except (EOFError, KeyboardInterrupt):
                print()
                break
        else:
            line = sys.stdin.readline()
            if not line:
                break

        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            tokens = shlex.split(line)
        except ValueError as exc:
            if fail_fast:
                raise SystemExit(f"parse error: {exc}") from exc
            print(f"parse error: {exc}", file=sys.stderr)
            continue
        if not tokens:
            continue

        verb = tokens[0].lower()
        if verb in {"quit", "exit", "q"}:
            break
        if verb == "help":
            if len(tokens) == 1:
                parser.print_help()
                continue
            tokens = tokens[1:] + ["--help"]
        yield tokens
