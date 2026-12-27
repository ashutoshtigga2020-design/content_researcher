/** Strict TypeScript API client mirroring backend Pydantic v2 schemas. */

export type SourcePlatform =
  | 'wikimedia'
  | 'internet_archive'
  | 'youtube_cc'
  | 'pexels'
  | 'pixabay';

export type Orientation = 'any' | 'landscape' | 'vertical';

export type JobStatus =
  | 'QUEUED'
  | 'INGESTING'
  | 'EXTRACTING'
  | 'AWAITING_VLM'
  | 'COMPLETED'
  | 'FAILED';

export type TrustTier = 'INSTITUTIONAL' | 'VERIFIED_STOCK' | 'UNKNOWN';

export type NormalizedLicense =
  | 'PUBLIC_DOMAIN'
  | 'CC_BY'
  | 'CC0'
  | 'ROYALTY_FREE'
  | 'RESTRICTED'
  | 'UNKNOWN';

export type CandidateStatus =
  | 'NEW'
  | 'RULE_REJECTED'
  | 'EXTRACTING_FRAMES'
  | 'READY_FOR_VLM'
  | 'VLM_IN_PROGRESS'
  | 'VLM_APPROVED'
  | 'MANUAL_REVIEW'
  | 'VLM_REJECTED'
  | 'HUMAN_VERIFIED'
  | 'HUMAN_REJECTED'
  | 'EXPORTED';

export type VisualStyle =
  | 'archival_real'
  | 'modern_real'
  | '3d_or_ai_render'
  | 'slideshow_or_talking_head';

export type CommercialDecision = 'APPROVE' | 'MANUAL_REVIEW' | 'REJECT';

export interface JobCounts {
  discovered: number;
  rule_rejected: number;
  ready_for_vlm: number;
  vlm_in_progress: number;
  vlm_approved: number;
  manual_review: number;
  vlm_rejected: number;
  human_verified: number;
  exported: number;
}

