# Five-minute setup

## 1. Start the recorder

On macOS or Linux with Python 3.11+, run these commands from the ApexOrchestrator checkout. The local secrets file is created once and stays with your ledger across restarts.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

umask 077
mkdir -p data
python - <<'PY'
from pathlib import Path
from secrets import token_urlsafe

config = Path("data/apex.env")
if not config.exists():
    with config.open("x") as file:
        for name in ("APEX_INGEST_TOKEN", "APEX_DASHBOARD_TOKEN", "APEX_SIGNING_KEY"):
            file.write(f"{name}={token_urlsafe(32)}\n")
PY
set -a
. data/apex.env
set +a
python -m apex init
python -m apex serve
```

Open http://localhost:3000 and sign in as `operator` with your `APEX_DASHBOARD_TOKEN` from `data/apex.env`. Keep the signing key available for verification and backup recovery. Give agents only the ingest token.

## 2. Send a test event

In a second terminal, load the same credentials and post a sample. Check **Call log** for the receipt. The example cost is an estimate.

```sh
set -a
. data/apex.env
set +a
curl --fail-with-body -sS http://localhost:3000/api/v1/calls \
  -H "Authorization: Bearer $APEX_INGEST_TOKEN" \
  -H 'Content-Type: application/json' --data @- <<JSON
{
  "call_id": "setup-$(date +%s)",
  "occurred_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "provider": "openai",
  "model": "gpt-4.1-mini",
  "agent": "first-test",
  "status": "succeeded",
  "input_tokens": 1000,
  "output_tokens": 250,
  "cost_usd": "0.0008",
  "cost_source": "estimated"
}
JSON
```

## 3. Connect n8n

1. Add an **HTTP Request** node after the node that calls your model. Send a **POST** to the recorder’s `/api/v1/calls` endpoint. Use the recorder hostname as seen by the n8n server or container. [HTTP Request node](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.httprequest)
2. Select **Generic Credential Type → Header Auth**. Set the header name to `Authorization` and the value to `Bearer <your APEX_INGEST_TOKEN>`.
3. Enable **Send Body**, set **Body Content Type** to **JSON**, and enter a JSON expression that maps the previous node’s result. For a non-streaming OpenRouter Chat Completions response, use the example below. [OpenRouter response and cost fields](https://learn.openrouter.ai/courses/first-request/read-the-response)

```javascript
{{ {
  call_id: "openrouter:" + $json.id,
  occurred_at: new Date($json.created * 1000).toISOString(),
  provider: "openrouter",
  model: $json.model,
  agent: "n8n-daily-digest",
  status: $json.choices?.[0]?.finish_reason === "error" ? "failed" : "succeeded",
  input_tokens: $json.usage?.prompt_tokens ?? null,
  output_tokens: $json.usage?.completion_tokens ?? null,
  cost_usd: $json.usage?.cost == null ? null : Number($json.usage.cost).toFixed(9),
  cost_source: $json.usage?.cost == null ? "unknown" : "reported"
} }}
```

Run the workflow once and confirm that the call appears in the log. For provider errors, connect the error output to a recorder node. Use a stable ID and timestamp captured for that attempt, the requested model, `status: "failed"`, and whatever usage and cost are available. Retry a failed recorder request with the same metadata. If your provider supplies token usage alone, use your own rates and mark the cost `estimated`, or send `null` until you have a price.

## Link a FibCatch verdict

For the call that produced the checked answer, keep the call metadata on the item as `apex_event` alongside the fields that FibCatch checks. Put the recorder’s HTTP Request node after the FibCatch Code node and use this JSON expression.

```javascript
{{ {
  ...$json.apex_event,
  fibcatch_verdict: $json.fibcatch?.verdict ?? null
} }}
```

The verdict is signed into the original receipt and appears in **Call log**. Resolve the response’s `receipt_path` against the recorder URL to link to the cost and verdict from your workflow. The receipt page uses the operator login.

## Run on a server

For agents on another machine, run the same app under a WSGI server on the recorder host and place it behind an HTTPS reverse proxy that forwards the `Authorization` header. Configure your agents with the HTTPS URL. Keep the SQLite database on a persistent local volume using `APEX_DB_PATH` and store the signing key in your secret manager.

```sh
python -m pip install gunicorn
gunicorn --bind 127.0.0.1:3000 'apex:create_app()'
```
