# ClipVault Local — Full System & End-to-End Test Specification

## 1. Objective
Build **ClipVault Local**, a local-first, copyright-safe video discovery, legal filtering, visual keyframe extraction, VLM triage, and YouTube attribution export platform. The system helps creators find authentic Public Domain, CC BY, and royalty-free footage (e.g., archival footage of extinct animals) across open platforms, trace clips seen on Reels/Shorts back to clean public archives, screen out TV watermarks and AI-generated hoaxes using an open-source Vision-Language Model (VLM) running on Google Colab or locally, and export verified master clips with YouTube-compliant attribution credits.

---

## 2. Repository Structure

Build this exact monorepo layout:

```text
clipvault-local/
├── GEMINI.md
├── PROJECT_SPEC.md
├── KICKOFF_PROMPT.txt
├── README.md
├── .env.example
├── .gitignore
├── docker-compose.yml                  # Local MongoDB 7 + optional Mongo Express
├── .agents/
│   ├── rules/
│   │   ├── backend-rules.md
│   │   └── frontend-rules.md
│   └── skills/
│       └── e2e-verify/SKILL.md
├── backend/
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py                     # FastAPI app, CORS, lifespan, MongoDB index bootstrap
│   │   ├── core/
│   │   │   ├── config.py               # Pydantic BaseSettings
│   │   │   ├── db.py                   # Async MongoDB client + collection helpers + index creation
│   │   │   └── storage.py              # StorageBackend Protocol: LocalDiskStorage & CloudflareR2Storage
│   │   ├── models/
│   │   │   ├── job.py                  # SearchJob, JobCreateRequest, JobCounts, JobStatus
│   │   │   ├── candidate.py            # VideoCandidate, CandidateStatus, TrustTier, VLMVerdict, ReviewUpdate
│   │   │   └── export.py               # ExportManifest, AttributionItem, ReferenceTraceResponse
│   │   ├── connectors/
│   │   │   ├── base.py                 # BaseConnector ABC, NormalizedCandidate DTO, Async rate limiter
│   │   │   ├── query_expander.py       # Topic synonym/scientific-name & archival query builder
│   │   │   ├── wikimedia.py            # MediaWiki API + extmetadata parser
│   │   │   ├── internet_archive.py     # IA advancedsearch mediatype:movies PD/CC connector
│   │   │   ├── youtube_cc.py           # YouTube Data API v3 + 7-day cache + 50-ID videos.list
│   │   │   ├── pexels_pixabay.py       # Pexels + Pixabay video APIs (landscape & 9:16 vertical)
│   │   │   └── registry.py             # Async fan-out orchestrator with asyncio.Semaphore
│   │   ├── services/
│   │   │   ├── legal_gate.py           # Deterministic NC/ND/license parser & Uploader Trust Matrix
│   │   │   ├── frame_extractor.py      # Direct HTTP ffmpeg seeking + local yt-dlp fallback
│   │   │   ├── vlm_engine.py           # Shared prompt + adapters (colab_worker, ollama_local, openai_compatible, mock_test)
│   │   │   ├── lease_queue.py          # Atomic claim, heartbeat, submit, and stale-lease recovery
│   │   │   ├── pipeline.py             # Stages 1–4 orchestration & real-time job counter updates
│   │   │   ├── reference_tracer.py     # Reels/Shorts screenshot -> VLM cues -> Wikimedia/IA archive lookup
│   │   │   └── exporter.py             # Verified master downloader + manifest.json + youtube_credits.txt
│   │   └── api/v1/
│   │       ├── health.py               # GET /api/v1/health (DB, ffmpeg, storage checks)
│   │       ├── jobs.py                 # POST /api/v1/jobs, GET /api/v1/jobs, GET /api/v1/jobs/{id}
│   │       ├── candidates.py           # GET /api/v1/candidates, GET /{id}, PATCH /{id}/review, keyframe serving
│   │       ├── reference.py            # POST /api/v1/reference/trace
│   │       ├── workers.py              # POST /api/v1/workers/claim, POST /api/v1/workers/submit
│   │       └── exports.py              # POST /api/v1/exports/{job_id}, GET /api/v1/exports/{job_id}
│   └── tests/
│       ├── conftest.py                 # Isolated test DB, AsyncClient, synthetic ffmpeg MP4 fixture
│       ├── test_legal_gate.py
│       ├── test_connectors.py
│       ├── test_frame_extractor.py
│       ├── test_state_machine.py
│       ├── test_vlm_and_worker.py
│       ├── test_reference_and_export.py
│       └── test_live_smoke.py          # Marked @pytest.mark.live (Wikimedia + IA real API smoke test)
├── colab_worker/
│   ├── worker_core.py                  # Importable Python worker module (testable locally via pytest)
│   └── vlm_worker.ipynb                # Colab T4 notebook installing Ollama + Qwen3.5-9B & running worker_core
├── frontend/
│   ├── package.json
│   ├── playwright.config.ts
│   ├── src/
│   │   ├── api/client.ts               # Strict TypeScript API client & DTOs
│   │   ├── components/
│   │   │   ├── FilmstripCard.tsx       # 4-frame strip, trust & license badges, VLM verdict, Lens button
│   │   │   ├── StatusBadge.tsx
│   │   │   └── AttributionModal.tsx
│   │   ├── pages/
│   │   │   ├── SearchLauncher.tsx      # Topic input, expanded query chips, source toggles, live progress
│   │   │   ├── ReviewStudio.tsx        # Filter tabs, filmstrip grid, keyboard shortcuts (A=Verify, R=Reject)
│   │   │   ├── ReferenceTracer.tsx     # Drag-and-drop Reel/Short screenshot -> trace clean archives
│   │   │   └── ExportLibrary.tsx       # Export bundle trigger + copyable youtube_credits.txt
│   │   ├── App.tsx
│   │   └── main.tsx
│   └── e2e/
│       └── full-workflow.spec.ts       # End-to-end Playwright browser tests across all 4 pages
└── exports/                            # Gitignored local directory for exported master clips & credits
```

