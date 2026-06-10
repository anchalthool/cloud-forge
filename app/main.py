import uuid
from enum import Enum

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from langchain_google_genai import ChatGoogleGenerativeAI

from rag.retriever import get_context
from app.s3_upload import upload_template_to_s3
from app.db import init_db
from datetime import datetime
from app.db import save_request
from app.db import get_request
from app.terraform_runner import run_terraform_plan, run_terraform_apply
from app.cloudformation_runner import (
    validate_cloudformation_template,
    deploy_cloudformation_template
)

app = FastAPI()
init_db()


class TemplateType(str, Enum):
    cloudformation = "cloudformation"
    terraform = "terraform"


class GenerateRequest(BaseModel):
    request: str
    template_type: TemplateType


@app.get("/")
def home():
    return {"message": "AI Infra Template Generator"}


@app.post("/generate-template")
def generate_template(data: GenerateRequest):
    user_request = data.request
    template_type = data.template_type.value

    prompt_files = {
        "cloudformation": "prompts/cloudformation_prompt.txt",
        "terraform": "prompts/terraform_prompt.txt"
    }

    extensions = {
        "cloudformation": "yaml",
        "terraform": "tf"
    }

    context = get_context(user_request)

    with open(prompt_files[template_type], "r") as file:
        prompt_template = file.read()

    prompt = prompt_template.format(
        context=context,
        user_request=user_request
    )

    llm = ChatGoogleGenerativeAI(
        model="gemini-2.5-flash"
    )

    response = llm.invoke(prompt)

    output = response.content.replace("```yaml", "").replace("```hcl", "").replace("```terraform", "").replace("```", "").strip()

    request_id = str(uuid.uuid4())
    file_path = f"generated/{request_id}.{extensions[template_type]}"

    with open(file_path, "w") as file:
        file.write(output)

    save_request(
        request_id=request_id,
        user_request=user_request,
        template_type=template_type,
        file_path=file_path,
        status="PENDING",
        created_at=datetime.utcnow().isoformat())
    print("Saved request to DB:", request_id)
    return {
        "request_id": request_id,
        "template_type": template_type,
        "template": output
    }


@app.post("/approve/{request_id}")
def approve_template(request_id: str):
    request_data = get_request(request_id)

    if not request_data:
        raise HTTPException(
            status_code=404,
            detail="Request not found"
        )

    template_type = request_data[2]
    file_path = request_data[3]
    extension = file_path.split(".")[-1]

    try:
        s3_path = upload_template_to_s3(
            file_path=file_path,
            request_id=request_id,
            template_type=template_type,
            extension=extension
        )

        validation_result = None

        if template_type == "terraform":
            validation_result = run_terraform_plan(
                file_path=file_path,
                request_id=request_id
            )

        elif template_type == "cloudformation":
            validation_result = validate_cloudformation_template(
                file_path=file_path
            )

        return {
            "status": "approved",
            "request_id": request_id,
            "template_type": template_type,
            "s3_path": s3_path,
            "validation": validation_result
        }

    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Template file not found"
        )

@app.post("/deploy/{request_id}")
def deploy_template(request_id: str):
    request_data = get_request(request_id)

    if not request_data:
        raise HTTPException(
            status_code=404,
            detail="Request not found"
        )

    template_type = request_data[2]
    file_path = request_data[3]

    if template_type == "terraform":
        result = run_terraform_apply(request_id)

    elif template_type == "cloudformation":
        result = deploy_cloudformation_template(
            file_path=file_path,
            request_id=request_id
        )

    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported template type: {template_type}"
        )

    return {
        "request_id": request_id,
        "template_type": template_type,
        "deployment": result
    }