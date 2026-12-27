import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  CheckCircle2,
  Clock,
  Play,
  Scissors,
  Search,
  Sparkles,
  Upload,
  Video,
} from 'lucide-react';
import {
  apiClient,
  videoStreamUrl,
  type CutClipsResponse,
  type IndexedVideo,
  type MatchedMoment,
  type MomentQuery,
  type SearchBooleanModeInput,
  type VideoCandidate,
} from '../api/client';

const MARKER_COLORS = [
  'bg-emerald-400 border-emerald-200',
  'bg-cyan-400 border-cyan-200',
  'bg-amber-400 border-amber-200',
  'bg-violet-400 border-violet-200',
  'bg-rose-400 border-rose-200',
];

function formatSec(sec: number): string {
  const safe = Math.max(0, sec);
  const mins = Math.floor(safe / 60);
  const rem = (safe % 60).toFixed(1).padStart(4, '0');
  return `${mins}:${rem}`;
}

export function MomentFinder() {
  const [searchParams] = useSearchParams();
  const initialCandidateId = searchParams.get('candidate_id') || '';

  const [videos, setVideos] = useState<IndexedVideo[]>([]);
  const [verifiedCandidates, setVerifiedCandidates] = useState<VideoCandidate[]>([]);
  const [selectedVideoId, setSelectedVideoId] = useState<string>('');
  const [selectedCandidateId, setSelectedCandidateId] = useState<string>(initialCandidateId);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [indexingBusy, setIndexingBusy] = useState(false);

  const [queryText, setQueryText] = useState('');
  const [booleanMode, setBooleanMode] = useState<SearchBooleanModeInput>('AUTO');
  const [searching, setSearching] = useState(false);
  const [queryHistory, setQueryHistory] = useState<MomentQuery[]>([]);
  const [activeQuery, setActiveQuery] = useState<MomentQuery | null>(null);

  const [editedBounds, setEditedBounds] = useState<Record<number, { start: number; end: number }>>(
    {},
  );
  const [cuttingIdx, setCuttingIdx] = useState<number | null>(null);
  const [cutResult, setCutResult] = useState<CutClipsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const videoRef = useRef<HTMLVideoElement | null>(null);

  const activeVideo = videos.find((v) => v._id === selectedVideoId) ?? null;

  useEffect(() => {
    void apiClient
      .listIndexedVideos(50)
      .then((list) => {
        setVideos(list);
        if (list.length > 0 && !selectedVideoId) {
          setSelectedVideoId(list[0]._id);
        }
      })
      .catch(() => {});

    void apiClient
      .listCandidates({ status: 'HUMAN_VERIFIED' })
      .then(setVerifiedCandidates)
      .catch(() => {});
  }, [selectedVideoId]);

  // Poll active video while PENDING or INDEXING
  useEffect(() => {
    if (!activeVideo) return;
    if (activeVideo.index_status === 'READY' || activeVideo.index_status === 'FAILED') return;

    const timer = setInterval(() => {
      void apiClient
        .getIndexedVideo(activeVideo._id)
        .then((updated) => {
          setVideos((prev) => prev.map((v) => (v._id === updated._id ? updated : v)));
        })
        .catch(() => {});
    }, 1000);
    return () => clearInterval(timer);
  }, [activeVideo]);

  // Load query history whenever selectedVideoId changes
  useEffect(() => {
    if (!selectedVideoId) {
      setQueryHistory([]);
      setActiveQuery(null);
      return;
    }
    void apiClient
      .listVideoQueries(selectedVideoId)
      .then((list) => {
        setQueryHistory(list);
        setActiveQuery(list[0] ?? null);
      })
      .catch(() => {});
  }, [selectedVideoId]);

  // Reset fine-tuned bounds when activeQuery changes
  useEffect(() => {
    if (!activeQuery) {
      setEditedBounds({});
      return;
    }
    const map: Record<number, { start: number; end: number }> = {};
    activeQuery.matched_moments.forEach((m, idx) => {
      map[idx] = { start: m.start_sec, end: m.end_sec };
    });
    setEditedBounds(map);
  }, [activeQuery]);

  const handleUploadIndex = async () => {
    if (!uploadFile) return;
    setIndexingBusy(true);
    setError(null);
    try {
      const created = await apiClient.indexLocalVideo(uploadFile);
      setVideos((prev) => [created, ...prev.filter((v) => v._id !== created._id)]);
      setSelectedVideoId(created._id);
      setUploadFile(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to upload and index video');
    } finally {
      setIndexingBusy(false);
    }
  };

  const handleCandidateIndex = async () => {
    if (!selectedCandidateId) return;
    setIndexingBusy(true);
    setError(null);
    try {
      const created = await apiClient.indexCandidateVideo(selectedCandidateId);
      setVideos((prev) => [created, ...prev.filter((v) => v._id !== created._id)]);
      setSelectedVideoId(created._id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to index verified ClipVault clip');
    } finally {
      setIndexingBusy(false);
    }
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeVideo || activeVideo.index_status !== 'READY' || !queryText.trim()) return;
    setSearching(true);
    setError(null);
    setCutResult(null);
    try {
      const result = await apiClient.searchVideoMoments(activeVideo._id, {
        query_text: queryText.trim(),
        boolean_mode: booleanMode,
      });
      setActiveQuery(result);
      setQueryHistory((prev) => [result, ...prev.filter((q) => q._id !== result._id)]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Moment search failed');
    } finally {
      setSearching(false);
    }
  };

  const jumpToTime = (sec: number) => {
    const el = videoRef.current;
    if (!el) return;
    el.currentTime = Math.max(0, sec);
  };

  const handleCutMoment = async (moment: MatchedMoment, idx: number) => {
    if (!activeQuery) return;
    const bounds = editedBounds[idx] ?? { start: moment.start_sec, end: moment.end_sec };
    setCuttingIdx(idx);
    setError(null);
    try {
      const res = await apiClient.cutMomentClips(activeQuery._id, [
        {
          start_sec: bounds.start,
          end_sec: bounds.end,
          label: `${activeQuery.query_text}_${idx + 1}`,
          pad_sec: 0.5,
        },
      ]);
      setCutResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to cut sub-clip');
    } finally {
      setCuttingIdx(null);
    }
  };

  const statusPillClass = (status: IndexedVideo['index_status']): string => {
    if (status === 'READY') return 'bg-emerald-900/60 text-emerald-200 border-emerald-700';
    if (status === 'FAILED') return 'bg-rose-900/60 text-rose-200 border-rose-700';
    return 'bg-amber-900/60 text-amber-200 border-amber-700';
  };

  const totalDuration = activeVideo?.duration_sec || 0;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">Moment Finder &amp; Temporal Grounding</h1>
        <p className="mt-1 text-sm text-slate-400">
          Index any local or verified ClipVault video once into FAISS, search simple or multi-clause
          visual/audio moments, jump along the timeline, and cut exact MP4 sub-clips via ffmpeg.
        </p>
      </div>

      {/* Video Upload / Verified Clip Indexer */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-xl border border-vault-border bg-vault-panel p-5">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
            <Upload className="h-4 w-4 text-cyan-400" /> Upload &amp; Index Local Video
          </h2>
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <input
              type="file"
              accept=".mp4,.mkv,.mov,.webm,video/*"
              data-testid="moment-video-file-input"
              onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
              className="flex-1 text-xs text-slate-300 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-800 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white hover:file:bg-slate-700"
            />
            <button
              type="button"
              disabled={!uploadFile || indexingBusy}
              data-testid="moment-upload-button"
              onClick={() => void handleUploadIndex()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-2 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              {indexingBusy ? 'Indexing...' : 'Index Video'}
            </button>
          </div>
        </div>

        <div className="rounded-xl border border-vault-border bg-vault-panel p-5">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
            <Video className="h-4 w-4 text-emerald-400" /> Index Verified ClipVault Video
          </h2>
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <select
              data-testid="verified-candidate-select"
              value={selectedCandidateId}
              onChange={(e) => setSelectedCandidateId(e.target.value)}
              className="flex-1 rounded-lg border border-vault-border bg-slate-950 px-3 py-2 text-xs text-white"
            >
              <option value="">Select a human-verified clip...</option>
              {verifiedCandidates.map((c) => (
                <option key={c._id} value={c._id}>
                  {c.title} ({c.platform})
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!selectedCandidateId || indexingBusy}
              data-testid="index-candidate-button"
              onClick={() => void handleCandidateIndex()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              Index Clip
            </button>
          </div>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-700 bg-rose-950/70 px-4 py-2.5 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* Active Indexed Video Selector & Status */}
      <div className="rounded-xl border border-vault-border bg-vault-panel p-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="min-w-[260px] flex-1">
            <label
              htmlFor="indexed-video-select"
              className="block text-xs font-semibold uppercase tracking-wider text-slate-400"
            >
              Active Indexed Video
            </label>
            <select
              id="indexed-video-select"
              data-testid="indexed-video-select"
              value={selectedVideoId}
              onChange={(e) => setSelectedVideoId(e.target.value)}
              className="mt-1.5 w-full rounded-lg border border-vault-border bg-slate-950 px-3 py-2 text-sm text-white"
            >
              {videos.length === 0 && <option value="">No indexed videos yet</option>}
              {videos.map((v) => (
                <option key={v._id} value={v._id}>
                  {v.title} ({v.index_status}
                  {v.duration_sec > 0 ? ` · ${v.duration_sec.toFixed(1)}s` : ''})
                </option>
              ))}
            </select>
          </div>

          {activeVideo && (
            <div className="flex items-center gap-3 text-xs text-slate-300">
              <span>{activeVideo.frame_count} frames indexed</span>
              <span
                data-testid="video-index-status-badge"
                className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold ${statusPillClass(
                  activeVideo.index_status,
                )}`}
              >
                {activeVideo.index_status}
              </span>
            </div>
          )}
        </div>

        {/* Search Bar */}
        {activeVideo && (
          <form onSubmit={handleSearch} className="mt-4 flex flex-wrap items-center gap-2">
            <input
              type="text"
              data-testid="moment-search-input"
              placeholder='Search moments e.g. "red scene", "person running AND outdoors"...'
              value={queryText}
              onChange={(e) => setQueryText(e.target.value)}
              disabled={activeVideo.index_status !== 'READY'}
              className="min-w-[240px] flex-1 rounded-lg border border-vault-border bg-slate-950 px-4 py-2 text-sm text-white placeholder-slate-500 focus:border-cyan-500 focus:outline-none disabled:opacity-50"
            />
            <select
              data-testid="moment-boolean-mode"
              value={booleanMode}
              onChange={(e) => setBooleanMode(e.target.value as SearchBooleanModeInput)}
              className="rounded-lg border border-vault-border bg-slate-950 px-3 py-2 text-xs text-white"
            >
              <option value="AUTO">Auto</option>
              <option value="AND">AND</option>
              <option value="OR">OR</option>
            </select>
            <button
              type="submit"
              disabled={activeVideo.index_status !== 'READY' || !queryText.trim() || searching}
              data-testid="moment-search-button"
              className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-2 text-sm font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
            >
              <Search className="h-4 w-4" />
              {searching ? 'Finding...' : 'Find Moments'}
            </button>
          </form>
        )}

        {/* Query History Chips */}
        {queryHistory.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              History:
            </span>
            {queryHistory.map((q) => (
              <button
                key={q._id}
                type="button"
                data-testid="moment-query-history-item"
                onClick={() => setActiveQuery(q)}
                className={`rounded-full border px-3 py-1 text-xs transition ${
                  activeQuery?._id === q._id
                    ? 'border-cyan-500 bg-cyan-950/70 text-cyan-200'
                    : 'border-vault-border bg-slate-950 text-slate-300 hover:border-slate-500'
                }`}
              >
                {q.query_text} ({q.matched_moments.length})
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Video Player + Timeline Marker Overlay */}
      {activeVideo && activeVideo.index_status === 'READY' && (
        <section className="rounded-xl border border-vault-border bg-vault-panel p-5">
          <video
            ref={videoRef}
            controls
            preload="metadata"
            data-testid="moment-video-player"
            src={videoStreamUrl(activeVideo._id)}
            className="mx-auto max-h-[420px] w-full rounded-lg border border-vault-border bg-black"
          />

          {/* Interactive Timeline Marker Track */}
          <div className="mt-4">
            <div className="mb-1.5 flex items-center justify-between text-xs text-slate-400">
              <span className="flex items-center gap-1">
                <Clock className="h-3.5 w-3.5" /> Matched Moment Timeline
              </span>
              <span>
                0:00.0 — {formatSec(totalDuration)}
              </span>
            </div>
            <div
              data-testid="timeline-track"
              className="relative h-8 w-full overflow-hidden rounded-lg border border-vault-border bg-slate-950"
            >
              {(activeQuery?.matched_moments ?? []).map((moment, idx) => {
                const leftPct = totalDuration > 0 ? (moment.start_sec / totalDuration) * 100 : 0;
                const widthPct =
                  totalDuration > 0
                    ? Math.max(((moment.end_sec - moment.start_sec) / totalDuration) * 100, 3)
                    : 10;
                const colorClass = MARKER_COLORS[idx % MARKER_COLORS.length];
                return (
                  <button
                    key={`${moment.start_sec}-${moment.end_sec}-${idx}`}
                    type="button"
                    data-testid="timeline-marker"
                    data-start-sec={moment.start_sec}
                    onClick={() => jumpToTime(moment.start_sec)}
                    title={`Jump to ${formatSec(moment.start_sec)} – ${formatSec(moment.end_sec)} (${Math.round(moment.confidence * 100)}%)`}
                    style={{
                      left: `${Math.min(leftPct, 97)}%`,
                      width: `${Math.min(widthPct, 100 - leftPct)}%`,
                    }}
                    className={`absolute top-1 bottom-1 rounded border opacity-90 transition hover:opacity-100 ${colorClass}`}
                  />
                );
              })}
            </div>
          </div>
        </section>
      )}

      {/* Matched Moment Cards */}
      {activeQuery && (
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white">
              Matched Moments for &ldquo;{activeQuery.query_text}&rdquo;
            </h2>
            <span className="text-xs text-slate-400">
              Status: {activeQuery.pipeline_status} · {activeQuery.matched_moments.length} match(es)
            </span>
          </div>

          {activeQuery.matched_moments.length === 0 ? (
            <div className="rounded-xl border border-dashed border-vault-border bg-vault-panel p-6 text-center text-xs text-slate-400">
              No grounded moments yet for this query.
            </div>
          ) : (
            <div className="space-y-3">
              {activeQuery.matched_moments.map((moment, idx) => {
                const bounds = editedBounds[idx] ?? {
                  start: moment.start_sec,
                  end: moment.end_sec,
                };
                return (
                  <div
                    key={`${moment.start_sec}-${moment.end_sec}-${idx}`}
                    data-testid="moment-card"
                    className="rounded-xl border border-vault-border bg-vault-panel p-4"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded bg-cyan-950/70 px-2 py-0.5 font-mono text-xs font-semibold text-cyan-200">
                            {formatSec(moment.start_sec)} → {formatSec(moment.end_sec)}
                          </span>
                          <span className="rounded-full border border-emerald-700 bg-emerald-950/70 px-2.5 py-0.5 text-xs font-medium text-emerald-200">
                            Confidence: {Math.round(moment.confidence * 100)}%
                          </span>
                          {moment.action_verified && (
                            <span className="inline-flex items-center gap-1 text-xs text-emerald-300">
                              <CheckCircle2 className="h-3.5 w-3.5" /> Action Verified
                            </span>
                          )}
                        </div>
                        <p className="mt-2 text-xs text-slate-300">{moment.description}</p>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          data-testid="jump-to-moment-button"
                          onClick={() => jumpToTime(bounds.start)}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-vault-border px-3 py-1.5 text-xs font-semibold text-slate-200 hover:bg-slate-800"
                        >
                          <Play className="h-3.5 w-3.5" /> Jump to Moment
                        </button>
                        <button
                          type="button"
                          disabled={cuttingIdx === idx}
                          data-testid="cut-export-button"
                          onClick={() => void handleCutMoment(moment, idx)}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                        >
                          <Scissors className="h-3.5 w-3.5" />
                          {cuttingIdx === idx ? 'Cutting...' : 'Cut & Export Sub-Clip'}
                        </button>
                      </div>
                    </div>

                    {/* Fine-tune start/end inputs */}
                    <div className="mt-3 flex flex-wrap items-center gap-4 border-t border-vault-border/60 pt-3 text-xs text-slate-400">
                      <label className="flex items-center gap-1.5">
                        Start (s):
                        <input
                          type="number"
                          step="0.1"
                          min="0"
                          data-testid="moment-start-input"
                          value={bounds.start}
                          onChange={(e) =>
                            setEditedBounds((prev) => ({
                              ...prev,
                              [idx]: { ...bounds, start: Number(e.target.value) },
                            }))
                          }
                          className="w-20 rounded border border-vault-border bg-slate-950 px-2 py-1 font-mono text-white"
                        />
                      </label>
                      <label className="flex items-center gap-1.5">
                        End (s):
                        <input
                          type="number"
                          step="0.1"
                          min="0"
                          data-testid="moment-end-input"
                          value={bounds.end}
                          onChange={(e) =>
                            setEditedBounds((prev) => ({
                              ...prev,
                              [idx]: { ...bounds, end: Number(e.target.value) },
                            }))
                          }
                          className="w-20 rounded border border-vault-border bg-slate-950 px-2 py-1 font-mono text-white"
                        />
                      </label>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {/* Exported Sub-Clip Confirmation */}
          {cutResult && cutResult.exported_clips.length > 0 && (
            <div
              data-testid="exported-clip-result"
              className="rounded-xl border border-emerald-700/70 bg-emerald-950/40 p-4 text-xs text-emerald-200"
            >
              <div className="font-semibold">
                Exported {cutResult.exported_clips.length} sub-clip(s) successfully:
              </div>
              <ul className="mt-2 space-y-1 font-mono text-[11px] text-emerald-100">
                {cutResult.exported_clips.map((clip) => (
                  <li key={clip.file_path} data-testid="exported-clip-path">
                    {clip.file_path} ({clip.duration_sec.toFixed(2)}s)
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
