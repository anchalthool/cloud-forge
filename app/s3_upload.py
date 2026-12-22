import os

import boto3
from dotenv import load_dotenv

load_dotenv()

s3 = boto3.client(
    "s3",
    region_name=os.getenv("AWS_REGION")
)


def upload_template_to_s3(file_path, request_id, template_type, extension):
    bucket_name = os.getenv("S3_BUCKET_NAME")
    s3_key = f"approved-{template_type}/{request_id}.{extension}"

    s3.upload_file(
        file_path,
        bucket_name,
        s3_key
    )

    return f"s3://{bucket_name}/{s3_key}"