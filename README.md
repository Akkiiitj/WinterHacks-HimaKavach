# WinterGuard UPI (V1.1)

Evidence-graph verification engine for Indian winter and festive donation appeals.

WinterGuard takes a donation QR image or `upi://pay?...` link (plus optional campaign URL and user-observed UPI app screen text) and builds a provenance-backed **Evidence Graph** separating **Observed Risk (`R`)** from **Evidence Coverage (`Cov`)**.

---

## Core Engineering Rules (Zero Hardcoding)
- **Strict LLM barrier:** Python deterministic code extracts all domains, URLs, VPAs, IDs, and metadata. Amazon Bedrock may **only** optionally suggest follow-up search query strings (which must re-run through Tavily + Python extraction) and summarize verified graph edges citing `[edge_id]` tokens.
- **Honest status vocabulary (`6 states`):** `observed`, `not_found`, `unavailable`, `missing`, `contradictory`, `manual_review`. Unavailable or missing sources are never treated as clean or as fraud.
- **Tavily-only search:**  No silent fallback scraping provider. If `TAVILY_API_KEY` is missing/down, discovery reports `unavailable`.
- **`PspAdapter` V1 boundary:** No live NPCI/bank KYC API is integrated in V1 (`psp_adapter` explicitly returns `unavailable`; QR `pn` and user-entered screen text are never substituted as bank KYC).
- **In-memory QR decode:** Uploaded QR screenshots are decoded in RAM and discarded immediately (no S3 storage).

---

## 6-Stage Pipeline
1. **QR & Claim Extraction (`services/qr_extractor.py`)** — Decodes QR image (`zxing-cpp` + OpenCV) or `upi://` URI (`pa`, `pn`, `mc`, `am`, `tn`).
2. **Web Discovery (`services/discovery.py` + `providers/tavily_provider.py`)** — Runs Tavily queries, ranks candidate org domains by name/VPA affinity, and filters out unrelated directories/aggregators.
3. **Bounded Concurrent Collectors (`services/collector_runner.py` + `collectors/`)**
   - `domain_intel.py`: `python-whois` + IETF RDAP JSON fallback + TLS cert check + DNS (`MX`/`SPF`) + SSRF private-IP guard (`http_safety.py`).
   - `web_crosslink.py`: Checks `robots.txt`, scans bounded pages (`/`, `/donate`, `/winter-drive`, `/contact`, `/about`) up to 2 MB, extracts text VPAs + decodes QR `<img>` assets, or falls back to `site:` search if blocked.
   - `adverse_search.py`: Whole-word adverse keyword search excluding anti-fraud/cyber-safety awareness interviews.
   - `registry_adapter.py`: Modular V1 active adapters (`ngodarpan_web_adapter.py`, `public_reg_extractor.py`, `manual_review.py`).
   - `psp_adapter.py`: Returns `unavailable` in V1.
4. **Identity Resolution & Graph (`services/identity_matcher.py` + `services/graph_engine.py`)** — Multi-stage deterministic normalisation (Unicode NFKC, suffix/affix trace), bounded compound-word segmentation (`AARDANAPAYMENT` ↔ `Aaradana`, `AADARANATHEHOMEFORORPHANEDNEEDYST`), initials (`S K Iyer` ↔ `Suresh Kumar Iyer`), RapidFuzz + character similarity, ambiguity ranking, and `nx.MultiDiGraph` provenance (lexical matches remain `candidate` / `inferred` leads and never lower risk without independent evidence). See [docs/IDENTITY_MATCHING.md](docs/IDENTITY_MATCHING.md).
5. **Dual-Axis Scoring & Hard Rules (`services/risk_engine.py` + `config/risk_rules.py`)**
   - Weights: Public Entity Linkage (`0.15`), PSP Bank-KYC (`0.10`, unavailable in V1 → max V1 Cov = `0.90`), Governance (`0.20`), Payment C   - Hard Rules: `HR-1` (Verified Domain VPA Contradiction → High Risk), `HR-2` (`Cov < 0.40` → Insufficient Evidence Gate), `HR-3` (Unlinked Personal VPA → Caution).
onsistency (`0.20`), Web/Domain (`0.15`), Campaign Proof (`0.10`), Adverse Media (`0.10`).
6. **Persistence & Grounded Explainer (`repositories/` + `services/explanation_service.py` + `explanation_validator.py`)** — Saves `InvestigationReport` to SQLite (local) or DynamoDB (AWS), invokes Bedrock Claude with Pydantic + semantic citation validation, and falls back deterministically if validation fails.

