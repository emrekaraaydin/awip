# AWIP — Agentic Web Intelligence Pipeline

A multi-role, local-first agentic pipeline that autonomously searches the web, scrapes relevant sources, and analyzes content using a locally hosted LLM — with zero data leaving your machine.

---

## What It Does

AWIP is not a chatbot. It is a background intelligence pipeline designed to run autonomously, collect real-time web data, and extract structured, actionable insights — without relying on external AI APIs.

You select a professional role and an optional target. The system does the rest:

1. Generates a search query from your role + target
2. Fetches real URLs via DuckDuckGo
3. Scrapes and cleans HTML content asynchronously
4. Filters outdated content by publication date
5. Truncates data to fit the LLM context window safely
6. Analyzes content using a locally running Llama 3.1 8B model
7. Outputs a structured Markdown table
8. Saves a full audit log and performance metrics

---

## Roles

| Role | Focus |
|------|-------|
| `cyber_analyst` | CVE vulnerabilities, patches, exploits |
| `medical_analyst` | FDA/EMA approvals, clinical trials |
| `financial_analyst` | Interest rates, earnings, macro indicators |
| `legal_auditor` | GDPR, KVKK, regulatory enforcement |

---

## Why Local LLM?

Commercial AI interfaces are built for humans. This pipeline is built for machines.

- **Data Privacy**: No data sent to external servers. Suitable for sensitive domains (finance, health, legal).
- **Automation**: Runs headlessly via cron jobs or scripts. No human interaction required.
- **Cost**: No API fees. Only electricity.

---

## Usage

```bash
python main.py --role cyber_analyst --target "Microsoft"
python main.py --role medical_analyst --target "FDA"
python main.py --role financial_analyst --target "Federal Reserve"
python main.py --role legal_auditor --target "GDPR"
```

Omit `--target` for a general scan based on the selected role.

---

## Installation

```bash
pip install -r requirements.txt
```

Requires [Ollama](https://ollama.com) running locally with `llama3.1` pulled:

```bash
ollama pull llama3.1
```

---

## Architecture

```
START
  └── url_generator     # DuckDuckGo real-time search
        └── web_fetcher # Async HTTP requests (httpx + asyncio.gather)
              └── llama_agent  # Local LLM analysis (Ollama)
                    └── save_log  # Audit trail
END
```

## Output Files

| File | Description |
|------|-------------|
| `agent_audit_log.txt` | Full transcript of each run |
| `metrics.txt` | Token counts, inference time, model stats per run |

---

## Technical Decisions

- **LangGraph** for stateful node-based pipeline orchestration
- **asyncio + httpx** for concurrent URL fetching without blocking
- **BeautifulSoup** for HTML sanitization and noise removal
- **Publication date filtering** to discard outdated content
- **45,000 character truncation** to stay within safe context window limits
- **num_ctx: 16384** to balance performance and coherence on 8B model

---

## Limitations

- Source sites may block scraping (403 errors)
- DuckDuckGo may rate-limit under heavy usage
- Small model (8B) may struggle with very large CVE or regulatory datasets
- Content quality depends on DDG search results

---

*Built on M2 MacBook Air · Llama 3.1 8B · LangGraph · May 2026*