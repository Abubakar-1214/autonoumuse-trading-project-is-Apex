"""Tests for 09_learning_eval/09_knowledge_base.

Sab se ahem baatein:

    * claim_id deterministic (normalised statement + entity); same input -> same id
    * evidence grade: no source -> ungraded + hypothesis; research note caps at
      literature + hypothesis; on-disk record -> observed + fact; only a
      validation record with verdict 'validated' can reach validated
    * immutable: existing claim never overwritten; correction is a new claim with supersedes
    * contradiction: same topic/entity + opposite stance -> both linked + open
      contradiction record, never silently resolved
    * retrieval filters valid_as_of <= as_of and carries provenance
    * real capture: 33 validation records (0 validated), calibration, cost, empty
      library, 33 hypotheses, 33 experiments + 2 episodes, 5 literature claims
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

APEX = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "09_learning_eval" / "09_knowledge_base"))

from records import (  # noqa: E402
    KNOWLEDGE_CLAIM,
    KNOWLEDGE_CONTRADICTION,
    KNOWLEDGE_ENTITY,
    KNOWLEDGE_INDEX,
    SCHEMAS,
    validate,
)
from knowledge_base import (  # noqa: E402
    KnowledgeError,
    build_calibration_claim,
    build_claim,
    build_cost_claim,
    build_derived_claims,
    build_entities,
    build_experiment_state_claim,
    build_feed_claims,
    build_hypothesis_registry_claim,
    build_index,
    build_literature_claims,
    build_source,
    build_strategy_library_claim,
    build_validation_claim,
    check_claim_conflicts,
    contradiction_links,
    detect_contradictions,
    grade_sources,
    load_claims,
    load_contradictions,
    load_entities,
    make_claim_id,
    make_contradiction_id,
    make_entity_id,
    parse_claim_feed,
    record_claim,
    record_contradiction,
    retrieve,
    retrieve_store,
    same_claim_content,
    write_immutable,
)

RUN_TOOL = APEX / "_tools" / "run_knowledge_base.py"
DAY = "2026-12-29"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_feed(tmp, items, name="feed.json"):
    path = Path(tmp) / name
    path.write_text(json.dumps(items), encoding="utf-8")
    return path


def run_tool(*args):
    return subprocess.run(
        [sys.executable, str(RUN_TOOL), *args],
        cwd=str(APEX),
        capture_output=True,
        text=True,
    )


class IdentityTests(unittest.TestCase):
    def test_claim_id_deterministic_and_normalised(self):
        entity = make_entity_id("finding", "validation_state")
        first = make_claim_id("  33 records exist. ", [entity])
        second = make_claim_id("33   records EXIST.", [entity])
        self.assertEqual(first, second)
        self.assertTrue(first.startswith("clm-"))

    def test_claim_id_changes_with_statement_or_entity(self):
        a = make_entity_id("finding", "x")
        b = make_entity_id("finding", "y")
        self.assertNotEqual(make_claim_id("same", [a]), make_claim_id("different", [a]))
        self.assertNotEqual(make_claim_id("same", [a]), make_claim_id("same", [b]))

    def test_entity_id_deterministic(self):
        self.assertEqual(make_entity_id("instrument", "EURUSD"), make_entity_id("instrument", "eurusd"))
        self.assertNotEqual(make_entity_id("instrument", "EURUSD"), make_entity_id("finding", "EURUSD"))

    def test_contradiction_id_order_independent(self):
        self.assertEqual(make_contradiction_id("clm-a", "clm-b", "t"), make_contradiction_id("clm-b", "clm-a", "t"))

    def test_schemas_registered(self):
        for schema in (KNOWLEDGE_CLAIM, KNOWLEDGE_ENTITY, KNOWLEDGE_INDEX, KNOWLEDGE_CONTRADICTION):
            self.assertIn(schema, SCHEMAS)


class EvidenceGradeTests(unittest.TestCase):
    def test_no_source_is_ungraded_and_hypothesis(self):
        claim = build_claim(
            "An unsupported assertion.",
            [("finding", "unsupported")],
            [],
            "2026-12-29",
            root=APEX,
            evidence_grade="validated",
            status="fact",
        )
        self.assertEqual(claim["evidence_grade"], "ungraded")
        self.assertEqual(claim["status"], "hypothesis")
        self.assertIn("grade_clamped", claim["limits"])
        self.assertIn("status_clamped", claim["limits"])
        validate(claim)

    def test_missing_source_path_stays_ungraded(self):
        source = build_source(APEX, "07_strategy/does/not/exist.json")
        self.assertFalse(source["exists"])
        self.assertIsNone(source["digest"])
        self.assertEqual(source["kind"], "missing")
        self.assertEqual(grade_sources(APEX, [source]), "ungraded")

    def test_literature_source_caps_at_literature_and_hypothesis(self):
        source = build_source(APEX, "../notion_research/layer09.md")
        self.assertTrue(source["exists"])
        self.assertEqual(source["kind"], "literature")
        self.assertEqual(grade_sources(APEX, [source]), "literature")
        claim = build_claim(
            "Unsupported claims must not become facts.",
            [("finding", "evidence_control")],
            [source],
            "2026-12-29",
            root=APEX,
            evidence_grade="validated",
            status="fact",
        )
        self.assertEqual(claim["evidence_grade"], "literature")
        self.assertEqual(claim["status"], "hypothesis")

    def test_record_source_allows_observed_fact(self):
        path = APEX / "07_strategy" / "06_cost_model" / "cost" / "EURUSD" / "2026-12-20.json"
        source = build_source(APEX, path)
        self.assertEqual(source["kind"], "record")
        self.assertEqual(grade_sources(APEX, [source]), "observed")
        claim = build_claim(
            "EURUSD cost record exists.",
            [("instrument", "EURUSD")],
            [source],
            "2026-12-20",
            root=APEX,
            status="fact",
        )
        self.assertEqual(claim["evidence_grade"], "observed")
        self.assertEqual(claim["status"], "fact")
        self.assertEqual(claim["sources"][0]["digest"], source["digest"])
        validate(claim)

    def test_validation_source_cap_depends_on_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "07_strategy" / "02_research_protocol" / "validation" / "hyp" / "2026-12-20.json"
            folder.parent.mkdir(parents=True)
            folder.write_text(json.dumps({"hypothesis_id": "hyp", "verdict": "rejected"}), encoding="utf-8")
            source = build_source(root, folder)
            self.assertEqual(source["kind"], "validation")
            self.assertEqual(grade_sources(root, [source]), "observed")
            folder.write_text(json.dumps({"hypothesis_id": "hyp", "verdict": "validated"}), encoding="utf-8")
            source = build_source(root, folder)
            self.assertEqual(grade_sources(root, [source]), "validated")

    def test_invalid_entity_kind_or_empty_statement_rejected(self):
        source = build_source(APEX, "../notion_research/layer09.md")
        with self.assertRaises(KnowledgeError):
            build_claim("", [("finding", "x")], [source], "2026-12-29", root=APEX)
        with self.assertRaises(KnowledgeError):
            build_claim("x", [("bogus", "x")], [source], "2026-12-29", root=APEX)
        with self.assertRaises(KnowledgeError):
            build_claim("x", [], [source], "2026-12-29", root=APEX)


class DerivedClaimTests(unittest.TestCase):
    def test_validation_claim_real_capture(self):
        claim = build_validation_claim(APEX, DAY)
        self.assertIsNotNone(claim)
        self.assertEqual(claim["evidence_grade"], "observed")
        self.assertEqual(claim["status"], "fact")
        self.assertIn("33 hypothesis validation records", claim["statement"])
        self.assertIn("0 validated", claim["statement"])
        self.assertIn("8 rejected", claim["statement"])
        self.assertIn("10 thin", claim["statement"])
        self.assertIn("15 unavailable", claim["statement"])
        self.assertEqual(len(claim["sources"]), 33)
        self.assertTrue(all(source["exists"] and source["digest"] for source in claim["sources"]))
        names = {ref["name"] for ref in claim["entity_refs"]}
        self.assertIn("validation_state", names)
        self.assertIn("EURUSD", names)

    def test_validation_claim_none_before_sources(self):
        self.assertIsNone(build_validation_claim(APEX, "2020-01-01"))

    def test_calibration_claim_real_numbers(self):
        pair_dir = APEX / "06_forecasting" / "09_calibration" / "forecast" / "EURUSD"
        claim = build_calibration_claim(APEX, pair_dir, DAY)
        self.assertEqual(claim["evidence_grade"], "observed")
        self.assertIn("EURUSD calibration Brier skill", claim["statement"])
        self.assertIn("-0.0144 (1w)", claim["statement"])
        self.assertIn("-0.0631 (1m)", claim["statement"])
        self.assertIn("-0.1527 (3m)", claim["statement"])
        self.assertEqual(claim["valid_as_of"], "2026-12-20")

    def test_cost_claim_real_numbers(self):
        instrument_dir = APEX / "07_strategy" / "06_cost_model" / "cost" / "EURUSD"
        claim = build_cost_claim(APEX, instrument_dir, DAY)
        self.assertEqual(claim["evidence_grade"], "observed")
        self.assertIn("round-trip cost excluding carry is 2.0 bps", claim["statement"])
        self.assertIn("min edge 2.5 bps", claim["statement"])

    def test_hypothesis_registry_claim(self):
        claim = build_hypothesis_registry_claim(APEX, DAY)
        self.assertIn("33 hypotheses", claim["statement"])
        self.assertIn("0 validated", claim["statement"])
        self.assertIn("26 proposed", claim["statement"])
        self.assertIn("blocked", claim["statement"])

    def test_strategy_library_claim_is_empty(self):
        claim = build_strategy_library_claim(APEX, DAY)
        self.assertIn("empty: 0 strategy specs", claim["statement"])
        self.assertEqual(claim["evidence_grade"], "observed")

    def test_experiment_state_claim(self):
        claim = build_experiment_state_claim(APEX, DAY)
        self.assertIn("33 experiments and 2 episodes", claim["statement"])
        self.assertIn("17 records have no recorded outcome", claim["statement"])

    def test_literature_claims_capped_at_literature(self):
        claims = build_literature_claims(APEX, DAY)
        self.assertEqual(len(claims), 5)
        for claim in claims:
            self.assertEqual(claim["evidence_grade"], "literature")
            self.assertEqual(claim["status"], "hypothesis")
            self.assertTrue(all(source["kind"] == "literature" for source in claim["sources"]))
            self.assertTrue(all(source["exists"] for source in claim["sources"]))

    def test_no_validated_claim_from_real_data(self):
        claims = build_derived_claims(APEX, DAY) + build_literature_claims(APEX, DAY)
        self.assertGreaterEqual(len(claims), 13)
        self.assertEqual([claim for claim in claims if claim["evidence_grade"] == "validated"], [])
        self.assertTrue(any(claim["evidence_grade"] == "observed" for claim in claims))
        self.assertTrue(any(claim["evidence_grade"] == "literature" for claim in claims))

    def test_future_dated_indexes_are_skipped(self):
        self.assertIsNone(build_hypothesis_registry_claim(APEX, "2026-12-01"))
        self.assertIsNone(build_strategy_library_claim(APEX, "2026-12-01"))
        self.assertIsNone(build_experiment_state_claim(APEX, "2026-12-01"))


class FeedTests(unittest.TestCase):
    def test_feed_claim_with_literature_source_cannot_be_fact(self):
        items = [
            {
                "statement": "Momentum persists in FX pairs per the research note.",
                "entities": ["mechanism:momentum_persistence"],
                "sources": ["../notion_research/layer09.md"],
                "valid_as_of": "2026-12-29",
                "evidence_grade": "validated",
                "status": "fact",
            }
        ]
        claim = build_feed_claims(items, APEX, DAY)[0]
        self.assertEqual(claim["evidence_grade"], "literature")
        self.assertEqual(claim["status"], "hypothesis")

    def test_feed_claim_without_source_is_ungraded(self):
        items = [
            {
                "statement": "Gold tends to rise when real yields fall.",
                "entities": ["instrument:XAUUSD", "mechanism:real_yield"],
            }
        ]
        claim = build_feed_claims(items, APEX, DAY)[0]
        self.assertEqual(claim["evidence_grade"], "ungraded")
        self.assertEqual(claim["status"], "hypothesis")
        self.assertEqual(claim["valid_as_of"], DAY)

    def test_feed_invalid_items_raise(self):
        bad_items = [
            [{"entities": ["finding:x"]}],
            [{"statement": "x", "entities": []}],
            [{"statement": "x", "entities": ["finding:x"], "sources": "not-a-list"}],
            [{"statement": "x", "entities": ["finding:x"], "stance": "maybe"}],
        ]
        for items in bad_items:
            with self.assertRaises(KnowledgeError):
                build_feed_claims(items, APEX, DAY)

    def test_parse_feed_accepts_json_array_and_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            array_path = write_feed(tmp, [{"statement": "a"}])
            self.assertEqual(len(parse_claim_feed(array_path)), 1)
            jsonl = Path(tmp) / "feed.jsonl"
            jsonl.write_text(json.dumps({"statement": "a"}) + "\n" + json.dumps({"statement": "b"}) + "\n", encoding="utf-8")
            self.assertEqual(len(parse_claim_feed(jsonl)), 2)
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(KnowledgeError):
                parse_claim_feed(bad)


class ContradictionTests(unittest.TestCase):
    def test_opposite_stance_on_same_topic_and_entity_is_a_contradiction(self):
        a = build_claim(
            "Carry premium gives a positive edge.",
            [("mechanism", "carry_premium"), ("instrument", "EURUSD")],
            [],
            "2026-12-29",
            root=APEX,
            topic="carry_edge",
            stance="affirm",
        )
        b = build_claim(
            "Carry premium does not give a positive edge.",
            [("mechanism", "carry_premium"), ("instrument", "EURUSD")],
            [],
            "2026-12-29",
            root=APEX,
            topic="carry_edge",
            stance="deny",
        )
        contradictions = detect_contradictions([a, b])
        self.assertEqual(len(contradictions), 1)
        con = contradictions[0]
        self.assertEqual(con["status"], "open")
        self.assertIsNone(con["resolution"])
        self.assertEqual(con["topic"], "carry_edge")
        self.assertEqual({con["claim_a"], con["claim_b"]}, {a["claim_id"], b["claim_id"]})
        self.assertIsNotNone(con["entity"])
        links = contradiction_links(contradictions)
        self.assertEqual(links[a["claim_id"]], [con["contradiction_id"]])
        self.assertEqual(links[b["claim_id"]], [con["contradiction_id"]])

    def test_same_stance_or_different_topic_is_not_a_contradiction(self):
        a = build_claim("A", [("finding", "x")], [], "2026-12-29", root=APEX, topic="t1", stance="affirm")
        b = build_claim("B", [("finding", "x")], [], "2026-12-29", root=APEX, topic="t1", stance="affirm")
        c = build_claim("C", [("finding", "x")], [], "2026-12-29", root=APEX, topic="t2", stance="deny")
        self.assertEqual(detect_contradictions([a, b, c]), [])

    def test_opposite_stance_without_shared_entity_is_not_a_contradiction(self):
        a = build_claim("A", [("finding", "x")], [], "2026-12-29", root=APEX, topic="t", stance="affirm")
        b = build_claim("B", [("finding", "y")], [], "2026-12-29", root=APEX, topic="t", stance="deny")
        self.assertEqual(detect_contradictions([a, b]), [])

    def test_run_tool_records_open_contradiction(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kb"
            feed = write_feed(
                tmp,
                [
                    {
                        "statement": "Carry premium gives a positive edge on EURUSD.",
                        "entities": ["mechanism:carry_premium", "instrument:EURUSD"],
                        "topic": "carry_edge",
                        "stance": "affirm",
                    },
                    {
                        "statement": "Carry premium does not give a positive edge on EURUSD.",
                        "entities": ["mechanism:carry_premium", "instrument:EURUSD"],
                        "topic": "carry_edge",
                        "stance": "deny",
                    },
                ],
            )
            proc = run_tool("--date", DAY, "--out-dir", str(out), "--claims", str(feed))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("+1 written", proc.stdout)
            self.assertIn("open contradictions: 1", proc.stdout)
            index = read_json(out / "index.json")
            self.assertEqual(index["counts"]["contradictions"]["open"], 1)
            self.assertEqual(len(index["contradictions"]), 1)
            con_id = index["contradictions"][0]["contradiction_id"]
            self.assertEqual(index["contradictions"][0]["status"], "open")
            for row in index["claims"]:
                if row["topic"] == "carry_edge":
                    self.assertEqual(row["contradictions"], [con_id])
            stored = load_contradictions(out / "contradictions")
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0]["status"], "open")
            self.assertIsNone(stored[0]["resolution"])

            second = run_tool("--date", DAY, "--out-dir", str(out), "--claims", str(feed))
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertIn("+0 written", second.stdout)
            self.assertIn("open contradictions: 1", second.stdout)


class RetrievalTests(unittest.TestCase):
    def test_as_of_filter_excludes_future_claims(self):
        claims = build_derived_claims(APEX, DAY) + build_literature_claims(APEX, DAY)
        before = retrieve(claims, "calibration", as_of="2026-12-19")
        self.assertEqual(before["count"], 0)
        at = retrieve(claims, "calibration", as_of="2026-12-20")
        self.assertEqual(at["count"], 2)
        self.assertTrue(all(row["valid_as_of"] <= "2026-12-20" for row in at["results"]))

    def test_query_matches_entity_and_statement_with_provenance(self):
        claims = build_derived_claims(APEX, DAY)
        result = retrieve(claims, "EURUSD cost", as_of=DAY)
        self.assertGreaterEqual(result["count"], 1)
        row = result["results"][0]
        self.assertEqual(row["evidence_grade"], "observed")
        self.assertTrue(row["sources"])
        self.assertTrue(row["sources"][0]["digest"])
        self.assertIn("EURUSD", row["entities"])

    def test_empty_query_raises(self):
        with self.assertRaises(KnowledgeError):
            retrieve([], "   ")

    def test_retrieve_store_with_contradiction_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kb"
            feed = write_feed(
                tmp,
                [
                    {
                        "statement": "Carry premium gives a positive edge on EURUSD.",
                        "entities": ["mechanism:carry_premium", "instrument:EURUSD"],
                        "topic": "carry_edge",
                        "stance": "affirm",
                    },
                    {
                        "statement": "Carry premium does not give a positive edge on EURUSD.",
                        "entities": ["mechanism:carry_premium", "instrument:EURUSD"],
                        "topic": "carry_edge",
                        "stance": "deny",
                    },
                ],
            )
            proc = run_tool("--date", DAY, "--out-dir", str(out), "--claims", str(feed))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            result = retrieve_store(out, "carry premium", as_of=DAY)
            self.assertEqual(result["count"], 2)
            for row in result["results"]:
                self.assertEqual(len(row["contradictions"]), 1)

            proc = run_tool("--date", DAY, "--out-dir", str(out), "--query", "calibration", "--as-of", "2026-12-20")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("retrieve: 'calibration' as_of 2026-12-20 | 2 match(es)", proc.stdout)


class StoreTests(unittest.TestCase):
    def test_write_immutable_and_dedupe(self):
        claim = build_claim("A stable claim.", [("finding", "x")], [], "2026-12-29", root=APEX)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "claims"
            self.assertEqual(record_claim(folder, claim), "written")
            self.assertEqual(record_claim(folder, claim), "duplicate")
            self.assertEqual(len(load_claims(folder)), 1)

    def test_conflicting_claim_is_refused_and_file_kept(self):
        claim = build_claim("A stable claim.", [("finding", "x")], [], "2026-12-29", root=APEX)
        altered = dict(claim)
        altered["statement"] = "A different claim with the same id."
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "claims"
            record_claim(folder, claim)
            with self.assertRaises(KnowledgeError):
                write_immutable(folder / f"{claim['claim_id']}.json", altered, compare=same_claim_content)
            kept = read_json(folder / f"{claim['claim_id']}.json")
            self.assertEqual(kept["statement"], "A stable claim.")
            self.assertEqual(
                check_claim_conflicts(folder, [altered]),
                [f"{claim['claim_id']}.json: immutable claim exists with different content"],
            )

    def test_load_claims_rejects_bad_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "claims"
            folder.mkdir()
            (folder / "clm-bad.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(KnowledgeError):
                load_claims(folder)
            (folder / "clm-bad.json").write_text(json.dumps({"schema": "apex.other/v1"}), encoding="utf-8")
            with self.assertRaises(KnowledgeError):
                load_claims(folder)

    def test_supersedes_keeps_old_claim_and_index_maps_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kb"
            first = run_tool("--date", DAY, "--out-dir", str(out))
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            index = read_json(out / "index.json")
            old_row = next(row for row in index["claims"] if "strategy library" in row["statement"])
            old_claim_id = old_row["claim_id"]
            old_file = read_json(out / "claims" / f"{old_claim_id}.json")

            feed = write_feed(
                tmp,
                [
                    {
                        "statement": "The strategy library has zero strategy specs (restated).",
                        "entities": ["finding:strategy_library_state"],
                        "sources": ["07_strategy/04_strategy_library/library/index.json"],
                        "valid_as_of": "2026-12-24",
                        "topic": "strategy_library_state",
                        "stance": "affirm",
                        "supersedes": old_claim_id,
                    }
                ],
            )
            second = run_tool("--date", DAY, "--out-dir", str(out), "--claims", str(feed))
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            index = read_json(out / "index.json")
            old_row = next(row for row in index["claims"] if row["claim_id"] == old_claim_id)
            self.assertIsNotNone(old_row["superseded_by"])
            new_row = next(row for row in index["claims"] if row["claim_id"] == old_row["superseded_by"])
            self.assertEqual(new_row["supersedes"], old_claim_id)
            self.assertEqual(read_json(out / "claims" / f"{old_claim_id}.json"), old_file)

    def test_unknown_supersedes_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kb"
            feed = write_feed(
                tmp,
                [
                    {
                        "statement": "A claim that supersedes nothing real.",
                        "entities": ["finding:x"],
                        "supersedes": "clm-doesnotexist",
                    }
                ],
            )
            proc = run_tool("--date", DAY, "--out-dir", str(out), "--claims", str(feed))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertFalse((out / "claims").exists())

    def test_entities_and_related_links(self):
        claims = build_derived_claims(APEX, DAY) + build_literature_claims(APEX, DAY)
        entities = build_entities(claims)
        by_name = {(entity["kind"], entity["name"]): entity for entity in entities}
        eurusd = by_name[("instrument", "EURUSD")]
        self.assertTrue(eurusd["claims"])
        related_names = {item["name"] for item in eurusd["related"]}
        self.assertIn("calibration_skill", related_names)
        self.assertIn("cost_model", related_names)
        self.assertEqual(len(entities), len(claims))
        for entity in entities:
            validate(entity)

    def test_index_counts_and_status(self):
        claims = build_derived_claims(APEX, DAY) + build_literature_claims(APEX, DAY)
        entities = build_entities(claims)
        contradictions = detect_contradictions(claims)
        index = build_index(DAY, claims, entities, contradictions)
        self.assertEqual(index["status"], "indexed")
        self.assertEqual(index["counts"]["claims"], len(claims))
        self.assertEqual(index["counts"]["by_grade"], {"literature": 5, "observed": 8})
        self.assertEqual(index["counts"]["by_status"], {"fact": 8, "hypothesis": 5})
        self.assertEqual(index["counts"]["contradictions"], {"open": 0, "resolved": 0})
        empty = build_index(DAY, [], [], [])
        self.assertEqual(empty["status"], "empty")


class RunToolTests(unittest.TestCase):
    def test_real_capture_and_idempotent_second_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kb"
            proc = run_tool("--date", DAY, "--out-dir", str(out))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("claims: +13 written | 0 duplicate(s) skipped", proc.stdout)
            self.assertIn("grades: literature=5 observed=8", proc.stdout)
            self.assertIn("statuses: fact=8 hypothesis=5", proc.stdout)
            index = read_json(out / "index.json")
            self.assertEqual(index["schema"], KNOWLEDGE_INDEX)
            self.assertEqual(index["status"], "indexed")
            self.assertEqual(index["counts"]["claims"], 13)
            self.assertEqual(index["counts"]["entities"], 13)
            self.assertEqual(index["counts"]["by_grade"].get("validated", 0), 0)
            self.assertEqual(len(load_claims(out / "claims")), 13)
            self.assertEqual(len(load_entities(out / "entities")), 13)

            second = run_tool("--date", DAY, "--out-dir", str(out))
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertIn("claims: +0 written | 13 duplicate(s) skipped", second.stdout)

    def test_date_before_sources_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kb"
            proc = run_tool("--date", "2020-01-01", "--out-dir", str(out))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("claims: +0 written", proc.stdout)
            index = read_json(out / "index.json")
            self.assertEqual(index["status"], "empty")
            self.assertEqual(index["counts"]["claims"], 0)

    def test_conflict_exits_1_and_keeps_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kb"
            first = run_tool("--date", DAY, "--out-dir", str(out))
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            old_row = next(row for row in read_json(out / "index.json")["claims"] if "validation records" in row["statement"])
            path = out / "claims" / f"{old_row['claim_id']}.json"
            altered = read_json(path)
            altered["statement"] = "Tampered statement with the same claim id."
            path.write_text(json.dumps(altered, indent=2), encoding="utf-8")
            proc = run_tool("--date", DAY, "--out-dir", str(out))
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("immutable claim", proc.stdout)
            kept = read_json(path)
            self.assertEqual(kept["statement"], "Tampered statement with the same claim id.")

    def test_bad_feed_exits_2_nothing_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kb"
            feed = Path(tmp) / "bad.json"
            feed.write_text("{not json", encoding="utf-8")
            proc = run_tool("--date", DAY, "--out-dir", str(out), "--claims", str(feed))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertFalse((out / "claims").exists())
            feed.write_text(json.dumps([{"statement": "missing entities"}]), encoding="utf-8")
            proc = run_tool("--date", DAY, "--out-dir", str(out), "--claims", str(feed))
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertFalse((out / "claims").exists())

    def test_query_cli_with_grade_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "kb"
            proc = run_tool(
                "--date",
                DAY,
                "--out-dir",
                str(out),
                "--query",
                "evidence grade",
                "--grade",
                "literature",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("1 match(es)", proc.stdout)
            self.assertIn("[literature/hypothesis]", proc.stdout)


if __name__ == "__main__":
    unittest.main()
