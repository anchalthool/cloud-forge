# AI Infrastructure Copilot

AI Infrastructure Copilot is a RAG-powered platform that transforms natural language infrastructure requirements into production-ready Infrastructure-as-Code (IaC) templates. The system supports both Terraform and AWS CloudFormation, allowing users to generate, review, validate, and deploy cloud infrastructure directly from plain English requests.

## Features

* Natural language to Infrastructure-as-Code generation
* Terraform (.tf) generation and deployment
* AWS CloudFormation (.yaml) generation and deployment
* Retrieval-Augmented Generation (RAG) using ChromaDB
* Gemini-powered infrastructure template generation
* Human approval workflow before deployment
* Terraform validation and planning
* CloudFormation template validation
* AWS S3 artifact storage
* Request tracking and metadata management using SQLite

## Architecture

```text
User Request
      ↓
FastAPI API
      ↓
ChromaDB Retrieval
      ↓
Gemini LLM
      ↓
Terraform / CloudFormation Template
      ↓
Store Metadata (SQLite)
      ↓
Approval Workflow
      ↓
Validation / Planning
      ↓
Deployment to AWS
```

## Technology Stack

### Backend

* Python
* FastAPI
* SQLite

### AI & Retrieval

* LangChain
* Google Gemini
* ChromaDB
* Vector Embeddings

### Cloud & Infrastructure

* AWS S3
* AWS CloudFormation
* Terraform
* Boto3

## Project Structure

```text
ai-infrastructure-copilot/
│
├── app/
│   ├── main.py
│   ├── db.py
│   ├── s3_upload.py
│   ├── terraform_runner.py
│   └── cloudformation_runner.py
│
├── rag/
│   ├── ingest.py
│   └── retriever.py
│
├── prompts/
│   ├── terraform_prompt.txt
│   └── cloudformation_prompt.txt
│
├── docs/
│   └── iac_policies.txt
│
├── generated/
├── chroma_db/
├── metadata.db
└── README.md
```

## Workflow

### 1. Generate Infrastructure Template

Example Request:

```json
{
  "request": "Create a secure S3 bucket with encryption enabled",
  "template_type": "terraform"
}
```

The system retrieves relevant infrastructure policies and examples using ChromaDB and generates an Infrastructure-as-Code template using Gemini.

### 2. Approval Workflow

Generated templates are stored and tracked with metadata before deployment.

```text
PENDING
   ↓
APPROVED
```

### 3. Validation

Terraform:

```bash
terraform init
terraform plan
```

CloudFormation:

```bash
aws cloudformation validate-template
```

### 4. Deployment

Terraform:

```bash
terraform apply
```

CloudFormation:

```bash
aws cloudformation create-stack
```

## Local Setup

Clone the repository:

```bash
git clone <repo-url>
cd ai-infrastructure-copilot
```

Create a virtual environment:

```bash
python -m venv .venv
source .venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Create a `.env` file:

```env
GOOGLE_API_KEY=<your_gemini_api_key>

AWS_REGION=us-east-1
S3_BUCKET_NAME=<your_bucket_name>
```

Run the application:

```bash
uvicorn app.main:app --reload
```

Open Swagger UI:

```text
http://127.0.0.1:8000/docs
```

## Future Enhancements

* Multi-cloud support (AWS, Azure, GCP)
* Role-based approvals
* Infrastructure drift detection
* React frontend dashboard
* CI/CD integration
* Policy-as-Code enforcement
* Cost estimation before deployment

## License

MIT License
