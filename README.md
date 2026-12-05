# ApexOrchestrator

A self-hosted AI call recorder for the paper trail behind FibCatch. Send call metadata to one endpoint and see what each model and agent call cost. The dashboard verifies the signed call log before it displays spend.

## Try it locally

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m apex demo
```

Open [the local dashboard](http://localhost:3000) to explore the read-only sample ledger. Python 3.11 or later is required.

## Record your own calls

Create a ledger, send a test event, and connect an n8n workflow with the [five-minute setup guide](docs/setup.md). The [v1 spec](docs/v1.md) describes the product scope and proposed hosted plans.

- **Overview** shows UTC daily spend, spend by provider and model, and recent calls.
- **Call log** shows each event’s usage, reported or estimated cost, FibCatch verdict when supplied, and signed receipt. Download a checkpoint to verify later.
- **Budget** projects 30 days of known spend and alerts in the dashboard when recorded or projected spend reaches the configured budget.

## Recorder API

Send `POST /api/v1/calls` with `Authorization: Bearer $APEX_INGEST_TOKEN` and a JSON body.

| Field | Format |
| --- | --- |
| `call_id` | Stable ID for a single provider call, up to 128 characters. Use letters, numbers, dots, underscores, colons, slashes, or hyphens. Start with a letter or number. |
| `occurred_at` | RFC 3339 timestamp with an offset, converted to UTC. |
| `provider`, `model`, `agent` | Identifiers for the billing provider, model, and submitting agent. |
| `status` | `succeeded` or `failed`. |
| `input_tokens`, `output_tokens` | Optional nonnegative integers or `null`. |
| `cost_usd` | Nonnegative USD decimal string with up to nine decimal places. Use `null` or omit it if the price is unknown. |
| `cost_source` | `reported` (the default for priced calls), `estimated`, or `unknown` (the default for unpriced calls). |
| `fibcatch_verdict` | Optional `PASS`, `WARN`, or `FAIL` from FibCatch for the call that produced the checked answer. |

The request schema accepts metadata only. The server returns `201` for a new call, `200` with the original receipt for an identical retry, and `409` for an ID that already has different metadata. A receipt includes the sequence, ledger ID, recorded time, entry hash, previous hash, and `receipt_path` for the operator’s dashboard.

## Verify the log

Each entry and the ledger head have HMAC-SHA256 signatures. The dashboard verifies them before displaying results. The ingest endpoint checks the signed head and last entry before appending. Keep the signing key separate from the database.

Download a checkpoint from **Call log** and retain it separately. Use it to verify that a restored ledger still includes all entries up to that checkpoint.

```sh
python -m apex verify --checkpoint /path/to/apex-checkpoint.json
```

An operator who controls both the database and signing key can rewrite history. Independently retained checkpoints detect edits or rollback through the retained sequence. The accuracy and completeness of recorded metadata depend on the agents that submit it.

## License

[BSD 2-Clause](LICENSE)
