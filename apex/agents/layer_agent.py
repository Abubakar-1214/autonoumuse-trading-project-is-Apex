"""Generic per-layer Agno agent engine — one agent per APEX layer.

Contract: apex/agents/LAYER_AGENTS.md
Specs:    apex/agents/layer_specs.py

A layer agent takes the layer's inputs (reads), calls that layer's deterministic
component tools (the `_tools/run_*.py` entry points), and writes one structured
record in the layer's write path:

    <layer_slug>/agent/report/<as_of>.json        apex.layer.agent_report/v1

The AI judgment is advisory: the deterministic verdict rule is pinned by
guardrails, every directly-observed finding must cite a record path + field +
value that exists in the deterministic output, and `unavailable` stays
unavailable. Dry-run is the default (no network): the same schema is filled by
the deterministic builder from the same tool outputs.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Literal

AGENTS_DIR = Path(__file__).resolve().parent
APEX_ROOT = AGENTS_DIR.parent
for _rel in ("_shared", "agents"):
    _path = str(APEX_ROOT / _rel)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from pydantic import BaseModel, Field, field_validator  # noqa: E402

from layer_specs import PAIRS, LayerSpec, spec_for  # noqa: E402
from records import LAYER_AGENT_REPORT, publish_one, stamp, validate  # noqa: E402
from runtime import agno_available, live_model_id  # noqa: E402

EvidenceTier = Literal["directly_observed", "inferred_from_proxy", "narrative_only"]
LayerStatus = Literal["complete", "partial", "unavailable", "blocked"]


class LayerFinding(BaseModel):
    """Ek claim jo ek deterministic record field se aata hai."""

    claim: str = Field(min_length=1)
    evidence_tier: EvidenceTier
    source: str = Field(min_length=1)
    field: str | None = None
    value: float | int | str | bool | list | dict | None = None


class LayerAgentOutput(BaseModel):
    """Structured output the layer agent returns (also the Agno output_schema)."""

    layer: str
    as_of: str
    status: LayerStatus
    headline: str = Field(min_length=1)
    verdict: str = Field(min_length=1)
    findings: list[LayerFinding] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)

    @field_validator("headline")
    @classmethod
    def _headline_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("headline must not be blank")
        return value


# ---------------------------------------------------------------------------
# deterministic toolbox — runs a layer's components through their run tools
# ---------------------------------------------------------------------------


def _tail(text: str | None, limit: int = 600) -> str:
    return (text or "").strip()[-limit:]


class LayerToolbox:
    """Runs (or reuses) a layer's deterministic component records.

    Default is reuse: a valid record for the as-of date from the layer's own
    write path is used as-is; when no record exists at or before the date the
    component is `missing` (unavailable) and nothing is invented. With
    `refresh=True` each component's run tool is executed to produce the record.
    """

    def __init__(
        self,
        spec: LayerSpec,
        apex_root: Path,
        as_of: str,
        pairs: tuple[str, ...] = PAIRS,
        refresh: bool = False,
    ):
        self.spec = spec
        self.apex_root = Path(apex_root)
        self.as_of = as_of
        self.pairs = tuple(pairs)
        self.refresh = refresh
        self.results: dict[str, dict] = {}
        self._tools = {tool.name: tool for tool in spec.tools}

    def tool(self, name: str):
        if name not in self._tools:
            raise KeyError(f"unknown tool {name!r} for layer {self.spec.layer}")
        return self._tools[name]

    def call(self, name: str) -> dict:
        if name in self.results:
            return self.results[name]
        result = self._run_tool(self.tool(name))
        self.results[name] = result
        return result

    def call_all(self) -> list[dict]:
        for tool in self.spec.tools:
            self.call(tool.name)
        return [self.results[tool.name] for tool in self.spec.tools]

    def _existing_outputs(self, tool) -> list[Path]:
        """Latest valid-looking output per template at or before as_of (point-in-time)."""
        root = self.apex_root
        chosen: list[Path] = []
        for path in tool.outputs(root, "*", self.pairs):
            try:
                text = path.relative_to(root).as_posix()
            except ValueError:
                text = path.as_posix()
            if "*" in text:
                matches = [candidate for candidate in root.glob(text) if candidate.is_file()]
                dated = []
                for candidate in matches:
                    match = re.search(r"(\d{4}-\d{2}-\d{2})\.json$", candidate.name)
                    if match and match.group(1) <= self.as_of:
                        dated.append((match.group(1), candidate))
                if dated:
                    latest = max(item[0] for item in dated)
                    chosen.extend(sorted(item[1] for item in dated if item[0] == latest))
            else:
                candidate = root / path
                if candidate.exists():
                    chosen.append(candidate)
        unique: list[Path] = []
        seen: set[str] = set()
        for candidate in chosen:
            key = candidate.resolve().as_posix()
            if key not in seen:
                seen.add(key)
                unique.append(candidate)
        return unique

    def _run_tool(self, tool) -> dict:
        runner = self.apex_root / tool.runner
        command = [sys.executable, str(runner), *tool.extra_args, "--date", self.as_of]
        base = {
            "component": tool.component,
            "tool": tool.name,
            "runner": tool.runner,
            "status": "error",
            "exit_code": None,
            "records": [],
            "missing": [],
            "errors": [],
            "raw": {},
            "mode": "refreshed",
        }
        if not self.refresh:
            base["mode"] = "reused"
            outputs = self._existing_outputs(tool)
            if not outputs:
                base["status"] = "missing"
                base["mode"] = "missing"
                return base
        else:
            if not runner.exists():
                base["errors"].append(f"runner not found: {tool.runner}")
                return base
            try:
                proc = subprocess.run(
                    command,
                    cwd=str(self.apex_root),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=tool.timeout_s,
                )
            except Exception as error:  # timeout or failed spawn
                base["errors"].append(f"{type(error).__name__}: {error}")
                return base

            base["exit_code"] = proc.returncode
            base["stdout_tail"] = _tail(proc.stdout)
            base["stderr_tail"] = _tail(proc.stderr)
            if proc.returncode != 0:
                base["errors"].append(f"runner exit code {proc.returncode}: {_tail(proc.stderr) or _tail(proc.stdout)}")
                return base
            outputs = tool.outputs(self.apex_root, self.as_of, self.pairs)

        errors: list[str] = []
        missing: list[str] = []
        records: list[dict] = []
        raw: dict[str, dict] = {}
        for path in outputs:
            rel = path.relative_to(self.apex_root).as_posix() if path.is_absolute() else path.as_posix()
            if not path.exists():
                missing.append(rel)
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                errors.append(f"{rel}: unreadable ({error})")
                records.append({"path": rel, "schema": None, "summary": None, "valid": False})
                continue
            try:
                validate(data)
            except Exception as error:
                errors.append(f"{rel}: invalid record ({error})")
                records.append({"path": rel, "schema": data.get("schema") if isinstance(data, dict) else None, "summary": None, "valid": False})
                continue
            raw[rel] = data
            records.append(
                {
                    "path": rel,
                    "schema": data.get("schema"),
                    "summary": tool.summarize(data),
                    "valid": True,
                }
            )

        base["records"] = records
        base["missing"] = missing
        base["errors"] = errors
        base["raw"] = raw
        if not records and missing:
            base["status"] = "error"
        elif missing or errors:
            base["status"] = "partial"
        else:
            base["status"] = "ok"
        return base

    def builder_records(self) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for name, result in self.results.items():
            raw = result.get("raw") or {}
            out[name] = [
                {"path": item["path"], "record": raw[item["path"]]}
                for item in result.get("records", [])
                if item.get("valid") and item["path"] in raw
            ]
        return out

    def record_index(self) -> dict[str, dict]:
        index: dict[str, dict] = {}
        for result in self.results.values():
            for rel, record in (result.get("raw") or {}).items():
                index[rel] = record
        return index

    def public(self) -> list[dict]:
        items = []
        for tool in self.spec.tools:
            result = self.results.get(tool.name)
            if result is None:
                continue
            items.append(
                {
                    "component": result["component"],
                    "tool": result["tool"],
                    "runner": result["runner"],
                    "status": result["status"],
                    "mode": result.get("mode"),
                    "exit_code": result["exit_code"],
                    "records": result["records"],
                    "missing": result["missing"],
                    "errors": result["errors"],
                }
            )
        return items


# ---------------------------------------------------------------------------
# inputs (the layer's Reads, resolved as-of)
# ---------------------------------------------------------------------------


def collect_inputs(spec: LayerSpec, apex_root: Path, as_of: str) -> list[dict]:
    root = Path(apex_root)
    items = []
    for read in spec.reads:
        found: list[str] = []
        for pattern in read.patterns:
            rendered = pattern.format(date=as_of)
            if any(ch in rendered for ch in "*?["):
                found.extend(
                    path.relative_to(root).as_posix()
                    for path in root.glob(rendered)
                    if path.is_file()
                )
            else:
                if (root / rendered).exists():
                    found.append(rendered)
        found = sorted(set(found))
        items.append(
            {
                "name": read.name,
                "patterns": list(read.patterns),
                "present": bool(found),
                "count": len(found),
                "paths": found[:20],
            }
        )
    return items


# ---------------------------------------------------------------------------
# guardrails — never fabricate, never override deterministic verdict
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"-?\d+\.\d+|-?\d{3,}")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_COMPONENT_ID_RE = re.compile(r"\b\d{2}\.\d{2}\b")


def _resolve_field(record, field: str | None):
    if not field:
        return True, record
    current = record
    for part in field.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _numeric_leaves(value, out: list[float] | None = None) -> list[float]:
    if out is None:
        out = []
    if isinstance(value, bool):
        return out
    if isinstance(value, (int, float)):
        out.append(float(value))
    elif isinstance(value, dict):
        for item in value.values():
            _numeric_leaves(item, out)
    elif isinstance(value, list):
        for item in value:
            _numeric_leaves(item, out)
    return out


def _value_matches(expected, actual) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return isinstance(expected, bool) and isinstance(actual, bool) and expected == actual
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return math.isclose(float(expected), float(actual), rel_tol=1e-6, abs_tol=1e-9)
    return expected == actual


def _claim_numbers(claim: str) -> list[float]:
    text = _DATE_RE.sub(" ", claim)
    text = _COMPONENT_ID_RE.sub(" ", text)
    numbers = []
    for token in _NUMBER_RE.findall(text):
        try:
            numbers.append(float(token))
        except ValueError:
            continue
    return numbers


def _claim_numbers_present(claim: str, numbers: list[float]) -> list[float]:
    missing = []
    for token in _claim_numbers(claim):
        if not any(math.isclose(token, candidate, rel_tol=1e-4, abs_tol=1e-6) for candidate in numbers):
            missing.append(token)
    return missing


def _layer_invariants(spec: LayerSpec, output: LayerAgentOutput, index: dict[str, dict]) -> list[str]:
    violations: list[str] = []
    if spec.layer == "06":
        for finding in output.findings:
            if finding.evidence_tier == "narrative_only" or not finding.field:
                continue
            record = index.get(finding.source)
            if not record or record.get("schema") != "apex.forecast.state/v1":
                continue
            if finding.field.startswith("horizons"):
                if not re.match(r"^horizons\.(1w|1m|3m)\.", finding.field):
                    violations.append(
                        f"horizon_merge_blocked: {finding.source} field {finding.field} must name a single horizon"
                    )
    if spec.layer == "09":
        if output.verdict in {"promoted", "auto_promoted", "live_updated"}:
            violations.append(f"auto_promotion_blocked: verdict {output.verdict}")
    if spec.layer == "08":
        if output.verdict in {"order_sent", "limit_raised", "kill_switch_disarmed"}:
            violations.append(f"risk_authority_blocked: verdict {output.verdict}")
    return violations


def apply_guardrails(
    output: LayerAgentOutput,
    spec: LayerSpec,
    toolbox: LayerToolbox,
    deterministic: dict,
) -> tuple[LayerAgentOutput, list[dict], list[str]]:
    checks: list[dict] = []
    violations: list[str] = []
    index = toolbox.record_index()
    all_results = [toolbox.results.get(tool.name) for tool in spec.tools]

    valid_outputs = all(
        result is not None
        and result.get("status") != "error"
        and all(item.get("valid") for item in result.get("records", []))
        for result in all_results
    )
    checks.append(
        {
            "name": "deterministic_outputs_valid",
            "passed": bool(valid_outputs),
            "detail": "every tool record loaded and passed records.validate",
        }
    )

    # 1. no fabricated values
    fabrication: list[str] = []
    for position, finding in enumerate(output.findings):
        if finding.evidence_tier == "narrative_only":
            continue
        record = index.get(finding.source)
        if record is None:
            fabrication.append(f"finding[{position}] unknown source {finding.source!r}")
            continue
        if finding.field:
            found, actual = _resolve_field(record, finding.field)
            if not found:
                fabrication.append(
                    f"finding[{position}] field {finding.field!r} not in {finding.source}"
                )
                continue
            if finding.value is not None and not _value_matches(finding.value, actual):
                fabrication.append(
                    f"finding[{position}] value {finding.value!r} != record {actual!r}"
                )
        elif finding.value is not None:
            numbers = _numeric_leaves(record)
            if isinstance(finding.value, (int, float)) and not isinstance(finding.value, bool):
                if not any(math.isclose(float(finding.value), n, rel_tol=1e-6, abs_tol=1e-9) for n in numbers):
                    fabrication.append(
                        f"finding[{position}] value {finding.value!r} not in {finding.source}"
                    )
        missing_numbers = _claim_numbers_present(finding.claim, _numeric_leaves(record))
        if missing_numbers:
            fabrication.append(
                f"finding[{position}] claim numbers {missing_numbers} not in {finding.source}"
            )
    if fabrication:
        violations.extend(f"fabrication_blocked: {item}" for item in fabrication)
    checks.append(
        {
            "name": "no_fabricated_values",
            "passed": not fabrication,
            "detail": fabrication or "every cited number/field exists in the deterministic record",
        }
    )

    # 2. verdict and status pinned to the deterministic rule
    override = []
    if output.verdict != deterministic["verdict"]:
        override.append(
            f"verdict_override_blocked: agent said {output.verdict}, deterministic rule is "
            f"{deterministic['verdict']}"
        )
    if output.status != deterministic["status"]:
        override.append(
            f"status_override_blocked: agent said {output.status}, deterministic status is "
            f"{deterministic['status']}"
        )
    if override:
        violations.extend(override)
    checks.append(
        {
            "name": "verdict_pinned",
            "passed": not override,
            "detail": override or f"verdict pinned to {deterministic['verdict']} ({deterministic['status']})",
        }
    )

    # 3. unavailable stays unavailable — blocked tools cannot be cited
    uncited_unavailable: list[str] = []
    for position, finding in enumerate(output.findings):
        if finding.evidence_tier == "narrative_only":
            continue
        if finding.source not in index:
            uncited_unavailable.append(f"finding[{position}] cites missing record {finding.source}")
    checks.append(
        {
            "name": "unavailable_preserved",
            "passed": not uncited_unavailable,
            "detail": uncited_unavailable or "no finding cites a missing/unavailable record",
        }
    )
    if uncited_unavailable:
        violations.extend(f"unavailable_blocked: {item}" for item in uncited_unavailable)

    # 4. layer-specific invariants
    invariant_violations = _layer_invariants(spec, output, index)
    if invariant_violations:
        violations.extend(invariant_violations)
    checks.append(
        {
            "name": "layer_invariants",
            "passed": not invariant_violations,
            "detail": invariant_violations or f"layer {spec.layer} invariants hold",
        }
    )

    merged_blockers = list(dict.fromkeys(list(deterministic.get("blockers", [])) + list(output.blockers)))
    pinned = output.model_copy(
        update={
            "verdict": deterministic["verdict"],
            "status": deterministic["status"],
            "blockers": merged_blockers,
        }
    )
    return pinned, checks, list(dict.fromkeys(violations))


# ---------------------------------------------------------------------------
# deterministic dry-run builder + live Agno agent
# ---------------------------------------------------------------------------


def _component_statuses(toolbox: LayerToolbox) -> dict[str, dict]:
    return {name: {"status": result.get("status")} for name, result in toolbox.results.items()}


def build_dry_output(spec: LayerSpec, toolbox: LayerToolbox) -> LayerAgentOutput:
    if spec.verdict_rule is None:
        raise RuntimeError(
            f"layer {spec.layer} ({spec.slug}) is a registered spec without a verdict builder — "
            "only layers 06 and 09 are piloted"
        )
    built = spec.verdict_rule(_component_statuses(toolbox), toolbox.builder_records())
    return LayerAgentOutput(
        layer=spec.layer,
        as_of=toolbox.as_of,
        status=built["status"],
        headline=built["headline"],
        verdict=built["verdict"],
        findings=[LayerFinding(**item) for item in built["findings"]],
        blockers=list(built["blockers"]),
    )


def _live_model(model_id: str):
    from agno.models.openai import OpenAIChat

    kwargs = {}
    base_url = os.environ.get("APEX_AGENT_BASE_URL", "").strip()
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAIChat(id=model_id, **kwargs)


def _make_tool(tool, toolbox: LayerToolbox):
    def call() -> str:
        """Run this layer's deterministic component and return its record summary JSON."""
        result = toolbox.call(tool.name)
        public = {key: value for key, value in result.items() if key != "raw"}
        return json.dumps(public, default=str)[:16000]

    call.__name__ = re.sub(r"[^0-9a-zA-Z_]", "_", tool.name)
    call.__doc__ = f"{tool.component} — {tool.description} Writes: {', '.join(tool.writes)}"
    return call


