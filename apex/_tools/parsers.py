"""Parser registry: raw bytes -> payload, keyed by connector_id.

Raw objects are stored exactly as the provider sent them, so any consumer that
needs the decoded shape has to decode it the same way the connector did. This
registry keeps that mapping in one place instead of letting each layer invent
its own json.loads.

A connector version bump changes the payload shape, so the key is the full
connector_id and the caller should pass connector_version through when it
matters.
"""

import json

import apexpath

APEX = apexpath.bootstrap()

from fred import FredConnector
from ecb import EcbConnector


def _fred_parse(raw, meta):
    connector = FredConnector(meta.get("instrument_id") or "UNKNOWN")
    return connector.parse(raw)


def _ecb_parse(raw, meta):
    connector = EcbConnector(instrument=meta.get("instrument_id") or "EURUSD")
    return connector.parse(raw)


PARSERS = {
    "fred.rest.v1": _fred_parse,
    "ecb.sdmx.v1": _ecb_parse,
}


def parse_raw(raw, meta):
    """Decode one raw object. Unknown connectors fall back to plain JSON."""
    connector_id = meta.get("connector_id")
    parser = PARSERS.get(connector_id)
    if parser is None:
        doc = json.loads(raw.decode("utf-8"))
        doc.setdefault("_unparsed_connector", connector_id)
        return doc
    return parser(raw, meta)
