"""Layer 01 — provenance and lineage tests.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

The point of these tests is the walk: given a number a model used, can we name
every step back to the provider's bytes, with the transform and its version at
each hop?
"""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "01_integrity" / "04_provenance_lineage"))

import apexpath

apexpath.bootstrap(ROOT)

from lineage import (
    KIND_PAYLOAD,
    KIND_POINT,
    KIND_RAW,
    KIND_SOURCE,
    KIND_VERDICT,
    LineageGraph,
    Node,
    build_graph,
    licence_violations,
    point_node_id,
    sha256_file,
    trace_report,
)

SOURCES = {
    "fred": {
        "source_id": "fred",
        "licence": "public_domain",
        "redistribution": "prohibited",
        "permitted_use": "internal_research",
        "publication_lag": "1d",
        "timezone": "America/Chicago",
    }
}

INDEX = [
    {
        "event_id": "e1",
        "source_id": "fred",
        "connector_id": "fred.rest.v1",
        "connector_version": "0.1.0",
        "path": "objects/fred/2026/12/11/e1.json",
        "bytes": 12,
        "payload_hash": "x",
        "provider_event_time": "2026-12-11",
        "received_at": "2026-12-12T18:00:00Z",
    }
]

VERDICTS = {
    "e1": {
        "record_id": "e1",
        "verdict": "warn",
        "score": 0.9,
        "ruleset": "macro.daily.v1",
        "ruleset_version": 1,
    }
}

POINTS = [
    {
        "dataset": "fred.DGS10",
        "provider_event_time": "2026-12-11",
        "known_at": "2026-12-12T00:00:00Z",
        "vintage": "2026-12-12",
        "value": 4.07,
        "event_id": "e1",
    }
]


class TestGraphBasics(unittest.TestCase):
    def setUp(self):
        self.graph = LineageGraph()
        self.graph.add_node(Node("a", KIND_SOURCE, "source a"))
        self.graph.add_node(Node("b", KIND_RAW, "raw b"))
        self.graph.add_node(Node("c", KIND_POINT, "point c"))
        self.graph.add_edge("a", "b", "acquire")
        self.graph.add_edge("b", "c", "expand")

    def test_trace_is_root_to_node(self):
        chain = self.graph.trace("c")
        self.assertEqual([n.node_id for n in chain], ["a", "b", "c"])

    def test_unknown_node_is_an_error_not_an_empty_answer(self):
        with self.assertRaises(KeyError):
            self.graph.trace("nope")

    def test_edge_to_unknown_node_is_refused(self):
        with self.assertRaises(KeyError):
            self.graph.add_edge("a", "ghost", "x")

    def test_edge_from_unknown_node_is_refused(self):
        with self.assertRaises(KeyError):
            self.graph.add_edge("ghost", "a", "x")

    def test_serialised_graph_keeps_transforms(self):
        doc = self.graph.to_dict()
        self.assertEqual(len(doc["nodes"]), 3)
        self.assertEqual(
            [(e["src"], e["dst"], e["transform"]) for e in doc["edges"]],
            [("a", "b", "acquire"), ("b", "c", "expand")],
        )


class TestLicencePropagation(unittest.TestCase):
    def _graph(self, parent_licence, child_licence):
        graph = LineageGraph()
        graph.add_node(Node("p", KIND_SOURCE, "p", {"licence": parent_licence}))
        graph.add_node(Node("c", KIND_POINT, "c", {"licence": child_licence}))
        graph.add_edge("p", "c", "expand")
        return graph

    def test_child_looser_than_parent_is_a_violation(self):
        problems = licence_violations(self._graph("internal_research", "redistributable"))
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["parent_licence"], "internal_research")

    def test_child_equal_is_fine(self):
        self.assertEqual(licence_violations(self._graph("cc_by", "cc_by")), [])

    def test_child_stricter_is_fine(self):
        self.assertEqual(
            licence_violations(self._graph("public_domain", "internal_research")), []
        )

    def test_missing_licence_is_skipped_not_guessed(self):
        self.assertEqual(licence_violations(self._graph(None, "redistributable")), [])


class TestBuildFromArtifacts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.landing = Path(self.tmp.name)
        raw = self.landing / "objects/fred/2026/12/11/e1.json"
        raw.parent.mkdir(parents=True)
        raw.write_bytes(b'{"a": 1}')
        self.raw = raw
        self.graph = build_graph(INDEX, VERDICTS, POINTS, SOURCES, self.landing)

    def test_the_whole_chain_exists(self):
        kinds = [n.kind for n in self.graph.trace(point_node_id("fred.DGS10", "2026-12-11"))]
        self.assertEqual(
            kinds, [KIND_SOURCE, KIND_RAW, KIND_PAYLOAD, KIND_VERDICT, KIND_POINT]
        )

    def test_trace_reports_the_actual_bytes_hash(self):
        report = trace_report(self.graph, point_node_id("fred.DGS10", "2026-12-11"))
        expected = hashlib.sha256(self.raw.read_bytes()).hexdigest()
        self.assertEqual(report["root_sha256"], expected)
        self.assertEqual(report["hops"], 5)

    def test_source_licence_reaches_the_point(self):
        node = self.graph.nodes[point_node_id("fred.DGS10", "2026-12-11")]
        self.assertEqual(node.meta["licence"], "public_domain")

    def test_no_licence_violation_on_a_clean_chain(self):
        self.assertEqual(licence_violations(self.graph), [])

    def test_verdict_is_recorded_with_its_ruleset_version(self):
        node = self.graph.nodes["verdict:e1"]
        self.assertEqual(node.meta["ruleset_version"], 1)
        self.assertEqual(node.meta["verdict"], "warn")

    def test_missing_raw_object_still_builds_with_index_hash(self):
        self.raw.unlink()
        graph = build_graph(INDEX, VERDICTS, POINTS, SOURCES, self.landing)
        node = graph.nodes["raw:e1"]
        self.assertEqual(node.meta["sha256"], "x")


class TestShaHelper(unittest.TestCase):
    def test_hash_matches_hashlib(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.bin"
            path.write_bytes(b"hello")
            self.assertEqual(sha256_file(path), hashlib.sha256(b"hello").hexdigest())


if __name__ == "__main__":
    unittest.main()
