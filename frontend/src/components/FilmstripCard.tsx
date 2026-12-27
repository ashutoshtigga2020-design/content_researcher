import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  FileText,
  Scissors,
  Search,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import { keyframeUrl, type VideoCandidate } from '../api/client';
import { LicenseBadge, StatusBadge, TrustBadge } from './StatusBadge';

interface FilmstripCardProps {
  candidate: VideoCandidate;
  selected: boolean;
  onSelect: () => void;
  onReview: (candidateId: string, decision: 'HUMAN_VERIFIED' | 'HUMAN_REJECTED') => void;
  onOpenAttribution: (candidate: VideoCandidate) => void;
  busy?: boolean;
}

function KeyframeThumb({ src, alt, index }: { src: string; alt: string; index: number }) {
  const [failed, setFailed] = useState(false);

  if (failed) {
    return (
      <div className="flex aspect-video w-full items-center justify-center rounded-md border border-vault-border bg-slate-900 text-xs text-slate-500">
        Frame {index + 1} unavailable
      </div>
    );
  }

  return (
    <img
      src={src}
      alt={alt}
      loading="lazy"
      data-testid="filmstrip-image"
      onError={() => setFailed(true)}
      className="aspect-video w-full rounded-md border border-vault-border bg-slate-950 object-cover"
    />
  );
}

export function FilmstripCard({
  candidate,
  selected,
  onSelect,
  onReview,
  onOpenAttribution,
  busy = false,
}: FilmstripCardProps) {
  const frames = candidate.keyframe_keys.slice(0, 4);
  const secondKey = frames[1] ?? frames[0];
  const absoluteSecondFrameUrl = secondKey
    ? `${window.location.origin}${keyframeUrl(secondKey)}`
    : candidate.source_url;
  const googleLensHref = `https://lens.google.com/uploadbyurl?url=${encodeURIComponent(
    absoluteSecondFrameUrl,
  )}`;

  const verdict = candidate.vlm_verdict;

  return (
    <article
      data-testid="filmstrip-card"
      data-candidate-id={candidate._id}
      data-status={candidate.pipeline_status}
      data-trust-tier={candidate.uploader_trust_tier}
      onClick={onSelect}
      className={`cursor-pointer rounded-xl border p-4 transition ${
        selected
          ? 'border-cyan-400 bg-vault-card ring-2 ring-cyan-400/30'
          : 'border-vault-border bg-vault-panel hover:border-slate-500'
      }`}
    >
      {/* Header row */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-slate-300">
              {candidate.platform.replace('_', ' ')}
            </span>
            <StatusBadge status={candidate.pipeline_status} testId="candidate-status-badge" />
            <LicenseBadge license={candidate.normalized_license} />
            <TrustBadge tier={candidate.uploader_trust_tier} />
          </div>
          <h3 className="mt-2 truncate text-base font-semibold text-white">{candidate.title}</h3>
          <p className="mt-0.5 text-xs text-slate-400">
            Uploader: <span className="text-slate-200">{candidate.uploader_name || 'Unknown'}</span>
            {candidate.duration_sec ? ` · ${Math.round(candidate.duration_sec)}s` : ''}
            {candidate.raw_license ? ` · ${candidate.raw_license}` : ''}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <a
            href={candidate.source_url}
            target="_blank"
            rel="noreferrer"
            onClick={(e) => e.stopPropagation()}
            className="inline-flex items-center gap-1 rounded-lg border border-vault-border px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800 hover:text-white"
          >
            Source <ExternalLink className="h-3.5 w-3.5" />
          </a>
          <a
            href={googleLensHref}
            target="_blank"
            rel="noreferrer"
            data-testid="google-lens-link"
            onClick={(e) => e.stopPropagation()}
            title="Reverse-image check Keyframe #2 on Google Lens"
            className="inline-flex items-center gap-1 rounded-lg border border-indigo-700/80 bg-indigo-950/60 px-2.5 py-1.5 text-xs font-medium text-indigo-200 hover:bg-indigo-900/70"
          >
            <Search className="h-3.5 w-3.5" /> Reverse Check
          </a>
        </div>
      </div>

      {/* 4-Frame Filmstrip */}
      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        {frames.length > 0 ? (
          frames.map((key, idx) => (
            <KeyframeThumb
              key={key}
              src={keyframeUrl(key)}
              alt={`${candidate.title} frame ${idx + 1}`}
              index={idx}
            />
          ))
        ) : (
          <div className="col-span-4 rounded-md border border-dashed border-vault-border py-6 text-center text-xs text-slate-500">
            {candidate.rejection_reason
              ? `Skipped frame extraction: ${candidate.rejection_reason}`
              : 'No keyframes extracted yet.'}
          </div>
        )}
      </div>

      {/* VLM Verdict Reasoning Panel */}
      {verdict && (
        <div className="mt-3 rounded-lg border border-vault-border bg-slate-950/70 p-3 text-xs">
          <div className="flex flex-wrap items-center gap-3 text-slate-300">
            <span>
              Match Score:{' '}
              <strong className="text-white">{verdict.topic_match_score}/10</strong>
            </span>
            <span>
              Style:{' '}
              <strong className="text-white">{verdict.visual_style.replace(/_/g, ' ')}</strong>
            </span>
            {verdict.detected_watermarks_or_logos.length > 0 && (
              <span className="inline-flex items-center gap-1 text-rose-300">
                <AlertTriangle className="h-3.5 w-3.5" />
                Watermarks: {verdict.detected_watermarks_or_logos.join(', ')}
              </span>
            )}
            {verdict.suspected_ai_hoax && (
              <span className="inline-flex items-center gap-1 text-rose-300">
                <ShieldAlert className="h-3.5 w-3.5" />
                Suspected AI Hoax
              </span>
            )}
          </div>
          <p className="mt-1.5 text-slate-400">{verdict.reason}</p>
        </div>
      )}

      {/* Action Footer */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-vault-border/70 pt-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            data-testid="attribution-button"
            onClick={(e) => {
              e.stopPropagation();
              onOpenAttribution(candidate);
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-vault-border px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800 hover:text-white"
          >
            <FileText className="h-3.5 w-3.5" /> Attribution
          </button>
          {(candidate.pipeline_status === 'HUMAN_VERIFIED' ||
            candidate.pipeline_status === 'EXPORTED') && (
            <Link
              to={`/moments?candidate_id=${encodeURIComponent(candidate._id)}`}
              data-testid="find-moments-shortcut"
              onClick={(e) => e.stopPropagation()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-700 bg-cyan-950/60 px-3 py-1.5 text-xs font-semibold text-cyan-200 hover:bg-cyan-900/70"
            >
              <Scissors className="h-3.5 w-3.5" /> Find Moments
            </Link>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={busy}
            data-testid="verify-button"
            onClick={(e) => {
              e.stopPropagation();
              onReview(candidate._id, 'HUMAN_VERIFIED');
            }}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
          >
            <CheckCircle2 className="h-4 w-4" /> Verify (A)
          </button>
          <button
            type="button"
            disabled={busy}
            data-testid="reject-button"
            onClick={(e) => {
              e.stopPropagation();
              onReview(candidate._id, 'HUMAN_REJECTED');
            }}
            className="inline-flex items-center gap-1.5 rounded-lg bg-rose-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-600 disabled:opacity-50"
          >
            <XCircle className="h-4 w-4" /> Reject (R)
          </button>
        </div>
      </div>
    </article>
  );
}
