from app.db import Repository
from app.models import Status, TemplateType


def test_json_and_bool_roundtrip(tmp_path):
    repo = Repository(tmp_path / "t.db")
    repo.init()
    repo.create(request_id="r1", user_request="x", template_type=TemplateType.terraform,
                status=Status.PENDING_REVIEW, checks={"passed": True, "errors": []},
                requires_iam=True)
    rec = repo.get("r1")
    assert rec["checks"] == {"passed": True, "errors": []}
    assert rec["requires_iam"] is True
    assert rec["template_type"] == "terraform"


def test_transition_is_conditional(tmp_path):
    repo = Repository(tmp_path / "t.db")
    repo.init()
    repo.create(request_id="r1", user_request="x", template_type="terraform",
                status=Status.APPROVED)
    assert repo.transition("r1", [Status.APPROVED], Status.DEPLOYING)
    assert not repo.transition("r1", [Status.APPROVED], Status.DEPLOYING)  # second caller loses
    assert repo.get("r1")["status"] == "DEPLOYING"
