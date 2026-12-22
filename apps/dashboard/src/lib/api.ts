// Cliente de la API local. El token del dispositivo va en la cabecera, nunca en la URL.
const KEY = 'clipforge.token';

export function getToken(): string | null {
  return sessionStorage.getItem(KEY) ?? localStorage.getItem(KEY);
}

export function saveToken(token: string, remember: boolean) {
  clearToken();
  (remember ? localStorage : sessionStorage).setItem(KEY, token.trim());
}

export function clearToken() {
  sessionStorage.removeItem(KEY);
  localStorage.removeItem(KEY);
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const res = await fetch(path, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init.headers ?? {}),
    },
  });
  if (!res.ok) {
    let msg = `Error ${res.status}`;
    try {
      const body = await res.json();
      if (typeof body.detail === 'string') msg = body.detail;
    } catch {
      /* sin cuerpo */
    }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

export type Overview = {
  version: string;
  dry_run: boolean;
  paused: boolean;
  free_disk_gb: number;
  jobs: Record<string, number>;
  accounts: number;
  key_protection: string;
  you: { device: string; scope: 'admin' | 'viewer' };
  publications: Record<string, number>;
  clips: Record<string, number>;
  sources: Record<string, number>;
  setup: { youtube_app: boolean; instagram_app: boolean; telegram: boolean; backup_key: boolean } | null;
};
export type PubRow = {
  id: number; title: string; format: string; status: string; url: string | null;
  dry_run: boolean; platform: string; account: string; created_at: string;
};
export type AccountRow = { id: number; platform: string; handle: string; language: string; status: string; daily_cap: number };
export type PlatformId = 'youtube' | 'instagram';
export type SourceId = 'contentrewards' | 'clipeamos';
export type WorksFor = 'both' | SourceId;
export type Totals = { published: number; views: number; earned: number };
export type BoardSummary = {
  platforms: (Totals & { id: PlatformId; name: string; on: boolean; ready: boolean; accounts: number; working: number; today: number; scheduled: number })[];
  sources: (Totals & { id: SourceId; name: string; on: boolean; accounts: number; campaigns: number })[];
};
export type ControlResult = { released?: number };
export type DeliveryGroup = {
  campaign_id: number; campaign: string; url: string | null;
  items: { id: number; title: string; url: string | null; account: string; platform: string; published_at: string | null }[];
};
export type BoardAccount = {
  id: number; platform: string; handle: string; language: string; topic: string | null; autopilot: boolean; status: string;
  today: number; today_planned: number; cap: number; daily_cap: number;
  campaigns: { id: number; name: string; source: string; manual_pending: boolean }[]; ready_clips: number;
  works_for: WorksFor; paused: boolean; min_gap_minutes: number; totals: Totals & { by_source: Record<string, Totals> };
  next: { at: string | null; title: string; clip_ready: boolean; campaign: string | null } | null;
  next_window: string | null; last_published_at: string | null; last_url: string | null;
  state: 'ok' | 'full' | 'idle' | 'waiting' | 'starving' | 'stopped' | 'off' | 'paused'; why: string;
};
export type BoardTopic = { topic: string; name: string; accounts: string[]; joined: string[]; available: number; ready_clips: number; covered: boolean; note: string };
export type Board = { accounts: BoardAccount[]; topics: BoardTopic[]; alerts: string[]; now: string; summary: BoardSummary };
export type Activity = {
  running: { resource: string; resource_name: string; kind: string; text: string; since: string }[];
  queued: { kind: string; count: number; text: string }[]; next: string | null; paused: boolean;
};
export type JobRow = { id: number; kind: string; resource: string; status: string; attempts: number; last_error: string | null; result?: Record<string, unknown> | null; created_at: string };
export type AuditRow = { id: number; at: string; actor: string; action: string; detail: Record<string, unknown> };
export type SourceRow = {
  id: number; kind: string; title: string; status: string; error: string | null; duration: number | null;
  language: string | null; template: string; clips: number; created_at: string;
};
export type ClipRow = {
  id: number; source_id: number; title: string; score: number; status: string; start: number; end: number;
  template: string; has_video: boolean; fix_attempts: number; created_at: string; duration: number;
  inspection_ok: boolean | null; cover_url?: string;
};
export type InspectionIssue = { layer: string; code: string; message: string; fix: string | null };
export type ClipDetail = ClipRow & {
  text: string; detail: Record<string, number>; hook: { start: number; end: number; text: string } | null;
  inspection: { ok: boolean; layers: Record<string, string>; facts: Record<string, string | number>; issues: InspectionIssue[] } | null;
  cuts: number; source: { id: number; title: string } | null; video_url?: string;
  publications: { id: number; status: string; url: string | null; format: string }[];
};
export type TemplateRow = { id: string; name: string; layout: string; notes: string; min_len: number; max_len: number };
export type InboxRow = { file: string; size_mb: number };
export type CampaignRank = {
  score: number; expected_per_clip: number; potential_per_clip: number;
  platforms: Record<string, { cpm: number; expected: number; p_min_views: number; have_account: boolean }>;
  budget: { remaining: number | null; burn_per_hour: number | null; hours_left: number | null; factor: number };
  blockers: string[];
};
export type CampaignRules = {
  required_text?: string[]; required_hashtags?: string[]; required_mentions?: string[]; title_must_include?: string[];
  min_duration?: number | null; max_duration?: number | null; min_views?: number | null; platforms?: string[];
  language?: string | null; template?: string | null; forbidden?: string[]; notes?: string[]; learned?: string[];
};
export type CampaignRow = {
  id: number; source: string; name: string; url: string | null; status: string; joined: boolean;
  platforms: string[]; cpm: Record<string, number>; max_per_clip: number | null; min_views: number | null;
  budget_total: number | null; budget_spent: number | null; language: string | null; deadline: string | null;
  updated_at: string; rules: CampaignRules; rank: CampaignRank | null; topic?: string | null;
  manual_rules?: string[]; manual_pending?: boolean;
};
export type CampaignDetail = CampaignRow & { brief: string; rejections: { reason: string; rule: string | null; at: string; clip_id: number | null }[] };
export type GeneRow = { gene: string; value: string; wins: number; losses: number; seen: number; rate: number };
export type TrendsData = {
  genes: GeneRow[]; settings: { keywords: string[]; language: string };
  controllable: Record<string, string[]>; explore: number;
};
export type AutopilotData = {
  config: { enabled: boolean; min_score: number; warmup_days: number; brake_failures: number; max_discard_rate: number };
  dry_run: boolean; brake: string[]; has_ready: boolean;
  agenda: { id: number; title: string; account: string; platform: string; status: string; scheduled_at: string | null;
    campaign_id: number | null; clip_id: number | null; verified: string | null; url: string | null }[];
  preview: { clip_id: number; account_id: number; campaign_id: number | null; title: string; slot: string; value: number; double_bet: boolean }[];
};
export type EarningsData = {
  month_estimated: number; by_campaign: Record<string, number>; by_account: Record<string, number>;
  views_daily: { day: string; views: number }[]; views_today: number; published: number;
  top: { title: string; views: number; earnings: number; url: string | null; account: string }[];
  thermometer: { spearman: number | null; samples: number; model_samples: number; weights: Record<string, number> | null };
};
