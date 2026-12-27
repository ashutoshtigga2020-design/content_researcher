# ClipVault Local — Master Engineering Rules

Read `@PROJECT_SPEC.md` before designing or modifying any module. Follow the phased build order strictly and verify every phase before moving to the next.

## Stack
- **Backend:** Python 3.11+, FastAPI, Pydantic v2, PyMongo Async (or Motor), httpx, ffmpeg, yt-dlp, pytest, respx, ruff.
- **Frontend:** Vite, React 18, TypeScript, Tailwind CSS, Playwright.
- **Database & Storage:** MongoDB (local Docker or Atlas Free M0) + pluggable storage (`local` disk or `r2` Cloudflare R2 via boto3).
- **VLM Worker:** Pluggable inference (`colab_worker`, `ollama_local`, `openai_compatible`, `mock_test`) + standalone `colab_worker/vlm_worker.ipynb`.

## Non-Negotiable Invariants
1. **Commercial License Safety:** Hard-reject `CC BY-NC`, `CC BY-ND`, `NC`, `ND`, missing licenses, or Wikimedia copyright-warning categories during Stage 2 before extracting frames or calling any VLM.
2. **Uploader Trust Ceiling (Enforced in Python, Not Just Prompts):** Any candidate with `uploader_trust_tier == "UNKNOWN"` MUST NEVER transition to `VLM_APPROVED`; automatically downgrade VLM `APPROVE` verdicts to `MANUAL_REVIEW`.
3. **YouTube Quota Protection:** Every YouTube Data API v3 `search.list` call MUST use `maxResults=50`, `videoLicense="creativeCommon"`, check `api_query_cache` (7-day TTL) first, and batch up to 50 video IDs into a single `videos.list` call.
4. **IP & Runtime Separation:** Never execute `yt-dlp` inside `colab_worker/`. Frame extraction runs strictly in `backend/app/services/frame_extractor.py` on the local machine.
5. **Crash-Safe Lease Queue:** Worker batch claims MUST use atomic MongoDB `find_one_and_update` with a 5-minute `lease_expires_at` timestamp and automatic expired-lease recovery.
6. **Zero Hardcoded Secrets:** All API keys, database URIs, and bucket credentials MUST be loaded via Pydantic `BaseSettings` from `.env`.
7. **Definition of Done:** Never mark a phase or the project complete until tests, linter, frontend build, and `/e2e-verify` pass with zero errors.