export interface SearchJob {
  _id: string;
  topic: string;
  expanded_queries: string[];
  sources: SourcePlatform[];
  commercial_only: boolean;
  orientation: Orientation;
  status: JobStatus;
  counts: JobCounts;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface JobCreateRequest {
  topic: string;
  expanded_queries?: string[];
  sources: SourcePlatform[];
  commercial_only: boolean;
  orientation: Orientation;
}

export interface VLMVerdict {
  topic_match_score: number;
  visual_style: VisualStyle;
  detected_watermarks_or_logos: string[];
  suspected_ai_hoax: boolean;
  uploader_looks_legitimate: boolean;
  commercial_decision: CommercialDecision;
  reason: string;
}

export interface VideoCandidate {
  _id: string;
  job_ids: string[];
  platform: SourcePlatform;
  source_id: string;
  source_url: string;
  stream_url: string | null;
  thumbnail_url: string | null;
  title: string;
  description: string;
  uploader_name: string;
  uploader_url: string | null;
  uploader_trust_tier: TrustTier;
  raw_license: string;
  normalized_license: NormalizedLicense;
  duration_sec: number | null;
  width: number | null;
  height: number | null;
  keyframe_keys: string[];
  pipeline_status: CandidateStatus;
  rejection_reason: string | null;
  lease_owner: string | null;
  lease_expires_at: string | null;
  vlm_verdict: VLMVerdict | null;
  human_notes: string | null;
  attribution_text: string;
  created_at: string;
  updated_at: string;
}

export interface AttributionItem {
  candidate_id: string;
  title: string;
  author: string;
  source_url: string;
  license: string;
  local_file_path: string | null;
  download_status: 'downloaded' | 'skipped_existing' | 'failed';
  error: string | null;
}

export interface ExportManifest {
  job_id: string;
  job_slug: string;
  topic: string;
  export_dir: string;
  credits_file_path: string;
  credits_text: string;
  total_verified: number;
  downloaded_count: number;
  failed_count: number;
  items: AttributionItem[];
  created_at: string;
}

export interface TraceAnalysis {
  identified_subject: string;
  scientific_or_alt_names: string[];
  estimated_era: string;
  search_queries: string[];
}

export interface ReferenceTraceResponse {
  trace_analysis: TraceAnalysis;
  job_id: string;
}

export interface HealthResponse {
  status: 'ok' | 'degraded';
  database: 'ok' | 'error';
  ffmpeg_available: boolean;
  storage_backend: string;
  storage_ready: boolean;
  vlm_provider: string;
}

export type VideoSourceType = 'local_upload' | 'candidate';
export type IndexStatus = 'PENDING' | 'INDEXING' | 'READY' | 'FAILED';
export type BooleanMode = 'SINGLE' | 'AND' | 'OR';
export type SearchBooleanModeInput = 'AUTO' | 'SINGLE' | 'AND' | 'OR';
export type MomentPipelineStatus =
  | 'RETRIEVING'
  | 'READY_FOR_GROUNDING'
  | 'GROUNDING_IN_PROGRESS'
  | 'COMPLETED'
  | 'FAILED';

export interface TranscriptSegment {
  start_sec: number;
  end_sec: number;
  text: string;
}

export interface IndexedVideo {
  _id: string;
  title: string;
  source_type: VideoSourceType;
  candidate_id: string | null;
  file_path: string;
  duration_sec: number;
  width: number | null;
  height: number | null;
  fps_indexed: number;
  frame_count: number;
  faiss_index_path: string | null;
  transcript_segments: TranscriptSegment[];
  index_status: IndexStatus;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface CoarseWindow {
  window_id: string;
  start_sec: number;
  end_sec: number;
  peak_score: number;
  dense_frame_keys: string[];
  dense_frame_timestamps: number[];
}

export interface MatchedMoment {
  start_sec: number;
  end_sec: number;
  confidence: number;
  action_verified: boolean;
  description: string;
}

export interface ExportedClip {
  label: string;
  start_sec: number;
  end_sec: number;
  pad_sec: number;
  actual_start_sec: number;
  actual_end_sec: number;
  duration_sec: number;
  file_path: string;
  created_at: string;
}

export interface MomentQuery {
  _id: string;
  video_id: string;
  query_text: string;
  sub_queries: string[];
  boolean_mode: BooleanMode;
  coarse_windows: CoarseWindow[];
  pipeline_status: MomentPipelineStatus;
  lease_owner: string | null;
  lease_expires_at: string | null;
  matched_moments: MatchedMoment[];
  exported_clips: ExportedClip[];
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface MomentSearchRequest {
  query_text: string;
  boolean_mode: SearchBooleanModeInput;
  force_full_scan?: boolean;
  top_k_windows?: number;
}

export interface CutClipItem {
  start_sec: number;
  end_sec: number;
  label: string;
  pad_sec: number;
}

export interface CutClipsResponse {
  query_id: string;
  video_id: string;
  export_dir: string;
  manifest_path: string;
  exported_clips: ExportedClip[];
}

const API_BASE = '/api/v1';

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init?.headers ?? {}),
    },
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`API ${response.status}: ${detail || response.statusText}`);
  }
  return (await response.json()) as T;
}

export function keyframeUrl(key: string): string {
  const clean = key.replace(/^\/+/, '');
  return `${API_BASE}/candidates/keyframes/${encodeURI(clean)}`;
}

export function videoStreamUrl(videoId: string): string {
  return `${API_BASE}/moments/videos/${encodeURIComponent(videoId)}/stream`;
}

