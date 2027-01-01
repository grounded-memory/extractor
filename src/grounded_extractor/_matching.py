# SPDX-License-Identifier: Apache-2.0
# Adapted from Kairose-master/engram-ontology's check_evidence.py; see NOTICE.
from unicodedata import normalize as unicode_normalize

from rdflib import Namespace

E = Namespace("https://kairose-master.github.io/engram-ontology/ns#")
OA = Namespace("http://www.w3.org/ns/oa#")
PROV = Namespace("http://www.w3.org/ns/prov#")
GM = Namespace("https://grounded-memory.github.io/extractor/ns#")


def normalize(text):
    return " ".join(unicode_normalize("NFC", text).casefold().split())


def match_status(source, quote):
    if quote in source:
        return E.verbatim
    normalized_quote = normalize(quote)
    if normalized_quote and normalized_quote in normalize(source):
        return E.normalizedMatch
    return E.notFound
