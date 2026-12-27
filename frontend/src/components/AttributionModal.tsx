import { useState } from 'react';
import { Check, Copy, X } from 'lucide-react';
import type { VideoCandidate } from '../api/client';

interface AttributionModalProps {
  candidate: VideoCandidate | null;
  onClose: () => void;
}

export function AttributionModal({ candidate, onClose }: AttributionModalProps) {
  const [copied, setCopied] = useState(false);

  if (!candidate) return null;

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(candidate.attribution_text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      data-testid="attribution-modal"
    >
      <div className="w-full max-w-xl rounded-xl border border-vault-border bg-vault-panel p-6 shadow-2xl">
        <div className="mb-4 flex items-center justify-between">
          <h3 className="text-lg font-semibold text-white">YouTube Attribution Credit</h3>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
            aria-label="Close modal"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <pre className="whitespace-pre-wrap rounded-lg border border-vault-border bg-slate-950 p-4 font-mono text-xs text-slate-200">
          {candidate.attribution_text}
        </pre>

        <div className="mt-4 flex justify-end gap-2">
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
          >
            {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
            {copied ? 'Copied' : 'Copy Credit'}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-vault-border px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
