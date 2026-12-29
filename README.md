# FilingBot

FilingBot reads stock trades that company insiders report to the US market regulator and sends a Telegram alert when one looks important.

[![CI](https://github.com/PrielKrishtal/filingbot/actions/workflows/lint.yml/badge.svg?branch=main)](https://github.com/PrielKrishtal/filingbot/actions/workflows/lint.yml)
![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis Streams](https://img.shields.io/badge/Redis-Streams-CC2222?logo=redis&logoColor=white)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)

<p align="center">
  <img src="assets/alert.png" width="680" alt="Telegram alert rated HIGH: the CEO of Microchip Technology bought $1.9M of company stock, with the trade details and a short explanation">
  <br>
  <em>A real alert from FilingBot</em>
</p>

## What it does

When executives, directors or major shareholders of a US public company trade its stock, they must report it to the SEC, usually within two business days. The reports are public, but most of them are routine, such as stock grants.

1. **Collect.** Every 5 minutes, FilingBot checks the SEC's public feed for new reports, called Form 4 filings.
2. **Read.** It extracts who traded, which company, how much and at what price.
3. **Rate.** Fixed rules handle routine transactions. An LLM rates open-market buys and sells as HIGH, MEDIUM, LOW or NOISE, and explains why.
4. **Alert.** HIGH and MEDIUM trades go to Telegram. Each user follows all companies or a personal watchlist.

## By the numbers

Production figures from December 2026.

| Measure | Result |
|---|---|
| Live since | October 2026 |
| Filings processed | 18,000+ from 3,300+ companies |
| Rated HIGH or MEDIUM | 3,100+ |
| Resolved without an LLM call | 62% |
| Automated tests | 60+ |
| Docker image size | 1.8 GB reduced to 427 MB |

## Architecture

![Architecture diagram: SEC EDGAR to ingestion, classification, notification and Telegram, connected by Redis Streams, with PostgreSQL as the database](assets/architecture.svg)

The ingestion service finds a new filing on EDGAR, the SEC's filing system, saves it to PostgreSQL and publishes its ID to `filing.raw`. The classification worker loads the filing and applies the rules. If it is an open-market buy or sell, the worker asks the LLM for a rating and includes a summary of the insider's earlier filings at that company. Types that have no rule and are not buys or sells are stored without a rating.

The worker saves the rating and publishes the ID to `filing.classified`. The notification worker then sends HIGH and MEDIUM filings to the users who follow that company. Each service runs in its own container, and stream messages carry only the filing ID, so every worker reads the filing itself from PostgreSQL.

## Key decisions

- **Redis Streams between services.** I chose Redis Streams with consumer groups over Celery or RabbitMQ. A slow LLM call never blocks ingestion, and new messages wait in the stream while a worker is down. The same Redis also holds the poll cursor and the bot's rate limits, so there is one less system to run.
- **Rules before the LLM.** Stock grants and tax withholding are not decisions the insider made, so a rule marks them as NOISE. Only open-market buys and sells reach the LLM. This saves quota and keeps routine results predictable.
- **Validated LLM output.** Groq must return JSON that matches a schema generated from the Pydantic model, and the code validates the reply again. An invalid answer never reaches the database or a user.
- **Duplicates rejected by the database.** Each filing's SEC accession number has a unique constraint in PostgreSQL. A check in code could miss a duplicate when two polls overlap. The constraint cannot.
- **Two models with separate cooldowns.** Each Groq model has its own limits, so the worker tracks them separately. It respects the wait time Groq sends and uses the second model in the meantime.
- **One ID across the pipeline.** Logs and Sentry errors carry the filing's accession number, so one search shows what happened to a filing in every stage.

## When things fail

| Problem | What happens |
|---|---|
| Groq rate limit or server error on `gpt-oss-120b` | The same request goes to `gpt-oss-20b`, and the first model rests until its wait time ends |
| Both models unavailable | The filing returns to `filing.raw`. If the whole batch is waiting, the worker pauses for up to 5 minutes |
| LLM output fails validation | One retry that includes the validation error, then `filing.dead_letter` |
| Unexpected error in a worker | The error is logged and reported to Sentry, the message goes to `filing.dead_letter`, and the worker continues |
| The same filing arrives twice | The database rejects the second copy and nothing is published |
| Filing is older than 24 hours | Buys and sells skip the LLM, and no alert is sent |
| Nightly backup fails | The script stops and sends me a Telegram message. Each dump is checked before upload |

## Tech stack

| Area | Tools |
|---|---|
| Services | Python 3.11, FastAPI, APScheduler, python-telegram-bot |
| Data | PostgreSQL 16, SQLAlchemy (async), Alembic |
| Messaging | Redis Streams |
| LLM | Groq API (`gpt-oss-120b`, `gpt-oss-20b`), Pydantic |
| Fetching and parsing | httpx, lxml |
| Monitoring | Sentry, structured JSON logs |
| Hosting | Docker Compose on an Oracle Cloud VM, backups in OCI Object Storage |
| Quality | pytest, ruff, pre-commit, GitHub Actions |

## Run it locally

You need Docker, a bot token from [@BotFather](https://t.me/BotFather) and a [Groq API key](https://console.groq.com/keys).

```bash
git clone https://github.com/PrielKrishtal/filingbot.git
cd filingbot
cp .env.example .env    # add your keys, and your name and email for the SEC
docker compose up -d postgres redis
docker compose run --rm ingestion alembic upgrade head
docker compose up -d --build
```

Send `/start` to your bot and choose which companies to follow. The first poll runs after 5 minutes and reads only filings published since startup.

### Run the tests

This needs Python 3.11 and the `.env` file from the previous step. The placeholder values are enough. Tests that need Redis are skipped if it is not reachable.

```bash
pip install -r requirements.txt
ruff check .
pytest
```

## Known limitations

- Only the first transaction in a filing is read.
- Insider history starts when FilingBot went live, so older trades are unknown.
- Each poll reads one page of the SEC feed, so a very large burst can be missed.
- Failed messages stay in `filing.dead_letter` and are not replayed automatically.
- Prices are taken as reported in the filing.

<details>
<summary><strong>Project structure</strong></summary>

```
filingbot/
├── ingestion/            # EDGAR poller, Form 4 parser, scheduler
├── workers/
│   ├── classification/   # rules, LLM calls, insider history
│   └── notification/     # alert text and Telegram delivery
├── telegram_bot/         # bot commands and watchlists
├── core/                 # settings, schemas, database, Redis, logging
├── alembic/              # database migrations
├── scripts/              # nightly backup
├── tests/
├── docker-compose.yml
└── Dockerfile
```

</details>

---

Built by [Priel Krishtal](https://prielkrishtal.github.io/)