def build_live_agent(spec: LayerSpec, toolbox: LayerToolbox, model_id: str):
    from agno.agent import Agent

    import agno_setup

    kwargs = agno_setup.agent_kwargs(
        f"layer-{spec.layer}-agent",
        spec.instructions,
        output_schema=LayerAgentOutput,
        tools=[_make_tool(tool, toolbox) for tool in spec.tools],
        extra={"tool_call_limit": spec.tool_call_limit},
    )
    return Agent(model=_live_model(model_id), **kwargs)


def _coerce_output(content) -> LayerAgentOutput:
    if isinstance(content, LayerAgentOutput):
        return content
    if isinstance(content, dict):
        return LayerAgentOutput.model_validate(content)
    if isinstance(content, str):
        return LayerAgentOutput.model_validate_json(content)
    raise TypeError(f"cannot coerce layer agent output of type {type(content).__name__}")


def _prompt(spec: LayerSpec, as_of: str) -> str:
    return (
        f"Layer {spec.layer} — {spec.title}. as_of={as_of}.\n"
        "Call the deterministic component tools you need for this layer, then return the "
        "structured report. Every directly-observed finding must cite the record path "
        "(source) + field + value exactly as returned by the tools. Never invent a number; "
        "unavailable stays unavailable; the deterministic verdict is authoritative."
    )


