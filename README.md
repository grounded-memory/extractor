# grounded-memory/extractor

Convert Ontology Anything `property_graph` v1.5 JSON and its source text to
Engram Ontology v0.2.0 Turtle. Kept facts need at least one verified quotation
to become candidate engrams. All held facts become rejected claims, including
duplicates and facts without a quotation.

## Install and run

Requires Python 3.10 or newer.

```sh
python -m pip install -e '.[test]'
python -m grounded_extractor convert extraction.json source.txt \
  --doc-id document-123 --tenant research \
  --source-url https://example.org/document-123 \
  --license https://creativecommons.org/licenses/by/4.0/ \
  --title 'Example document' --format markdown \
  --output document.ttl --stats document.stats.json
python -m grounded_extractor verify document.ttl another.ttl
python -m pytest
```

The source is UTF-8 converted text, not the original binary document. For
located sources, use `oa-convert input.pdf --jsonl > source.chunks.jsonl` and
pass that file as the source with `--format pdf`. Each text row becomes its own
immutable raw event; image rows have no text and are skipped. OA extraction
chunk IDs are not `oa-convert` row numbers. For ordinary `oa-convert` rows the
extractor chooses a source by compatible location and quote. Custom dumps may
supply explicit `chunk_id` and document-relative `char_start`. Quotes cannot span
raw events: use a single converted text file if cross-segment quotes are needed.

Verification compares the original quote first, then NFC, casefolding, and
whitespace normalization. It never strips punctuation. Offset selectors use
zero-based character offsets into the cited event (exclusive end) and are
emitted only when the supplied span matches exactly. Inferred Markdown/text
line numbers are relative to the cited event; an explicit input line wins.
Kept facts with no usable quote are counted as `demoted_unverified`. With mixed
provenance, only usable quotations support an engram; unsuccessful comparisons
remain available for audit and do not count as supporting evidence.

`convert` runs both verification checks on the serialized Turtle before writing
it. `verify` checks each file independently, emits JSON, and returns a nonzero
exit status if any file fails. Counts of `verbatim` and `normalizedMatch` cover
all segments, including those cited by rejected claims. `held_input_count`
counts rejected claims carrying the extractor's held-input marker, not all
rejections. The SHACL strength datatype is `xsd:decimal`, not `xsd:float`.

## Python API

```python
from grounded_extractor.converter import DocumentMetadata, convert
from grounded_extractor.verify import verify_graph

metadata = DocumentMetadata(
    doc_id="document-123", tenant="research",
    source_url="https://example.org/document-123", license="CC0",
    title="Example document", format="text",
)
graph, stats = convert(property_graph, source_text, metadata)
report = verify_graph(graph)
if report.ok:
    graph.serialize(destination="document.ttl", format="turtle")
```

Raw event IRIs are deterministic over document metadata, chunk order, location,
and exact text. The CLI uses the source file's UTC modification time as the
snapshot timestamp. For reproducible programmatic output, pass the original
snapshot time as `generated_at`.

## Licensing

Extractor code is Apache-2.0. The unchanged vendored Engram Ontology and SHACL
shapes are CC BY 4.0; the upstream evidence checker is Apache-2.0. See `NOTICE`
for attribution and the pinned revision. Validation uses the bundled assets
and does not fetch schemas or source documents over the network.
