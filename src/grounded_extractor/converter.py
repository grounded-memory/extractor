"""Convert Ontology Anything property_graph v1.5 and its source text to RDF."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Mapping, Sequence
from urllib.parse import quote as iri_quote, urlsplit

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS, XSD

from ._matching import E, GM, OA, PROV, match_status, normalize


@dataclass(frozen=True)
class DocumentMetadata:
    doc_id: str
    tenant: str
    source_url: str
    license: str
    title: str
    format: str


@dataclass(frozen=True)
class SourceChunk:
    text: str
    locator: Mapping = field(default_factory=dict)
    chunk_id: int | None = None
    char_start: int | None = None


@dataclass(frozen=True)
class ConversionStats:
    held_input_count: int
    demoted_unverified: int


REASONS = {
    "evidence_not_found": E.evidenceNotFound,
    "schema_violation": E.schemaViolation,
    "type_conflict": E.conflictingClaim,
    "conflict": E.conflictingClaim,
    "unresolved_reference": E.unresolvedReference,
    "chunk_failed": E.sourceMissing,
}
LOCATORS = ("file", "page", "line", "paragraph", "section", "sheet", "slide", "chapter", "cell")
NEWLINE = re.compile(r"\r\n|\r|\n")


def _nonnegative(value):
    return type(value) is int and value >= 0


def load_source(path: Path) -> list[SourceChunk]:
    """Read UTF-8 text without newline translation, or oa-convert JSONL segments."""
    path = Path(path)
    text = path.read_bytes().decode("utf-8")
    if not path.name.endswith(".chunks.jsonl"):
        return [SourceChunk(text)]

    chunks = []
    for index, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("expected a JSON object")
            if row.get("type") == "image":
                continue  # oa-convert provides no source text on image rows
            locator = row.get("locator", {})
            if not isinstance(row.get("text"), str) or not isinstance(locator, dict):
                raise ValueError("expected text and an optional locator object")
            for key in ("chunk_id", "char_start"):
                if row.get(key) is not None and not _nonnegative(row[key]):
                    raise ValueError(f"{key} must be a non-negative integer")
            chunks.append(SourceChunk(row["text"], locator, row.get("chunk_id"), row.get("char_start")))
        except ValueError as exc:
            raise ValueError(f"{path}:{index}: {exc}") from exc
    if not chunks:
        raise ValueError(f"{path}: no text chunks")
    return chunks


def _digest(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def _as_rdf_url(value, *, required=False):
    if urlsplit(value).scheme and not re.search(r'[\s<>"{}|\\^`]', value):
        return URIRef(value)
    if required:
        raise ValueError(f"Expected an absolute source URL, got {value!r}")
    return Literal(value)


def _position(chunk, provenance, quote):
    start, end = provenance.get("char_start"), provenance.get("char_end")
    if not (_nonnegative(start) and _nonnegative(end)):
        return None
    # OA offsets may be document-relative. Only emit coordinates we can prove
    # against the actual RawEvent, never unvalidated bytes or document offsets.
    bases = (chunk.char_start, 0) if chunk.char_start is not None else (0,)
    for base in bases:
        a, b = start - base, end - base
        if 0 <= a < b <= len(chunk.text) and chunk.text[a:b] == quote:
            return a, b
    return None


def _line_number(text, quote, status, position):
    if status == E.verbatim:
        offset = position[0] if position else text.index(quote)
        return sum(1 for _ in NEWLINE.finditer(text, 0, offset)) + 1
    if status == E.normalizedMatch:
        offset = normalize(text).index(normalize(quote))
        cursor = 0
        for number, line in enumerate(NEWLINE.split(text), 1):
            normalized = normalize(line)
            if not normalized:
                continue
            if cursor <= offset < cursor + len(normalized):
                return number
            cursor += len(normalized) + 1
    return None


def _select_source(sources, provenance, quote):
    def compatible(chunk):
        return all(
            provenance.get(key) is None or chunk.locator.get(key) is None
            or provenance[key] == chunk.locator[key] for key in LOCATORS
        )

    def rank(source):
        chunk, _ = source
        locator_hits = sum(provenance.get(k) is not None and provenance[k] == chunk.locator.get(k)
                           for k in LOCATORS)
        return (
            provenance.get("chunk_id") is not None and provenance["chunk_id"] == chunk.chunk_id,
            compatible(chunk),
            locator_hits,
        )

    # With explicit IDs, don't ground against another chunk; oa-convert segment
    # rows have no IDs and are matched using location and verified text instead.
    chunk_id = provenance.get("chunk_id")
    identified = [s for s in sources if chunk_id is not None and s[0].chunk_id == chunk_id]
    candidates = [s for s in (identified or sources) if compatible(s[0])
                  and (chunk_id is None or s[0].chunk_id in (None, chunk_id))]
    matches = []
    for chunk, event in candidates:
        status = match_status(chunk.text, quote)
        position = _position(chunk, provenance, quote)
        if status != E.notFound:
            matches.append(((chunk, event), status, position, True))
    if matches:
        return max(matches, key=lambda m: (*rank(m[0]), m[1] == E.verbatim, m[2] is not None))
    if candidates:
        return max(candidates, key=rank), E.notFound, None, False
    # Preserve the quoted claim but do not promote it when no supplied chunk
    # agrees with its location. Record the comparison honestly on the fallback.
    source = max(sources, key=rank)
    return source, match_status(source[0].text, quote), None, False


def _add_segment(graph, node, sources, provenance, doc_format):
    quote = provenance.get("evidence")
    if not isinstance(quote, str) or not quote:
        return None
    (chunk, event), status, position, grounded = _select_source(sources, provenance, quote)
    quote_selector = URIRef(f"{node}/quote")
    for prop, value in ((RDF.type, E.EvidenceSegment), (RDF.type, OA.SpecificResource),
                        (OA.hasSource, event), (PROV.wasQuotedFrom, event),
                        (E.verificationStatus, status), (OA.hasSelector, quote_selector)):
        graph.add((node, prop, value))
    graph.add((quote_selector, RDF.type, OA.TextQuoteSelector))
    graph.add((quote_selector, OA.exact, Literal(quote)))
    if position is not None:
        selector = URIRef(f"{node}/position")
        graph.add((node, OA.hasSelector, selector))
        graph.add((selector, RDF.type, OA.TextPositionSelector))
        graph.add((selector, OA.start, Literal(position[0])))
        graph.add((selector, OA.end, Literal(position[1])))

    location = {**chunk.locator, **provenance}
    if location.get("line") is None and doc_format in {"markdown", "md", "text", "txt", "plain", "text/plain", "text/markdown"}:
        location["line"] = _line_number(chunk.text, quote, status, position)
    for prop in ("page", "line"):
        value = location.get(prop)
        if type(value) is int and value > 0:
            graph.add((node, E[prop], Literal(value, datatype=XSD.positiveInteger)))
    for prop in ("paragraph", "section"):
        if location.get(prop) is not None:
            graph.add((node, RDFS.comment, Literal(f"{prop} {location[prop]}")))

    check = URIRef(f"{node}/check")
    graph.add((check, RDF.type, E.EvidenceCheck))
    graph.add((check, RDF.type, PROV.Activity))
    graph.add((check, E.checkedSegment, node))
    graph.add((check, PROV.used, node))
    return node, event, grounded


def _display(entity):
    props = entity.get("properties", {})
    for key in ("name", "title", "label", "id"):
        value = props.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return entity["id"]


def _statement(fact, kind, names):
    def name(key):
        return names.get(key, key)

    if kind == "entity":
        return f"{_display(fact)} ({fact['type']})"
    if fact.get("roles"):
        def participants(ids):
            return ", ".join(map(name, ids if isinstance(ids, list) else [ids]))

        roles = "; ".join(f"{role}: {participants(ids)}" for role, ids in sorted(fact["roles"].items()))
        return f"{fact['type']} ({roles})"
    return f"{name(fact['source_id'])} — {fact['type']} → {name(fact['target_id'])}"


def _strength(confidence):
    try:
        value = Decimal(str(confidence))
    except InvalidOperation:
        value = Decimal("0.6")
    if not value.is_finite():
        value = Decimal("0.6")
    value = max(Decimal(0), min(Decimal(1), value))
    return Literal(format(value, "f"), datatype=XSD.decimal)


def _reason(graph, reason):
    if reason in REASONS:
        return REASONS[reason]
    words = reason.split("_")
    local = words[0] + "".join(word[:1].upper() + word[1:] for word in words[1:])
    # Preserve distinct identifiers for future spellings outside Rust's snake_case.
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z][a-z0-9]*)*", reason):
        local = "reason/" + iri_quote(reason, safe="")
    node = GM[local]
    graph.add((node, RDF.type, E.RejectionReason))
    graph.add((node, RDFS.label, Literal(reason.replace("_", " "), lang="en")))
    return node


def convert(
    property_graph: Mapping,
    source: str | Sequence[SourceChunk],
    metadata: DocumentMetadata,
    *,
    generated_at: datetime | None = None,
) -> tuple[Graph, ConversionStats]:
    """Build the RDF graph. Use verify_graph before publishing it as Turtle."""
    chunks = [SourceChunk(source)] if isinstance(source, str) else list(source)
    if not chunks:
        raise ValueError("At least one text source is required")
    if not isinstance(property_graph, Mapping):
        raise ValueError("Expected a property_graph JSON object")
    entities, relations, held = (property_graph.get(key, []) for key in ("entities", "relations", "held"))
    for key, items in (("entities", entities), ("relations", relations), ("held", held)):
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise ValueError(f"property_graph.{key} must be an array of objects")

    graph = Graph(bind_namespaces="none")
    for prefix, namespace in (("eng", E), ("oa", OA), ("prov", PROV), ("dcterms", DCTERMS),
                              ("rdfs", RDFS), ("xsd", XSD), ("gm", GM)):
        graph.bind(prefix, namespace)
    tenant = GM[f"tenant/{iri_quote(metadata.tenant, safe='')}"]
    graph.add((tenant, RDF.type, E.Tenant))
    graph.add((tenant, RDFS.label, Literal(metadata.tenant)))
    stamp = generated_at if generated_at is not None else datetime.now(timezone.utc)
    if stamp.utcoffset() is None:
        raise ValueError("generated_at must include a timezone")
    source_url = _as_rdf_url(metadata.source_url, required=True)
    license_value = _as_rdf_url(metadata.license)
    meta_payload = asdict(metadata)
    sources = []
    for index, chunk in enumerate(chunks):
        key = _digest([meta_payload, index, asdict(chunk)])
        event = GM[f"event/{key}"]
        sources.append((chunk, event))
        for prop, value in ((RDF.type, E.RawEvent), (E.immutable, Literal(True)), (E.tenant, tenant),
                            (E.content, Literal(chunk.text)), (DCTERMS.source, source_url),
                            (DCTERMS.license, license_value), (DCTERMS.title, Literal(metadata.title)),
                            (DCTERMS.identifier, Literal(metadata.doc_id)),
                            (DCTERMS.format, Literal(metadata.format)), (PROV.generatedAtTime, Literal(stamp))):
            graph.add((event, prop, value))

    document_key = _digest([str(event) for _, event in sources])
    names = {entity["id"]: _display(entity) for entity in entities}
    demoted = 0
    for kind, facts in (("entity", entities), ("relation", relations), ("held", held)):
        for index, fact in enumerate(facts):
            node = GM[f"claim/{document_key}/{kind}/{index}-{_digest(fact)}"]
            if kind == "held":
                content = f"{fact['name']} ({fact['kind']}: {fact['type']})"
                if fact.get("detail") is not None:
                    content += " — " + json.dumps(fact["detail"], ensure_ascii=False, sort_keys=True)
                provenance = [fact["provenance"]] if fact.get("provenance") else []
            else:
                content = _statement(fact, kind, names)
                provenance = fact.get("provenance", [])
            segments = [result for i, prov in enumerate(provenance)
                        if (result := _add_segment(graph, URIRef(f"{node}/segment/{i}"),
                                                   sources, prov, metadata.format.lower())) is not None]
            verified = [(seg, event) for seg, event, grounded in segments if grounded]
            graph.add((node, E.tenant, tenant))
            graph.add((node, E.content, Literal(content)))
            if kind != "held" and verified:
                graph.add((node, RDF.type, E.Engram))
                graph.add((node, E.status, E.candidate))
                graph.add((node, E.strength, _strength(fact.get("confidence"))))
                for segment, event in verified:
                    graph.add((node, PROV.wasDerivedFrom, event))
                    graph.add((node, E.hasEvidenceSegment, segment))
                for segment, _, grounded in segments:
                    if not grounded:
                        graph.add((node, GM.unverifiedSegment, segment))
            else:
                graph.add((node, RDF.type, E.RejectedClaim))
                if kind == "held":
                    graph.add((node, GM.heldInputIndex, Literal(index)))
                    reason = _reason(graph, fact["reason"])
                else:
                    demoted += 1
                    reason = E.evidenceNotFound
                graph.add((node, E.rejectionReason, reason))
                for segment, _, _ in segments:
                    graph.add((node, E.citedSegment, segment))
    return graph, ConversionStats(len(held), demoted)
