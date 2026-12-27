"""Command line interface."""

from __future__ import annotations

import argparse
import io
import ipaddress
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from hookreel import __version__
from hookreel.forward import Target, replay
from hookreel.jsondiff import diff, parse_json
from hookreel.proxy import RecordingProxy
from hookreel.render import (
    delivery_json,
    delivery_line,
    diff_json,
    list_json,
    render_delivery,
    render_diff,
    render_list,
    replay_json,
)
from hookreel.store import Delivery, Store, StoreError

EXIT_OK = 0
EXIT_DIFFERENT = 1
EXIT_ERROR = 2

DEFAULT_DB = ".hookreel/hookreel.db"
_MAX_SQLITE_INTEGER = 2**63 - 1

_SIGNATURE_NOTE = (
    "A replay sends the recorded bytes and headers unchanged, so provider signatures still verify, "
    "unless the provider's check enforces a timestamp tolerance and the delivery is older."
)


class CommandError(Exception):
    """A problem to report to the user with exit code 2."""


def main(argv: Sequence[str] | None = None) -> int:
    """Run hookreel and return the exit code."""
    for stream in (sys.stdout, sys.stderr):
        # Recorded text may not exist in the console encoding; escape it instead of failing.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    args = _build_parser().parse_args(argv)
    try:
        code = _COMMANDS[args.command](args)
        sys.stdout.flush()
        return code
    except (CommandError, StoreError) as error:
        return _fail(str(error))
    except BrokenPipeError:
        # The reader, such as `head`, has gone. Stop the interpreter from flushing to it at exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return EXIT_ERROR
    except KeyboardInterrupt:
        return _fail("interrupted")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hookreel",
        description="Record, replay and diff local webhook deliveries.",
        epilog=_SIGNATURE_NOTE,
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"hookreel {__version__}")
    parser.add_argument(
        "--db",
        type=Path,
        default=Path(os.environ.get("HOOKREEL_DB") or DEFAULT_DB),
        metavar="PATH",
        help=f"database file (default: $HOOKREEL_DB or {DEFAULT_DB})",
    )
    parser.add_argument("--no-color", action="store_true", help="disable coloured output")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    listen = commands.add_parser(
        "listen", help="start the recording proxy", description="Start the recording proxy."
    )
    listen.add_argument("--to", required=True, type=_target, metavar="URL", help="local app URL")
    listen.add_argument("--port", type=_port, default=4040, help="port (default: %(default)s)")
    listen.add_argument(
        "--host", default="127.0.0.1", help="address to bind (default: %(default)s)"
    )

    list_ = commands.add_parser(
        "list", help="list recent deliveries", description="List recent deliveries, newest first."
    )
    list_.add_argument(
        "--limit", type=_positive, default=20, help="maximum number (default: %(default)s)"
    )
    _add_json_flag(list_)

    show = commands.add_parser(
        "show",
        help="show one delivery",
        description="Show the full request and response of one delivery, including secret headers.",
    )
    show.add_argument("id", type=_positive)
    _add_json_flag(show)

    replay_ = commands.add_parser(
        "replay",
        help="send a recorded request again",
        description=f"Send a recorded request again. {_SIGNATURE_NOTE}",
        epilog="Exits with 1 when the response status is not 2xx.",
    )
    replay_.add_argument("id", type=_positive)
    replay_.add_argument(
        "--to", type=_target, metavar="URL", help="target URL (default: the original one)"
    )
    _add_json_flag(replay_)

    diff_ = commands.add_parser(
        "diff",
        help="compare the JSON structure of two request bodies",
        description="Compare the JSON structure of two request bodies.",
        epilog="Exits with 1 when there are differences.",
    )
    diff_.add_argument("a", type=_positive, help="id of the first delivery")
    diff_.add_argument("b", type=_positive, help="id of the second delivery")
    diff_.add_argument("--values", action="store_true", help="also report changed scalar values")
    _add_json_flag(diff_)

    clear = commands.add_parser(
        "clear",
        help="delete all recorded deliveries",
        description="Delete all recorded deliveries.",
    )
    clear.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    return parser


def _add_json_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="print JSON")