---

## 3. Database Schema & Mandatory Indexes (MongoDB)

Create these 3 collections and ensure indexes are created idempotently during FastAPI lifespan startup:

### 3.1 `search_jobs`
- `_id`: string (UUID)
- `topic`: string
- `expanded_queries`: list[str]
- `sources`: list[str] (`wikimedia`, `internet_archive`, `youtube_cc`, `pexels`, `pixabay`)
- `commercial_only`: bool (default `True`)
- `orientation`: Literal[`any`, `landscape`, `vertical`]
- `status`: Literal[`QUEUED`, `INGESTING`, `EXTRACTING`, `AWAITING_VLM`, `COMPLETED`, `FAILED`]
- `counts`: `{discovered, rule_rejected, ready_for_vlm, vlm_in_progress, vlm_approved, manual_review, vlm_rejected, human_verified, exported}`
- `error_message`: str | None
- `created_at`, `updated_at`: UTC datetime

### 3.2 `video_candidates`
- `_id`: string (UUID)
- `job_ids`: list[str]
- `platform`: Literal[`wikimedia`, `internet_archive`, `youtube_cc`, `pexels`, `pixabay`]
- `source_id`: string
- `source_url`: string (canonical web page URL for attribution)
- `stream_url`: string | None (direct media/download URL)
- `thumbnail_url`: string | None
- `title`: string
- `description`: string
- `uploader_name`: string
- `uploader_url`: string | None
- `uploader_trust_tier`: Literal[`INSTITUTIONAL`, `VERIFIED_STOCK`, `UNKNOWN`]
- `raw_license`: string
- `normalized_license`: Literal[`PUBLIC_DOMAIN`, `CC_BY`, `CC0`, `ROYALTY_FREE`, `RESTRICTED`, `UNKNOWN`]
- `duration_sec`: float | None
- `width`, `height`: int | None
- `keyframe_keys`: list[str] (storage keys for 3–5 compressed 768px JPEGs)
- `pipeline_status`: Literal[`NEW`, `RULE_REJECTED`, `EXTRACTING_FRAMES`, `READY_FOR_VLM`, `VLM_IN_PROGRESS`, `VLM_APPROVED`, `MANUAL_REVIEW`, `VLM_REJECTED`, `HUMAN_VERIFIED`, `HUMAN_REJECTED`, `EXPORTED`]
- `rejection_reason`: str | None
- `lease_owner`: str | None
- `lease_expires_at`: datetime | None
- `vlm_verdict`: embedded `VLMVerdict` | None
- `human_notes`: str | None
- `attribution_text`: str
- `created_at`, `updated_at`: UTC datetime

