# Stage 1 Public Sample Documents

All sample documents below are public, redistributable files with verified open licenses.
None come from private user materials.

| Sample | Format | Source URL | License | Retrieved (KST) |
| --- | --- | --- | --- | --- |
| `samples/sample-contracts.pdf` | PDF (2 pages) | https://github.com/grounded-memory/ontology-anything/blob/main/tests/fixtures/field/span.pdf | Apache-2.0 | 2027-01-01 |
| `samples/sample-noori.hwp` | HWP 5.0 | https://github.com/ohah/hwpjs/blob/main/apps/docs/docs/public/demo/noori.hwp | MIT | 2027-01-01 |
| `samples/sample-lecture.md` | Markdown (lecture notes) | https://github.com/bohr109/cs329z-learning-notes/blob/main/concepts/agent-communication-and-delegation.md | CC-BY-4.0 | 2027-01-01 |

## Extraction Method

- Preprocessed and verified with the official `ontology-anything` `v0.2.0` release binary (`--verifier exact -f property_graph`).
- Local Ollama (`qwen2.5:3b` on CPU) timed out alongside the TrustGraph 3.2.5 Docker stack, so candidate facts were produced through `examples/grounded_plugin.py` (a Protocol 1 strategy plugin derived from `ontology-anything`'s Apache-2.0 `examples/plugins/cooccurrence.py`) and checked by `ontology-anything`'s Rust `exact` verifier.
- Each document includes two intentionally ungrounded candidate probes so `ontology-anything`'s verifier exercises `held[]` (`evidence_not_found` and `schema_violation`) end to end.
- Converted to Engram Ontology v0.2.0 Turtle (`examples/rdf/*.ttl`) with `python -m grounded_extractor convert` and re-checked with both `python -m grounded_extractor verify` and `python -m engram_ontology check-evidence --strict-missing`.

