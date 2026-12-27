import { useEffect, useState } from 'react';
import { Check, Copy, Download, FolderCheck } from 'lucide-react';
import { apiClient, type ExportManifest, type SearchJob } from '../api/client';

export function ExportLibrary() {
  const [jobs, setJobs] = useState<SearchJob[]>([]);
  const [selectedJobId, setSelectedJobId] = useState<string>('');
  const [manifest, setManifest] = useState<ExportManifest | null>(null);
  const [exporting, setExporting] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void apiClient
      .listJobs(25)
      .then((list) => {
        setJobs(list);
        if (list.length > 0) {
          setSelectedJobId(list[0]._id);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!selectedJobId) {
      setManifest(null);
      return;
    }
    void apiClient
      .getExport(selectedJobId)
      .then(setManifest)
      .catch(() => setManifest(null));
  }, [selectedJobId]);

  const selectedJob = jobs.find((j) => j._id === selectedJobId) ?? null;

  const handleExport = async () => {
    if (!selectedJobId) return;
    setExporting(true);
    setError(null);
    try {
      const result = await apiClient.triggerExport(selectedJobId);
      setManifest(result);
      const refreshed = await apiClient.listJobs(25);
      setJobs(refreshed);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  const handleCopyCredits = async () => {
    if (!manifest) return;
    try {
      await navigator.clipboard.writeText(manifest.credits_text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">Export Library &amp; YouTube Credits</h1>
        <p className="mt-1 text-sm text-slate-400">
          Download verified master clips into your local <code>exports/</code> directory and copy
          YouTube-compliant attribution credits.
        </p>
      </div>

      <div className="rounded-xl border border-vault-border bg-vault-panel p-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="min-w-[260px] flex-1">
            <label
              htmlFor="export-job-select"
              className="block text-xs font-semibold uppercase tracking-wider text-slate-400"
            >
              Select Job to Export
            </label>
            <select
              id="export-job-select"
              data-testid="export-job-select"
              value={selectedJobId}
              onChange={(e) => setSelectedJobId(e.target.value)}
              className="mt-2 w-full rounded-lg border border-vault-border bg-slate-950 px-3 py-2.5 text-sm text-white"
            >
              {jobs.length === 0 && <option value="">No jobs available</option>}
              {jobs.map((job) => (
                <option key={job._id} value={job._id}>
                  {job.topic} ({job.counts.human_verified + job.counts.exported} verified/exported)
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            disabled={!selectedJobId || exporting}
            data-testid="export-bundle-button"
            onClick={() => void handleExport()}
            className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <Download className="h-4 w-4" />
            {exporting ? 'Exporting Bundle...' : 'Export Bundle'}
          </button>
        </div>

        {selectedJob && (
          <p className="mt-3 text-xs text-slate-400">
            Ready to package:{' '}
            <strong className="text-white">
              {selectedJob.counts.human_verified + selectedJob.counts.exported}
            </strong>{' '}
            human-verified clips for &ldquo;{selectedJob.topic}&rdquo;.
          </p>
        )}

        {error && (
          <div className="mt-4 rounded-lg border border-rose-700 bg-rose-950/70 px-4 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}
      </div>

      {manifest && (
        <section
          data-testid="export-manifest-summary"
          className="space-y-4 rounded-xl border border-vault-border bg-vault-panel p-6"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2 text-emerald-300">
              <FolderCheck className="h-5 w-5" />
              <span className="text-sm font-semibold">
                Exported {manifest.downloaded_count}/{manifest.total_verified} verified clips
              </span>
            </div>
            <span className="font-mono text-xs text-slate-400">{manifest.export_dir}</span>
          </div>

          <div className="overflow-x-auto rounded-lg border border-vault-border">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950 text-slate-400">
                <tr>
                  <th className="px-3 py-2">Title</th>
                  <th className="px-3 py-2">License</th>
                  <th className="px-3 py-2">Status</th>
                  <th className="px-3 py-2">Local Path</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-vault-border text-slate-200">
                {manifest.items.map((item) => (
                  <tr key={item.candidate_id}>
                    <td className="px-3 py-2 font-medium">{item.title}</td>
                    <td className="px-3 py-2">{item.license}</td>
                    <td className="px-3 py-2 uppercase">{item.download_status}</td>
                    <td className="px-3 py-2 font-mono text-[11px] text-slate-400">
                      {item.local_file_path || item.error || 'N/A'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div>
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-white">youtube_credits.txt</h2>
              <button
                type="button"
                data-testid="copy-credits-button"
                onClick={() => void handleCopyCredits()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500"
              >
                {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                {copied ? 'Copied!' : 'Copy Credits'}
              </button>
            </div>
            <pre
              data-testid="credits-preview"
              className="max-h-80 overflow-auto whitespace-pre-wrap rounded-lg border border-vault-border bg-slate-950 p-4 font-mono text-xs text-slate-200"
            >
              {manifest.credits_text}
            </pre>
          </div>
        </section>
      )}
    </div>
  );
}