**Mandatory Indexes on `video_candidates`:**
1. Unique compound index: `(platform, source_id)` — enforces idempotent upserts across repeated jobs.
2. Compound queue index: `(pipeline_status, lease_expires_at)` — powers atomic lease claiming and stale-lease recovery.
3. Index: `job_ids` — powers fast Review Studio filtering by job.

### 3.3 `api_query_cache`
- `cache_key`: SHA-256 hex digest of `(platform, normalized_query, filters_json)`
- `platform`: str
- `payload`: list[dict]
- `created_at`: UTC datetime

**Mandatory Indexes on `api_query_cache`:**
1. Unique index on `cache_key`.
2. TTL index on `created_at` with `expireAfterSeconds=604800` (7 days).

---

## 4. Functional Module Specifications

### 4.1 Multi-Source Connectors (`backend/app/connectors/`)
- **Wikimedia Commons (`wikimedia.py`):** Query `https://commons.wikimedia.org/w/api.php` using `generator=search` (`gsrnamespace=6`), `prop=imageinfo`, `iiprop=url|extmetadata|size|mime|duration`, filtering strictly to video MIME types (`video/*`, `application/ogg`). Parse `LicenseShortName`, `UsageTerms`, `Artist`, and `Categories`. Immediately flag any item whose categories indicate copyright violations, deletion requests, or non-free media. Set proper descriptive `User-Agent` header per Wikimedia API etiquette.
- **Internet Archive (`internet_archive.py`):** Query `https://archive.org/advancedsearch.php` with `mediatype:movies` and license URL filters matching Public Domain (`publicdomain`) or Creative Commons Attribution (`creativecommons.org/licenses/by/` excluding `nc`/`nd`). Fetch metadata endpoint (`https://archive.org/metadata/{identifier}`) to resolve playable `.mp4`/`.ogv` stream URLs and creator metadata.
- **YouTube Creative Commons (`youtube_cc.py`):** Skip gracefully with a clear warning if `YOUTUBE_API_KEY` is unset. Always check `api_query_cache` first. Call `search.list` with `part=snippet`, `type=video`, `videoLicense=creativeCommon`, `maxResults=50`. Batch all returned video IDs (up to 50 per request) into `videos.list(part="snippet,contentDetails,status")` to confirm `status.license == "creativeCommon"` and extract full descriptions and durations.
- **Pexels & Pixabay (`pexels_pixabay.py`):** Skip gracefully if keys are unset. Support `orientation` filtering (`landscape` or `vertical` 9:16 for Shorts). Assign `normalized_license="ROYALTY_FREE"` and `uploader_trust_tier="VERIFIED_STOCK"`.

### 4.2 Deterministic Legal & Trust Gate (`backend/app/services/legal_gate.py`)
- Reject immediately (`pipeline_status="RULE_REJECTED"`) if `commercial_only=True` and any of the following match:
  - License contains `NC`, `Non-Commercial`, `ND`, `NoDerivs`, `All Rights Reserved`, `Fair Use`, or is empty/unknown.
  - Wikimedia categories contain deletion/copyright warning flags.
