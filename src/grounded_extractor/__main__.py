"""Command-line conversion and verification of Engram Turtle files."""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from rdflib import Graph
from rdflib.exceptions import ParserError

from .converter import DocumentMetadata, convert, load_source
from .verify import verify_file, verify_graph


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    conversion = commands.add_parser("convert", help="convert and validate one property graph")
    conversion.add_argument("property_graph", type=Path)
    conversion.add_argument("source", type=Path, help="UTF-8 text or .chunks.jsonl")
    conversion.add_argument("-o", "--output", type=Path, required=True)
    conversion.add_argument("--stats", type=Path, help="write conversion and verification stats as JSON")
    for name in DocumentMetadata.__dataclass_fields__:
        conversion.add_argument("--" + name.replace("_", "-"), required=True)
    verification = commands.add_parser("verify", help="validate each Turtle file independently")
    verification.add_argument("files", type=Path, nargs="+")
    return parser


def _json(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _convert(args):
    paths = [args.property_graph, args.source, args.output]
    if args.stats is not None:
        paths.append(args.stats)
    if len(set(p.resolve() for p in paths)) != len(paths):
        raise ValueError("Input, output, and stats paths must be distinct")
    metadata = DocumentMetadata(**{name: getattr(args, name) for name in DocumentMetadata.__dataclass_fields__})
    snapshot_time = datetime.fromtimestamp(args.source.stat().st_mtime, timezone.utc)
    graph, stats = convert(json.loads(args.property_graph.read_text(encoding="utf-8")),
                           load_source(args.source), metadata, generated_at=snapshot_time)
    turtle = graph.serialize(format="turtle", encoding="utf-8")
    # Verify what consumers will actually read, before publishing output.
    report = verify_graph(Graph().parse(data=turtle, format="turtle"))
    if not report.ok:
        sys.stderr.write(_json(asdict(report)))
        return 1
    args.output.write_bytes(turtle)
    if args.stats is not None:
        args.stats.write_text(_json({**asdict(report), **asdict(stats)}), encoding="utf-8")
    return 0


def _verify(paths):
    results = []
    for path in paths:
        try:
            report = verify_file(path)
            results.append({"file": str(path), "ok": report.ok, **asdict(report)})
        except (OSError, ValueError, SyntaxError, ParserError) as exc:
            results.append({"file": str(path), "ok": False, "error": str(exc)})
    ok = all(result["ok"] for result in results)
    sys.stdout.write(_json({"ok": ok, "files": results}))
    return 0 if ok else 1


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.command == "verify":
        return _verify(args.files)
    try:
        return _convert(args)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, SyntaxError, ParserError) as exc:
        sys.stderr.write(f"Conversion failed: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
