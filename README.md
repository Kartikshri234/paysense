# PaySense

A personal finance and budgeting app built for Indian UPI spending. Paste bank/PhonePe SMS alerts or upload CSV/PDF statements, automatically deduplicate and categorize cryptic merchant strings, and get a dynamic **Safe-to-Spend daily limit** plus an optimized monthly savings plan.

> Note: PhonePe does not expose a public API for personal transaction history (only merchant payment APIs). PaySense ingests exported PhonePe/bank PDF and CSV statements, copied UPI SMS alerts, and manual entries.

## What it does

- **Statement, SMS & email ingestion:** Parses multi-line bank PDF statements (including HDFC-style balance-delta PDFs where Debit/Credit is verified mathematically via closing balance), PhonePe PDF/CSV exports (`pdfplumber`), multi-line UPI SMS alerts, forwarded `.eml` bank alert emails, and read-only **Gmail OAuth sync** (`gmail.readonly`, Fernet-encrypted tokens).
- **Reimbursement & split-bill netting (`/transactions/`):** Automatically suggests matching debit ↔ credit pass-through pairs across different parties (e.g., paying a bill or exam fee for friends who send you back the exact amount within a few days). Confirming a pair removes both halves from spend, income, anomaly alerts, forecasts, and Safe-to-Spend math — with one-click Undo.
- **Accounts & encrypted UPI handles:** Manage personal bank accounts and UPI IDs on `/accounts/` (Fernet-encrypted at rest, masked on display) to improve self-transfer detection.
- **Deduplication & cleanup:** Matches exact UTRs and fuzzy amount/time/merchant windows so importing both an SMS alert and a bank statement doesn't double-count. Flags self-transfers and refunds separately.
- **Hybrid ML categorizer & model registry:** Word + character n-gram TF-IDF Logistic Regression handles truncated narrations like `UPI/6352.../DR/ZOMAT/ICIC`. Low-confidence predictions fall back to keyword rules, manual category corrections persist as user overrides, and `manage.py retrain_categorizer` (or `/ml-metrics/`) retrains with a regression guard logged to `ModelRun`.
- **Daily Safe-to-Spend engine & calendar strip:** Locks fixed commitments (rent, hostel, WiFi, SIP, EMIs) and savings target first, applies weekday/weekend spend weights learned from history, spreads overspend recovery across several days instead of dropping tomorrow to ₹0, shows a day-by-day allowance strip across the month, includes a quick-log expense bar + live *"What if I spend ₹X today?"* recovery calculator, and lets you lock daily surplus into a savings vault.
- **Ask your ledger (`/ask/`):** Deterministic natural-language Q&A (*"How much did I spend on food on weekends last month?"*, *"Top 5 merchants this year"*, *"Small payments under 100"*) mapped to safe read-only Django ORM queries with an auditable filter trace — zero hallucinated math.
- **Constraint-optimized monthly plan:** Uses `scipy.optimize` (SLSQP) to solve for category caps that hit your savings target while protecting essential categories (groceries, health, bills, travel). Includes a live **What-If savings slider** comparing the optimized plan against a 50/30/20 baseline and updating goal ETAs.
- **Analytics & alerts:** Reality check (your onboarding guesses vs. trailing actual spend), micro-spend leakage tracker (`≤ ₹100` payments), recurring UPI autopay detection with one-click **Lock as fixed bill**, month-close review + printable/PDF report & JSON export, anomaly flags (per-category robust z-score + Isolation Forest), and P10–P90 cumulative spend forecasts.
- **Privacy, audit & Indian formatting:** VPAs, account suffixes, and Gmail tokens are encrypted at rest with Fernet and masked in the UI. `/privacy/` adds an `AuditEvent` log, portable JSON archive export, ledger wipe, and permanent account deletion. Custom `inr` / `inr_signed` template filters format amounts cleanly with Indian lakh/crore grouping (`₹1,92,000`, `-₹3,550`). `.gitignore` blocks `.env`, local SQLite DBs, and personal PDF/CSV files from ever being committed.

## Architecture

