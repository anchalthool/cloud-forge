from app.demo import DemoLLM, DemoRunner
from app.extraction import extract_code
from app.generator import PromptLibrary
from app.risk import requires_iam


def test_root_redirects_to_console(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code in (302, 307)
    assert r.headers["location"] == "/ui/"


def test_console_assets_are_served_without_auth(client):
    page = client.get("/ui/")
    assert page.status_code == 200
    assert '<script src="app.js" type="module">' in page.text
    assert "fonts.googleapis.com" not in page.text  # fonts are bundled, no external calls
    for asset in ("app.js", "app.css", "fonts/ibm-plex-sans-latin-400-normal.woff2"):
        assert client.get(f"/ui/{asset}").status_code == 200


def test_health_hides_demo_key_outside_demo_mode(client):
    body = client.get("/health").json()
    assert "demo_api_key" not in body and "demo_mode" not in body


def _prompt(settings, request, template_type):
    return PromptLibrary(settings.prompts_dir).render(
        f"generate_{template_type}.txt", region="us-east-1", policies="", examples="", user_request=request)


def test_demo_llm_returns_the_closest_vetted_example(settings, retriever):
    llm = DemoLLM(retriever, delay=0)
    tf = extract_code(llm.complete("", _prompt(settings, "lambda function", "terraform")), "terraform")
    assert 'resource "aws_lambda_function"' in tf
    cfn = extract_code(llm.complete("", _prompt(settings, "sqs queue", "cloudformation")), "cloudformation")
    assert "AWS::SQS::Queue" in cfn


def test_demo_runner_simulates_plan_with_real_iam_detection(settings, retriever):
    template = extract_code(DemoLLM(retriever, delay=0).complete(
        "", _prompt(settings, "lambda function", "terraform")), "terraform")
    record = {"request_id": "12345678-0000", "template": template, "template_type": "terraform"}
    runner = DemoRunner(delay=0)
    plan = runner.plan(record)
    assert plan.requires_iam and requires_iam(template, "terraform")
    assert "aws_iam_role.hello" in plan.summary["iam_resources"]
    assert plan.summary["create"] == len(plan.summary["resources"])
    outputs = runner.deploy(record).details["outputs"]
    assert set(outputs) == {"function_name", "function_arn"}
