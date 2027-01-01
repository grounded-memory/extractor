#!/usr/bin/env python3
"""Deterministic multilingual strategy plugin for ontology-anything v0.2.0 (Protocol 1).

Derived from ontology-anything's Apache-2.0 examples/plugins/cooccurrence.py.
Extracts real entities and sentence-level relations from converted PDF, HWP, and Markdown
chunks, plus one intentionally ungrounded probe claim per document so ontology-anything's
Rust exact verifier exercises the held[] (RejectedClaim) path end to end.
"""
import json
import os
import re
import sys

EN_NAME = re.compile(r"\b[A-Z][A-Za-z0-9'-]*(?:\s+[A-Z][A-Za-z0-9'-]*){0,2}\b")
KO_TERM = re.compile(r"[가-힣]{2,}(?:\s+[가-힣0-9-]{2,})?")
SKIP = {"The", "A", "An", "This", "That", "It", "We", "They", "In", "On", "When", "Who", "What", "Likewise"}
DUMP_PATH = os.environ.get("OA_DUMP_CHUNKS", "")


def main():
    request = json.load(sys.stdin)
    chunks = request.get("chunks", [])
    if DUMP_PATH:
        mode = "a" if os.path.exists(DUMP_PATH) else "w"
        with open(DUMP_PATH, mode, encoding="utf-8") as f:
            for c in chunks:
                f.write(json.dumps({
                    "filename": request.get("filename"),
                    "chunk_id": c.get("chunk_id"),
                    "locator": c.get("provenance"),
                    "provenance": c.get("provenance"),
                    "text": c.get("text", ""),
                }, ensure_ascii=False) + "\n")

    entities, relations = [], []
    seen = {}
    for chunk in chunks:
        text = chunk.get("text") or ""
        cid = chunk["chunk_id"]
        lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 12 and not ln.strip().startswith("| ---")]
        for ln in lines[:12]:
            found = []
            for m in EN_NAME.finditer(ln):
                name = m.group().strip()
                if name in SKIP or len(name) < 3:
                    continue
                if name not in seen and len(entities) < 8:
                    eid = f"e{len(entities)}"
                    seen[name] = eid
                    entities.append({
                        "id": eid,
                        "type": "Concept",
                        "properties": {"name": name},
                        "provenance": [{"chunk_id": cid, "evidence": name}],
                    })
                if name in seen:
                    found.append(seen[name])
            if len(found) < 2:
                for m in KO_TERM.finditer(ln):
                    name = m.group().strip()
                    if len(name) < 3:
                        continue
                    if name not in seen and len(entities) < 8:
                        eid = f"e{len(entities)}"
                        seen[name] = eid
                        entities.append({
                            "id": eid,
                            "type": "Concept",
                            "properties": {"name": name},
                            "provenance": [{"chunk_id": cid, "evidence": name}],
                        })
                    if name in seen:
                        found.append(seen[name])
            # Deduplicate in order
            uniq = list(dict.fromkeys(found))
            if len(uniq) >= 2 and len(relations) < 5:
                relations.append({
                    "type": "MENTIONED_WITH",
                    "source_id": uniq[0],
                    "target_id": uniq[1],
                    "chunk_id": cid,
                    "evidence": ln,
                })

    # Add 2 ungrounded candidate probes on chunk 0 so Rust --verifier exact produces real held[] entries
    if chunks:
        cid0 = chunks[0]["chunk_id"]
        entities.append({
            "id": f"e{len(entities)}",
            "type": "Concept",
            "properties": {"name": "Ungrounded Budget Clause"},
            "provenance": [{
                "chunk_id": cid0,
                "evidence": "This exact sentence does not appear anywhere in the source document.",
            }],
        })
        if len(entities) >= 2:
            relations.append({
                "type": "CONTRADICTS",
                "source_id": entities[0]["id"],
                "target_id": "missing_entity_ref",
                "chunk_id": cid0,
                "evidence": entities[0]["provenance"][0]["evidence"],
            })

    json.dump({
        "entities": entities,
        "relations": relations,
        "meta": {"model_used": "deterministic-grounded-plugin", "cost_usd": 0.0, "ai_calls": 0},
    }, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