def _target(text: str) -> Target:
    try:
        return Target.parse(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _port(text: str) -> int:
    return _integer(text, 0, 65535)


def _positive(text: str) -> int:
    return _integer(text, 1, _MAX_SQLITE_INTEGER)


def _integer(text: str, low: int, high: int) -> int:
    try:
        number = int(text)
    except ValueError:
        number = low - 1
    if not low <= number <= high:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number from {low} to {high}")
    return number


def _listen(args: argparse.Namespace) -> int:
    target: Target = args.to
    if args.port == target.port and target.host in {args.host, "localhost", "127.0.0.1", "::1"}:
        raise CommandError(f"--to {target.url} is the address of the proxy itself")
    try:
        server = RecordingProxy((args.host, args.port), target, args.db, _print_line)
    except OSError as error:
        raise CommandError(f"cannot listen on {args.host}:{args.port}: {error}") from error
    with server:
        if not _is_loopback(args.host):
            print(f"warning: {args.host} accepts connections from other machines", file=sys.stderr)
        host = f"[{args.host}]" if ":" in args.host else args.host
        _print_line(f"Listening on http://{host}:{server.server_port} -> {target.url}")
        _print_line(f"Recording to {args.db} (Ctrl+C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            _print_line("Stopped")
    return EXIT_OK


def _list(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        deliveries = store.recent(args.limit)
    if args.json:
        _print_json(list_json(deliveries))
    else:
        print(render_list(deliveries))
    return EXIT_OK


def _show(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        delivery = _get(store, args.id)
    if args.json:
        _print_json(delivery_json(delivery))
    else:
        print(render_delivery(delivery))
    return EXIT_OK


def _replay(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        original = _get(store, args.id)
        result = replay(store, original, args.to or Target.parse(original.target_url))
    if args.json:
        _print_json(replay_json(result))
    else:
        line = delivery_line(
            result.id,
            result.method,
            result.path,
            result.response_status,
            result.duration_ms,
            result.error,
        )
        print(f"{line}, replay of #{original.id}")
    if result.response_status is None:
        return EXIT_ERROR
    return EXIT_OK if 200 <= result.response_status < 300 else EXIT_DIFFERENT


def _diff(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        bodies = [_get(store, args.a), _get(store, args.b)]
    documents = []
    for delivery in bodies:
        try:
            documents.append(parse_json(delivery.request_body))
        except ValueError as error:
            raise CommandError(
                f"the request body of delivery {delivery.id} is not valid JSON: {error}"
            ) from error
    try:
        changes = diff(documents[0], documents[1], values=args.values)
    except ValueError as error:
        raise CommandError(str(error)) from error
    if args.json:
        _print_json(diff_json(args.a, args.b, changes))
    else:
        print(render_diff(args.a, args.b, changes, color=_use_color(args)))
    return EXIT_DIFFERENT if changes else EXIT_OK


def _clear(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        if not args.yes:
            try:
                answer = input(f"Delete {store.count()} recorded deliveries from {args.db}? [y/N] ")
            except EOFError:
                raise CommandError("no answer; use --yes to skip the confirmation") from None
            if answer.strip().lower() not in ("y", "yes"):
                print("Nothing deleted.")
                return EXIT_OK
        deleted = store.clear()
    print(f"Deleted {deleted} {'delivery' if deleted == 1 else 'deliveries'}.")
    return EXIT_OK


_COMMANDS = {
    "listen": _listen,
    "list": _list,
    "show": _show,
    "replay": _replay,
    "diff": _diff,
    "clear": _clear,
}


def _get(store: Store, delivery_id: int) -> Delivery:
    delivery = store.get(delivery_id)
    if delivery is None:
        raise CommandError(f"no delivery with id {delivery_id} in {store.path}")
    return delivery


def _fail(message: str) -> int:
    print(f"hookreel: error: {message}", file=sys.stderr)
    return EXIT_ERROR


def _print_json(payload: dict[str, object]) -> None:
    # Non-ASCII text stays escaped, so the output is valid in any console encoding.
    print(json.dumps(payload, indent=2))


def _print_line(line: str) -> None:
    print(line, flush=True)


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def _use_color(args: argparse.Namespace) -> bool:
    if args.no_color or os.environ.get("NO_COLOR"):
        return False
    forced = os.environ.get("FORCE_COLOR", "0") not in ("", "0")
    if not forced and not sys.stdout.isatty():
        return False
    if os.name == "nt":
        # Starting a shell turns on ANSI escape processing in older Windows consoles.
        os.system("")
    return True
