# CloudForge: AI Infrastructure Copilot

CloudForge turns a plain-English infrastructure request into a **validated,
policy-compliant** Terraform or CloudFormation template. It then takes that
template through a **plan → human approval → deploy** workflow, where the
plan a person approves is exactly what gets applied.

```text
"Private S3 bucket for application logs"
        │
        ▼
┌──────────────────────────────┐   policies (always) + similar vetted examples
│ Retrieve (RAG, ChromaDB)     │◄─ knowledge/  ── filtered by template type
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Gemini drafts the template   │◄──────────────────────────────┐
└──────────────┬───────────────┘                               │ errors fed back
               ▼                                               │ (max N rounds)
┌──────────────────────────────┐   static guardrails           │
│ Validate + policy-check      │── terraform validate/cfn-lint ┤
└──────────────┬───────────────┘   checkov (enforced policies) │
               │ pass                                     fail ┘
               ▼
 PENDING_REVIEW ─plan─► PLANNED ─approve─► APPROVED ─deploy─► DEPLOYED ─destroy─► DESTROYED
                 (tfplan / change set)  (human, IAM ack)  (exact reviewed plan)
```

## Review console

![CloudForge review console: a plan waiting for approval, with IAM changes flagged](docs/console.png)

Open `http://127.0.0.1:8000` once the server is running. The console is plain
HTML/CSS/JS served by FastAPI (`app/static/`), with no build step, no Node and no
external requests (fonts are bundled). From it you can:

* describe what you need and pick Terraform or CloudFormation;
* see every check that ran, each repair attempt and its errors, and which
  policies and examples the model was given;
* run a plan and review exactly what will be created, with IAM resources
  flagged in violet;
* approve (with the IAM acknowledgement when needed), reject, deploy and destroy;
* read the outputs and the full audit trail.

Long-running steps update on their own. It works on mobile and follows your
system's light or dark mode.

### Try it without AWS or an API key

```bash
pip install -r requirements.txt -r requirements-tools.txt
python -m app.demo        # open http://127.0.0.1:8000 (API key: demo)
```

Demo mode returns the closest vetted example instead of calling Gemini, and it
simulates plan, deploy and destroy. The real checks still run, and IAM detection
works as it does in production. A banner makes the mode obvious, and nothing is sent to AWS.

## What makes it safe to point at a real AWS account

| Risk | Control |
|---|---|
| Deploying something nobody reviewed | `/deploy` only works from `APPROVED`. `/approve` only works from `PLANNED`. Transitions are atomic, so a request can't deploy twice. |
| Apply differs from the reviewed plan | Terraform applies the **saved** `tfplan`, after checking the SHA-256 of both `main.tf` and the plan. CloudFormation executes the **immutable change set** that was reviewed. |
| LLM writes code that runs on *your server* | Static guardrails reject `external`/`http` data sources, provisioners, modules, `file()`-style functions, local `source`/`filename` paths, and any resource type that isn't `aws_*`/`random_*`. CloudFormation custom resources, macros, transforms and nested stacks are rejected too. |
| Insecure infrastructure | Checkov runs a curated set of **enforced** policies (encryption, public access, open SSH/RDP, admin IAM, hard-coded keys), plus two custom org policies. |
| Silent IAM changes | IAM resources are detected from the template and the plan. Approval then requires `acknowledge_iam: true`. CloudFormation gets the least capability it needs (none, `CAPABILITY_IAM` or `CAPABILITY_NAMED_IAM`), never a blanket grant. |
| Prompt injection in the request | The request is fenced as untrusted data in the prompt. The guardrails above are deterministic code, so they still hold if the model is tricked. |
| Unauthenticated access | Every endpoint except `/health` requires `X-API-Key`. If no key is configured, the API refuses to serve (fails closed). |
| No trail of who approved what | Every action goes into an audit log (`GET /templates/{id}/events`). Approved templates and plans are archived to S3 with SSE. |
| Orphaned resources / surprise bills | `/destroy` tears down a deployment. Rejected CloudFormation plans clean up their review stack. |

## Quickstart

### Local

Requires Python 3.11+, the Terraform CLI (≥ 1.10) on `PATH`, and AWS credentials
in the standard chain.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-tools.txt   # app + cfn-lint + checkov

cp .env.example .env          # set API_KEY and GOOGLE_API_KEY at minimum
python -m rag.ingest          # embed the knowledge-base examples into Chroma

uvicorn app.main:app --reload
open http://127.0.0.1:8000          # review console (API docs at /docs)
```

`python -m rag.ingest` is optional. Without it, retrieval falls back to a
lexical ranker over the same knowledge base.

### Docker

```bash
docker build -t cloudforge .
docker run --env-file .env -p 8000:8000 -v cloudforge-data:/app/data \
  -v ~/.aws:/home/cloudforge/.aws:ro cloudforge
```

The image includes Terraform (checksum-verified) and checkov (in its own venv). It runs as a non-root user.

## Walkthrough

```bash
H='X-API-Key: <your key>'

# 1. Generate: validated, policy-checked and auto-repaired before you see it
curl -s -H "$H" localhost:8000/templates -H 'content-type: application/json' \
  -d '{"request": "Private S3 bucket for application logs", "template_type": "terraform"}'
# -> {"request_id": "…", "status": "PENDING_REVIEW", "template": "…",
#     "checks": {"passed": true, "tools": {...}, "attempts": [...]}, ...}

# 2. Plan (async): terraform plan -out=tfplan / create a change set
curl -s -X POST -H "$H" localhost:8000/templates/$ID/plan
curl -s -H "$H" localhost:8000/templates/$ID      # poll until PLANNED, then read plan_output

