# SPDX-License-Identifier: Apache-2.0
"""Verify Engram v0.2.0 SHACL conformance and recompute quote evidence."""

from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from pyshacl import validate
from rdflib import Graph, Literal
from rdflib.namespace import RDF, RDFS, XSD

from ._matching import E, GM, OA, PROV, match_status

TYPE = RDF.type / (RDFS.subClassOf * "*")


# The following three functions are from Kairose-master/engram-ontology's
# check_evidence.py (Apache-2.0; see NOTICE).
def is_text(value):
    return isinstance(value, Literal) and value.datatype in (None, XSD.string, RDF.langString)


def position_matches(graph, selector, source, quotes):
    offsets = []
    for prop in (OA.start, OA.end):
        values = list(graph.objects(selector, prop))
        value = values[0].toPython() if len(values) == 1 and isinstance(values[0], Literal) else None
        if type(value) is not int:
            return False
        offsets.append(value)
    start, end = offsets
    return 0 <= start <= end <= len(source) and source[start:end] in quotes


def check_segment(graph, segment, strict_missing):
    """Yield (failure, message) pairs for one segment."""
    recorded = set(graph.objects(segment, E.verificationStatus))
    unchecked = not recorded or recorded == {E.unchecked}
    if unchecked:
        yield False, "unchecked (no verified status recorded)"

    sources = set(graph.objects(segment, OA.hasSource | PROV.wasQuotedFrom))
    if len(sources) > 1:
        yield True, "multiple source events"
        return
    event = next(iter(sources), None)
    if event is None or (event, TYPE, E.RawEvent) not in graph:
        yield strict_missing, "source text unavailable"
        return
    texts = list(graph.objects(event, E.summary)) or list(graph.objects(event, E.content))
    if len(texts) > 1:
        yield True, "multiple source text values"
        return
    if not texts or not is_text(texts[0]):
        yield strict_missing, "source text unavailable"
        return
    source = str(texts[0])

    selectors = set(graph.objects(segment, OA.hasSelector))
    quotes = set()
    for selector in sorted(selectors, key=str):
        if (selector, TYPE, OA.TextQuoteSelector) not in graph:
            continue
        values = list(graph.objects(selector, OA.exact))
        if len(values) != 1 or not is_text(values[0]) or not str(values[0]):
            yield True, f"expected one non-empty oa:exact on {selector.n3()}"
        else:
            quotes.add(str(values[0]))
    if not quotes:
        yield False, "no quote to check"
        return

    computed = {match_status(source, quote) for quote in quotes}
    for status in sorted(computed, key=str):
        if not unchecked and recorded != {status}:
            values = ", ".join(value.n3(graph.namespace_manager) for value in sorted(recorded, key=str))
            yield True, f"status mismatch: computed {status.n3(graph.namespace_manager)}, recorded {values}"
        else:
            yield False, f"computed {status.n3(graph.namespace_manager)}"
    for selector in sorted(selectors, key=str):
        if (selector, TYPE, OA.TextPositionSelector) in graph and not position_matches(graph, selector, source, quotes):
            yield True, f"position mismatch on {selector.n3()}"
    if E.notFound in computed:
        for engram in sorted(set(graph.subjects(E.hasEvidenceSegment, segment)), key=str):
            yield True, f"engram {engram.n3(graph.namespace_manager)} cites a quote computed as eng:notFound"


@dataclass(frozen=True)
class VerificationReport:
    shacl_conforms: bool
    check_evidence_failures: list[str]
    engram_count: int
    segment_count: int
    verbatim_count: int
    normalized_match_count: int
    not_found_on_engrams: int
    rejected_claim_count: int
    held_input_count: int
    shacl_report: str

    @property
    def ok(self) -> bool:
        return self.shacl_conforms and not self.check_evidence_failures and not self.not_found_on_engrams


def _vendor_graph(name: str) -> Graph:
    resource = files("grounded_extractor").joinpath("_vendor", name)
    if resource.is_file():
        return Graph().parse(data=resource.read_bytes(), format="turtle")
    # Editable installations use the canonical files in the checkout.
    path = Path(__file__).resolve().parents[2] / "vendor" / "engram-ontology" / name
    return Graph().parse(path, format="turtle")


def verify_graph(graph: Graph) -> VerificationReport:
    """Run the pinned SHACL shapes and upstream evidence checks in strict-missing mode."""
    ontology = _vendor_graph("engram.ttl")
    shapes = _vendor_graph("engram.shacl.ttl")
    conforms, _, report_text = validate(
        graph, shacl_graph=shapes, ont_graph=ontology, inference="none", advanced=True,
    )
    engrams = set(graph.subjects(TYPE, E.Engram))
    segments = set(graph.subjects(TYPE, E.EvidenceSegment))
    rejected = set(graph.subjects(TYPE, E.RejectedClaim))
    failures = [
        f"{segment.n3(graph.namespace_manager)}: {message}"
        for segment in sorted(segments, key=str)
        for failure, message in check_segment(graph, segment, strict_missing=True)
        if failure
    ]

    def has_status(segment, status):
        return (segment, E.verificationStatus, status) in graph

    return VerificationReport(
        shacl_conforms=bool(conforms),
        check_evidence_failures=failures,
        engram_count=len(engrams),
        segment_count=len(segments),
        verbatim_count=sum(has_status(s, E.verbatim) for s in segments),
        normalized_match_count=sum(has_status(s, E.normalizedMatch) for s in segments),
        not_found_on_engrams=sum(
            any(has_status(s, E.notFound) for s in graph.objects(engram, E.hasEvidenceSegment))
            for engram in engrams
        ),
        rejected_claim_count=len(rejected),
        held_input_count=sum((claim, GM.heldInputIndex, None) in graph for claim in rejected),
        shacl_report=str(report_text),
    )


def load_turtle(path: Path) -> Graph:
    path = Path(path)
    return Graph().parse(data=path.read_bytes(), format="turtle", publicID=path.resolve().as_uri())


def verify_file(path: Path) -> VerificationReport:
    return verify_graph(load_turtle(path))
