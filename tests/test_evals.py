import yaml

from evals.run_eval import CONFIGS, evaluate_case, resource_types, run, summarize, to_markdown
from tests.conftest import BAD_TF, GOOD_TF, FakeLLM, make_generator


def test_cases_file_is_well_formed():
    from evals.run_eval import EVAL_DIR

    cases = yaml.safe_load((EVAL_DIR / "cases.yaml").read_text())
    ids = [c["id"] for t in cases.values() for c in t]
    assert len(ids) == len(set(ids))
    assert all(c.get("expect") for t in cases.values() for c in t)


def test_resource_types():
    assert "aws_s3_bucket" in resource_types(GOOD_TF, "terraform")
    assert resource_types("Resources:\n  Q:\n    Type: AWS::SQS::Queue\n", "cloudformation") == {"AWS::SQS::Queue"}


def test_intent_check_catches_missing_resources(settings, retriever):
    gen = make_generator(settings, FakeLLM(GOOD_TF), retriever)
    case = {"id": "x", "request": "queue", "expect": ["aws_sqs_queue"]}
    r = evaluate_case(gen, case, "terraform", "rag")
    assert r.checks_passed and not r.intent_met and not r.passed
    assert r.missing == ["aws_sqs_queue"]


def test_configs_change_behaviour_and_summary_renders(settings, retriever):
    gen = make_generator(settings, FakeLLM(BAD_TF, GOOD_TF), retriever)
    cases = {"terraform": [{"id": "b", "request": "bucket", "expect": ["aws_s3_bucket"]}]}
    # rag (no repair) consumes BAD_TF and fails; rag+repair then gets GOOD_TF.
    results = run(gen, cases, ["rag", "rag+repair"], ["terraform"], None)
    by_config = {r.config: r for r in results}
    assert not by_config["rag"].passed
    assert by_config["rag+repair"].passed
    summary = summarize(results)
    assert set(summary) <= set(CONFIGS)
    assert "| rag+repair |" in to_markdown(summary, results)