---

## Project Structure
```text
winterguard-upi/
├── .env.example
├── docker-compose.yml
├── README.md
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py
│   │   ├── api/routes.py
│   │   ├── config/ (settings.py, risk_rules.py)
│   │   ├── models/ (evidence.py, graph.py, investigation.py)
│   │   ├── providers/ (tavily_provider.py, bedrock_claude_provider.py)
│   │   ├── collectors/ (http_safety.py, domain_intel.py, web_crosslink.py, adverse_search.py, psp_adapter.py, registry_adapter.py, registries/)
│   │   ├── repositories/ (base.py, sqlite_repository.py, dynamodb_repository.py)
│   │   └── services/ (qr_extractor.py, discovery.py, collector_runner.py, identity_matcher.py, graph_engine.py, risk_engine.py, explanation_service.py, explanation_validator.py, investigation_service.py)
│   └── tests/test_pipeline_scenarios.py
└── frontend/
    ├── Dockerfile
    ├── package.json
    ├── vite.config.ts
    └── src/ (App.tsx, types.ts, api/client.ts, graph/EvidenceGraph.tsx, components/ProvenanceDrawer.tsx, components/RiskMeters.tsx)
```

---

## Local Development Setup (Tested & Working)

### 1. Backend
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
copy ..\.env.example .env
# Edit backend\.env and add TAVILY_API_KEY=tvly-...
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```
Check readiness at `http://localhost:8000/ready`.

### 2. Frontend
```powershell
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`.

### 3. Run Automated Tests
```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v
```
*(Current status: 17/17 tests passing; frontend `npm run build` passing.)*

---

## AWS Deployment Guide (Handoff Checklist)

The codebase switches from local mode (`SQLite` + deterministic explanation fallback) to AWS mode purely via environment variables—no code edits required:

### 1. Amazon DynamoDB
- Create table: **`winterguard_investigations`**
- Partition key: **`investigation_id`** (`String`)
- Billing mode: On-demand (`PAY_PER_REQUEST`)

### 2. AWS App Runner (`backend/Dockerfile`)
- Deploy `backend/` using `backend/Dockerfile` (exposes port `8000`).
- Set environment variables:
  ```env
  APP_ENV=prod
  STORAGE_BACKEND=dynamodb
  DYNAMODB_TABLE_NAME=winterguard_investigations
  AWS_REGION=ap-south-1
  TAVILY_API_KEY=<your-tavily-key>
  ENABLE_BEDROCK_EXPLAINER=true
  ENABLE_LLM_QUERY_PLANNER=false
  BEDROCK_MODEL_ID=anthropic.claude-3-5-haiku-20241022-v1:0
  MAX_FETCH_BYTES=2097152
  CORS_ORIGINS=https://<your-amplify-domain>
  ```
- **IAM Instance Role (Least Privilege):**
  - DynamoDB: `dynamodb:PutItem`, `dynamodb:GetItem`, `dynamodb:DescribeTable` on the `winterguard_investigations` table ARN.
  - Bedrock: `bedrock:InvokeModel` on the configured model ARN (note: if AWS credits don't cover Anthropic Marketplace billing, set `BEDROCK_MODEL_ID` to an enabled AWS-native Bedrock model such as `amazon.nova-lite-v1:0`—`bedrock_claude_provider.py` uses the unified Bedrock `converse` API).
  - CloudWatch Logs: App Runner default logging captures structured JSON telemetry (`collector_latencies_ms`, `collector_statuses`, `risk_band`, `coverage_score`).

### 3. AWS Amplify (`frontend/`)
- Connect `frontend/` (build command: `npm run build`, output directory: `dist`).
- Set build environment variable:
  ```env
  VITE_API_BASE_URL=https://<your-app-runner-url>
  ```
- Ensure `CORS_ORIGINS` on App Runner matches the final `https://...amplifyapp.com` URL.

---

## API Endpoints
- `POST /api/v1/investigations` — Multipart `qr_image` and/or `upi_uri`, optional `campaign_url`, optional `user_observed_screen_text`
- `GET /api/v1/investigations/{id}` — Full persisted `InvestigationReport`
- `GET /api/v1/investigations/{id}/graph` — React Flow nodes and edges
- `GET /api/v1/investigations/{id}/evidence` — Evidence records with provenance
- `GET /health` & `GET /ready` — Liveness and configuration readiness