- Assign `uploader_trust_tier`:
  - `INSTITUTIONAL`: Wikimedia Public Domain / CC0 / museum/national archive/university/gov uploaders (configurable allowlist in `legal_gate.py`, e.g., `National Film and Sound Archive`, `Prelinger Archives`, `Smithsonian`, `Library of Congress`, `NASA`, `NOAA`, `US Fish and Wildlife`, `Wikimedia Commons`).
  - `VERIFIED_STOCK`: Pexels, Pixabay.
  - `UNKNOWN`: All other individual accounts (especially YouTube CC uploaders).
- Auto-generate baseline `attribution_text` containing: Title, Creator/Uploader, Source URL, and Exact License.

### 4.3 Residential Keyframe Extractor (`backend/app/services/frame_extractor.py`)
- Runs strictly locally. Resizes all extracted frames to max width `768px`, JPEG quality 80 (~40–80 KB each).
- **Direct HTTP Streams (Wikimedia, Internet Archive, Pexels, Pixabay):** Probe duration via `ffprobe` (fallback to metadata duration) and extract **4 evenly spaced keyframes** (15%, 40%, 65%, 85%) using fast input seeking (`ffmpeg -ss <t> -i <url> -frames:v 1 -vf scale=768:-2 ...`).
- **YouTube CC Candidates:** Never fail the pipeline if `yt-dlp` encounters rate limiting. First download high-res YouTube storyboard/thumbnails (`maxresdefault`, `hq1`, `hq2`, `hq3`). If `ENABLE_YTDLP_FRAMES=true`, invoke `yt-dlp` locally (configured for Node/Deno JS runtime) to grab 4 keyframes with timeout and exponential backoff, falling back cleanly to the multi-thumbnail set on error.
- Save all frames via `StorageBackend` (`LocalDiskStorage` writes to `backend/data/keyframes/`; `CloudflareR2Storage` uploads to S3-compatible R2 bucket).

### 4.4 Pluggable VLM Triage Engine & Colab Worker
**Strict `VLMVerdict` Pydantic Schema:**
- `topic_match_score`: int (`1` to `10`)
- `visual_style`: Literal[`archival_real`, `modern_real`, `3d_or_ai_render`, `slideshow_or_talking_head`]
- `detected_watermarks_or_logos`: list[str]
- `suspected_ai_hoax`: bool
- `uploader_looks_legitimate`: bool
- `commercial_decision`: Literal[`APPROVE`, `MANUAL_REVIEW`, `REJECT`]
- `reason`: str

**Hard Post-Processing Rule in Backend (`lease_queue.py` & `vlm_engine.py`):**
- If `detected_watermarks_or_logos` is non-empty OR `suspected_ai_hoax` is `True` -> force `VLM_REJECTED`.
- Else if `commercial_decision == "APPROVE"` AND `uploader_trust_tier == "UNKNOWN"` -> force `MANUAL_REVIEW` (never auto-approve untrusted uploaders).
- Else map `APPROVE -> VLM_APPROVED`, `MANUAL_REVIEW -> MANUAL_REVIEW`, `REJECT -> VLM_REJECTED`.

**4 Providers Controlled by `VLM_PROVIDER` in `.env`:**
1. `colab_worker`: Leaves candidates in `READY_FOR_VLM` for `colab_worker/vlm_worker.ipynb` (or `/api/v1/workers/claim` HTTP polling with `WORKER_API_TOKEN` bearer auth).
2. `ollama_local`: Calls local Ollama `/api/chat` (`qwen3.5:4b` / `qwen3.5:9b`) with `format=VLMVerdict.model_json_schema()`.
3. `openai_compatible`: Calls configured OpenAI-compatible multimodal endpoint with JSON schema response format.
4. `mock_test`: Deterministic local mock judge for fast automated testing (returns `APPROVE` for clean inputs, `REJECT` if title/metadata contains `[WATERMARK]` or `[AI_HOAX]`).