# ---------------------------------------------------------------------------
# LayerAgent
# ---------------------------------------------------------------------------


class LayerAgent:
    def __init__(
        self,
        spec: LayerSpec,
        as_of: str,
        apex_root: Path | None = None,
        pairs: tuple[str, ...] = PAIRS,
        model_id: str | None = None,
        agent=None,
        toolbox: LayerToolbox | None = None,
        refresh: bool = False,
    ):
        self.spec = spec
        self.as_of = str(as_of)[:10]
        self.apex_root = Path(apex_root) if apex_root else APEX_ROOT
        self.pairs = tuple(pairs)
        self.model_id = model_id
        self.agent = agent
        self.toolbox = toolbox or LayerToolbox(spec, self.apex_root, self.as_of, self.pairs, refresh=refresh)
        self.runtime = {}
        self.guardrails = {}
        self.written: Path | None = None

    def run(self, write: bool = True) -> dict:
        spec = self.spec
        toolbox = self.toolbox
        runtime: dict = {
            "agent": f"layer-{spec.layer}-agent",
            "mode": "dry_run",
            "model_id": None,
            "agno_available": agno_available(),
            "fallback_reason": None,
            "agent_called_tools": [],
            "engine_completed_tools": [],
        }
        output: LayerAgentOutput | None = None
        live = self.agent is not None or live_model_id() is not None
        if live:
            try:
                if self.agent is not None:
                    runtime["mode"] = "agno"
                    runtime["model_id"] = "injected"
                    runner = self.agent
                else:
                    model_id = self.model_id or live_model_id()
                    runtime["mode"] = "agno"
                    runtime["model_id"] = model_id
                    runner = build_live_agent(spec, toolbox, model_id)
                response = runner.run(_prompt(spec, self.as_of))
                output = _coerce_output(response.content)
            except Exception as error:
                runtime["fallback_reason"] = f"{type(error).__name__}: {error}"
                runtime["mode"] = "dry_run"
                output = None
        runtime["agent_called_tools"] = list(toolbox.results)
        for tool in spec.tools:
            if tool.name not in toolbox.results:
                toolbox.call(tool.name)
                runtime["engine_completed_tools"].append(tool.name)

        built = spec.verdict_rule(_component_statuses(toolbox), toolbox.builder_records())
        if output is None:
            output = build_dry_output(spec, toolbox)

        pinned, checks, violations = apply_guardrails(output, spec, toolbox, built)
        self.guardrails = {
            "violations": violations,
            "checks": checks,
            "all_passed": all(check["passed"] for check in checks),
        }
        self.runtime = runtime

        payload = {
            "layer": spec.layer,
            "layer_slug": spec.slug,
            "as_of": self.as_of,
            "status": pinned.status,
            "headline": pinned.headline,
            "verdict": pinned.verdict,
            "inputs": collect_inputs(spec, self.apex_root, self.as_of),
            "components": toolbox.public(),
            "findings": [finding.model_dump() for finding in pinned.findings],
            "blockers": pinned.blockers,
            "guardrails": self.guardrails,
            "runtime": runtime,
            "spec": {
                "layer": spec.layer,
                "context": spec.context,
                "verdict_rule": spec.verdict_rule_name,
                "tools": [tool.name for tool in spec.tools],
                "instructions": list(spec.instructions),
            },
            "limits": {
                "llm_role": "advisory layer orchestrator; deterministic verdict pinned by guardrails",
                "no_fabrication": "every directly-observed finding cites a deterministic record path + field + value",
                "unavailable": "unavailable stays unavailable",
                "dry_run": "APEX_AGENT_MODEL + provider key na ho to koi network call nahi",
                "layer_limits": list(spec.limits),
            },
        }
        record = validate(stamp(payload, LAYER_AGENT_REPORT))
        if write:
            self.written = publish_one(payload, LAYER_AGENT_REPORT, spec.report_path(self.apex_root, self.as_of))
        return record


def run_layer(layer: str, as_of: str, **kwargs) -> dict:
    return LayerAgent(spec_for(layer), as_of, **kwargs).run()