export const apiClient = {
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>('/health');
  },

  expandPreview(topic: string): Promise<{ expanded_queries: string[] }> {
    const params = new URLSearchParams({ topic });
    return requestJson<{ expanded_queries: string[] }>(`/jobs/expand-preview?${params.toString()}`);
  },

  createJob(payload: JobCreateRequest): Promise<SearchJob> {
    return requestJson<SearchJob>('/jobs', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  listJobs(limit = 25): Promise<SearchJob[]> {
    return requestJson<SearchJob[]>(`/jobs?limit=${limit}`);
  },

  getJob(jobId: string): Promise<SearchJob> {
    return requestJson<SearchJob>(`/jobs/${encodeURIComponent(jobId)}`);
  },

  listCandidates(filters?: {
    job_id?: string;
    status?: CandidateStatus;
    platform?: SourcePlatform;
    trust_tier?: TrustTier;
  }): Promise<VideoCandidate[]> {
    const params = new URLSearchParams();
    if (filters?.job_id) params.set('job_id', filters.job_id);
    if (filters?.status) params.set('status', filters.status);
    if (filters?.platform) params.set('platform', filters.platform);
    if (filters?.trust_tier) params.set('trust_tier', filters.trust_tier);
    const qs = params.toString();
    return requestJson<VideoCandidate[]>(`/candidates${qs ? `?${qs}` : ''}`);
  },

  reviewCandidate(
    candidateId: string,
    decision: 'HUMAN_VERIFIED' | 'HUMAN_REJECTED',
    humanNotes?: string,
  ): Promise<VideoCandidate> {
    return requestJson<VideoCandidate>(`/candidates/${encodeURIComponent(candidateId)}/review`, {
      method: 'PATCH',
      body: JSON.stringify({
        decision,
        human_notes: humanNotes ?? null,
      }),
    });
  },

  traceReference(file: File): Promise<ReferenceTraceResponse> {
    const form = new FormData();
    form.append('file', file);
    return requestJson<ReferenceTraceResponse>('/reference/trace', {
      method: 'POST',
      body: form,
    });
  },

  triggerExport(jobId: string): Promise<ExportManifest> {
    return requestJson<ExportManifest>(`/exports/${encodeURIComponent(jobId)}`, {
      method: 'POST',
    });
  },

  getExport(jobId: string): Promise<ExportManifest> {
    return requestJson<ExportManifest>(`/exports/${encodeURIComponent(jobId)}`);
  },

  indexLocalVideo(file: File, title?: string): Promise<IndexedVideo> {
    const form = new FormData();
    form.append('file', file);
    if (title) form.append('title', title);
    return requestJson<IndexedVideo>('/moments/videos/index', {
      method: 'POST',
      body: form,
    });
  },

  indexCandidateVideo(candidateId: string, title?: string): Promise<IndexedVideo> {
    return requestJson<IndexedVideo>('/moments/videos/index', {
      method: 'POST',
      body: JSON.stringify({ candidate_id: candidateId, title: title ?? null }),
    });
  },

  listIndexedVideos(limit = 50): Promise<IndexedVideo[]> {
    return requestJson<IndexedVideo[]>(`/moments/videos?limit=${limit}`);
  },

  getIndexedVideo(videoId: string): Promise<IndexedVideo> {
    return requestJson<IndexedVideo>(`/moments/videos/${encodeURIComponent(videoId)}`);
  },

  searchVideoMoments(videoId: string, payload: MomentSearchRequest): Promise<MomentQuery> {
    return requestJson<MomentQuery>(`/moments/videos/${encodeURIComponent(videoId)}/search`, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  listVideoQueries(videoId: string, limit = 30): Promise<MomentQuery[]> {
    return requestJson<MomentQuery[]>(
      `/moments/videos/${encodeURIComponent(videoId)}/queries?limit=${limit}`,
    );
  },

  getMomentQuery(queryId: string): Promise<MomentQuery> {
    return requestJson<MomentQuery>(`/moments/queries/${encodeURIComponent(queryId)}`);
  },

  cutMomentClips(queryId: string, clips: CutClipItem[]): Promise<CutClipsResponse> {
    return requestJson<CutClipsResponse>(`/moments/queries/${encodeURIComponent(queryId)}/cut`, {
      method: 'POST',
      body: JSON.stringify({ clips }),
    });
  },
};
