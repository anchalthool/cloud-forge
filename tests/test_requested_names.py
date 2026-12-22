import json

from app.checks.requirements import QueueNameChecker, requested_queue_name


def test_name_survives_chat_follow_up():
    text = 'Generate a complete revised infrastructure template using this conversation.\n' + json.dumps({
        'earlier_requests': [{'content': 'Create an SQS queue named order-processing'}],
        'previous_template': 'queue named wrong-name',
        'latest_request': 'Set visibility timeout to 120 seconds',
    })
    assert requested_queue_name(text) == 'order-processing'
    assert requested_queue_name('Create a queue') is None


def test_cloudformation_missing_name_is_error(tmp_path):
    check = QueueNameChecker('order-processing', 'cloudformation')
    template = 'Resources:\n  Queue:\n    Type: AWS::SQS::Queue\n    Properties:\n      VisibilityTimeout: 120\n'
    assert check.run(template, tmp_path)
    assert not check.run(template + '      QueueName: order-processing\n', tmp_path)


def test_terraform_name_is_resource_property(tmp_path):
    check = QueueNameChecker('order-processing', 'terraform')
    assert check.run('output "name" { value = "order-processing" }', tmp_path)
    assert not check.run('resource "aws_sqs_queue" "orders" {\n name = "order-processing"\n}', tmp_path)


def test_later_explicit_name_wins():
    assert requested_queue_name('Create a queue named first. Use a queue named second.') == 'second'


def test_missing_name_enters_repair_loop(settings, retriever):
    from app.models import TemplateType
    from tests.conftest import FakeLLM, make_generator
    llm = FakeLLM('resource "aws_sqs_queue" "orders" {}',
                  'resource "aws_sqs_queue" "orders" {\n name = "order-processing"\n}')
    generator = make_generator(settings, llm, retriever, checkers=lambda _: [])
    result = generator.generate('Create an SQS queue named order-processing', TemplateType.terraform)
    assert result.passed
    assert len(result.attempts) == 2
    assert 'physical name' in llm.prompts[-1]
