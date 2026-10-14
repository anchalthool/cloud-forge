"""Archive approved templates (and the plan that was approved) to S3."""

from __future__ import annotations

import json
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.config import Settings

EXTENSIONS = {"terraform": "tf", "cloudformation": "yaml"}


class ArchiveError(RuntimeError):
    pass


class ArtifactStore:
    def __init__(self, settings: Settings, client=None):
        self.settings = settings
        self._client = client

    @property
    def enabled(self) -> bool:
        return bool(self.settings.s3_bucket_name)

    @property
    def client(self):
        if self._client is None:
            self._client = boto3.client("s3", region_name=self.settings.aws_region)
        return self._client

    def archive(self, record: dict[str, Any], approved_by: str) -> str | None:
        """Upload template + plan + metadata. Returns the s3:// prefix, or None
        when archiving isn't configured. Objects are SSE-encrypted."""
        if not self.enabled:
            return None
        bucket = self.settings.s3_bucket_name
        prefix = f"approved/{record['template_type']}/{record['request_id']}/"
        ext = EXTENSIONS[record["template_type"]]
        metadata = {
            "request_id": record["request_id"],
            "user_request": record["user_request"],
            "template_sha256": record["template_sha256"],
            "approved_by": approved_by,
            "plan_summary": record.get("plan_summary"),
        }
        objects = {
            f"template.{ext}": record["template"],
            "plan.txt": record.get("plan_output") or "",
            "metadata.json": json.dumps(metadata, indent=2, default=str),
        }
        try:
            for name, body in objects.items():
                self.client.put_object(
                    Bucket=bucket, Key=prefix + name, Body=body.encode("utf-8"),
                    ServerSideEncryption="AES256",
                )
        except (ClientError, BotoCoreError) as exc:
            raise ArchiveError(f"Failed to archive to s3://{bucket}/{prefix}: {exc}") from exc
        return f"s3://{bucket}/{prefix}"
