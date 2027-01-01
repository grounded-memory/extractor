import json
from pathlib import Path
import subprocess
import sys

from rdflib import Literal
from rdflib.namespace import RDF

from grounded_extractor._matching import E, OA
from grounded_extractor.converter import convert
from grounded_extractor.verify import verify_graph
from test_converter import META, entity


def test_checks_are_independent():
    graph, _ = convert({"entities": [entity("Ada", "Ada", {"char_start": 0, "char_end": 3})]}, "Ada", META)
    position, = graph.subjects(RDF.type, OA.TextPositionSelector)
    graph.set((position, OA.start, Literal(1)))
    report = verify_graph(graph)
    assert report.shacl_conforms and not report.ok
    assert any("position mismatch" in failure for failure in report.check_evidence_failures)
    graph.set((position, OA.start, Literal(0)))
    graph.remove((None, E.immutable, None))
    report = verify_graph(graph)
    assert not report.shacl_conforms and not report.ok and not report.check_evidence_failures


def test_verifier_rejects_status_tampering_not_found_and_missing_content():
    graph, _ = convert({"entities": [entity("Ada", "Ada")]}, "Ada", META)
    segment, = graph.subjects(RDF.type, E.EvidenceSegment)
    graph.set((segment, E.verificationStatus, E.notFound))
    report = verify_graph(graph)
    assert not report.shacl_conforms and report.not_found_on_engrams == 1
    assert any("status mismatch" in failure for failure in report.check_evidence_failures)
    graph.set((segment, E.verificationStatus, E.verbatim))
    raw, = graph.subjects(RDF.type, E.RawEvent)
    graph.remove((raw, E.content, None))
    report = verify_graph(graph)
    assert report.shacl_conforms and not report.ok
    assert any("source text unavailable" in failure for failure in report.check_evidence_failures)


def cli(*args):
    return subprocess.run([sys.executable, "-m", "grounded_extractor", *map(str, args)],
                          capture_output=True, text=True, check=False)


def test_cli_convert_and_verify_multiple_files(tmp_path: Path):
    data = tmp_path / "graph.json"
    source = tmp_path / "source.txt"
    output = tmp_path / "output.ttl"
    stats = tmp_path / "stats.json"
    data.write_text(json.dumps({"entities": [entity("Ada", "Ada"), entity("bad", "missing")],
                                "relations": [], "held": [{"name": "One", "kind": "entity",
                                                           "type": "Person", "reason": "low_agreement"}],
                                "meta": {}}), encoding="utf-8")
    source.write_bytes(b"First line\r\nAda\r\n")
    convert_args = ("convert", data, source, "-o", output, "--stats", stats,
                    "--doc-id", "doc", "--tenant", "t1", "--source-url", "https://example.org",
                    "--title", "Document", "--license", "CC0", "--format", "text")
    converted = cli(*convert_args)
    assert converted.returncode == 0, converted.stderr
    report = json.loads(stats.read_text())
    assert report["shacl_conforms"] and report["check_evidence_failures"] == []
    assert report["held_input_count"] == report["demoted_unverified"] == report["engram_count"] == 1
    verified = cli("verify", output)
    assert verified.returncode == 0, verified.stderr
    assert json.loads(verified.stdout)["files"][0]["held_input_count"] == 1

    tampered = tmp_path / "tampered.ttl"
    tampered.write_text(output.read_text().replace('oa:exact "Ada"', 'oa:exact "Mallory"'))
    broken = tmp_path / "broken.ttl"
    broken.write_text("not Turtle")
    verified = cli("verify", output, tampered, broken)
    assert verified.returncode == 1
    results = json.loads(verified.stdout)["files"]
    assert [row["ok"] for row in results] == [True, False, False]
    assert results[1]["check_evidence_failures"] and results[2]["error"]

    data.write_text("not JSON")
    output.unlink()
    assert cli(*convert_args).returncode != 0
    assert not output.exists()
