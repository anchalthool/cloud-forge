# Conversational CloudForge

Open `/ui/chat.html` on the running FastAPI service. The review console also
has a **Chat** link. Use the same API key as the review console.

1. Choose Terraform or CloudFormation and describe the infrastructure.
2. Generate a revision. The existing RAG, validation, policy checks, and bounded
   repair loop run for every turn.
3. Follow up with changes such as “Keep logs for 90 days in the same region.”
4. Open the revision's review link to inspect its code and checks, create a plan,
   and explicitly approve it before deploying.

Each turn creates a fresh infrastructure request. Earlier approvals never transfer
to a new revision. Chat itself cannot plan, approve, deploy, or destroy resources.
Revisions are independent requests, **not in-place updates of deployed stacks**.
Do not deploy multiple revisions expecting them to share Terraform state or an
existing CloudFormation stack. That requires a separate stack-update workflow.

## Memory and execution

Conversations, messages, and links to generated requests are stored in the existing
SQLite database under `DATA_DIR`. Refreshing the page or restarting the server
preserves them. The browser stores only the selected conversation ID and API key.
Follow-up prompts include earlier user requirements and the latest generated
template, while the pipeline continues to retrieve security policies.

Context is bounded to 24,000 characters of user requests and an 80,000-character
previous template. A full conversation returns a clear error rather than silently
forgetting requirements. These are prompt limits, not a guarantee of model recall;
review generated code for functional correctness as well as policy compliance.

Only one turn per conversation can run at a time. Claims are atomic in SQLite;
different conversations can run independently. Failed requests remain in history.
Startup releases interrupted turns with a visible recovery message. Run **one
Uvicorn process**, as startup recovery assumes exclusive ownership of background
jobs. Generation runs synchronously in FastAPI's thread pool; this is not a durable
job queue. A disconnected browser can reconnect to poll the conversation state.

This is a shared trusted workspace protected by one API key. All key holders can
read all conversations. Public multi-user hosting needs per-user authentication,
ownership enforcement, rate limits, and a durable queue before broader release.

## Run locally

Use the repository's existing installation and `.env` instructions. For real
generation configure `GOOGLE_API_KEY`, `API_KEY`, Terraform, Checkov, and cfn-lint.
Then run:

```sh
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

To inspect the UI without cloud credentials:

```sh
python -m app.demo
```

Demo mode uses scripted examples. It saves conversation state but does not
implement arbitrary follow-up changes. It does not deploy anything to AWS.

## Cloudflare entry point

The included Worker serves static UI assets and routes `/health`, `/templates`,
and `/conversations` to the Python API. Gemini, retrieval, validation tools, and
SQLite stay on the Python host. This is a hybrid architecture, not a migration
of the validation pipeline to Cloudflare Workflows or Durable Objects.

1. Host FastAPI at a reachable HTTPS origin with persistent storage. Keep demo
   mode off for real usage. Restrict access to your trusted workspace.
2. Set `API_ORIGIN` in `wrangler.toml` to that origin, without a path.
3. Install Wrangler and run `npx wrangler dev` to inspect the Worker locally.
4. When ready to publish, run `npx wrangler deploy` using your Cloudflare account.
5. Open the Worker URL and enter the API key. Keys are forwarded to the API;
   they are not embedded in Worker code or configuration.

Worker/API request timeouts still apply to long generations. For production-scale
workloads, move generation into a durable queue and return a job ID to poll.

Worker routing checks: `node --test cloudflare/worker.test.mjs`.
Backend checks: `python -m pytest`.

## Integrated console

Chat now opens at `/ui/index.html#/chat` inside the main console. It uses the
console API key dialog and authenticated API client. Old `/ui/chat.html` links
redirect to this route. Return to Chat from any revision to resume the saved
conversation. Localhost and the Cloudflare domain still have separate browser
storage, so each origin needs its key entered once.

Explicit `queue named ...` requests now receive a functional name check in
addition to security/tool checks. A missing literal CloudFormation `QueueName`
or Terraform `name` enters the existing repair loop. This bounded check does
not verify arbitrary natural-language requirements or computed queue names.
The console displays the latest user message for legacy chat request records,
while preserving the full generation context in backend storage.
