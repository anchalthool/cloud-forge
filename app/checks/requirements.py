"""Bounded functional checks for explicit literal SQS queue names.

This is not a general natural-language requirements verifier.
"""
import json
import re
from pathlib import Path

from app.checks.base import ERROR, Issue
from app.risk import TemplateParseError, load_cfn, tf_blocks


def requested_queue_name(request: str) -> str | None:
    texts = [request]
    prefix = 'Generate a complete revised infrastructure template using this conversation.'
    if request.startswith(prefix):
        try:
            data = json.loads(request.split('\n', 1)[1])
            texts = [m['content'] for m in data['earlier_requests']] + [data['latest_request']]
        except (ValueError, KeyError, TypeError, IndexError):
            return None
    name = None
    for text in texts:
        matches = re.findall(r'\b(?:SQS\s+)?queue\s+named\s+[`\"\']?([A-Za-z0-9_-]+(?:\.fifo)?)', text, re.I)
        if matches:
            name = matches[-1]
    return name


class QueueNameChecker:
    name = 'requested-queue-name'
    blocking = False

    def __init__(self, name: str, template_type: str):
        self.expected = name
        self.template_type = template_type

    def run(self, template: str, workdir: Path) -> list[Issue]:
        names = []
        if self.template_type == 'cloudformation':
            try:
                resources = load_cfn(template).get('Resources', {})
                names = [r.get('Properties', {}).get('QueueName') for r in resources.values()
                         if isinstance(r, dict) and r.get('Type') == 'AWS::SQS::Queue']
            except (TemplateParseError, AttributeError, TypeError):
                pass  # The syntax checker supplies detailed parse errors.
        else:
            for body in tf_blocks(template, r'resource\s+"aws_sqs_queue"\s+"[^"]+"'):
                names += re.findall(r'^\s*name\s*=\s*"([^"\n]+)"', body, re.M)
        if self.expected in names:
            return []
        return [Issue(check=self.name, severity=ERROR,
                      message=f'Explicitly set the SQS queue physical name to {self.expected!r} '
                              '(QueueName in CloudFormation or name in Terraform).')]
