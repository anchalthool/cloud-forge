from app.extraction import content_to_text, extract_code


def test_strips_prose_around_fence():
    text = "Sure! Here is the template:\n```hcl\nresource \"x\" \"y\" {}\n```\nHope this helps."
    assert extract_code(text, "terraform") == 'resource "x" "y" {}\n'


def test_prefers_block_in_expected_language():
    text = "```bash\nterraform init\n```\n\n```yaml\nResources: {}\n```"
    assert extract_code(text, "cloudformation") == "Resources: {}\n"


def test_handles_yml_and_untagged_fences():
    assert extract_code("```yml\nA: 1\n```", "cloudformation") == "A: 1\n"
    assert extract_code("```\nA: 1\n```", "cloudformation") == "A: 1\n"


def test_unterminated_fence_is_stripped():
    assert extract_code("```hcl\nresource \"a\" \"b\" {}\n", "terraform") == 'resource "a" "b" {}\n'


def test_plain_text_passthrough():
    assert extract_code("Resources:\n  A: {}\n", "cloudformation") == "Resources:\n  A: {}\n"


def test_list_content_from_langchain():
    parts = [{"type": "text", "text": "```hcl\n"}, {"type": "text", "text": "a = 1\n```"}]
    assert content_to_text(parts) == "```hcl\na = 1\n```"
