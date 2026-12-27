import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Keyboard, RefreshCw } from 'lucide-react';
import {
  apiClient,
  type CandidateStatus,
  type SourcePlatform,
  type TrustTier,
  type VideoCandidate,
} from '../api/client';
import { AttributionModal } from '../components/AttributionModal';
import { FilmstripCard } from '../components/FilmstripCard';

type FilterTab =
  | 'ALL'
  | 'VLM_APPROVED'
  | 'MANUAL_REVIEW'
  | 'VLM_REJECTED'
  | 'HUMAN_VERIFIED';

const TABS: { id: FilterTab; label: string }[] = [
  { id: 'ALL', label: 'All' },
  { id: 'VLM_APPROVED', label: 'VLM Approved' },
  { id: 'MANUAL_REVIEW', label: 'Manual Review' },
  { id: 'VLM_REJECTED', label: 'VLM Rejected' },
  { id: 'HUMAN_VERIFIED', label: 'Human Verified' },
];

export function ReviewStudio() {
  const [searchParams] = useSearchParams();
  const jobId = searchParams.get('job_id') || undefined;

  const [candidates, setCandidates] = useState<VideoCandidate[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<FilterTab>('ALL');
  const [platformFilter, setPlatformFilter] = useState<SourcePlatform | 'ALL'>('ALL');
  const [trustFilter, setTrustFilter] = useState<TrustTier | 'ALL'>('ALL');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [attributionCandidate, setAttributionCandidate] = useState<VideoCandidate | null>(null);

  const loadCandidates = useCallback(async () => {
    setLoading(true);
    try {
      const data = await apiClient.listCandidates({ job_id: jobId });
      setCandidates(data);
    } finally {
      setLoading(false);
    }
  }, [jobId]);

  useEffect(() => {
    void loadCandidates();
  }, [loadCandidates]);

  const filtered = useMemo(() => {
    return candidates.filter((c) => {
      if (activeTab !== 'ALL' && c.pipeline_status !== (activeTab as CandidateStatus)) {
        return false;
      }
      if (platformFilter !== 'ALL' && c.platform !== platformFilter) {
        return false;
      }
      if (trustFilter !== 'ALL' && c.uploader_trust_tier !== trustFilter) {
        return false;
      }
      return true;
    });
  }, [candidates, activeTab, platformFilter, trustFilter]);

  useEffect(() => {
    if (selectedIndex >= filtered.length) {
      setSelectedIndex(Math.max(0, filtered.length - 1));
    }
  }, [filtered.length, selectedIndex]);

  const handleReview = useCallback(
    async (candidateId: string, decision: 'HUMAN_VERIFIED' | 'HUMAN_REJECTED') => {
      setBusyId(candidateId);
      try {
        const updated = await apiClient.reviewCandidate(candidateId, decision);
        setCandidates((prev) => prev.map((c) => (c._id === updated._id ? updated : c)));
      } finally {
        setBusyId(null);
      }
    },
    [],
  );

  // Keyboard shortcuts: J/K select card, A verify, R reject (ignoring inputs/textareas/selects)
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      if (filtered.length === 0) return;

      const key = event.key.toLowerCase();
      if (key === 'j') {
        event.preventDefault();
        setSelectedIndex((prev) => Math.min(prev + 1, filtered.length - 1));
      } else if (key === 'k') {
        event.preventDefault();
        setSelectedIndex((prev) => Math.max(prev - 1, 0));
      } else if (key === 'a') {
        event.preventDefault();
        const current = filtered[selectedIndex];
        if (current) void handleReview(current._id, 'HUMAN_VERIFIED');
      } else if (key === 'r') {
        event.preventDefault();
        const current = filtered[selectedIndex];
        if (current) void handleReview(current._id, 'HUMAN_REJECTED');
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [filtered, selectedIndex, handleReview]);

  const tabCounts = useMemo(() => {
    const counts: Record<FilterTab, number> = {
      ALL: candidates.length,
      VLM_APPROVED: 0,
      MANUAL_REVIEW: 0,
      VLM_REJECTED: 0,
      HUMAN_VERIFIED: 0,
    };
    for (const c of candidates) {
      if (c.pipeline_status in counts) {
        counts[c.pipeline_status as FilterTab] += 1;
      }
    }
    return counts;
  }, [candidates]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">Review Studio</h1>
          <p className="mt-1 text-sm text-slate-400">
            Inspect 4-frame filmstrips, trust tiers, and VLM verdicts before exporting masters.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-lg border border-vault-border bg-vault-panel px-3 py-1.5 text-xs text-slate-300">
            <Keyboard className="h-3.5 w-3.5 text-cyan-400" />
            J/K Navigate · A Verify · R Reject
          </span>
          <button
            type="button"
            onClick={() => void loadCandidates()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-vault-border bg-vault-panel px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
        </div>
      </div>

      {/* Filter Tabs + Dropdowns */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-vault-border bg-vault-panel p-3">
        <div className="flex flex-wrap gap-1.5">
          {TABS.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                data-testid={`filter-tab-${tab.id}`}
                onClick={() => {
                  setActiveTab(tab.id);
                  setSelectedIndex(0);
                }}
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  active
                    ? 'bg-cyan-600 text-white'
                    : 'bg-slate-900 text-slate-300 hover:bg-slate-800'
                }`}
              >
                {tab.label} ({tabCounts[tab.id]})
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            data-testid="platform-filter-select"
            value={platformFilter}
            onChange={(e) => setPlatformFilter(e.target.value as SourcePlatform | 'ALL')}
            className="rounded-lg border border-vault-border bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200"
          >
            <option value="ALL">All Sources</option>
            <option value="wikimedia">Wikimedia Commons</option>
            <option value="internet_archive">Internet Archive</option>
            <option value="youtube_cc">YouTube CC</option>
            <option value="pexels">Pexels</option>
            <option value="pixabay">Pixabay</option>
          </select>

          <select
            data-testid="trust-filter-select"
            value={trustFilter}
            onChange={(e) => setTrustFilter(e.target.value as TrustTier | 'ALL')}
            className="rounded-lg border border-vault-border bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200"
          >
            <option value="ALL">All Trust Tiers</option>
            <option value="INSTITUTIONAL">Institutional</option>
            <option value="VERIFIED_STOCK">Verified Stock</option>
            <option value="UNKNOWN">Unknown</option>
          </select>
        </div>
      </div>

      {/* Filmstrip Cards */}
      {loading ? (
        <div className="rounded-xl border border-vault-border bg-vault-panel p-8 text-center text-sm text-slate-400">
          Loading candidates...
        </div>
      ) : filtered.length === 0 ? (
        <div className="rounded-xl border border-dashed border-vault-border bg-vault-panel p-10 text-center text-sm text-slate-400">
          No candidates match the current filter.
        </div>
      ) : (
        <div className="space-y-4">
          {filtered.map((candidate, idx) => (
            <FilmstripCard
              key={candidate._id}
              candidate={candidate}
              selected={idx === selectedIndex}
              onSelect={() => setSelectedIndex(idx)}
              onReview={handleReview}
              onOpenAttribution={setAttributionCandidate}
              busy={busyId === candidate._id}
            />
          ))}
        </div>
      )}

      <AttributionModal
        candidate={attributionCandidate}
        onClose={() => setAttributionCandidate(null)}
      />
    </div>
  );
}
