# ClipVault Local — Antigravity Workspace Starter

This folder contains the complete architecture blueprint, Antigravity rules, E2E verification skill, Docker setup, and pre-scaffolded directory tree for **ClipVault Local**.

## Quick Start in Google Antigravity

1. **Unzip** `clipvault-local.zip` to your local workspace directory.
2. **Install prerequisites** if not already installed:
   - Python 3.11+
   - Node.js 22+
   - `ffmpeg` (available in your system `PATH`)
   - Docker Desktop (for local MongoDB) or a free MongoDB Atlas M0 URI
3. **Configure environment:** Copy `.env.example` to `.env` and fill in any optional API keys (`YOUTUBE_API_KEY`, `PEXELS_API_KEY`, `PIXABAY_API_KEY`, or Atlas/R2 credentials for Colab T4 mode). Wikimedia Commons and Internet Archive work out of the box with zero keys.
4. **Open `clipvault-local/` in Google Antigravity:**
   - Enable **Planning Mode**
   - Set **Plan Review Policy** = **Always Ask**
   - Set **Terminal Auto Execution** = **Request Review**
5. **Paste the contents of `KICKOFF_PROMPT.txt`** into Antigravity to start the phased build and end-to-end verification loop.
