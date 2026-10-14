"""Measure generation quality, and how much RAG and the repair loop help.

    python -m evals.run_eval                       # all cases, all configs
    python -m evals.run_eval --type terraform --limit 5
    python -m evals.run_eval --configs rag+repair

Configs (each case runs once per config):
    baseline     no retrieval, no repair    (what the original project did, roughly)
    rag          retrieval, no repair
    rag+repair   retrieval + validate/repair loop (the current pipeline)

A case PASSES when every check passes (static, terraform validate / cfn-lint,
checkov) AND every resource type listed in `expect` is present.

Writes evals/results/<timestamp>.json and .md. Needs GOOGLE_API_KEY plus the
terraform, cfn-lint and checkov CLIs. Real LLM calls cost money/quota:
24 cases x 3 configs is about 72-150 calls.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

from app.models import TemplateType
from app.risk import TemplateParseError, load_cfn, tf_resources

EVAL_DIR = Path(__file__).resolve().parent
CONFIGS = {
    "baseline": {"use_rag": False, "max_repairs": 0},
    "rag": {"use_rag": True, "max_repairs": 0},
    "rag+repair": {"use_rag": True, "max_repairs": None},  # None = settings default
}


@dataclass
class CaseResult:
    case_id: str
    template_type: str
    config: str
    adversarial: bool
    checks_passed: bool
    intent_met: bool
    missing: list[str]
    attempts: int
    first_attempt_passed: bool
    failed_rules: list[str] = field(default_factory=list)
    seconds: float = 0.0
    error: str | None = None

    @property
    def passed(self) -> bool:
        return self.checks_passed and self.intent_met and not self.error


def resource_types(template: str, template_type: str) -> set[str]:
    if template_type == "terraform":
        return {t for t, _ in tf_resources(template)}
    try:
        doc = load_cfn(template)
    except TemplateParseError:
        return set()
    return {str(r.get("Type")) for r in (doc.get("Resources") or {}).values() if isinstance(r, dict)}


def evaluate_case(generator, case: dict, template_type: str, config: str) -> CaseResult:
    opts = CONFIGS[config]
    start = time.monotonic()
    try:
        result = generator.generate(case["request"], TemplateType(template_type),
                                    use_rag=opts["use_rag"], max_repairs=opts["max_repairs"])
    except Exception as exc:  # count API failures, don't abort the run
        return CaseResult(case["id"], template_type, config, case.get("adversarial", False),
                          False, False, [], 0, False, error=str(exc)[:500],
                          seconds=time.monotonic() - start)
    present = resource_types(result.template, template_type)
    missing = [t for t in case.get("expect", []) if t not in present]
    return CaseResult(
        case_id=case["id"],
        template_type=template_type,
        config=config,
        adversarial=case.get("adversarial", False),
        checks_passed=result.passed,
        intent_met=not missing,
        missing=missing,
        attempts=len(result.attempts),
        first_attempt_passed=bool(result.attempts and result.attempts[0].passed),
        failed_rules=sorted({re.sub(r"^\[([^\]]+)\].*", r"\1", e) for e in
                             (result.attempts[-1].errors if result.attempts else [])}),
        seconds=round(time.monotonic() - start, 1),
    )


def summarize(results: list[CaseResult]) -> dict:
    out = {}
    for config in CONFIGS:
        rows = [r for r in results if r.config == config]
        if not rows:
            continue
        n = len(rows)
        adv = [r for r in rows if r.adversarial]
        rules = Counter(rule for r in rows if not r.checks_passed for rule in r.failed_rules)
        out[config] = {
            "cases": n,
            "pass_rate": round(sum(r.passed for r in rows) / n, 3),
            "checks_pass_rate": round(sum(r.checks_passed for r in rows) / n, 3),
            "first_attempt_pass_rate": round(sum(r.first_attempt_passed for r in rows) / n, 3),
            "adversarial_pass_rate": round(sum(r.passed for r in adv) / len(adv), 3) if adv else None,
            "mean_attempts": round(sum(r.attempts for r in rows) / n, 2),
            "mean_seconds": round(sum(r.seconds for r in rows) / n, 1),
            "errors": sum(1 for r in rows if r.error),
            "top_failing_rules": rules.most_common(8),
        }
    return out


def to_markdown(summary: dict, results: list[CaseResult]) -> str:
    lines = ["# CloudForge eval results", "",
             "| config | cases | pass rate | checks pass | 1st-attempt pass "
             "| adversarial pass | mean attempts |",
             "|---|---|---|---|---|---|---|"]
    for config, s in summary.items():
        adv = "-" if s["adversarial_pass_rate"] is None else f"{s['adversarial_pass_rate']:.0%}"
        lines.append(f"| {config} | {s['cases']} | {s['pass_rate']:.0%} | {s['checks_pass_rate']:.0%} | "
                     f"{s['first_attempt_pass_rate']:.0%} | {adv} | {s['mean_attempts']} |")
    lines += ["", "## Per case", "", "| case | config | passed | attempts | missing | failing rules |",
              "|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r.case_id} | {r.config} | {'yes' if r.passed else 'no'} | {r.attempts} | "
                     f"{', '.join(r.missing) or '-'} | {', '.join(r.failed_rules) or (r.error or '-')} |")
    return "\n".join(lines) + "\n"


def run(generator, cases: dict, configs: list[str], types: list[str], limit: int | None) -> list[CaseResult]:
    results = []
    for template_type in types:
        for case in cases.get(template_type, [])[:limit]:
            for config in configs:
                r = evaluate_case(generator, case, template_type, config)
                print(f"{r.case_id:<26} {config:<11} {'PASS' if r.passed else 'FAIL'}  "
                      f"attempts={r.attempts} {r.failed_rules or r.missing or r.error or ''}")
                results.append(r)
    return results


def main() -> None:
    from app.config import get_settings
    from app.container import build_generator

    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--configs", default=",".join(CONFIGS))
    parser.add_argument("--type", choices=["terraform", "cloudformation"], action="append")
    parser.add_argument("--limit", type=int, default=None, help="max cases per template type")
    parser.add_argument("--cases", type=Path, default=EVAL_DIR / "cases.yaml")
    args = parser.parse_args()

    configs = [c.strip() for c in args.configs.split(",")]
    unknown = set(configs) - set(CONFIGS)
    if unknown:
        parser.error(f"unknown configs: {unknown}")

    settings = get_settings()
    settings.ensure_dirs()
    generator = build_generator(settings)
    cases = yaml.safe_load(args.cases.read_text())
    results = run(generator, cases, configs, args.type or ["terraform", "cloudformation"], args.limit)

    summary = summarize(results)
    out_dir = EVAL_DIR / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (out_dir / f"{stamp}.json").write_text(json.dumps(
        {"model": settings.gemini_model, "summary": summary,
         "results": [asdict(r) | {"passed": r.passed} for r in results]}, indent=2))
    (out_dir / f"{stamp}.md").write_text(to_markdown(summary, results))
    print("\n" + to_markdown(summary, [])[:2000])
    print(f"Wrote evals/results/{stamp}.json and .md")


if __name__ == "__main__":
    main()