**Colab Pull-Worker (`colab_worker/worker_core.py` + `vlm_worker.ipynb`):**
- Supports **Mode A (Atlas + R2 Direct)** and **Mode B (HTTP API Polling)** via configuration.
- Claims batches of N candidates with 5-minute lease, downloads `768px` JPEGs, calls Ollama locally on T4 GPU, validates JSON with Pydantic (1 retry on malformed JSON), submits verdicts, and exits cleanly when queue is drained.

### 4.5 Reels/Shorts Reverse-Reference Tracer (`reference_tracer.py`)
- Endpoint `POST /api/v1/reference/trace` accepts multipart image upload (PNG/JPG screenshot paused from Instagram Reels, Facebook Reels, or Shorts).
- Uses active VLM adapter (or deterministic mock in test mode) to extract: `identified_subject`, `scientific_or_alt_names`, `estimated_era`, and `search_queries`.
- Automatically launches a new `SearchJob` restricted to `["wikimedia", "internet_archive"]` to locate clean, uncropped Public Domain masters and returns `{trace_analysis, job_id}`.

### 4.6 Attribution Packager & Exporter (`exporter.py`)
- Endpoint `POST /api/v1/exports/{job_id}` processes all `HUMAN_VERIFIED` candidates for that job.
- Downloads master clips into `exports/<job_slug>/clips/` (skipping already-downloaded files; tolerating individual download errors without aborting the batch and recording status in `manifest.json`).
- Generates `exports/<job_slug>/youtube_credits.txt` formatted strictly with 4 fields per clip:
  - Title
  - Author / Creator
  - Source URL
  - License
- Updates exported candidates to `pipeline_status="EXPORTED"`.

### 4.7 React Review Studio (`frontend/`)
- **Navigation:** 4 clean routes: `Launcher`, `Review Studio`, `Reference Tracer`, `Export Library`.
- **SearchLauncher:** Topic input, editable expanded-query preview chips, platform toggles, commercial-only badge, orientation selector, and live 2-second polling progress bar with stage breakdown.
- **ReviewStudio:** Filter tabs (`All`, `VLM Approved`, `Manual Review`, `VLM Rejected`, `Human Verified`), source & trust-tier filter dropdowns, `FilmstripCard` showing all 4 keyframes side-by-side, license pill, trust-tier badge, VLM verdict reasoning panel, 1-click **Reverse Check (Google Lens)** link on Keyframe #2, Verify/Reject buttons, and keyboard navigation (`J`/`K` select card, `A` verify, `R` reject).
- **ReferenceTracer:** Drag-and-drop screenshot uploader, displays VLM visual analysis and links straight to the spawned archive search job.
- **ExportLibrary:** Shows verified clip count, triggers `POST /api/v1/exports/{job_id}`, lists downloaded file paths, and displays a 1-click Copy button for `youtube_credits.txt`.

---

## 5. Phased Implementation Plan

Execute sequentially. After each phase, run its verification commands and fix every failure before starting the next phase:

- **Phase 1 (Foundation & Queue):** Monorepo scaffold, `pyproject.toml`, `config.py`, `db.py` (with indexes), Pydantic models, `lease_queue.py`, `health.py`, `workers.py`, and `test_state_machine.py`.
- **Phase 2 (Connectors & Legal Gate):** `query_expander.py`, Wikimedia, Internet Archive, YouTube CC (with TTL cache + 50-ID batching), Pexels/Pixabay, `registry.py`, `legal_gate.py`, `test_legal_gate.py`, and `test_connectors.py`.
- **Phase 3 (Storage, Frame Extraction & Jobs Pipeline):** `storage.py` (Local + R2), `frame_extractor.py`, `pipeline.py`, `jobs.py`, `candidates.py`, and `test_frame_extractor.py` (using a real synthetic MP4 generated via `ffmpeg`).
- **Phase 4 (VLM Engine & Colab Pull-Worker):** `vlm_engine.py` (all 4 providers + trust ceiling enforcement), `colab_worker/worker_core.py`, `colab_worker/vlm_worker.ipynb`, and `test_vlm_and_worker.py`.
- **Phase 5 (Reference Tracer & Attribution Exporter):** `reference_tracer.py`, `exporter.py`, `reference.py`, `exports.py`, and `test_reference_and_export.py`.
- **Phase 6 (React Review Studio UI):** Complete Vite + React + TypeScript + Tailwind frontend wired to live FastAPI endpoints + `npm run build` verification.
- **Phase 7 (End-to-End Testing & Hardening):** Write `frontend/e2e/full-workflow.spec.ts` and execute `/e2e-verify` until every single unit, integration, worker dry-run, live smoke, and Playwright browser test passes.

