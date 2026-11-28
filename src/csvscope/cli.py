import argparse
import json
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile

from csvscope.compare import has_errors, inspect, totals
from csvscope.render import render_html, render_text


def parse_delimiter(value):
    if value in {"tab", r"\t"}:
        return "\t"
    if len(value) != 1 or not value.isascii() or value in {'"', "\r", "\n", "\x00"}:
        raise argparse.ArgumentTypeError("use one ASCII delimiter, or 'tab'")
    return value


def nonnegative(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("use a nonnegative integer")
    return number


def write_html(path, report):
    document = render_html(report)
    temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    draft = Path(temporary.name)
    try:
        with temporary:
            temporary.write(document)
        draft.replace(path)
    finally:
        draft.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="csvscope",
        description="Compare how pandas and DuckDB read a local UTF-8 CSV.",
    )
    parser.add_argument("file", type=Path)
    parser.add_argument("--delimiter", type=parse_delimiter, help="set the delimiter for all")
    parser.add_argument("--no-header", action="store_true", help="treat the first record as data")
    parser.add_argument("--key", action="append", default=[], metavar="COLUMN",
                        help="match rows by a unique column (repeat for a composite key)")
    parser.add_argument("--limit", type=nonnegative, default=12, metavar="N",
                        help="show at most N examples per check and comparison (default: 12)")
    parser.add_argument("--format", choices=("text", "json"), default="text",
                        help="stdout format (default: text)")
    parser.add_argument("--html", type=Path, metavar="FILE", help="write a standalone HTML report")
    parser.add_argument("--fail-on-diff", action="store_true", help="exit with 1 if checks differ")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('csvscope')}")
    args = parser.parse_args(argv)

    if not args.file.is_file():
        parser.error(f"expected a local file: {args.file}")
    if len(set(args.key)) != len(args.key):
        parser.error("each --key column must be unique")
    if args.html and args.html.exists() and args.file.samefile(args.html):
        parser.error("the HTML report must have a different path from the input file")

    report = inspect(args.file.resolve(), delimiter=args.delimiter, header=not args.no_header,
                     keys=args.key, limit=args.limit)
    if args.html:
        try:
            write_html(args.html, report)
        except OSError as error:
            print(f"csvscope: could not write HTML: {error}", file=sys.stderr)
            return 2
    output = (
        json.dumps(report, indent=2)
        if args.format == "json"
        else render_text(report)
    )
    try:
        print(output)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding
        print(output.encode(encoding, errors="backslashreplace").decode(encoding))
    if has_errors(report):
        return 2
    return int(args.fail_on_diff and bool(totals(report)))
