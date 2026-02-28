# ApexOrchestrator

**Self-hosted AI orchestration layer** — your personal control tower for LLMs.

A modular, future-proof toolkit that lets you:
- Call multiple AI providers (OpenAI, Anthropic, Grok/xAI, local Ollama, …)
- Automatically swap models based on cost, performance, or historical success
- Track every prompt/response with **immutable Merkle-tree logging**
- Monitor real-time & forecasted costs
- Get AI-driven suggestions to use cheaper/faster models
- Beautiful dashboard with cost projections (Prophet) and usage analytics

Because model providers will keep changing — **control & orchestration skills won't**.

## Features

- 🌐 Multi-provider support (OpenAI + Anthropic + local models out of the box)
- 🔄 **Auto-pilot** model selection using prompt similarity
- 💰 Precise cost tracking + 30-day cost forecasting
- 📜 Tamper-evident logging using simple Merkle tree
- 📊 Streamlit dashboard with live metrics & interactive prompt testing
- 🐳 Dockerized (API + Dashboard in separate services)
- 🔒 Self-hosted — your keys, your data, your rules

## Quick Start

```bash
# 1. Clone & enter
git clone https://github.com/sarcasticapes/apexorchestrator.git
cd apexorchestrator

# 2. Add your API keys in app/models.py

# 3. Launch (API on :8000, Dashboard on :8501)
docker compose up --build
```

Then open:

- Dashboard → http://localhost:8501
- API docs    → http://localhost:8000/docs

Test a prompt right in the dashboard or via curl:

```bash
curl -X POST http://localhost:8000/generate \
  -H "Content-Type: application/json" \
  -d '{"text": "Explain quantum entanglement in simple terms", "model": "auto"}'
```

## Project Layout

```
.
├── app/                    # Core application code
│   ├── main.py             # FastAPI server
│   ├── models.py           # Model abstraction & auto-swap logic
│   ├── logger.py           # Merkle-tree backed logging
│   ├── cost_tracker.py     # Cost calc + forecasting
│   └── dashboard.py        # Streamlit UI
├── data/                   # SQLite database (gitignored content)
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── .gitignore
└── README.md
```

## Roadmap Ideas

- [ ] xAI/Grok native integration
- [ ] Prompt templating & versioning
- [ ] Rate limiting & caching layer
- [ ] Export logs to JSON/CSV/Parquet
- [ ] Webhook notifications on high spend
- [ ] Full blockchain-style audit trail (IPFS + Merkle DAG)

## License

[MIT License](LICENSE)

Built with ♥ by SarcasticApeSquad • 2026
