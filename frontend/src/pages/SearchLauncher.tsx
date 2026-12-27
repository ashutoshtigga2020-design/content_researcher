import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, Plus, Rocket, ShieldCheck, X } from 'lucide-react';
import {
  apiClient,
  type Orientation,
  type SearchJob,
  type SourcePlatform,
} from '../api/client';
import { StatusBadge } from '../components/StatusBadge';

const ALL_SOURCES: { id: SourcePlatform; label: string; note: string }[] = [
  { id: 'wikimedia', label: 'Wikimedia Commons', note: 'Open PD/CC' },
  { id: 'internet_archive', label: 'Internet Archive', note: 'Archival Movies' },
  { id: 'youtube_cc', label: 'YouTube CC', note: 'Trust-Gated' },
  { id: 'pexels', label: 'Pexels', note: 'Royalty-Free' },
  { id: 'pixabay', label: 'Pixabay', note: 'Royalty-Free' },
];

export function SearchLauncher() {
  const [topic, setTopic] = useState('');
  const [expandedQueries, setExpandedQueries] = useState<string[]>([]);
  const [customQuery, setCustomQuery] = useState('');
  const [sources, setSources] = useState<SourcePlatform[]>([
    'wikimedia',
    'internet_archive',
    'youtube_cc',
  ]);
  const [orientation, setOrientation] = useState<Orientation>('any');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeJob, setActiveJob] = useState<SearchJob | null>(null);
  const [recentJobs, setRecentJobs] = useState<SearchJob[]>([]);

  useEffect(() => {
    void apiClient.listJobs(10).then(setRecentJobs).catch(() => {});
  }, []);

  // Live query expansion preview as user types topic
  useEffect(() => {
    const trimmed = topic.trim();
    if (!trimmed) {
      setExpandedQueries([]);
      return;
    }
    const timer = setTimeout(() => {
      void apiClient
        .expandPreview(trimmed)
        .then((res) => setExpandedQueries(res.expanded_queries))
        .catch(() => {});
    }, 220);
    return () => clearTimeout(timer);
  }, [topic]);

  // 2-second polling for active job until COMPLETED or FAILED
  useEffect(() => {
    if (!activeJob) return;
    if (activeJob.status === 'COMPLETED' || activeJob.status === 'FAILED') return;

    const interval = setInterval(() => {
      void apiClient
        .getJob(activeJob._id)
        .then((updated) => {
          setActiveJob(updated);
          setRecentJobs((prev) => [
            updated,
            ...prev.filter((j) => j._id !== updated._id),
          ]);
        })
        .catch(() => {});
    }, 1000);

    return () => clearInterval(interval);
  }, [activeJob]);

  const toggleSource = (id: SourcePlatform) => {
    setSources((prev) =>
      prev.includes(id) ? prev.filter((s) => s !== id) : [...prev, id],
    );
  };

  const removeChip = (chip: string) => {
    setExpandedQueries((prev) => prev.filter((q) => q !== chip));
  };

  const addChip = () => {
    const cleaned = customQuery.trim();
    if (cleaned && !expandedQueries.includes(cleaned)) {
      setExpandedQueries((prev) => [...prev, cleaned]);
      setCustomQuery('');
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!topic.trim() || sources.length === 0) return;
    setSubmitting(true);
    setError(null);
    try {
      const created = await apiClient.createJob({
        topic: topic.trim(),
        expanded_queries: expandedQueries.length > 0 ? expandedQueries : undefined,
        sources,
        commercial_only: true,
        orientation,
      });
      setActiveJob(created);
      setRecentJobs((prev) => [created, ...prev.filter((j) => j._id !== created._id)]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to launch search job');
    } finally {
      setSubmitting(false);
    }
  };

  const progressPercent = (job: SearchJob): number => {
    if (job.status === 'COMPLETED') return 100;
    if (job.status === 'FAILED') return 100;
    if (job.status === 'QUEUED') return 15;
    if (job.status === 'INGESTING') return 35;
    if (job.status === 'EXTRACTING') return 65;
    return 85;
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-white">Footage Discovery Launcher</h1>
          <p className="mt-1 text-sm text-slate-400">
            Search open archives and royalty-free sources with automatic commercial license gating
            and VLM triage.
          </p>
        </div>
        <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-700 bg-emerald-950/70 px-3 py-1 text-xs font-semibold text-emerald-300">
          <ShieldCheck className="h-4 w-4" /> Commercial-Safe Mode Enforced
        </span>
      </div>

      <form
        onSubmit={handleSubmit}
        className="space-y-5 rounded-xl border border-vault-border bg-vault-panel p-6"
      >
        <div>
          <label htmlFor="topic-input" className="block text-sm font-medium text-slate-200">
            Research Topic
          </label>
          <input
            id="topic-input"
            data-testid="topic-input"
            type="text"
            required
            placeholder="e.g., Tasmanian tiger, Apollo 11, Woolly mammoth..."
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
            className="mt-1.5 w-full rounded-lg border border-vault-border bg-slate-950 px-4 py-2.5 text-sm text-white placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
          />
        </div>

        {/* Editable expanded query chips */}
        <div>
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Expanded Archival Queries
            </span>
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            {expandedQueries.map((chip) => (
              <span
                key={chip}
                data-testid="expanded-query-chip"
                className="inline-flex items-center gap-1.5 rounded-full border border-cyan-800 bg-cyan-950/60 px-3 py-1 text-xs text-cyan-200"
              >
                {chip}
                <button
                  type="button"
                  onClick={() => removeChip(chip)}
                  className="text-cyan-400 hover:text-white"
                  aria-label={`Remove query ${chip}`}
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </span>
            ))}
          </div>
          <div className="mt-2 flex gap-2">
            <input
              type="text"
              placeholder="Add custom archival query..."
              value={customQuery}
              onChange={(e) => setCustomQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  addChip();
                }
              }}
              className="flex-1 rounded-lg border border-vault-border bg-slate-950 px-3 py-1.5 text-xs text-white placeholder-slate-500 focus:border-cyan-500 focus:outline-none"
            />
            <button
              type="button"
              onClick={addChip}
              className="inline-flex items-center gap-1 rounded-lg border border-vault-border px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5" /> Add
            </button>
          </div>
        </div>

        {/* Source toggles + orientation */}
        <div className="grid gap-4 md:grid-cols-3">
          <div className="md:col-span-2">
            <span className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
              Sources
            </span>
            <div className="mt-2 flex flex-wrap gap-2">
              {ALL_SOURCES.map((src) => {
                const active = sources.includes(src.id);
                return (
                  <button
                    key={src.id}
                    type="button"
                    data-testid={`source-toggle-${src.id}`}
                    onClick={() => toggleSource(src.id)}
                    className={`rounded-lg border px-3 py-2 text-left text-xs transition ${
                      active
                        ? 'border-cyan-500 bg-cyan-950/60 text-white'
                        : 'border-vault-border bg-slate-950 text-slate-400 hover:border-slate-600'
                    }`}
                  >
                    <div className="font-semibold">{src.label}</div>
                    <div className="text-[11px] opacity-75">{src.note}</div>
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <label
              htmlFor="orientation-select"
              className="block text-xs font-semibold uppercase tracking-wider text-slate-400"
            >
              Orientation
            </label>
            <select
              id="orientation-select"
              data-testid="orientation-select"
              value={orientation}
              onChange={(e) => setOrientation(e.target.value as Orientation)}
              className="mt-2 w-full rounded-lg border border-vault-border bg-slate-950 px-3 py-2.5 text-sm text-white focus:border-cyan-500 focus:outline-none"
            >
              <option value="any">Any Orientation</option>
              <option value="landscape">Landscape (16:9)</option>
              <option value="vertical">Vertical (9:16 Shorts)</option>
            </select>
          </div>
        </div>

        {error && (
          <div className="rounded-lg border border-rose-700 bg-rose-950/70 px-4 py-2.5 text-xs text-rose-200">
            {error}
          </div>
        )}

        <div className="flex justify-end">
          <button
            type="submit"
            disabled={submitting || !topic.trim() || sources.length === 0}
            data-testid="launch-job-button"
            className="inline-flex items-center gap-2 rounded-lg bg-cyan-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            <Rocket className="h-4 w-4" />
            {submitting ? 'Launching...' : 'Launch Discovery Job'}
          </button>
        </div>
      </form>

      {/* Active Job Live Progress */}
      {activeJob && (
        <section
          data-testid="job-progress-card"
          className="rounded-xl border border-vault-border bg-vault-panel p-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-white">
                Active Job: {activeJob.topic}
              </h2>
              <p className="text-xs text-slate-400">Job ID: {activeJob._id}</p>
            </div>
            <div className="flex items-center gap-3">
              <StatusBadge status={activeJob.status} testId="job-status-badge" />
              <Link
                to={`/review?job_id=${encodeURIComponent(activeJob._id)}`}
                data-testid="open-review-studio-link"
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
              >
                Open Review Studio <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          </div>

          <div className="mt-4 h-2.5 w-full overflow-hidden rounded-full bg-slate-900">
            <div
              className="h-full rounded-full bg-cyan-500 transition-all duration-300"
              style={{ width: `${progressPercent(activeJob)}%` }}
            />
          </div>

          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
            {[
              ['Discovered', activeJob.counts.discovered],
              ['Rule Rejected', activeJob.counts.rule_rejected],
              ['Ready VLM', activeJob.counts.ready_for_vlm],
              ['VLM Approved', activeJob.counts.vlm_approved],
              ['Manual Review', activeJob.counts.manual_review],
              ['VLM Rejected', activeJob.counts.vlm_rejected],
              ['Human Verified', activeJob.counts.human_verified],
            ].map(([label, val]) => (
              <div
                key={String(label)}
                className="rounded-lg border border-vault-border bg-slate-950/70 p-2.5 text-center"
              >
                <div className="text-lg font-bold text-white">{val}</div>
                <div className="text-[11px] text-slate-400">{label}</div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Recent Jobs */}
      {recentJobs.length > 0 && (
        <section className="rounded-xl border border-vault-border bg-vault-panel p-5">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
            Recent Discovery Jobs
          </h2>
          <div className="mt-3 divide-y divide-vault-border">
            {recentJobs.map((job) => (
              <div
                key={job._id}
                className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm"
              >
                <div>
                  <div className="font-medium text-white">{job.topic}</div>
                  <div className="text-xs text-slate-400">
                    {job.counts.discovered} discovered · {job.counts.vlm_approved} approved ·{' '}
                    {job.counts.manual_review} manual review · {job.counts.human_verified} verified
                  </div>
                </div>
                <div className="flex items-center gap-3">
                  <StatusBadge status={job.status} />
                  <Link
                    to={`/review?job_id=${encodeURIComponent(job._id)}`}
                    className="rounded-lg border border-vault-border px-3 py-1 text-xs text-slate-200 hover:bg-slate-800"
                  >
                    Review
                  </Link>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
