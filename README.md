# ApexOrchestrator

A self-hosted AI call recorder for the paper trail behind FibCatch. Compare what your agents spent this week, see how much went to calls FibCatch flagged, and follow a flag to the signed receipt. Every weekly review can be exported and checked against the ledger that produced it.

![Weekly review with sample data showing agent spending changes, FibCatch verdicts, and the cost of flagged calls](docs/weekly-review.png)

## Try it locally

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m apex demo
```

Open [the local dashboard](http://localhost:3000) to explore the read-only sample ledger. Python 3.11 or later is required.

On Windows, run the demo from PowerShell in the repository directory.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m apex demo
```

Open **Weekly review** in the dashboard. It compares the last seven complete UTC days with the preceding seven. Agents appear in order of the largest changes in known spend, including agents that started or stopped making calls. The review shows pricing coverage in both weeks and links to up to ten flagged receipts, with FAIL verdicts first. The flagged spend total includes every recorded WARN and FAIL in the selected week.

## Keep a verifiable weekly review

From a live ledger, choose a week ending date and select **Download review**. The JSON includes the report and the signed checkpoint used to render it. Each export stays tied to that checkpoint, even if an agent sends a late call for the same week.

With the source database and its signing key configured, verify the downloaded file locally. Substitute the path to your downloaded JSON.

```sh
python -m apex verify-review /path/to/apex-review.json
```

The command verifies the ledger, checks the file's keyed signature, and recalculates the figures through the saved sequence. Verification requires the source ledger and signing key. The demo uses a temporary ledger and key. In the JSON, amounts are integer billionths of a dollar, and a `null` known spend means all calls in that group were unpriced.

To collect the same JSON from a scheduled integration, use operator authentication with `GET /api/v1/review`. The optional `end=YYYY-MM-DD` selects a completed UTC day as the end of the review. Omitting it selects yesterday UTC.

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