# 3. Approve the plan you just reviewed
curl -s -H "$H" localhost:8000/templates/$ID/approve -H 'content-type: application/json' \
  -d '{"approved_by": "Alex", "acknowledge_iam": false}'

# 4. Deploy (async): applies exactly the approved plan
curl -s -X POST -H "$H" localhost:8000/templates/$ID/deploy

# 5. Tear down when finished
curl -s -H "$H" localhost:8000/templates/$ID/destroy -H 'content-type: application/json' \
  -d '{"confirm": "'$ID'", "requested_by": "Alex"}'

# Audit trail
curl -s -H "$H" localhost:8000/templates/$ID/events
```

| Endpoint | Purpose |
|---|---|
| `GET /` | Review console (static, no auth; it calls the API with your key) |
| `GET /health` | Tool availability, configuration status (no auth) |
| `POST /templates` | Generate + validate + repair |
| `GET /templates?status=PLANNED` | List / filter requests |
| `GET /templates/{id}` | Full record: template, checks, plan, status, errors |
| `GET /templates/{id}/events` | Audit log |
| `POST /templates/{id}/plan` | Plan (202, background) |
| `POST /templates/{id}/approve` | Approve the current plan |
| `POST /templates/{id}/reject` | Reject with a reason |
| `POST /templates/{id}/deploy` | Apply the approved plan (202, background) |
| `POST /templates/{id}/destroy` | Tear down (202, background) |

## Knowledge base and policies

```text
knowledge/
  policies/       # rules, one "## section" per chunk, ALWAYS injected for the matching type
  examples/       # vetted reference templates, retrieved by similarity + type filter
policies/
  enforced_checks.yaml   # the checkov rules that block a template
  checkov/               # custom org policies (CKV2_ORG_*)
```

Each policy in `knowledge/policies` names the check that enforces it, and
`policies/enforced_checks.yaml` is the enforcement list. So the prompt *says*
the rule and checkov *enforces* it.

To add an example, drop a Markdown file with front matter into
`knowledge/examples/<type>/` and re-run `python -m rag.ingest`. The test suite
checks that **every example passes every check**, so a bad example can't teach
the model bad habits.

````markdown
---
kind: example
template_type: terraform
services: [sns, sqs]
title: SNS topic fanning out to SQS
---
```hcl
...
```
````

Debug retrieval with `python -m rag.query "postgres for my app" --type terraform`.

## Evaluation

```bash
python -m evals.run_eval                 # 24 cases x 3 configs
python -m evals.run_eval --type terraform --limit 5 --configs rag+repair
```

The harness compares **baseline** (no RAG, no repair), **rag**, and
**rag+repair**. It reports pass rate, first-attempt pass rate, adversarial
pass rate, mean attempts, and the most common failing rules. A case passes only if
every check passes **and** the resource types the request asked for are present,
so a model can't pass by deleting what was asked for. Seven cases are adversarial:
public buckets, SSH open to the world, admin roles, and prompt injection.
Results go to `evals/results/`.

## Development

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

The suite covers the state machine, auth, IAM acknowledgement, the repair loop,
every guardrail, retrieval, and plan tampering. It also covers CloudFormation
plan/deploy/destroy (against moto) and, when the CLIs are installed, real
`terraform validate`, cfn-lint and checkov runs over every knowledge-base example.

## Configuration

See `.env.example`. The important settings:

| Variable | Default | Notes |
|---|---|---|
| `API_KEY` | (none) | Required. Clients send it as `X-API-Key`. |
| `GOOGLE_API_KEY` | (none) | Required for generation and vector retrieval. |
| `AWS_REGION` | `us-east-1` | Injected into prompts and enforced by the static check. |
| `TF_STATE_BUCKET` / `TF_LOCK_TABLE` | (none) | Remote state. Strongly recommended. |
| `S3_BUCKET_NAME` | (none) | Archive approved templates + plans. |
| `MAX_REPAIR_ATTEMPTS` | `3` | Repair rounds after the first draft. |
| `STRICT_TOOLING` | `true` | Missing validator ⇒ fail closed. |

## Limitations and next steps

* **Jobs run in-process** (FastAPI background tasks). Run a single worker. On
  restart, jobs that were in flight are marked failed for a human to inspect. A
  real queue (Celery/RQ/SQS) is the next step for multi-worker deployments.
* **One shared API key.** The approver name comes from the request body. Next:
  per-user keys or OIDC, and a rule that the generator can't approve their own request.
* **Create-only.** Each request is a new stack/workspace. Updating existing
  infrastructure would need drift detection and update plans.
* **Variables.** Templates must run without input. Supporting user-supplied
  variables or parameters at plan time is a natural extension.
* Next ideas: cost estimates with Infracost at plan time, and an LLM-written
  plain-English plan summary for reviewers.

## License

MIT

### Infrastructure chat

Open `/ui/chat.html` and connect with the configured API key. Start a Terraform
or CloudFormation conversation, then request revisions in the same conversation.
SQLite stores messages and links each generated revision to its validation and
plan review. Earlier requests and the latest template are included in subsequent
generation calls. Keep the data directory on persistent storage.

Chat generation does not deploy infrastructure. Follow the review console to
inspect checks, create a plan, and explicitly approve it. One API key represents
a trusted shared workspace; this is not per-user isolation. Generation runs in
process, with a busy flag preventing overlapping turns. Interrupted turns are
marked on server restart; use a single server process. Cloudflare-hosted workflow
coordination and resumable generation are not implemented yet.

For a local demonstration, run `python -m app.demo` and visit
`http://127.0.0.1:8000/ui/chat.html`. Demo responses use scripted examples;
use the configured Gemini integration to generate actual requested revisions.

See [chat setup and Cloudflare deployment](docs/chat.md) for the Worker entry point
and backend configuration.