---

## 6. Mandatory End-to-End Testing Matrix

The project is NOT complete until all 5 test layers pass:

1. **Layer 1 — Backend Unit Tests (`pytest`):**
   - `legal_gate.py`: rejects `CC BY-NC`, `CC BY-ND`, `NC-SA`, missing license, Wikimedia copyright-warning categories; approves `Public Domain`, `CC0`, `CC BY 4.0`, `ROYALTY_FREE`.
   - Connectors: mocked HTTP tests verify Wikimedia `extmetadata` parsing, IA movie filtering, YouTube 50-ID batching + cache hit preventing duplicate `search.list` calls, and graceful skip when optional API keys are missing.
   - Attribution formatter: verifies all 4 required credit fields appear cleanly.
2. **Layer 2 — Integration & State Machine Tests (`pytest` + real MongoDB):**
   - Idempotent `(platform, source_id)` upsert prevents duplicate candidates across 2 jobs.
   - Concurrent `/workers/claim` calls never lease the same candidate twice.
   - Expired `lease_expires_at` automatically returns a stalled `VLM_IN_PROGRESS` item to the next worker claim.
   - Trust ceiling check: submitting a VLM `APPROVE` verdict for an `UNKNOWN` uploader persists `MANUAL_REVIEW` (never `VLM_APPROVED`).
   - Synthetic `ffmpeg` MP4 test: generates a 6-second test video via `ffmpeg -f lavfi -i testsrc=duration=6:size=1280x720:rate=15`, extracts 4 valid JPEGs under 768px width, and verifies file readability.
3. **Layer 3 — Colab Worker Dry-Run Verification:**
   - Validate `colab_worker/vlm_worker.ipynb` parses cleanly as valid JSON notebook format.
   - Execute `colab_worker/worker_core.py` against the local FastAPI test server using a mocked Ollama transport; verify full claim -> image decode -> Pydantic schema validation -> malformed-JSON retry -> submit cycle.
4. **Layer 4 — Live Open-Archive Smoke Test (`pytest -m live`):**
   - Hits real Wikimedia Commons and Internet Archive endpoints (no API keys required) for `"Thylacinus cynocephalus"` and confirms >= 1 authentic Public Domain video candidate is normalized and passes Stage 2.
5. **Layer 5 — Full-Stack Browser E2E Tests (`Playwright`):**
   - Boots FastAPI (with `VLM_PROVIDER=mock_test` and isolated `clipvault_e2e` MongoDB database + seeded/mocked connectors) and Vite frontend.
   - **Flow A (Launch & Progress):** User enters `"Tasmanian tiger"` in SearchLauncher, submits job, sees progress bar reach completion.
   - **Flow B (Review Studio & Trust Safety):** Navigates to ReviewStudio, verifies 4-frame filmstrip images render with `naturalWidth > 0`, verifies an `UNKNOWN` YouTube uploader is shown in `Manual Review` (never `VLM Approved`), verifies watermarked clip is in `VLM Rejected`, triggers keyboard shortcut `A` to verify an approved clip and `R` to reject another, reloads page, and confirms state persists from MongoDB.
   - **Flow C (Reference Tracer):** Uploads a sample PNG in ReferenceTracer, confirms VLM analysis renders and spawns an archive search job.
   - **Flow D (Export & Credits):** Navigates to ExportLibrary, clicks Export Bundle, verifies `manifest.json` + `youtube_credits.txt` are created on disk and credit text renders in the UI with all 4 CC BY fields.
