from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import json

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS
from rdflib import namespace

from grounded_extractor._matching import E, GM, OA, PROV
from grounded_extractor.converter import DocumentMetadata, convert, load_source
from grounded_extractor.verify import verify_graph

META = DocumentMetadata("doc-1", "team/a", "https://example.org/doc", "CC0", "A source", "markdown")
STAMP = datetime(2026, 8, 1, tzinfo=timezone.utc)


def entity(key, quote, locations=None, **fields):
    return {"id": key, "type": "Person", "properties": {"name": key},
            "provenance": [{"modality": "text", "evidence": quote, **(locations or {})}], **fields}


def test_kept_facts_round_trip_and_verify():
    source = "Intro\r\n🦉 Ada met Bob.\r\nCafe\u0301  Straße\r\n"
    start = source.index("Ada")
    data = {
        "meta": {"format_version": "1.5"},
        "entities": [entity("Ada", "Ada", {"char_start": start, "char_end": start + 3}, confidence=0.75),
                     entity("Bob", "CAFÉ\tSTRASSE", {"char_start": 0, "char_end": 2})],
        "relations": [{"id": "r1", "type": "met", "source_id": "Ada", "target_id": "Bob",
                       "provenance": [{"modality": "text", "evidence": "Ada met Bob."}], "confidence": 1.5}],
    }
    graph, stats = convert(data, source, META, generated_at=STAMP)
    turtle = graph.serialize(format="turtle")
    assert "@prefix oa: <http://www.w3.org/ns/oa#> ." in turtle
    graph = Graph().parse(data=turtle, format="turtle")
    assert str(dict(graph.namespaces())["oa"]) == str(OA)
    event, = graph.subjects(RDF.type, E.RawEvent)
    tenant, = graph.subjects(RDF.type, E.Tenant)
    assert graph.value(event, E.content) == Literal(source)
    assert graph.value(event, E.immutable).toPython() is True
    assert graph.value(event, E.tenant) == tenant
    assert graph.value(event, DCTERMS.source) == URIRef(META.source_url)
    assert graph.value(event, DCTERMS.license) == Literal(META.license)
    assert graph.value(event, DCTERMS.title) == Literal(META.title)
    assert graph.value(event, PROV.generatedAtTime).toPython() == STAMP

    claims = {str(graph.value(node, E.content)): node for node in graph.subjects(RDF.type, E.Engram)}
    assert set(claims) == {"Ada (Person)", "Bob (Person)", "Ada — met → Bob"}
    for content, strength, line, status in [
        ("Ada (Person)", "0.75", 2, E.verbatim), ("Bob (Person)", "0.6", 3, E.normalizedMatch),
        ("Ada — met → Bob", "1", 2, E.verbatim),
    ]:
        claim = claims[content]
        assert graph.value(claim, E.tenant) == tenant
        assert graph.value(claim, E.status) == E.candidate
        assert graph.value(claim, E.strength).toPython() == Decimal(strength)
        assert graph.value(claim, PROV.wasDerivedFrom) == event
        segment, = graph.objects(claim, E.hasEvidenceSegment)
        assert (segment, RDF.type, OA.SpecificResource) in graph
        assert graph.value(segment, E.verificationStatus) == status
        assert graph.value(segment, OA.hasSource) == graph.value(segment, PROV.wasQuotedFrom) == event
        assert graph.value(segment, E.line) == Literal(line, datatype=namespace.XSD.positiveInteger)
        check, = graph.subjects(E.checkedSegment, segment)
        assert (check, RDF.type, E.EvidenceCheck) in graph
    position, = graph.subjects(RDF.type, OA.TextPositionSelector)
    assert graph.value(position, OA.start).toPython() == start
    assert graph.value(position, OA.end).toPython() == start + 3
    report = verify_graph(graph)
    assert report.ok and report.shacl_conforms and report.check_evidence_failures == []
    assert (report.engram_count, report.segment_count, report.verbatim_count, report.normalized_match_count) == (3, 3, 2, 1)
    assert report.not_found_on_engrams == stats.demoted_unverified == 0


def test_all_nine_held_reasons_and_duplicates():
    reasons = {
        "evidence_not_found": E.evidenceNotFound, "schema_violation": E.schemaViolation,
        "type_conflict": E.conflictingClaim, "conflict": E.conflictingClaim,
        "unresolved_reference": E.unresolvedReference, "chunk_failed": E.sourceMissing,
        "low_agreement": GM.lowAgreement, "inferred_only": GM.inferredOnly,
        "escalation_cap": GM.escalationCap,
    }
    held = [{"kind": "entity", "type": "Thing", "name": reason, "reason": reason,
             "provenance": {"modality": "text", "evidence": "absent", "page": 2}}
            for reason in reasons]
    del held[5]["provenance"]
    held.append(held[0])
    graph, stats = convert({"held": held}, "Some source.", replace(META, format="pdf"))
    claims = list(graph.subjects(RDF.type, E.RejectedClaim))
    assert len(claims) == stats.held_input_count == len(held) == 10
    for claim in claims:
        item = held[int(graph.value(claim, GM.heldInputIndex))]
        reason = graph.value(claim, E.rejectionReason)
        assert reason == reasons[item["reason"]]
        assert str(graph.value(claim, E.content)).startswith(item["name"])
        if reason in [GM.lowAgreement, GM.inferredOnly, GM.escalationCap]:
            assert (reason, RDF.type, E.RejectionReason) in graph
            assert graph.value(reason, RDFS.label) == Literal(item["reason"].replace("_", " "), lang="en")
        if "provenance" in item:
            segment, = graph.objects(claim, E.citedSegment)
            assert graph.value(segment, E.verificationStatus) == E.notFound
            assert graph.value(segment, E.page) == Literal(2, datatype=namespace.XSD.positiveInteger)
        else:
            assert not list(graph.objects(claim, E.citedSegment))
    report = verify_graph(graph)
    assert report.ok and report.engram_count == 0
    assert report.held_input_count == report.rejected_claim_count == 10


