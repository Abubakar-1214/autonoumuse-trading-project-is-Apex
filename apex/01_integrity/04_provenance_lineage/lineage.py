"""Provenance and lineage: every output can name its full ancestry.

Contract: apex/01_integrity/04_provenance_lineage/CONTEXT.md

The test of lineage is not "do we have a graph" but "pick a result and walk it
back to a provider's bytes". So the graph here records the real chain this
system produces:

    source -> raw object -> parsed payload -> verdict -> timeline -> as-of point

Licence travels down the same edges. A record whose source forbids
redistribution cannot have a descendant marked redistributable, and that is
checked mechanically rather than by convention.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Least permissive first. A child may never be looser than its parent.
LICENCE_RANK = {
    "prohibited": 0,
    "internal_research": 1,
    "cc_by": 2,
    "public_domain": 3,
    "redistributable": 4,
}

KIND_SOURCE = "source"
KIND_RAW = "raw_object"
KIND_PAYLOAD = "payload"
KIND_VERDICT = "verdict"
KIND_TIMELINE = "timeline"
KIND_POINT = "point"


@dataclass
class Node:
    node_id: str
    kind: str
    label: str
    meta: dict = field(default_factory=dict)

    def to_dict(self):
        return {"node_id": self.node_id, "kind": self.kind, "label": self.label,
                "meta": self.meta}


@dataclass
class Edge:
    src: str
    dst: str
    transform: str
    transform_version: str = "1"

    def to_dict(self):
        return {"src": self.src, "dst": self.dst, "transform": self.transform,
                "transform_version": self.transform_version}


class LineageGraph:
    def __init__(self):
        self.nodes = {}
        self.edges = []
        self._parents = {}
        self._children = {}

    def add_node(self, node):
        self.nodes[node.node_id] = node
        return node

    def add_edge(self, src, dst, transform, version="1"):
        if src not in self.nodes:
            raise KeyError(f"unknown parent node: {src}")
        if dst not in self.nodes:
            raise KeyError(f"unknown child node: {dst}")
        self.edges.append(Edge(src, dst, transform, version))
        self._parents.setdefault(dst, []).append(src)
        self._children.setdefault(src, []).append(dst)
        return self

    def parents(self, node_id):
        return list(self._parents.get(node_id, []))

    def trace(self, node_id):
        """Root-to-node chain. Raises if the node is unknown."""
        if node_id not in self.nodes:
            raise KeyError(f"unknown node: {node_id}")
        chain, seen = [], set()

        def walk(current):
            if current in seen:
                return
            seen.add(current)
            for parent in self.parents(current):
                walk(parent)
            chain.append(self.nodes[current])

        walk(node_id)
        return chain

    def to_dict(self):
        return {
            "generated_at": datetime.now(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "edges": [e.to_dict() for e in self.edges],
        }

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return path


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_node_id(source_id):
    return f"source:{source_id}"


def raw_node_id(event_id):
    return f"raw:{event_id}"


def payload_node_id(event_id):
    return f"payload:{event_id}"


def verdict_node_id(event_id):
    return f"verdict:{event_id}"


def point_node_id(dataset, observation_date):
    return f"point:{dataset}@{observation_date}"


def build_graph(index_metas, verdicts, points, sources, landing_root):
    """Assemble the chain from the artifacts that already exist on disk."""
    graph = LineageGraph()

    for source_id, source in sources.items():
        graph.add_node(
            Node(
                node_id=source_node_id(source_id),
                kind=KIND_SOURCE,
                label=f"{source_id} source record",
                meta={
                    "licence": source.get("licence"),
                    "redistribution": source.get("redistribution"),
                    "permitted_use": source.get("permitted_use"),
                    "publication_lag": source.get("publication_lag"),
                    "timezone": source.get("timezone"),
                },
            )
        )

    for meta in index_metas:
        event_id = meta["event_id"]
        source_id = meta["source_id"]
        source = sources.get(source_id, {})
        licence = source.get("licence")

        raw_path = Path(landing_root) / meta["path"]
        digest = sha256_file(raw_path) if raw_path.exists() else meta.get("payload_hash")
        graph.add_node(
            Node(
                node_id=raw_node_id(event_id),
                kind=KIND_RAW,
                label=meta["path"],
                meta={
                    "sha256": digest,
                    "bytes": meta.get("bytes"),
                    "provider_event_time": meta.get("provider_event_time"),
                    "received_at": meta.get("received_at"),
                    "licence": licence,
                },
            )
        )
        graph.add_edge(
            source_node_id(source_id), raw_node_id(event_id), "acquire", "0.1.0"
        )

        graph.add_node(
            Node(
                node_id=payload_node_id(event_id),
                kind=KIND_PAYLOAD,
                label=f"{meta.get('connector_id')} parse",
                meta={
                    "connector_id": meta.get("connector_id"),
                    "connector_version": meta.get("connector_version"),
                    "payload_hash": digest,
                    "licence": licence,
                },
            )
        )
        graph.add_edge(
            raw_node_id(event_id),
            payload_node_id(event_id),
            "parse",
            str(meta.get("connector_version") or "1"),
        )

        verdict = verdicts.get(event_id)
        if verdict:
            graph.add_node(
                Node(
                    node_id=verdict_node_id(event_id),
                    kind=KIND_VERDICT,
                    label=f"{verdict['verdict']} ({verdict['ruleset']})",
                    meta={
                        "verdict": verdict["verdict"],
                        "score": verdict["score"],
                        "ruleset": verdict["ruleset"],
                        "ruleset_version": verdict["ruleset_version"],
                        "licence": licence,
                    },
                )
            )
            graph.add_edge(
                payload_node_id(event_id),
                verdict_node_id(event_id),
                "validate",
                str(verdict["ruleset_version"]),
            )

    for point in points:
        node_id = point_node_id(point["dataset"], point["provider_event_time"])
        if node_id in graph.nodes:
            continue
        source_id = point["dataset"].split(".")[0]
        licence = sources.get(source_id, {}).get("licence")
        graph.add_node(
            Node(
                node_id=node_id,
                kind=KIND_POINT,
                label=f"{point['dataset']} {point['provider_event_time']}",
                meta={
                    "dataset": point["dataset"],
                    "value": point["value"],
                    "known_at": point["known_at"],
                    "vintage": point["vintage"],
                    "event_id": point["event_id"],
                    "licence": licence,
                },
            )
        )
        event_id = point["event_id"]
        if payload_node_id(event_id) in graph.nodes:
            graph.add_edge(
                payload_node_id(event_id), node_id, "expand_observations", "1"
            )
        if verdict_node_id(event_id) in graph.nodes:
            graph.add_edge(verdict_node_id(event_id), node_id, "gate_on_verdict", "1")

    return graph


def licence_violations(graph):
    """A child may never be looser than its parent. Returns every violation."""
    problems = []
    for edge in graph.edges:
        parent = graph.nodes[edge.src]
        child = graph.nodes[edge.dst]
        parent_licence = parent.meta.get("licence")
        child_licence = child.meta.get("licence")
        if parent_licence is None or child_licence is None:
            continue
        if LICENCE_RANK.get(child_licence, -1) > LICENCE_RANK.get(parent_licence, -1):
            problems.append(
                {
                    "edge": f"{edge.src} -> {edge.dst}",
                    "transform": edge.transform,
                    "parent_licence": parent_licence,
                    "child_licence": child_licence,
                }
            )
    return problems


def trace_report(graph, node_id):
    chain = graph.trace(node_id)
    return {
        "node": node_id,
        "hops": len(chain),
        "chain": [
            {"kind": n.kind, "id": n.node_id, "label": n.label} for n in chain
        ],
        "root_sha256": next(
            (n.meta.get("sha256") for n in chain if n.kind == KIND_RAW), None
        ),
        "transforms": [f"{n.kind}:{n.label}" for n in chain],
    }
