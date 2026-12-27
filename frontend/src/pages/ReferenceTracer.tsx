import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, ImagePlus, Sparkles } from 'lucide-react';
import { apiClient, type ReferenceTraceResponse } from '../api/client';

export function ReferenceTracer() {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ReferenceTraceResponse | null>(null);

  const handleFile = (file: File | null) => {
    setSelectedFile(file);
    setResult(null);
    setError(null);
    if (file) {
      setPreviewUrl(URL.createObjectURL(file));
    } else {
      setPreviewUrl(null);
    }
  };

  const handleTrace = async () => {
    if (!selectedFile) return;
    setLoading(true);
    setError(null);
    try {
      const response = await apiClient.traceReference(selectedFile);
      setResult(response);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reference trace failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">Reels / Shorts Reference Tracer</h1>
        <p className="mt-1 text-sm text-slate-400">
          Drop a paused screenshot from Instagram Reels, Facebook Reels, or YouTube Shorts to trace
          it back to clean Public Domain archives on Wikimedia Commons &amp; Internet Archive.
        </p>
      </div>

      <div className="rounded-xl border border-vault-border bg-vault-panel p-6">
        <label
          htmlFor="reference-file-input"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            const file = e.dataTransfer.files?.[0] ?? null;
            handleFile(file);
          }}
          className="flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-vault-border bg-slate-950/60 p-8 text-center transition hover:border-cyan-500"
        >
          <ImagePlus className="h-10 w-10 text-cyan-400" />
          <p className="mt-3 text-sm font-medium text-white">
            {selectedFile ? selectedFile.name : 'Drag & drop a PNG/JPG screenshot or click to browse'}
          </p>
          <p className="mt-1 text-xs text-slate-400">
            Strictly searches Wikimedia Commons &amp; Internet Archive for clean PD/CC masters
          </p>
          <input
            id="reference-file-input"
            data-testid="reference-file-input"
            type="file"
            accept="image/png,image/jpeg,image/webp"
            onChange={(e) => handleFile(e.target.files?.[0] ?? null)}
            className="sr-only"
          />
        </label>

        {previewUrl && (
          <div className="mt-4 flex justify-center">
            <img
              src={previewUrl}
              alt="Reference screenshot preview"
              className="max-h-60 rounded-lg border border-vault-border object-contain"
            />
          </div>
        )}

        {error && (
          <div className="mt-4 rounded-lg border border-rose-700 bg-rose-950/70 px-4 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}

        <div className="mt-4 flex justify-end">
          <button
            type="button"
            disabled={!selectedFile || loading}
            data-testid="trace-submit-button"
            onClick={() => void handleTrace()}
            className="inline-flex items-center gap-2 rounded-lg bg-cyan-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" />
            {loading ? 'Analyzing Screenshot...' : 'Trace Clean Archive Master'}
          </button>
        </div>
      </div>

      {result && (
        <section
          data-testid="trace-result-panel"
          className="rounded-xl border border-emerald-700/60 bg-vault-panel p-6"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold text-white">
                Identified Subject: {result.trace_analysis.identified_subject}
              </h2>
              <p className="text-xs text-slate-400">
                Estimated Era: {result.trace_analysis.estimated_era}
              </p>
            </div>
            <Link
              to={`/review?job_id=${encodeURIComponent(result.job_id)}`}
              data-testid="trace-open-job-link"
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
            >
              Open Spawned Archive Job <ArrowRight className="h-4 w-4" />
            </Link>
          </div>

          <div className="mt-4 grid gap-4 sm:grid-cols-2">
            <div className="rounded-lg border border-vault-border bg-slate-950/60 p-3">
              <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Scientific / Alternate Names
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {result.trace_analysis.scientific_or_alt_names.map((name) => (
                  <span
                    key={name}
                    className="rounded-full bg-slate-800 px-2.5 py-0.5 text-xs text-slate-200"
                  >
                    {name}
                  </span>
                ))}
              </div>
            </div>

            <div className="rounded-lg border border-vault-border bg-slate-950/60 p-3">
              <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Archive Queries Launched
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {result.trace_analysis.search_queries.map((q) => (
                  <span
                    key={q}
                    className="rounded-full border border-cyan-800 bg-cyan-950/60 px-2.5 py-0.5 text-xs text-cyan-200"
                  >
                    {q}
                  </span>
                ))}
              </div>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
