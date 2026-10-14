from app.config import PROJECT_ROOT
from rag.knowledge import load_knowledge
from rag.retriever import KnowledgeRetriever, lexical_rank

KB = PROJECT_ROOT / "knowledge"


def test_chunk_ids_are_unique_and_stable():
    first = [c.id for c in load_knowledge(KB)]
    second = [c.id for c in load_knowledge(KB)]
    assert first == second
    assert len(first) == len(set(first))


def test_policies_are_chunked_per_rule_and_examples_whole():
    chunks = load_knowledge(KB)
    titles = {c.title for c in chunks if c.kind == "policy"}
    assert {"S3 encryption", "S3 public access", "IAM least privilege"} <= titles
    s3_example = next(c for c in chunks if c.source == "examples/terraform/s3-private-bucket.md")
    assert "aws_s3_bucket_public_access_block" in s3_example.text  # not split mid-example


def test_all_policies_for_type_are_always_included(retriever):
    ctx = retriever.retrieve("anything at all", "terraform")
    titles = {c.title for c in ctx.policies}
    assert "S3 encryption" in titles                  # template_type: any
    assert "AWS provider v5 style" in titles          # terraform-only
    assert not any(c.template_type == "cloudformation" for c in ctx.policies)


def test_examples_are_filtered_by_template_type(retriever):
    ctx = retriever.retrieve("private s3 bucket for logs", "cloudformation")
    assert ctx.examples, "expected at least one example"
    assert all(c.template_type in ("cloudformation", "any") for c in ctx.examples)
    assert ctx.examples[0].source == "examples/cloudformation/s3-private-bucket.md"


def test_lexical_ranking_matches_services():
    examples = [c for c in load_knowledge(KB) if c.kind == "example" and c.template_type == "terraform"]
    top = lexical_rank("postgres database for my app", examples, 1)
    assert top[0].source == "examples/terraform/rds-postgres-private.md"
    top = lexical_rank("a queue with a dead letter queue", examples, 1)
    assert top[0].source == "examples/terraform/sqs-queue-with-dlq.md"


class _BrokenStore:
    def similarity_search(self, *a, **kw):
        raise RuntimeError("embedding API down")


def test_vector_failure_falls_back_to_lexical():
    r = KnowledgeRetriever(KB, k=2, vector_store_factory=lambda: _BrokenStore())
    ctx = r.retrieve("lambda function", "terraform")
    assert ctx.method == "lexical"
    assert ctx.examples[0].source == "examples/terraform/lambda-least-privilege.md"