```mermaid
flowchart LR
    A["SMS / CSV / PDF / .eml / Gmail OAuth"] --> B["Parsers & Normalization"]
    B --> C["UTR + Fuzzy Deduplication<br/>Self-Transfer & Refund Detection"]
    C --> D["Fernet Encryption<br/>Masked VPAs & Account IDs"]
    D --> E["Hybrid Categorizer<br/>Char+Word TF-IDF + Rule Fallback"]
    E --> F["PostgreSQL / SQLite Ledger<br/>(+ AuditEvent & ModelRun)"]
    F --> G["ML Analytics<br/>Anomaly · Recurring · P10–P90 Forecast"]
    F --> H["Safe-to-Spend Engine &<br/>SciPy SLSQP Budget Optimizer"]
    F --> I["Ask Ledger Q&A<br/>Deterministic ORM Queries"]
    G --> J["Django Templates + DRF APIs<br/>Chart.js Dashboards"]
    H --> J
    I --> J
```

## Tech stack

- **Backend:** Python 3.12+ (tested on Python 3.14), Django, Django REST Framework
- **Database:** PostgreSQL in Docker Compose (SQLite dev fallback via `USE_SQLITE=1`)
- **Async jobs:** Celery + Redis (runs synchronously when `REDIS_URL` is empty)
- **ML & optimization:** scikit-learn, SciPy, NumPy, pandas, pdfplumber
- **Frontend:** Django templates, HTML5, CSS3, vanilla JavaScript, Chart.js
- **Testing & ops:** pytest, pytest-django, Docker Compose, GitHub Actions CI

## ML categorizer benchmarks

Measured on 1,500 synthetic noisy Indian UPI narrations across 15 categories (`python -m ml.evaluate`). Roughly 25% of merchant templates are held out to test generalization to brand-new merchants:

| Split | Samples | Rule Baseline (Macro F1) | ML Only (Macro F1) | Hybrid Confidence-Gated (Macro F1) |
| :--- | ---: | ---: | ---: | ---: |
| Validation (noisy/truncated) | 282 | 0.712 | **0.978** | 0.947 |
| Unseen merchants (holdout) | 375 | 0.621 | 0.574 | **0.688** |

Pure ML scores strongly on noisy variants of known merchants but slightly trails keyword rules on completely unseen brand names. Routing low-confidence ML predictions (`< 0.42`) to keyword rules boosts unseen-merchant macro F1 by **+6.7 points** over rules alone and **+11.5 points** over pure ML.

*(These numbers are from a reproducible synthetic benchmark — you can inspect per-class F1 and top confusions in the app at `/ml-metrics/`.)*

## Local setup

```bash
git clone https://github.com/Kartikshri234/paysense.git
cd paysense

pip install -r requirements.txt
cp .env.example .env

python manage.py migrate
python -m ml.evaluate
python manage.py runserver
```

Open `http://127.0.0.1:8000/register/` to create your own account, complete **Setup & Bills** (`/onboarding/`), and import your real data on `/import/` (PhonePe/bank PDF or CSV statements, pasted UPI SMS alerts, forwarded `.eml` emails, or read-only Gmail OAuth sync). A downloadable CSV format example is available directly on `/import/`.

## Running with Docker Compose (PostgreSQL + Redis + Celery)

```bash
cp .env.example .env
# Set a strong DJANGO_SECRET_KEY and FIELD_ENCRYPTION_KEY in .env
docker compose up --build
```

The app runs on `http://127.0.0.1:8000` backed by PostgreSQL 16, Redis 7, and a separate Celery worker container.

## Running tests

```bash
pytest
```

## Project layout

```text
config/     Django settings, Celery app, URL routing
core/       Auth, onboarding, financial profile, fixed bills, savings goals
ledger/     Transactions, Fernet security, SMS/CSV/PDF parsers, dedup, import pipeline
ml/         Synthetic UPI dataset, hybrid categorizer, evaluation, anomaly, recurring, forecast
planner/    Safe-to-Spend engine, SciPy budget optimizer, analytics, DRF APIs
templates/  Server-rendered Django templates
static/     Stylesheet and Chart.js / fetch scripts
tests/      Unit and integration tests
```

## Roadmap

- Account Aggregator (Setu AA sandbox) connector for consent-based bank feeds