def test_demotes_punctuation_and_missing_quotes_but_keeps_other_verified_evidence():
    invalid = entity("Ana Maria", "Ana Maria", {"verified": True})
    missing = entity("no quote", None)
    mixed = entity("Ana", "Ana")
    mixed["provenance"].append({"modality": "text", "evidence": "unrelated"})
    graph, stats = convert({"entities": [invalid, missing, mixed]}, "Ana, Maria", META)
    assert stats.demoted_unverified == 2
    rejected = list(graph.subjects(RDF.type, E.RejectedClaim))
    assert all(graph.value(c, E.rejectionReason) == E.evidenceNotFound for c in rejected)
    claim, = graph.subjects(RDF.type, E.Engram)
    verified, = graph.objects(claim, E.hasEvidenceSegment)
    audit, = graph.objects(claim, GM.unverifiedSegment)
    assert graph.value(verified, E.verificationStatus) == E.verbatim
    assert graph.value(audit, E.verificationStatus) == E.notFound
    report = verify_graph(graph)
    assert report.ok and report.not_found_on_engrams == 0
    assert report.rejected_claim_count == 2 and report.held_input_count == 0


def test_chunk_jsonl_matches_pdf_location_and_does_not_invent_hwp_page(tmp_path):
    path = tmp_path / "doc.chunks.jsonl"
    rows = [
        {"role": "paragraph", "type": "text", "text": "Same quote", "locator": {"page": 1}},
        {"role": "image", "type": "image", "mime": "image/png", "data": "AAAA", "locator": {"page": 2}},
        {"role": "paragraph", "type": "text", "text": "Same quote\n", "locator": {"page": 3}},
    ]
    path.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    chunks = load_source(path)
    fact = entity("Ashton", "Same quote", {"page": 3, "chunk_id": 0, "char_start": 0, "char_end": 10})
    graph, _ = convert({"entities": [fact]}, chunks, replace(META, format="pdf"))
    events = list(graph.subjects(RDF.type, E.RawEvent))
    assert len(events) == 2
    segment, = graph.subjects(RDF.type, E.EvidenceSegment)
    assert graph.value(segment, E.page) == Literal(3, datatype=namespace.XSD.positiveInteger)
    assert graph.value(graph.value(segment, OA.hasSource), E.content) == Literal("Same quote\n")
    assert verify_graph(graph).ok

    hwp = entity("Bea", "Bea", {"paragraph": 5, "section": "Background", "page": 0, "line": True})
    graph, _ = convert({"entities": [hwp]}, "Bea", replace(META, format="hwp"))
    segment, = graph.subjects(RDF.type, E.EvidenceSegment)
    assert set(graph.objects(segment, RDFS.comment)) == {Literal("paragraph 5"), Literal("section Background")}
    assert graph.value(segment, E.page) is None and graph.value(segment, E.line) is None
    assert verify_graph(graph).ok


def test_explicit_chunk_ids_and_document_offsets(tmp_path):
    path = tmp_path / "segments.chunks.jsonl"
    path.write_text('{"chunk_id": 6, "char_start": 90, "text": "X Alice"}\n'
                    '{"chunk_id": 7, "char_start": 200, "text": "No match"}\n', encoding="utf-8")
    chunks = load_source(path)
    first = entity("Alice", "Alice", {"chunk_id": 6, "char_start": 92, "char_end": 97, "line": 17})
    second = entity("Other Alice", "Alice", {"chunk_id": 7})
    graph, stats = convert({"entities": [first, second]}, chunks, META)
    position, = graph.subjects(RDF.type, OA.TextPositionSelector)
    assert graph.value(position, OA.start) == Literal(2)
    assert graph.value(position, OA.end) == Literal(7)
    segment, = graph.subjects(OA.hasSelector, position)
    assert graph.value(segment, E.line) == Literal(17, datatype=namespace.XSD.positiveInteger)
    assert stats.demoted_unverified == 1
    report = verify_graph(graph)
    assert report.ok and report.engram_count == report.rejected_claim_count == 1


def test_event_ids_are_deterministic_tenant_scoped_and_content_addressed():
    def event(text, meta):
        graph, _ = convert({}, text, meta)
        return next(graph.subjects(RDF.type, E.RawEvent))
    assert event("aaa", META) == event("aaa", META)
    assert event("aaa", META) != event("aaa", replace(META, tenant="team/b"))
    assert event("aaa", META) != event("bbb", META)


def test_source_errors_and_exact_plain_text(tmp_path):
    text = tmp_path / "sample.txt"
    text.write_bytes(b"a\r\nb\rc\n")
    assert load_source(text)[0].text == "a\r\nb\rc\n"
    graph, _ = convert({"entities": [entity("c", "c")]}, load_source(text), replace(META, format="text"))
    assert next(graph.objects(None, E.line)) == Literal(3, datatype=namespace.XSD.positiveInteger)
    broken = tmp_path / "broken.chunks.jsonl"
    broken.write_text('{"type":"image"}\n{"text":12}', encoding="utf-8")
    with pytest.raises(ValueError, match=r"broken.chunks.jsonl:2:"):
        load_source(broken)
