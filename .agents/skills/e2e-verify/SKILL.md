---
name: e2e-verify
description: "Run the full ClipVault Local end-to-end verification suite: backend lint, pytest unit/integration/ffmpeg/worker tests, live open-archive smoke test, frontend production build, and Playwright full-stack browser E2E tests. Do not use for single-file lint or formatting edits."
---

# ClipVault End-to-End Verification Procedure

Execute every stage below in order. If any step fails, diagnose the root cause, fix the code (never weaken or delete assertions to force a pass), and re-run from the failed stage until all 6 stages are green.

## Stage 1: Environment & Infrastructure Check
1. Verify `python --version` (>= 3.11), `node --version` (>= 20), and `ffmpeg -version` are available.
2. Ensure MongoDB is reachable (start `docker compose up -d mongodb` if local MongoDB is not running).

## Stage 2: Backend Static Analysis & Unit/Integration Suite
Run inside `backend/`:
```bash
ruff check app tests
pytest -v -m "not live"
```
Confirm all suites pass:
- `test_legal_gate.py` (NC/ND rejection + trust tiers)
- `test_connectors.py` (Wikimedia, IA, YouTube 50-ID batching + cache)
- `test_frame_extractor.py` (synthetic ffmpeg MP4 -> 4 valid 768px JPEGs)
- `test_state_machine.py` (idempotent upsert, atomic lease claim, expired-lease recovery, UNKNOWN trust ceiling)
- `test_vlm_and_worker.py` (all VLM adapters + `colab_worker/worker_core.py` dry-run + notebook JSON validation)
- `test_reference_and_export.py` (screenshot trace + `youtube_credits.txt` 4-field check)
- `test_moment_retrieval.py` (3s moving-average smoothing, NMS window extraction, boolean `AND`/`OR` fusion, `GroundingResult` validation & interval merging)
- `test_moment_pipeline_e2e.py` (real 15s multi-segment `ffmpeg` MP4 -> FAISS index -> `TEMPORAL_GROUNDING` worker dry-run with retry -> `clip_cutter.py` + `ffprobe` duration verification)

## Stage 3: Live Open-Archive Smoke Test
Run inside `backend/`:
```bash
pytest -v -m live
```
Confirm real Wikimedia Commons and Internet Archive APIs return at least 1 valid Public Domain video candidate for `"Thylacinus cynocephalus"` without requiring API keys. (If the environment has no outbound internet access, report this explicitly as skipped due to offline sandbox rather than silently ignoring.)

## Stage 4: Frontend Type Check & Production Build
Run inside `frontend/`:
```bash
npm run build
```
Confirm zero TypeScript or Vite bundling errors.

## Stage 5: Full-Stack Playwright Browser E2E Tests
1. Start the backend in isolated E2E test mode (`MONGODB_DB=clipvault_e2e`, `VLM_PROVIDER=mock_test`, `EMBEDDING_PROVIDER=mock_test`, `STORAGE_BACKEND=local`, `ENABLE_TEST_CONNECTOR=true`) and verify `GET /api/v1/health` returns `200 OK`.
2. Start the Vite frontend dev/preview server.
3. Run inside `frontend/`:
```bash
npx playwright test --reporter=list
```
4. Confirm all end-to-end flows pass across `full-workflow.spec.ts` and `moment-finder.spec.ts`:
   - SearchLauncher job creation and live status completion.
   - ReviewStudio 4-frame filmstrip rendering, `UNKNOWN` trust ceiling (`MANUAL_REVIEW`), watermark rejection (`VLM_REJECTED`), keyboard shortcuts (`A`/`R`), and reload persistence.
   - ReferenceTracer screenshot upload and archive trace job spawn.
   - ExportLibrary bundle creation and `youtube_credits.txt` verification on disk and in UI.
   - MomentFinder synthetic 15s MP4 upload, FAISS `READY` indexing, moment search, timeline marker `<video>` seeking, and `ffmpeg` sub-clip cut & export verification on disk.
5. Shut down background E2E server processes cleanly and clean up the `clipvault_e2e` test database.

## Stage 6: Verification Report
Produce a concise summary table listing each stage, command run, pass/fail counts, and any fixed defects discovered during verification.
