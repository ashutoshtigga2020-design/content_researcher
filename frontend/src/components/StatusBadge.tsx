import type {
  CandidateStatus,
  JobStatus,
  NormalizedLicense,
  TrustTier,
} from '../api/client';

const STATUS_STYLES: Record<CandidateStatus | JobStatus, string> = {
  QUEUED: 'bg-slate-700/80 text-slate-200 border-slate-600',
  INGESTING: 'bg-sky-900/60 text-sky-200 border-sky-700',
  EXTRACTING: 'bg-indigo-900/60 text-indigo-200 border-indigo-700',
  AWAITING_VLM: 'bg-amber-900/60 text-amber-200 border-amber-700',
  COMPLETED: 'bg-emerald-900/60 text-emerald-200 border-emerald-700',
  FAILED: 'bg-rose-900/70 text-rose-200 border-rose-700',
  NEW: 'bg-slate-700/80 text-slate-200 border-slate-600',
  RULE_REJECTED: 'bg-rose-950/80 text-rose-300 border-rose-800',
  EXTRACTING_FRAMES: 'bg-indigo-900/60 text-indigo-200 border-indigo-700',
  READY_FOR_VLM: 'bg-amber-900/60 text-amber-200 border-amber-700',
  VLM_IN_PROGRESS: 'bg-amber-800/60 text-amber-100 border-amber-600',
  VLM_APPROVED: 'bg-emerald-900/60 text-emerald-200 border-emerald-700',
  MANUAL_REVIEW: 'bg-amber-900/70 text-amber-200 border-amber-600',
  VLM_REJECTED: 'bg-rose-900/70 text-rose-200 border-rose-700',
  HUMAN_VERIFIED: 'bg-teal-900/70 text-teal-200 border-teal-600',
  HUMAN_REJECTED: 'bg-rose-950/80 text-rose-300 border-rose-800',
  EXPORTED: 'bg-violet-900/70 text-violet-200 border-violet-600',
};

const TRUST_STYLES: Record<TrustTier, string> = {
  INSTITUTIONAL: 'bg-emerald-950/80 text-emerald-300 border-emerald-700',
  VERIFIED_STOCK: 'bg-sky-950/80 text-sky-300 border-sky-700',
  UNKNOWN: 'bg-amber-950/80 text-amber-300 border-amber-700',
};

const LICENSE_STYLES: Record<NormalizedLicense, string> = {
  PUBLIC_DOMAIN: 'bg-emerald-900/50 text-emerald-200 border-emerald-700',
  CC0: 'bg-emerald-900/50 text-emerald-200 border-emerald-700',
  CC_BY: 'bg-cyan-900/50 text-cyan-200 border-cyan-700',
  ROYALTY_FREE: 'bg-sky-900/50 text-sky-200 border-sky-700',
  RESTRICTED: 'bg-rose-900/70 text-rose-200 border-rose-700',
  UNKNOWN: 'bg-slate-800 text-slate-300 border-slate-600',
};

export function StatusBadge({
  status,
  testId,
}: {
  status: CandidateStatus | JobStatus;
  testId?: string;
}) {
  return (
    <span
      data-testid={testId}
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold tracking-wide ${STATUS_STYLES[status]}`}
    >
      {status.replace(/_/g, ' ')}
    </span>
  );
}

export function TrustBadge({ tier }: { tier: TrustTier }) {
  return (
    <span
      data-testid="trust-tier-badge"
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${TRUST_STYLES[tier]}`}
    >
      Trust: {tier.replace(/_/g, ' ')}
    </span>
  );
}

export function LicenseBadge({ license }: { license: NormalizedLicense }) {
  return (
    <span
      data-testid="license-badge"
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${LICENSE_STYLES[license]}`}
    >
      {license.replace(/_/g, ' ')}
    </span>
  );
}
