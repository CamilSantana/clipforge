<script lang="ts">
  import { onDestroy, onMount, tick } from 'svelte';
  import {
    api, ApiError, clearToken, getToken, saveToken,
    type AccountRow, type Board, type BoardAccount, type Activity, type AuditRow, type ClipDetail, type ClipRow, type InboxRow, type JobRow, type Overview,
    type PubRow, type SourceRow, type TemplateRow, type CampaignRow, type CampaignDetail, type TrendsData, type AutopilotData, type EarningsData,
  } from '#lib/api.ts';

  type Tab = 'inicio' | 'pipeline' | 'clip' | 'campanas' | 'campana' | 'tendencias' | 'autopiloto' | 'cuentas' | 'publicar' | 'pagos' | 'actividad' | 'ajustes';

  let token = $state(getToken());
  let tokenInput = $state('');
  let remember = $state(true);
  let tab = $state<Tab>('inicio');
  let error = $state('');
  let notice = $state('');
  let updatedAt = $state<Date | null>(null);

  let overview = $state<Overview | null>(null);
  let accounts = $state<AccountRow[]>([]);
  let board = $state<Board | null>(null);
  let activity = $state<Activity | null>(null);
  let jobs = $state<JobRow[]>([]);
  let pubs = $state<PubRow[]>([]);
  let audit = $state<{ intact: boolean; events: AuditRow[] } | null>(null);
  let sources = $state<SourceRow[]>([]);
  let clips = $state<ClipRow[]>([]);
  let inbox = $state<InboxRow[]>([]);
  let templates = $state<TemplateRow[]>([]);
  let clipId = $state<number | null>(null);
  let clip = $state<ClipDetail | null>(null);
  let campaigns = $state<CampaignRow[]>([]);
  let clipeamosConnected = $state(false);
  let campaignId = $state<number | null>(null);
  let campaign = $state<CampaignDetail | null>(null);
  let trendsData = $state<TrendsData | null>(null);
  const TOPIC_NAMES: Record<string, string> = { gaming: 'Gaming', streamers: 'Streamers y podcasts', music: 'Música',
    sports: 'Deportes', film: 'Cine y series', business: 'Negocios y finanzas', tech: 'Tecnología', anime: 'Anime', general: 'General' };
  let auto = $state<AutopilotData | null>(null);
  let earn = $state<EarningsData | null>(null);
  let devices = $state<{ id: number; name: string; scope: string; revoked: boolean; last_seen_at: string | null }[]>([]);

  const isAdmin = $derived(overview?.you.scope === 'admin');
  const mood = $derived(
    !overview ? 'idle' : overview.paused ? 'paused' : (overview.jobs.dead ?? 0) > 0 ? 'alert'
      : (overview.jobs.running ?? 0) > 0 ? 'working' : 'idle',
  );
  const moodTitle = $derived(
    mood === 'paused' ? 'En pausa' : mood === 'alert' ? 'Necesita que mires algo'
      : mood === 'working' ? 'Trabajando' : 'Todo listo',
  );
  const moodColor = $derived(
    mood === 'paused' ? 'bg-muted' : mood === 'alert' ? 'bg-bad' : mood === 'working' ? 'bg-cyan'
      : overview?.dry_run ? 'bg-warn' : 'bg-ok',
  );
  const moodSub = $derived(
    mood === 'working' ? (activity?.running.length ? activity.running.map((r) => `${r.text} (${since(r.since)})`).join(' · ') : `${overview?.jobs.running ?? 0} trabajo(s) en curso`)
      : mood === 'alert' ? `${overview?.jobs.dead ?? 0} trabajo(s) fallaron · revisa Actividad`
      : overview?.dry_run ? 'Modo ensayo: no publica nada real'
      : activity?.next ? `Lo próximo: ${activity.next}` : 'Esperando trabajo',
  );
  const queueText = $derived(
    activity?.queued.length ? 'En cola: ' + activity.queued.slice(0, 4).map((q) => `${q.count} ${q.text}`).join(' · ') : '',
  );
  function since(iso: string): string {
    const s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
    return s < 60 ? `hace ${s} s` : `hace ${Math.round(s / 60)} min`;
  }
  function hourText(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    const today = new Date();
    const tomorrow = new Date(); tomorrow.setDate(today.getDate() + 1);
    const day = d.toDateString() === today.toDateString() ? 'hoy' : d.toDateString() === tomorrow.toDateString() ? 'mañana'
      : d.toLocaleDateString('es-DO', { weekday: 'short', day: 'numeric' });
    return `${day} ${d.toLocaleTimeString('es-DO', { hour: 'numeric', minute: '2-digit' })}`;
  }
  const pendingCamps = $derived.by(() => {
    const m = new Map<number, { id: number; name: string; handles: string[] }>();
    for (const a of board?.accounts ?? []) {
      if (a.state !== 'waiting') continue;
      for (const c of a.campaigns) if (c.manual_pending) {
        const e = m.get(c.id) ?? { id: c.id, name: c.name, handles: [] };
        e.handles.push(a.handle);
        m.set(c.id, e);
      }
    }
    return [...m.values()];
  });
  const STATE_STYLE: Record<BoardAccount['state'], string> = {
    ok: 'text-ok border-ok/40 bg-ok/10', full: 'text-muted border-line bg-panel2', idle: 'text-warn border-warn/40 bg-warn/10', waiting: 'text-warn border-warn/40 bg-warn/10',
    starving: 'text-warn border-warn/40 bg-warn/10', stopped: 'text-bad border-bad/40 bg-bad/10', off: 'text-bad border-bad/40 bg-bad/10',
  };
  const STATE_LABEL: Record<BoardAccount['state'], string> = {
    ok: 'Al día', full: 'Hecho por hoy', idle: 'Sin campaña', waiting: 'Te espera', starving: 'Preparando clip', stopped: 'Frenada', off: 'Apagada',
  };

  const nav: { id: Tab; label: string; admin?: boolean }[] = [
    { id: 'inicio', label: 'Inicio' },
    { id: 'pipeline', label: 'Pipeline' },
    { id: 'campanas', label: 'Campañas' },
    { id: 'tendencias', label: 'Tendencias' },
    { id: 'autopiloto', label: 'Autopiloto' },
    { id: 'cuentas', label: 'Cuentas' },
    { id: 'publicar', label: 'Publicar', admin: true },
    { id: 'pagos', label: 'Pagos e informes' },
    { id: 'actividad', label: 'Actividad' },
    { id: 'ajustes', label: 'Ajustes', admin: true },
  ];

  async function load() {
    if (!token) return;
    try {
      overview = await api<Overview>('/api/overview');
      activity = await api<Activity>('/api/activity/now');
      if (tab === 'cuentas' || tab === 'inicio') board = await api<Board>('/api/accounts/board');
      [accounts, jobs, pubs, sources, clips] = await Promise.all([
        api<AccountRow[]>('/api/accounts'),
        api<JobRow[]>('/api/jobs?limit=30'),
        api<PubRow[]>('/api/publications?limit=60'),
        api<SourceRow[]>('/api/sources?limit=30'),
        api<ClipRow[]>('/api/clips?limit=150'),
      ]);
      if (!templates.length) templates = await api<TemplateRow[]>('/api/templates');
      const cs = await api<{ campaigns: CampaignRow[]; clipeamos_connected: boolean }>('/api/campaigns');
      campaigns = cs.campaigns;
      clipeamosConnected = cs.clipeamos_connected;
      if (tab === 'tendencias') trendsData = await api<TrendsData>('/api/trends');
      if (tab === 'autopiloto' || tab === 'inicio') auto = await api<AutopilotData>('/api/autopilot');
      if (tab === 'inicio' || tab === 'pagos') earn = await api<EarningsData>('/api/earnings');
      if (tab === 'campana' && campaignId !== null) campaign = await api<CampaignDetail>(`/api/campaigns/${campaignId}`);
      if (overview.you.scope === 'admin') {
        [audit, devices, inbox] = await Promise.all([
          api<{ intact: boolean; events: AuditRow[] }>('/api/audit?limit=30'), api<typeof devices>('/api/devices'), api<InboxRow[]>('/api/inbox'),
        ]);
      }
      if (tab === 'ajustes' && overview.you.scope === 'admin') r2 = await api<{ configured: boolean; bucket: string | null }>('/api/storage/r2');
      if (tab === 'clip' && clipId !== null) clip = await api<ClipDetail>(`/api/clips/${clipId}`);
      updatedAt = new Date();
      error = '';
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        logout();
        error = 'La llave no es válida o fue revocada.';
      } else {
        error = e instanceof Error ? e.message : 'No se pudo conectar con el motor';
      }
    }
  }

  let timer: ReturnType<typeof setInterval>;
  onMount(() => {
    load();
    timer = setInterval(load, 5000);
  });
  onDestroy(() => clearInterval(timer));

  function login(event: SubmitEvent) {
    event.preventDefault();
    if (!tokenInput.trim()) return;
    saveToken(tokenInput, remember);
    token = getToken();
    tokenInput = '';
    error = '';
    load();
  }
  function logout() {
    clearToken();
    token = null;
    overview = null;
  }
  let syncing = $state(false);
  async function syncCampaigns() {
    if (syncing) return;
    syncing = true;
    error = '';
    notice = clipeamosConnected ? 'Leyendo Clipeamos y Content Rewards…' : 'Leyendo Content Rewards…';
    try {
      const { job_id } = await api<{ job_id: number }>('/api/campaigns/sync', { method: 'POST' });
      for (let i = 0; i < 60; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        const job = (await api<JobRow[]>('/api/jobs?limit=50')).find((j) => j.id === job_id);
        if (!job || job.status === 'queued' || job.status === 'running') continue;
        const r = (job.result ?? {}) as Record<string, { campaigns?: number; error?: string }>;
        const part = (k: string, label: string) =>
          r[k] ? (r[k].error ? `${label}: falló (${r[k].error})` : `${label}: ${r[k].campaigns ?? 0} campañas`) : '';
        notice = job.status === 'done'
          ? [part('clipeamos', 'Clipeamos'), part('contentrewards', 'Content Rewards')].filter(Boolean).join(' · ') || 'Sincronizado.'
          : '';
        if (job.status !== 'done') error = `La sincronización falló: ${job.last_error ?? 'sin detalle'}`;
        break;
      }
      await load();
    } catch (e) {
      error = e instanceof Error ? e.message : 'No se pudo sincronizar';
      notice = '';
    } finally {
      syncing = false;
    }
  }
  async function act(fn: () => Promise<unknown>, ok: string) {
    try {
      await fn();
      notice = ok;
      error = '';
      await load();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Algo falló';
    }
  }
  function go(t: Tab) {
    tab = t;
    notice = '';
    if (t === 'tendencias' || t === 'campanas' || t === 'autopiloto' || t === 'pagos') load();
  }
  async function openClip(id: number) {
    clipId = id;
    clip = null;
    go('clip');
    try {
      clip = await api<ClipDetail>(`/api/clips/${id}`);
    } catch (e) {
      error = e instanceof Error ? e.message : 'No se pudo abrir el clip';
    }
  }

  let srcForm = $state({ mode: 'file', file: '', url: '', template: 'blur', language: '', campaign_id: 0 });
  async function addSource(event: SubmitEvent) {
    event.preventDefault();
    const body: Record<string, unknown> = {
      template: srcForm.template, language: srcForm.language || null, campaign_id: srcForm.campaign_id || null,
    };
    if (srcForm.mode === 'file') body.file = srcForm.file;
    else body.url = srcForm.url;
    await act(() => api('/api/sources', { method: 'POST', body: JSON.stringify(body) }),
      'Video en cola: la app lo transcribe, busca los mejores momentos y los edita.');
    srcForm.file = '';
    srcForm.url = '';
  }
  let clipPub = $state({ account_id: 0, format: 'short', campaign_id: 0 });
  async function publishClip(event: SubmitEvent) {
    event.preventDefault();
    if (!clip) return;
    let fixed: string[] = [];
    await act(async () => {
      const r = await api<{ fixed: string[] }>(`/api/clips/${clip!.id}/publish`, {
        method: 'POST', body: JSON.stringify({ ...clipPub, campaign_id: clipPub.campaign_id || null }),
      });
      fixed = r.fixed ?? [];
    }, overview?.dry_run ? 'Publicación simulada en cola (modo ensayo).' : 'Publicación en cola.');
    if (fixed.length) notice += ' Ajustes del brief: ' + fixed.join(' · ');
  }

  // ---------- Campañas ----------
  const money = (n: number | null | undefined, d = 2) =>
    n === null || n === undefined ? '—' : `$${n.toLocaleString('es-DO', { minimumFractionDigits: d, maximumFractionDigits: d })}`;
  async function openCampaign(id: number, anchor?: string) {
    campaignId = id;
    campaign = null;
    go('campana');
    try {
      campaign = await api<CampaignDetail>(`/api/campaigns/${id}`);
      briefDraft = campaign.brief;
      if (anchor) {
        await tick();
        const el = document.getElementById(anchor)?.closest('section') ?? document.getElementById(anchor);
        el?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        el?.classList.add('ring-2', 'ring-warn');
        setTimeout(() => el?.classList.remove('ring-2', 'ring-warn'), 2500);
      }
    } catch (e) {
      error = e instanceof Error ? e.message : 'No se pudo abrir la campaña';
    }
  }
  let showNewCampaign = $state(false);
  let campForm = $state({
    name: '', url: '', yt: true, ig: true, tt: false, cpm_youtube: '', cpm_instagram: '', cpm_tiktok: '',
    max_per_clip: '', min_views: '', budget_total: '', budget_spent: '', language: '', brief: '',
  });
  const num = (v: string) => (v.trim() === '' ? null : Number(v.replace(',', '.')));
  async function addCampaign(event: SubmitEvent) {
    event.preventDefault();
    const f = campForm;
    const platforms = [f.yt && 'youtube', f.ig && 'instagram', f.tt && 'tiktok'].filter(Boolean);
    const cpm: Record<string, number> = {};
    for (const p of ['youtube', 'instagram', 'tiktok'] as const) {
      const v = num(f[`cpm_${p}`]);
      if (v !== null && platforms.includes(p)) cpm[p] = v;
    }
    await act(() => api('/api/campaigns', {
      method: 'POST',
      body: JSON.stringify({
        name: f.name, url: f.url || null, platforms, cpm, max_per_clip: num(f.max_per_clip), min_views: num(f.min_views),
        budget_total: num(f.budget_total), budget_spent: num(f.budget_spent), language: f.language || null, brief: f.brief,
      }),
    }), 'Campaña añadida. la app leyó el brief y sacó sus reglas.');
    showNewCampaign = false;
  }
  async function connectClipeamos() {
    try {
      const r = await api<{ url: string }>('/api/connect/clipeamos', { method: 'POST' });
      window.open(r.url, '_blank', 'noopener');
      notice = 'Inicia sesión en Clipeamos en la pestaña nueva. Solo pide permiso de lectura.';
    } catch (e) {
      error = e instanceof Error ? e.message : 'No se pudo conectar';
    }
  }
  let briefDraft = $state('');
  let rejectionText = $state('');
  let budgetSpent = $state('');
  async function campaignPost(path: string, body: unknown, ok: string) {
    await act(() => api(`/api/campaigns/${campaignId}${path}`, { method: 'POST', body: JSON.stringify(body ?? {}) }), ok);
  }

  const chartMax = $derived(Math.max(0, ...(earn?.views_daily ?? []).map((d) => d.views)));
  const chartPath = $derived.by(() => {
    const pts = earn?.views_daily ?? [];
    if (!pts.length) return 'M0 190 L600 190';
    const max = Math.max(1, chartMax);
    return pts.map((d, i) => `${i ? 'L' : 'M'}${Math.round((i / (pts.length - 1)) * 600)} ${Math.round(190 - (d.views / max) * 170)}`).join(' ');
  });

  // ---------- Autopiloto ----------
  const when = (iso: string | null) =>
    iso ? new Date(iso).toLocaleString('es-DO', { weekday: 'short', hour: '2-digit', minute: '2-digit' }) : '—';
  async function apConfig(body: Record<string, unknown>, ok: string) {
    await act(() => api('/api/autopilot', { method: 'POST', body: JSON.stringify(body) }), ok);
  }
  async function accSettings(id: number, body: Record<string, unknown>) {
    await act(() => api(`/api/accounts/${id}/settings`, { method: 'POST', body: JSON.stringify(body) }), 'Cuenta actualizada.');
  }

  // ---------- Tendencias ----------
  let kwText = $state('');
  let kwLang = $state('es');
  $effect(() => {
    if (trendsData && !kwText) {
      kwText = trendsData.settings.keywords.join(', ');
      kwLang = trendsData.settings.language;
    }
  });
  const geneLabel: Record<string, string> = {
    duracion: 'Duración (s)', emojis: 'Emojis en el título', titulo: 'Tipo de título', titulo_mayusculas: 'Título en mayúsculas',
    hashtags: 'Hashtags', hora_utc: 'Hora (UTC)', subtitulos_mayusculas: 'Subtítulos en mayúsculas',
    palabras_por_bloque: 'Palabras por bloque', gancho_adelantado: 'Gancho adelantado',
  };
  const geneGroups = $derived.by(() => {
    const out: Record<string, { value: string; rate: number; seen: number }[]> = {};
    for (const g of trendsData?.genes ?? []) (out[g.gene] ??= []).push({ value: g.value, rate: g.rate, seen: g.seen });
    return out;
  });
  async function clipAction(action: 'discard' | 'render') {
    if (!clip) return;
    await act(() => api(`/api/clips/${clip!.id}/${action}`, { method: 'POST' }),
      action === 'discard' ? 'Clip descartado.' : 'Clip en cola para editar.');
  }
  const statusLabel: Record<string, string> = {
    candidate: 'Candidato', rendering: 'Editando', inspecting: 'Revisando', ready: 'Listo',
    discarded: 'Descartado', published: 'Publicado', queued: 'En cola', imported: 'Importado',
    transcribed: 'Transcrito', analyzed: 'Analizado', failed: 'Falló',
  };
  const layerLabel: Record<string, string> = {
    archivo: 'Archivo', sonido: 'Sonido', imagen: 'Imagen', ojo_final: 'Ojo final (IA)', tras_subir: 'Tras subir',
  };
  const partLabel: Record<string, string> = {
    publico: 'Público', gancho: 'Gancho', texto: 'Texto', audio: 'Audio', visual: 'Visual', ia: 'IA (0-10)', castigos: 'Castigos',
  };
  const factLabel: Record<string, string> = {
    resolution: 'Resolución', fps: 'FPS', video_codec: 'Códec video', pix_fmt: 'Color', bitrate_mbps: 'Bitrate',
    audio_codec: 'Códec audio', audio_rate: 'Audio', lufs: 'Volumen', true_peak: 'Pico', size_mb: 'Peso', duration: 'Duración',
  };
  const factUnit: Record<string, string> = {
    bitrate_mbps: ' Mbps', audio_rate: ' Hz', lufs: ' LUFS', true_peak: ' dBFS', size_mb: ' MB', duration: ' s',
  };
  function fmtDur(t: number) {
    const m = Math.floor(t / 60);
    return `${m}:${String(Math.floor(t % 60)).padStart(2, '0')}`;
  }

  const published = $derived((overview?.publications.published ?? 0) + (overview?.publications.simulated ?? 0));
  const kpis = $derived([
    { label: 'Ganado este mes', value: money(earn?.month_estimated ?? 0), note: 'Estimado según cada campaña', tint: 'text-ok' },
    { label: 'Vistas hoy', value: (earn?.views_today ?? 0).toLocaleString('es-DO'), note: earn?.published ? `${earn.published} clips reales midiendo` : 'Empieza a medir al publicar', tint: 'text-cyan' },
    { label: 'Clips publicados', value: String(published), note: overview?.dry_run ? 'En modo ensayo' : `${overview?.publications.pending ?? 0} en cola`, tint: 'text-lilac' },
    { label: 'Cuentas conectadas', value: String(overview?.accounts ?? 0), note: `${overview?.free_disk_gb ?? 0} GB libres en disco`, tint: 'text-warn' },
  ]);

  type Tap = { title: string; sub: string; cta: string; dot: string; run: () => void };
  const taps = $derived.by((): Tap[] => {
    const s = overview?.setup;
    if (!s) return [];
    const list: Tap[] = [];
    if (!s.youtube_app) list.push({ title: 'Crear la app de Google', sub: 'Para subir a YouTube', cta: 'Configurar', dot: '#7C5CFF', run: () => go('cuentas') });
    else if (!accounts.some((a) => a.platform === 'youtube')) list.push({ title: 'Conectar YouTube', sub: 'Inicia sesión en Google', cta: 'Conectar', dot: '#7C5CFF', run: () => connect('youtube') });
    if (!s.instagram_app) list.push({ title: 'Crear la app de Meta', sub: 'Para publicar en Instagram', cta: 'Configurar', dot: '#22D3EE', run: () => go('cuentas') });
    else if (!accounts.some((a) => a.platform === 'instagram')) list.push({ title: 'Conectar Instagram', sub: 'Cuenta profesional + Página', cta: 'Conectar', dot: '#22D3EE', run: () => connect('instagram') });
    if (!s.backup_key) list.push({ title: 'Crear clave de respaldo', sub: 'Guárdala en Bóveda', cta: 'Crear', dot: '#F87171', run: () => go('ajustes') });
    if (!s.telegram) list.push({ title: 'Avisos por Telegram', sub: 'Te escribe cuando algo pasa', cta: 'Activar', dot: '#FBBF24', run: () => go('ajustes') });
    return list;
  });

  const lanes = $derived([
    { name: 'Candidatos', tint: 'text-muted', items: clips.filter((c) => c.status === 'candidate').sort((a, b) => b.score - a.score) },
    { name: 'Editando', tint: 'text-cyan', items: clips.filter((c) => c.status === 'rendering' || c.status === 'inspecting') },
    { name: 'Listos', tint: 'text-ok', items: clips.filter((c) => c.status === 'ready').sort((a, b) => b.score - a.score) },
    { name: 'Descartados', tint: 'text-bad', items: clips.filter((c) => c.status === 'discarded') },
  ]);

  let clientForm = $state({ provider: 'youtube', client_id: '', client_secret: '', config_id: '' });
  // Identificadores públicos de la app de Meta "ClipForge Publisher" (no son secretos).
  const META_IDS = { client_id: '3808068232676949', config_id: '994757396694008' };
  function onProviderChange() {
    if (clientForm.provider === 'instagram') {
      if (!clientForm.client_id) clientForm.client_id = META_IDS.client_id;
      if (!clientForm.config_id) clientForm.config_id = META_IDS.config_id;
    } else if (clientForm.client_id === META_IDS.client_id) {
      clientForm.client_id = '';
    }
  }
  async function saveClient(event: SubmitEvent) {
    event.preventDefault();
    const { provider, client_id, client_secret } = clientForm;
    const config_id = provider === 'instagram' ? clientForm.config_id.trim() : '';
    await act(() => api(`/api/providers/${provider}/client`, { method: 'POST', body: JSON.stringify({ client_id, client_secret, config_id }) }),
      'Credenciales guardadas cifradas.');
    clientForm.client_id = '';
    clientForm.client_secret = '';
    clientForm.config_id = '';
  }
  async function connect(provider: string) {
    try {
      const { url } = await api<{ url: string }>(`/api/oauth/${provider}/start`, { method: 'POST' });
      window.open(url, '_blank', 'noopener,noreferrer');
      notice = 'Inicia sesión en la ventana que se abrió. Al terminar, la cuenta aparece aquí.';
    } catch (e) {
      error = e instanceof Error ? e.message : 'No se pudo iniciar la conexión';
    }
  }
  const health = (a: AccountRow) => (a.status === 'active' ? 100 : a.status === 'needs_reauth' ? 35 : 15);

  let pubForm = $state({ account_id: 0, video: '', title: '', description: '', format: 'short' });
  const pubAccount = $derived(accounts.find((a) => a.id === pubForm.account_id));
  const formats = $derived(pubAccount?.platform === 'instagram' ? [['reel', 'Reel']] : [['short', 'Short'], ['normal', 'Video normal']]);
  async function publish(event: SubmitEvent) {
    event.preventDefault();
    await act(() => api('/api/publications', { method: 'POST', body: JSON.stringify(pubForm) }),
      overview?.dry_run ? 'En cola. Modo ensayo: se simula, no se sube nada.' : 'En cola para publicar.');
  }

  let backupKey = $state('');
  let r2 = $state<{ configured: boolean; bucket: string | null }>({ configured: false, bucket: null });
  let r2Form = $state({ account_id: '', access_key: '', secret_key: '', bucket: '' });
  async function saveR2(event: SubmitEvent) {
    event.preventDefault();
    await act(() => api('/api/storage/r2', { method: 'POST', body: JSON.stringify(r2Form) }),
      'R2 guardado (cifrado). Instagram ya puede publicar cuando salgas del modo ensayo.');
    r2Form = { account_id: '', access_key: '', secret_key: '', bucket: '' };
  }
  let tg = $state({ bot_token: '', chat_id: '' });
  let newDevice = $state('');
  let createdToken = $state('');
  async function createBackupKey() {
    try {
      backupKey = (await api<{ backup_key: string }>('/api/backup/setup', { method: 'POST' })).backup_key;
      await load();
    } catch (e) {
      error = e instanceof Error ? e.message : 'No se pudo crear';
    }
  }
  async function saveTelegram(event: SubmitEvent) {
    event.preventDefault();
    await act(async () => {
      const r = await api<{ test_sent: boolean }>('/api/notify/telegram', { method: 'POST', body: JSON.stringify(tg) });
      if (!r.test_sent) throw new Error('Guardado, pero el mensaje de prueba no llegó. Revisa el token y el chat_id.');
    }, 'Telegram conectado: revisa tu chat.');
    tg = { bot_token: '', chat_id: '' };
  }
  async function addDevice(event: SubmitEvent) {
    event.preventDefault();
    try {
      createdToken = (await api<{ token: string }>('/api/devices', { method: 'POST', body: JSON.stringify({ name: newDevice }) })).token;
      newDevice = '';
      await load();
    } catch (e) {
      error = e instanceof Error ? e.message : 'No se pudo crear';
    }
  }

  const statusColor: Record<string, string> = {
    done: 'text-ok', running: 'text-cyan', queued: 'text-muted', failed: 'text-warn', dead: 'text-bad',
  };
  const statusText: Record<string, string> = {
    done: 'Hecho', running: 'En curso', queued: 'En cola', failed: 'Reintentando', dead: 'Falló',
    active: 'Activa', paused: 'Pausada', needs_reauth: 'Reconectar',
  };
  const fmtTime = (iso: string | null) => (iso ? new Date(iso).toLocaleString('es-DO') : '—');
  const ago = $derived(updatedAt ? 'actualizado ahora' : 'conectando…');
  const panel = 'rounded-[18px] border border-line bg-panel p-5';
  const input = 'rounded-xl border border-line bg-ink px-3 py-2 outline-none focus:border-violet';
  const btn = 'min-h-11 rounded-xl bg-violet px-4 text-sm font-semibold text-white hover:bg-lilac disabled:opacity-40';
</script>

{#snippet empty(title: string, text: string, phase: string)}
  <div class="flex flex-col items-center gap-3 py-10 text-center">
    <div class="grid size-14 place-items-center rounded-2xl border border-line bg-panel2">
      <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#A78BFA" stroke-width="2" aria-hidden="true"><path d="M7 5l11 7-11 7z" /></svg>
    </div>
    <p class="font-display text-lg font-semibold">{title}</p>
    <p class="max-w-md text-sm text-muted">{text}</p>
    <span class="rounded-full border border-line px-3 py-1 text-xs text-lilac">{phase}</span>
  </div>
{/snippet}

{#if !token}
  <main class="grid min-h-screen place-items-center p-6">
    <form onsubmit={login} class="rise w-full max-w-sm rounded-3xl border border-line bg-panel p-8">
      <div class="mb-6 flex items-center gap-3">
        <div class="grid size-10 place-items-center rounded-xl bg-gradient-to-br from-violet to-cyan">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#0B0B12" stroke-width="2.4" aria-hidden="true"><path d="M6 4l12 8-12 8z" /></svg>
        </div>
        <div>
          <h1 class="font-display text-2xl font-bold">ClipForge</h1>
          <p class="text-sm text-muted">Entra con la llave de este dispositivo</p>
        </div>
      </div>
      <label class="mb-2 block text-sm text-muted" for="tok">Llave (está en session.token)</label>
      <input id="tok" type="password" autocomplete="off" bind:value={tokenInput} class="mb-3 w-full {input}" />
      <label class="mb-5 flex items-center gap-2 text-sm text-muted">
        <input type="checkbox" bind:checked={remember} /> Recordar en este dispositivo
      </label>
      <button class="{btn} w-full">Entrar</button>
      {#if error}<p class="mt-3 text-sm text-bad">{error}</p>{/if}
    </form>
  </main>
{:else}
  <div class="flex min-h-screen flex-col md:flex-row">
    <nav class="flex shrink-0 flex-col gap-1 border-b border-[#1F1E2E] bg-[#11111B] p-4 md:sticky md:top-0 md:h-screen md:w-60 md:border-r md:border-b-0 md:py-6" aria-label="Menú principal">
      <div class="flex items-center gap-2.5 px-2 pb-3 md:pb-5">
        <div class="grid size-9 place-items-center rounded-[10px] bg-gradient-to-br from-violet to-cyan">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#0B0B12" stroke-width="2.4" aria-hidden="true"><path d="M6 4l12 8-12 8z" /></svg>
        </div>
        <span class="font-display text-xl font-bold">ClipForge</span>
      </div>
      <div class="nice-scroll flex min-h-0 gap-0.5 overflow-x-auto md:flex-1 md:flex-col md:overflow-y-auto md:overflow-x-hidden">
        {#each nav.filter((n) => !n.admin || isAdmin) as n (n.id)}
          <button onclick={() => go(n.id)} aria-current={tab === n.id ? 'page' : undefined}
            class="min-h-10 shrink-0 whitespace-nowrap rounded-xl px-3.5 text-left text-sm font-medium {tab === n.id ? 'bg-[#231F45] text-white shadow-[inset_3px_0_0_#7C5CFF]' : 'text-muted hover:text-white'}">
            {n.label}
          </button>
        {/each}
      </div>
      <div class="mt-3 hidden shrink-0 flex-col gap-1.5 rounded-[14px] border border-[#2A2840] bg-[#171628] p-3.5 md:flex">
        <span class="text-xs text-muted">Modo</span>
        {#if overview?.paused}
          <span class="flex items-center gap-2 font-semibold"><span class="size-2 rounded-full bg-muted"></span>En pausa</span>
        {:else if overview?.dry_run}
          <span class="flex items-center gap-2 font-semibold"><span class="live size-2 rounded-full bg-warn"></span>Modo ensayo</span>
        {:else}
          <span class="flex items-center gap-2 font-semibold"><span class="live size-2 rounded-full bg-ok"></span>Publicando de verdad</span>
        {/if}
        {#if isAdmin && overview}
          <button class="mt-1 text-left text-xs text-lilac hover:text-white"
            onclick={() => act(() => api(`/api/control/${overview!.paused ? 'resume' : 'pause'}`, { method: 'POST' }), overview!.paused ? 'Motor reanudado.' : 'Motor en pausa.')}>
            {overview.paused ? 'Reanudar' : 'Pausar todo'}
          </button>
        {/if}
        <button class="text-left text-xs text-muted hover:text-white" onclick={logout}>Salir</button>
      </div>
    </nav>

    <main class="flex min-w-0 flex-1 flex-col gap-6 p-4 md:px-8 md:py-7">
      <header class="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 class="font-display text-3xl font-bold">Hola, Fenrir</h1>
          <p class="text-sm text-muted">La app trabaja sola. Tú solo miras.</p>
        </div>
        <div class="flex items-center gap-3.5 rounded-2xl border border-[#2A2840] bg-panel2 py-2.5 pr-4 pl-2.5">
          <span class="relative grid size-10 place-items-center" aria-hidden="true">
            <span class="absolute size-6 rounded-full {moodColor} opacity-25 {mood === 'paused' ? '' : 'ping'}"></span>
            <span class="size-3 rounded-full {moodColor}"></span>
          </span>
          <div class="flex flex-col">
            <span class="font-semibold">{moodTitle}</span>
            <span class="max-w-[46ch] text-[13px] text-muted">{moodSub}</span>
            {#if queueText}<span class="max-w-[46ch] text-[12px] text-muted/80">{queueText}</span>{/if}
          </div>
        </div>
      </header>

      {#if error}<p class="rounded-xl border border-bad/40 bg-bad/10 px-4 py-2 text-sm text-bad" role="alert">{error}</p>{/if}
      {#if notice}<p class="rounded-xl border border-cyan/30 bg-cyan/10 px-4 py-2 text-sm text-cyan" role="status">{notice}</p>{/if}

      {#if tab === 'inicio'}
        <section class="grid grid-cols-2 gap-4 xl:grid-cols-4" aria-label="Resumen">
          {#each kpis as k (k.label)}
            <div class="card rise flex min-w-0 flex-col gap-2 rounded-[18px] border border-line bg-panel p-[18px]">
              <span class="text-[13px] text-muted">{k.label}</span>
              <span class="font-display text-3xl font-bold">{k.value}</span>
              <span class="text-[13px] {k.tint}">{k.note}</span>
            </div>
          {/each}
        </section>

        <section class="flex flex-wrap gap-4">
          <div class="{panel} flex min-w-0 flex-[2_1_420px] flex-col gap-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h2 class="font-semibold">Vistas en vivo · últimos 14 días</h2>
              <span class="flex items-center gap-1.5 text-xs text-ok"><span class="live size-[7px] rounded-full bg-ok"></span>{ago}</span>
            </div>
            <div class="relative">
              <svg viewBox="0 0 600 200" class="h-auto w-full" role="img" aria-label="Vistas por día de los últimos 14 días">
                <path d="M0 50H600M0 100H600M0 150H600" stroke="#23223A" />
                <path class="line" d={chartPath} fill="none" stroke="#A78BFA" stroke-width="3" stroke-linejoin="round" />
              </svg>
              {#if !chartMax}<p class="absolute inset-0 grid place-items-center px-4 text-center text-sm text-muted">Las vistas aparecen aquí cuando publiques los primeros clips.</p>{/if}
            </div>
            <div class="flex justify-between text-xs text-muted"><span>{earn?.views_daily[0]?.day.slice(5) ?? ''}</span><span>Máx. {chartMax.toLocaleString('es-DO')} vistas/día</span><span>hoy</span></div>
          </div>

          <div class="{panel} flex min-w-0 flex-[1_1_280px] flex-col gap-3">
            <h2 class="font-semibold">Toques pendientes</h2>
            <span class="text-[13px] text-muted">Lo único que la app no puede hacer por ti</span>
            {#each taps as t (t.title)}
              <div class="flex items-center gap-3 rounded-[14px] border border-[#2A2840] bg-[#191830] p-3">
                <span class="size-2.5 shrink-0 rounded-full" style="background:{t.dot}"></span>
                <div class="flex min-w-0 flex-1 flex-col gap-0.5"><span class="text-sm font-semibold">{t.title}</span><span class="text-xs text-muted">{t.sub}</span></div>
                <button class={btn} onclick={t.run}>{t.cta}</button>
              </div>
            {:else}
              <p class="rounded-[14px] border border-[#2A2840] bg-[#191830] p-3 text-sm text-ok">Todo listo. No tienes nada pendiente.</p>
            {/each}
          </div>
        </section>
      {/if}

      {#if tab === 'pipeline'}
        <section class="flex flex-wrap gap-4">
          {#if isAdmin}
            <form class="{panel} flex min-w-0 flex-[1_1_320px] flex-col gap-3" onsubmit={addSource}>
              <h2 class="font-semibold">Nuevo video</h2>
              <p class="text-[13px] text-muted">Solo material autorizado: tuyo, con permiso o el que da la campaña. Deja el archivo en la carpeta <code class="text-lilac">inbox</code> de ClipForge o pega un enlace directo (Drive, Dropbox).</p>
              <div class="flex gap-2" role="radiogroup" aria-label="Origen">
                <button type="button" class="min-h-10 flex-1 rounded-xl border px-3 text-sm {srcForm.mode === 'file' ? 'border-violet bg-violet/20' : 'border-line'}" onclick={() => (srcForm.mode = 'file')}>Archivo</button>
                <button type="button" class="min-h-10 flex-1 rounded-xl border px-3 text-sm {srcForm.mode === 'url' ? 'border-violet bg-violet/20' : 'border-line'}" onclick={() => (srcForm.mode = 'url')}>Enlace</button>
              </div>
              {#if srcForm.mode === 'file'}
                <label class="flex flex-col gap-1 text-sm">Video en inbox
                  <select class={input} bind:value={srcForm.file} required>
                    <option value="" disabled>{inbox.length ? 'Elige un archivo' : 'La carpeta inbox está vacía'}</option>
                    {#each inbox as f (f.file)}<option value={f.file}>{f.file} · {f.size_mb} MB</option>{/each}
                  </select>
                </label>
              {:else}
                <label class="flex flex-col gap-1 text-sm">Enlace https
                  <input class={input} type="url" placeholder="https://drive.google.com/file/d/…" bind:value={srcForm.url} required />
                </label>
              {/if}
              <div class="flex gap-2">
                <label class="flex min-w-0 flex-1 flex-col gap-1 text-sm">Plantilla
                  <select class="{input} w-full" bind:value={srcForm.template}>
                    {#each templates as t (t.id)}<option value={t.id}>{t.name}</option>{/each}
                  </select>
                </label>
                <label class="flex w-28 shrink-0 flex-col gap-1 text-sm">Idioma
                  <select class="{input} w-full" bind:value={srcForm.language}>
                    <option value="">Detectar</option><option value="es">Español</option><option value="en">Inglés</option>
                  </select>
                </label>
              </div>
              <label class="flex flex-col gap-1 text-sm">Campaña (opcional)
                <select class="{input} w-full" bind:value={srcForm.campaign_id}>
                  <option value={0}>Sin campaña</option>
                  {#each campaigns.filter((c) => c.status === 'active') as c (c.id)}<option value={c.id}>{c.name}</option>{/each}
                </select>
              </label>
              <button class={btn}>Sacar clips</button>
            </form>
          {/if}
          <div class="{panel} flex min-w-0 flex-[2_1_420px] flex-col gap-3">
            <h2 class="font-semibold">Videos de origen</h2>
            {#each sources as s (s.id)}
              <div class="flex items-center gap-3 rounded-[14px] border border-[#2A2840] bg-[#191830] p-3">
                <span class="size-2.5 shrink-0 rounded-full {s.status === 'failed' ? 'bg-bad' : s.status === 'analyzed' ? 'bg-ok' : 'live bg-cyan'}"></span>
                <div class="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span class="truncate text-sm font-semibold">{s.title || `Video #${s.id}`}</span>
                  <span class="text-xs {s.status === 'failed' ? 'text-bad' : 'text-muted'}">{s.error ?? `${statusLabel[s.status] ?? s.status}${s.duration ? ` · ${fmtDur(s.duration)}` : ''} · ${s.clips} clips`}</span>
                </div>
              </div>
            {:else}
              <p class="text-sm text-muted">Todavía no has importado ningún video.</p>
            {/each}
          </div>
        </section>
      {/if}

      {#if tab === 'inicio' || tab === 'pipeline'}
        <section class="{panel} flex flex-col gap-3.5" aria-label="Pipeline">
          <div class="flex items-center justify-between gap-2">
            <h2 class="font-semibold">Pipeline de clips</h2>
            {#if tab === 'inicio'}<button class="text-sm text-lilac hover:underline" onclick={() => go('pipeline')}>Ver todo</button>{/if}
          </div>
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {#each lanes as l (l.name)}
              <div class="flex min-w-[150px] flex-col gap-2.5">
                <div class="flex justify-between text-[13px] text-muted"><span>{l.name}</span><span class="font-semibold {l.tint}">{l.items.length}</span></div>
                {#each l.items.slice(0, tab === 'pipeline' ? 24 : 3) as c (c.id)}
                  <button class="card flex flex-col gap-2 rounded-xl border border-[#2A2840] bg-[#191830] p-3 text-left" onclick={() => openClip(c.id)}>
                    <div class="relative flex h-24 items-end justify-between overflow-hidden rounded-lg bg-gradient-to-br from-[#2A2150] to-[#0F2A33] p-1.5">
                      {#if c.cover_url}<img src={c.cover_url} alt="" class="absolute inset-0 size-full object-cover object-[center_12%] opacity-85" loading="lazy" />{/if}
                      <span class="relative rounded-md bg-ink/80 px-1.5 py-0.5 text-[11px]">{fmtDur(c.duration)}</span>
                      <span class="relative rounded-md bg-ink/80 px-1.5 py-0.5 text-[11px] font-bold text-lilac">{Math.round(c.score)}</span>
                    </div>
                    <span class="line-clamp-2 text-[13px] font-semibold">{c.title}</span>
                    <span class="text-[11px] text-muted">{statusLabel[c.status] ?? c.status}{c.fix_attempts ? ` · ${c.fix_attempts} corrección(es)` : ''}</span>
                  </button>
                {:else}
                  <div class="rounded-xl border border-dashed border-[#2A2840] p-3 text-[12px] text-muted">Vacío</div>
                {/each}
              </div>
            {/each}
          </div>
          {#if !clips.length}<p class="text-xs text-muted">Importa un video en Pipeline y la app sacará los mejores momentos.</p>{/if}
          {#if tab === 'pipeline' && pubs.length}
            <h3 class="mt-2 text-sm font-semibold">Publicaciones</h3>
            <div class="flex flex-col gap-2">
              {#each pubs.slice(0, 20) as p (p.id)}
                <div class="flex items-center justify-between gap-3 text-[13px]">
                  <span class="truncate">{p.title}</span>
                  <span class="shrink-0 text-muted">{p.platform} · {p.account} · {p.status === 'simulated' ? 'ensayo' : p.status}
                    {#if p.url}· <a class="text-lilac hover:underline" href={p.url} target="_blank" rel="noopener noreferrer">ver</a>{/if}</span>
                </div>
              {/each}
            </div>
          {/if}
        </section>
      {/if}

      {#if tab === 'clip'}
        {#if !clip}
          <section class={panel}><p class="text-sm text-muted">Cargando clip…</p></section>
        {:else}
          <button class="self-start text-sm text-lilac hover:underline" onclick={() => go('pipeline')}>← Volver al pipeline</button>
          <section class="flex flex-wrap gap-4">
            <div class="{panel} flex w-full max-w-[340px] flex-col gap-3">
              {#if clip.video_url}
                <!-- svelte-ignore a11y_media_has_caption -->
                <video src={clip.video_url} poster={clip.cover_url} controls playsinline class="aspect-[9/16] w-full rounded-xl bg-black"></video>
              {:else}
                <div class="grid aspect-[9/16] w-full place-items-center rounded-xl bg-gradient-to-br from-[#2A2150] to-[#0F2A33] p-6 text-center text-sm text-muted">Este momento aún no está editado.</div>
              {/if}
              {#if clip.cover_url}<a class="text-xs text-lilac hover:underline" href={clip.cover_url} target="_blank" rel="noopener noreferrer">Ver portada</a>{/if}
            </div>
            <div class="flex min-w-0 flex-[1_1_380px] flex-col gap-4">
              <div class="{panel} flex flex-col gap-2">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="rounded-full bg-violet/20 px-2.5 py-0.5 text-xs text-lilac">{statusLabel[clip.status] ?? clip.status}</span>
                  <span class="text-xs text-muted">{clip.source?.title} · {fmtDur(clip.start)}–{fmtDur(clip.end)} · {fmtDur(clip.duration)} · {clip.cuts} tramos</span>
                </div>
                <h2 class="font-display text-xl font-bold">{clip.title}</h2>
                <div class="flex items-end gap-2"><span class="font-display text-4xl font-bold text-lilac">{Math.round(clip.score)}</span><span class="pb-1 text-sm text-muted">/ 100 puntaje viral</span></div>
                <div class="grid grid-cols-2 gap-x-4 gap-y-1.5 sm:grid-cols-3">
                  {#each Object.entries(clip.detail).filter(([k]) => k in partLabel) as [k, v] (k)}
                    <div class="flex justify-between text-[13px]"><span class="text-muted">{partLabel[k]}</span><span class={k === 'castigos' && v > 0 ? 'text-bad' : ''}>{typeof v === 'number' ? v.toFixed(2) : v}</span></div>
                  {/each}
                </div>
                {#if clip.hook}<p class="rounded-xl border border-[#2A2840] bg-[#191830] p-3 text-[13px]"><span class="text-warn">Gancho adelantado:</span> “{clip.hook.text}”</p>{/if}
              </div>

              <div class="{panel} flex flex-col gap-3">
                <h2 class="font-semibold">Inspector de formato</h2>
                {#if clip.inspection?.layers}
                  <div class="flex flex-wrap gap-2">
                    {#each Object.entries(clip.inspection.layers) as [layer, st] (layer)}
                      <span class="rounded-full border px-2.5 py-1 text-xs {st === 'ok' ? 'border-ok/40 text-ok' : st === 'fallo' ? 'border-bad/40 text-bad' : 'border-line text-muted'}">{layerLabel[layer] ?? layer}: {st}</span>
                    {/each}
                  </div>
                  {#each clip.inspection.issues as i (i.code + i.message)}
                    <p class="text-[13px] text-bad">• {i.message}{i.fix ? ' (se corrige solo)' : ''}</p>
                  {/each}
                  <div class="grid grid-cols-2 gap-x-4 gap-y-1 text-[13px] sm:grid-cols-3">
                    {#each Object.entries(clip.inspection.facts).filter(([k]) => k in factLabel) as [k, v] (k)}
                      <div class="flex justify-between gap-2"><span class="text-muted">{factLabel[k]}</span><span>{v}{factUnit[k] ?? ''}</span></div>
                    {/each}
                  </div>
                {:else}
                  <p class="text-sm text-muted">Se revisa cuando termine la edición.</p>
                {/if}
              </div>

              {#if isAdmin}
                <div class="{panel} flex flex-col gap-3">
                  <h2 class="font-semibold">Acciones</h2>
                  {#if clip.status === 'ready'}
                    <form class="flex flex-wrap items-end gap-2" onsubmit={publishClip}>
                      <label class="flex min-w-[180px] flex-1 flex-col gap-1 text-sm">Cuenta
                        <select class={input} bind:value={clipPub.account_id} required>
                          <option value={0} disabled>{accounts.length ? 'Elige cuenta' : 'Conecta una cuenta primero'}</option>
                          {#each accounts as a (a.id)}<option value={a.id}>{a.platform} · {a.handle}</option>{/each}
                        </select>
                      </label>
                      <label class="flex w-32 flex-col gap-1 text-sm">Formato
                        <select class={input} bind:value={clipPub.format}>
                          <option value="short">Short</option><option value="normal">Video normal</option><option value="reel">Reel</option>
                        </select>
                      </label>
                      <label class="flex min-w-[160px] flex-1 flex-col gap-1 text-sm">Campaña
                        <select class={input} bind:value={clipPub.campaign_id}>
                          <option value={0}>La del video / ninguna</option>
                          {#each campaigns as c (c.id)}<option value={c.id}>{c.name}</option>{/each}
                        </select>
                      </label>
                      <button class={btn} disabled={!clipPub.account_id}>{overview?.dry_run ? 'Publicar (ensayo)' : 'Publicar'}</button>
                    </form>
                  {/if}
                  <div class="flex flex-wrap gap-2">
                    {#if clip.status === 'candidate' || clip.status === 'discarded'}<button class={btn} onclick={() => clipAction('render')}>Editar este momento</button>{/if}
                    {#if clip.status !== 'discarded'}<button class="min-h-11 rounded-xl border border-line px-4 text-sm hover:border-bad hover:text-bad" onclick={() => clipAction('discard')}>Descartar</button>{/if}
                  </div>
                  {#each clip.publications as p (p.id)}
                    <p class="text-[13px] text-muted">Publicación #{p.id}: {p.status === 'simulated' ? 'ensayo' : p.status} {#if p.url}<a class="text-lilac hover:underline" href={p.url} target="_blank" rel="noopener noreferrer">ver</a>{/if}</p>
                  {/each}
                </div>
              {/if}

              <details class="{panel} text-sm">
                <summary class="cursor-pointer font-semibold">Transcripción del momento</summary>
                <p class="mt-2 whitespace-pre-line text-muted">{clip.text}</p>
              </details>
            </div>
          </section>
        {/if}
      {/if}

      {#if tab === 'inicio'}
        <section class="flex flex-wrap gap-4">
          <div class="{panel} flex min-w-0 flex-[3_1_460px] flex-col gap-3">
            <h2 class="font-semibold">Radar de campañas</h2>
            {#each campaigns.filter((c) => c.status === 'active').slice(0, 4) as c (c.id)}
              <button class="flex items-center justify-between gap-3 rounded-xl border border-[#2A2840] bg-[#191830] px-3 py-2 text-left text-[13px]" onclick={() => openCampaign(c.id)}>
                <span class="truncate font-semibold">{c.name}</span>{#if c.manual_pending}<span class="shrink-0 text-warn" title="Tiene tareas para ti">✋ tareas</span>{/if}<span class="shrink-0 text-ok">{money(c.rank?.expected_per_clip)}/clip</span>
              </button>
            {:else}
              <p class="text-sm text-muted">Conecta Clipeamos o añade una campaña para ver cuánto deja cada una.</p>
            {/each}
          </div>
          <div class="{panel} flex min-w-0 flex-[2_1_300px] flex-col gap-3">
            <h2 class="font-semibold">Salud de cuentas</h2>
            {#each accounts as a (a.id)}
              <div class="flex items-center gap-3">
                <span class="grid size-[34px] shrink-0 place-items-center rounded-[10px] text-xs font-bold text-ink {a.platform === 'youtube' ? 'bg-[#F87171]' : 'bg-[#C084FC]'}">{a.platform === 'youtube' ? 'YT' : 'IG'}</span>
                <div class="flex min-w-0 flex-1 flex-col gap-1">
                  <div class="flex justify-between text-[13px]"><span class="font-semibold">{a.handle}</span><span class="text-muted">{a.language === 'en' ? 'Inglés' : 'Español'}</span></div>
                  <div class="h-1.5 rounded-full bg-line"><div class="bar h-1.5 rounded-full {a.status === 'active' ? 'bg-ok' : 'bg-warn'}" style="width:{health(a)}%"></div></div>
                </div>
              </div>
            {:else}
              <p class="text-sm text-muted">Conecta tus cuentas para ver su salud.</p>
            {/each}
          </div>
        </section>
      {/if}

      {#if tab === 'campanas'}
        <section class="{panel} flex flex-col gap-3">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 class="font-semibold">Radar de campañas</h2>
              <p class="text-[13px] text-muted">Ordenadas por lo que te deja cada clip según tus cuentas, tus vistas y el presupuesto que les queda.</p>
            </div>
            {#if isAdmin}
              <div class="flex flex-wrap gap-2">
                <button class={btn} disabled={syncing} onclick={syncCampaigns}>{syncing ? 'Sincronizando…' : 'Sincronizar campañas'}</button>
                {#if !clipeamosConnected}
                  <button class="min-h-11 rounded-xl border border-line px-4 text-sm hover:border-violet" onclick={connectClipeamos}>Conectar Clipeamos</button>
                {/if}
                <button class="min-h-11 rounded-xl border border-line px-4 text-sm hover:border-violet" onclick={() => (showNewCampaign = !showNewCampaign)}>{showNewCampaign ? 'Cerrar' : 'Añadir a mano'}</button>
              </div>
            {/if}
          </div>
          {#if showNewCampaign && isAdmin}
            <form class="grid gap-3 rounded-[14px] border border-[#2A2840] bg-[#191830] p-4 md:grid-cols-2" onsubmit={addCampaign}>
              <label class="flex flex-col gap-1 text-sm">Nombre<input class={input} bind:value={campForm.name} required minlength="2" /></label>
              <label class="flex flex-col gap-1 text-sm">Enlace (https)<input class={input} type="url" bind:value={campForm.url} placeholder="https://…" /></label>
              <fieldset class="flex flex-wrap items-end gap-3 text-sm md:col-span-2">
                <legend class="mb-1">Plataformas y CPM (USD por 1.000 vistas)</legend>
                {#each [['yt', 'youtube', 'YouTube'], ['ig', 'instagram', 'Instagram'], ['tt', 'tiktok', 'TikTok']] as [k, p, label] (k)}
                  <label class="flex items-center gap-2"><input type="checkbox" bind:checked={campForm[k as 'yt' | 'ig' | 'tt']} /> {label}
                    <input class="{input} w-20" inputmode="decimal" placeholder="0,40" bind:value={campForm[`cpm_${p}` as 'cpm_youtube']} /></label>
                {/each}
              </fieldset>
              <label class="flex flex-col gap-1 text-sm">Máximo por clip (USD)<input class={input} inputmode="decimal" bind:value={campForm.max_per_clip} /></label>
              <label class="flex flex-col gap-1 text-sm">Vistas mínimas para cobrar<input class={input} inputmode="numeric" bind:value={campForm.min_views} /></label>
              <label class="flex flex-col gap-1 text-sm">Presupuesto total (USD)<input class={input} inputmode="decimal" bind:value={campForm.budget_total} /></label>
              <label class="flex flex-col gap-1 text-sm">Gastado (USD)<input class={input} inputmode="decimal" bind:value={campForm.budget_spent} /></label>
              <label class="flex flex-col gap-1 text-sm md:col-span-2">Brief (pega aquí las reglas de la campaña)
                <textarea class="{input} min-h-32" bind:value={campForm.brief} placeholder="Texto obligatorio, hashtags, duración, vistas mínimas…"></textarea></label>
              <button class="{btn} md:col-span-2">Guardar campaña</button>
            </form>
          {/if}
          <div class="flex flex-col gap-3">
            {#each campaigns as c, i (c.id)}
              <button class="card flex flex-col gap-3 rounded-[14px] border border-[#2A2840] bg-[#191830] p-4 text-left md:flex-row md:items-center" onclick={() => openCampaign(c.id)}>
                <span class="font-display text-2xl font-bold text-muted md:w-8">{i + 1}</span>
                <div class="flex min-w-0 flex-1 flex-col gap-1.5">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="font-semibold">{c.name}</span>
                    <span class="rounded-full border border-line px-2 py-0.5 text-[11px] text-muted">{({ clipeamos: 'Clipeamos', contentrewards: 'Content Rewards', manual: 'A mano' } as Record<string, string>)[c.source] ?? c.source}</span>
                    {#if c.joined}<span class="rounded-full bg-ok/15 px-2 py-0.5 text-[11px] text-ok">unido</span>{/if}
                    {#if c.status !== 'active'}<span class="rounded-full bg-warn/15 px-2 py-0.5 text-[11px] text-warn">{c.status}</span>{/if}
                  </div>
                  <div class="flex flex-wrap gap-1.5">
                    {#each Object.entries(c.rank?.platforms ?? {}) as [p, v] (p)}
                      <span class="rounded-md px-2 py-0.5 text-[11px] {v.have_account ? 'bg-violet/20 text-lilac' : 'bg-line text-muted line-through'}">{p} {money(v.cpm)}/mil</span>
                    {/each}
                    {#if c.rules?.min_duration}<span class="rounded-md bg-line px-2 py-0.5 text-[11px]">≥{c.rules.min_duration}s</span>{/if}
                    {#if c.rules?.max_duration}<span class="rounded-md bg-line px-2 py-0.5 text-[11px]">≤{c.rules.max_duration}s</span>{/if}
                    {#if c.rules?.required_hashtags?.length}<span class="rounded-md bg-line px-2 py-0.5 text-[11px]">{c.rules.required_hashtags.length} hashtags</span>{/if}
                    {#if c.rules?.required_text?.length}<span class="rounded-md bg-line px-2 py-0.5 text-[11px]">texto obligatorio</span>{/if}
                  </div>
                  {#if c.budget_total}
                    <div class="flex items-center gap-2 text-[11px] text-muted">
                      <div class="h-1.5 w-40 rounded-full bg-line"><div class="h-1.5 rounded-full bg-cyan" style="width:{Math.min(100, ((c.budget_spent ?? 0) / c.budget_total) * 100)}%"></div></div>
                      {money(c.budget_total - (c.budget_spent ?? 0), 0)} restantes{c.rank?.budget.hours_left != null ? ` · se acaba en ~${Math.round(c.rank.budget.hours_left)} h` : ''}
                    </div>
                  {/if}
                  {#each c.rank?.blockers ?? [] as b (b)}<span class="text-[12px] text-bad">{b}</span>{/each}
                </div>
                <div class="flex flex-col items-start md:items-end">
                  <span class="font-display text-2xl font-bold text-ok">{money(c.rank?.expected_per_clip)}</span>
                  <span class="text-[11px] text-muted">por clip esperado</span>
                  {#if c.rank && c.rank.potential_per_clip > c.rank.expected_per_clip}<span class="text-[11px] text-warn">{money(c.rank.potential_per_clip)} con otras cuentas</span>{/if}
                </div>
              </button>
            {:else}
              {@render empty('Sin campañas todavía', 'Pulsa Sincronizar campañas: se leen Clipeamos (si está conectado) y Content Rewards. También puedes añadir una a mano pegando su brief.', 'Fase 3')}
            {/each}
          </div>
        </section>
      {/if}

      {#if tab === 'campana'}
        <button class="self-start text-sm text-lilac hover:underline" onclick={() => go('campanas')}>← Volver al radar</button>
        {#if !campaign}
          <section class={panel}><p class="text-sm text-muted">Cargando campaña…</p></section>
        {:else}
          <section class="flex flex-wrap gap-4">
            <div class="{panel} flex min-w-0 flex-[2_1_420px] flex-col gap-3">
              <div class="flex flex-wrap items-center gap-2">
                <h2 class="font-display text-xl font-bold">{campaign.name}</h2>
                <span class="rounded-full border border-line px-2 py-0.5 text-[11px] text-muted">{campaign.source}</span>
                {#if isAdmin}
                  <label class="flex items-center gap-1 text-[13px] text-muted">Tema
                    <select class="{input} w-44" value={campaign.topic ?? 'general'} aria-label="Tema de la campaña"
                      onchange={(e) => { const t = (e.target as HTMLSelectElement).value; act(() => api(`/api/campaigns/${campaign!.id}/topic`, { method: 'POST', body: JSON.stringify({ topic: t }) }), 'Tema guardado.'); }}>
                      {#each Object.entries(TOPIC_NAMES) as [k, v] (k)}<option value={k}>{v}</option>{/each}
                    </select>
                  </label>
                {:else if campaign.topic}<span class="rounded-full border border-line px-2 py-0.5 text-[11px] text-muted">{TOPIC_NAMES[campaign.topic] ?? campaign.topic}</span>{/if}
                {#if campaign.url}<a class="text-xs text-lilac hover:underline" href={campaign.url} target="_blank" rel="noopener noreferrer">Abrir</a>{/if}
              </div>
              <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div><p class="text-[12px] text-muted">Por clip esperado</p><p class="font-display text-xl font-bold text-ok">{money(campaign.rank?.expected_per_clip)}</p></div>
                <div><p class="text-[12px] text-muted">Máx. por clip</p><p class="font-display text-xl font-bold">{money(campaign.max_per_clip)}</p></div>
                <div><p class="text-[12px] text-muted">Vistas mínimas</p><p class="font-display text-xl font-bold">{campaign.rules?.min_views ?? campaign.min_views ?? '—'}</p></div>
                <div><p class="text-[12px] text-muted">Presupuesto restante</p><p class="font-display text-xl font-bold">{campaign.budget_total ? money(campaign.budget_total - (campaign.budget_spent ?? 0), 0) : '—'}</p></div>
              </div>
              <div class="mt-2 grid gap-4 md:grid-cols-2">
                <section aria-labelledby="reglas-solas" class="flex flex-col gap-2 rounded-xl border border-[#2A2840] bg-[#191830] p-4">
                  <h3 id="reglas-solas" class="text-base font-semibold text-ok">✓ Se cumplen solas</h3>
  <ul class="flex flex-col gap-1 text-[14px] leading-relaxed">
                  {#each campaign.rules?.required_text ?? [] as t (t)}<li>• Texto obligatorio: «{t}»</li>{/each}
                  {#if campaign.rules?.required_hashtags?.length}<li>• Hashtags: {campaign.rules.required_hashtags.join(' ')}</li>{/if}
                  {#if campaign.rules?.required_mentions?.length}<li>• Menciones: {campaign.rules.required_mentions.join(' ')}</li>{/if}
                  {#if campaign.rules?.min_duration || campaign.rules?.max_duration}<li>• Duración: {campaign.rules.min_duration ?? 0}–{campaign.rules.max_duration ?? '∞'} s</li>{/if}
                  {#if campaign.rules?.platforms?.length}<li>• Plataformas: {campaign.rules.platforms.join(', ')}</li>{/if}
                  {#if campaign.rules?.template}<li>• Plantilla: {campaign.rules.template}</li>{/if}
                  {#if campaign.rules?.language}<li>• Idioma: {campaign.rules.language}</li>{/if}
                  {#each campaign.rules?.forbidden ?? [] as f (f)}<li class="text-bad">• Prohibido: {f}</li>{/each}
                  {#each campaign.rules?.notes ?? [] as n (n)}<li class="text-muted">• {n}</li>{/each}
                  {#each campaign.rules?.learned ?? [] as l (l)}<li class="text-warn">• Aprendido de un rechazo: {l}</li>{/each}
                </ul>
                </section>
                <section aria-labelledby="reglas-tuyas" class="flex flex-col gap-2 rounded-xl border p-4 {campaign.manual_pending ? 'border-warn bg-[#2a2213]' : 'border-[#2A2840] bg-[#191830]'}">
                  <h3 id="reglas-tuyas" class="text-base font-semibold {campaign.manual_pending ? 'text-warn' : 'text-ok'}">{campaign.manual_rules?.length ? '✋ Tienes que hacerlas tú' : '✓ Nada que hacer por tu parte'}</h3>
                  {#if campaign.manual_rules?.length}
                    <ul class="flex flex-col gap-1 text-[14px] leading-relaxed">
                      {#each campaign.manual_rules as t (t)}<li>• {t}</li>{/each}
                    </ul>
                    {#if isAdmin}
                      <label class="mt-1 flex min-h-11 cursor-pointer items-center gap-3 rounded-xl border border-line px-3 text-[14px] font-semibold">
                        <input type="checkbox" class="size-5 accent-[#8B5CF6]" checked={!campaign.manual_pending}
                          onchange={(e) => campaignPost('/manual-ack', { done: (e.currentTarget as HTMLInputElement).checked }, (e.currentTarget as HTMLInputElement).checked ? 'Listo: la campaña ya puede empezar.' : 'La campaña queda en espera.')} />
                        Ya las hice: la campaña puede empezar
                      </label>
                    {/if}
                    <p class="text-[13px] {campaign.manual_pending ? 'text-warn' : 'text-ok'}" role="status">{campaign.manual_pending ? 'En espera: no se publicará nada de esta campaña hasta que marques la casilla.' : 'Confirmado: la campaña puede trabajar.'}</p>
                  {:else}
                    <p class="text-[14px] text-muted">ClipForge puede trabajar esta campaña sola en cuanto la marques como unida.</p>
                  {/if}
                </section>
              </div>
              {#if isAdmin}
                <label class="mt-2 flex flex-col gap-1 text-sm">Brief
                  <textarea class="{input} min-h-40" bind:value={briefDraft}></textarea></label>
                <div class="flex flex-wrap gap-2">
                  <button class={btn} onclick={() => campaignPost('/brief', { brief: briefDraft }, 'Brief releído. Si cambió algo queda en Actividad.')}>Releer brief</button>
                  <button class="min-h-11 rounded-xl border border-line px-4 text-sm" onclick={() => campaignPost(campaign!.joined ? '/leave' : '/join', null, 'Hecho.')}>{campaign.joined ? 'Marcar como no unido' : 'Marcar como unido'}</button>
                  <button class="min-h-11 rounded-xl border border-line px-4 text-sm" onclick={() => campaignPost(campaign!.status === 'active' ? '/pause' : '/resume', null, 'Hecho.')}>{campaign.status === 'active' ? 'Pausar' : 'Reanudar'}</button>
                </div>
              {:else}
                <p class="whitespace-pre-line text-[13px] text-muted">{campaign.brief}</p>
              {/if}
            </div>
            <div class="flex min-w-0 flex-[1_1_300px] flex-col gap-4">
              {#if isAdmin}
                <form class="{panel} flex flex-col gap-2" onsubmit={(e) => { e.preventDefault(); campaignPost('/budget', { budget_spent: Number(budgetSpent.replace(',', '.')) }, 'Presupuesto actualizado.'); }}>
                  <h3 class="text-sm font-semibold">Presupuesto gastado ahora</h3>
                  <p class="text-[12px] text-muted">Si la campaña no viene de Clipeamos, apúntalo de vez en cuando y la app calcula cuándo se acaba.</p>
                  <div class="flex gap-2"><input class="{input} min-w-0 flex-1" inputmode="decimal" bind:value={budgetSpent} required /><button class={btn}>Guardar</button></div>
                </form>
                <form class="{panel} flex flex-col gap-2" onsubmit={(e) => { e.preventDefault(); campaignPost('/rejections', { reason: rejectionText }, 'Rechazo anotado: la app ajusta las reglas.'); rejectionText = ''; }}>
                  <h3 class="text-sm font-semibold">¿Te rechazaron un clip?</h3>
                  <textarea class="{input} min-h-20" bind:value={rejectionText} placeholder="Pega el motivo del rechazo" required minlength="2"></textarea>
                  <button class={btn}>Aprender de esto</button>
                </form>
              {/if}
              <div class="{panel} flex flex-col gap-2">
                <h3 class="text-sm font-semibold">Rechazos</h3>
                {#each campaign.rejections as r, i (i)}
                  <p class="text-[13px]"><span class="text-muted">{fmtTime(r.at)}</span> · {r.reason}</p>
                {:else}<p class="text-[13px] text-muted">Ninguno.</p>{/each}
              </div>
            </div>
          </section>
        {/if}
      {/if}

      {#if tab === 'autopiloto' && auto}
        <section class="flex flex-wrap gap-4">
          <div class="{panel} flex min-w-0 flex-[1_1_320px] flex-col gap-3">
            <div class="flex items-center justify-between gap-3">
              <h2 class="font-semibold">Autopiloto</h2>
              <span class="rounded-full px-3 py-1 text-xs {auto.brake.length ? 'bg-bad/15 text-bad' : auto.config.enabled ? 'bg-ok/15 text-ok' : 'bg-line text-muted'}">
                {auto.brake.length ? 'Frenado' : auto.config.enabled ? 'Encendido' : 'Apagado'}</span>
            </div>
            <p class="text-[13px] text-muted">Cada 10 minutos elige qué clip sale, en qué cuenta, para qué campaña y a qué hora. {auto.dry_run ? 'Ahora está en modo ensayo: todo se simula.' : ''}</p>
            {#each auto.brake as b (b)}<p class="rounded-xl border border-bad/40 bg-bad/10 px-3 py-2 text-[13px] text-bad">Freno: {b}</p>{/each}
            {#if isAdmin}
              <div class="flex flex-wrap gap-2">
                <button class={btn} onclick={() => apConfig({ enabled: !auto!.config.enabled }, auto!.config.enabled ? 'Autopiloto apagado.' : 'Autopiloto encendido.')}>{auto.config.enabled ? 'Apagar' : 'Encender'}</button>
                <button class="min-h-11 rounded-xl border border-line px-4 text-sm" onclick={() => act(() => api('/api/autopilot/run', { method: 'POST' }), 'Revisando ahora…')}>Decidir ahora</button>
              </div>
              <label class="flex flex-col gap-1 text-sm">Puntaje mínimo para publicar: <b>{auto.config.min_score}</b>
                <input type="range" min="0" max="100" step="5" value={auto.config.min_score} onchange={(e) => apConfig({ min_score: Number((e.target as HTMLInputElement).value) }, 'Puntaje mínimo guardado.')} /></label>
            {/if}
            <p class="text-[12px] text-muted">Horas de oro (hora de tu audiencia): 12–14 y 18–22. Cuentas nuevas empiezan con 1 clip al día y suben poco a poco durante {auto.config.warmup_days} días.</p>
          </div>
          <div class="{panel} flex min-w-0 flex-[2_1_420px] flex-col gap-3">
            <h2 class="font-semibold">Ritmo por cuenta</h2>
            {#each auto.accounts as a (a.id)}
              <div class="flex flex-wrap items-center gap-3 rounded-[14px] border border-[#2A2840] bg-[#191830] p-3 text-[13px]">
                <span class="grid size-[34px] shrink-0 place-items-center rounded-[10px] text-xs font-bold text-ink {a.platform === 'youtube' ? 'bg-[#F87171]' : 'bg-[#C084FC]'}">{a.platform === 'youtube' ? 'YT' : 'IG'}</span>
                <div class="flex min-w-0 flex-1 flex-col"><span class="font-semibold">{a.handle}</span><span class="text-muted">hoy {a.cap_today} de {a.daily_cap} · cada {Math.round(a.min_gap_minutes / 60 * 10) / 10} h · {a.language === 'en' ? 'inglés' : 'español'}{a.topic ? ` · ${TOPIC_NAMES[a.topic] ?? a.topic}` : ''}</span></div>
                {#if isAdmin}
                  <select class="{input} w-20" value={a.daily_cap} onchange={(e) => accSettings(a.id, { daily_cap: Number((e.target as HTMLSelectElement).value) })} aria-label="Clips al día">
                    {#each [0, 1, 2, 3, 4, 5, 6, 8, 10] as n (n)}<option value={n}>{n}/día</option>{/each}
                  </select>
                  <select class="{input} w-24" value={a.min_gap_minutes} onchange={(e) => accSettings(a.id, { min_gap_minutes: Number((e.target as HTMLSelectElement).value) })} aria-label="Separación">
                    {#each [60, 120, 180, 240, 360] as n (n)}<option value={n}>cada {n / 60} h</option>{/each}
                  </select>
                  <select class="{input} w-44" value={a.topic ?? 'none'} onchange={(e) => accSettings(a.id, { topic: (e.target as HTMLSelectElement).value })} aria-label="Tema del canal">
                    <option value="none">Sin tema (todo)</option>
                    {#each Object.entries(TOPIC_NAMES) as [k, v] (k)}<option value={k}>{v}</option>{/each}
                  </select>
                  <select class="{input} w-24" value={a.language} onchange={(e) => accSettings(a.id, { language: (e.target as HTMLSelectElement).value })} aria-label="Idioma">
                    <option value="en">Inglés</option><option value="es">Español</option>
                  </select>
                  <button class="min-h-10 rounded-xl border px-3 {a.autopilot ? 'border-ok/40 text-ok' : 'border-line text-muted'}" onclick={() => accSettings(a.id, { autopilot: !a.autopilot })}>{a.autopilot ? 'Auto' : 'Manual'}</button>
                {/if}
              </div>
            {:else}
              <p class="text-sm text-muted">Conecta una cuenta para que el autopiloto tenga dónde publicar.</p>
            {/each}
          </div>
        </section>
        <section class="{panel} flex flex-col gap-3">
          <h2 class="font-semibold">Agenda</h2>
          {#each auto.preview as d (d.clip_id + '-' + d.account_id)}
            <div class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-dashed border-violet/40 px-3 py-2 text-[13px]">
              <span class="truncate">Próxima decisión: <b>{d.title}</b>{d.double_bet ? ' · doble apuesta' : ''}</span>
              <span class="text-muted">{when(d.slot)} · valor {d.value}</span>
            </div>
          {/each}
          {#each auto.agenda as p (p.id)}
            <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line py-2 text-[13px]">
              <span class="min-w-0 truncate">{p.title} <span class="text-muted">· {p.account}</span></span>
              <span class="flex shrink-0 items-center gap-2 text-muted">{when(p.scheduled_at)} ·
                <span class={p.status === 'failed' ? 'text-bad' : p.status === 'pending' ? 'text-cyan' : 'text-ok'}>{p.status === 'simulated' ? 'ensayo' : p.status === 'pending' ? 'programada' : p.status}</span>
                {#if p.verified}<span>· verificado: {p.verified}</span>{/if}
                {#if p.url}<a class="text-lilac hover:underline" href={p.url} target="_blank" rel="noopener noreferrer">ver</a>{/if}
                {#if isAdmin && p.status === 'pending'}<button class="text-bad hover:underline" onclick={() => act(() => api(`/api/publications/${p.id}/cancel`, { method: 'POST' }), 'Publicación cancelada.')}>cancelar</button>{/if}
              </span>
            </div>
          {:else}
            {#if !auto.preview.length}<p class="text-sm text-muted">Nada programado. {auto.has_ready ? 'Hay clips listos: falta conectar una cuenta o que llegue la hora de oro.' : 'Primero hacen falta clips listos en el Pipeline.'}</p>{/if}
          {/each}
        </section>
      {/if}

      {#if tab === 'tendencias'}
        <section class="flex flex-wrap gap-4">
          <div class="{panel} flex min-w-0 flex-[1_1_320px] flex-col gap-3">
            <h2 class="font-semibold">Qué mira la app</h2>
            <p class="text-[13px] text-muted">Cada 12 horas busca en YouTube los Shorts más rápidos de estos temas (con la API oficial, sin descargar nada) y aprende su estilo: duración, emojis, tipo de título, hashtags y hora.</p>
            {#if isAdmin}
              <form class="flex flex-col gap-2" onsubmit={(e) => { e.preventDefault(); act(() => api('/api/trends/settings', { method: 'POST', body: JSON.stringify({ keywords: kwText.split(',').map((k) => k.trim()).filter(Boolean), language: kwLang }) }), 'Temas guardados.'); }}>
                <label class="flex flex-col gap-1 text-sm">Temas o creadores (separados por comas)
                  <input class={input} bind:value={kwText} placeholder="kesto, podcast, gaming clips" /></label>
                <label class="flex flex-col gap-1 text-sm">Idioma
                  <select class={input} bind:value={kwLang}><option value="es">Español</option><option value="en">Inglés (EE. UU.)</option></select></label>
                <div class="flex gap-2">
                  <button class={btn}>Guardar</button>
                  <button type="button" class="min-h-11 rounded-xl border border-line px-4 text-sm" onclick={() => act(() => api('/api/trends/scan', { method: 'POST' }), 'Buscando tendencias…')}>Buscar ahora</button>
                </div>
              </form>
            {/if}
            <p class="text-[12px] text-muted">Necesita una cuenta de YouTube conectada. Exploración: {Math.round((trendsData?.explore ?? 0.2) * 100)} % de los clips prueban algo nuevo; el resto usa lo que mejor funciona. El brief de la campaña siempre manda.</p>
          </div>
          <div class="{panel} flex min-w-0 flex-[2_1_420px] flex-col gap-4">
            <h2 class="font-semibold">ADN de estilo</h2>
            {#each Object.entries(geneGroups) as [gene, values] (gene)}
              <div class="flex flex-col gap-1.5">
                <span class="text-[13px] text-muted">{geneLabel[gene] ?? gene}</span>
                {#each values as v (v.value)}
                  <div class="flex items-center gap-3 text-[13px]">
                    <span class="w-24 shrink-0">{v.value}</span>
                    <div class="h-2 flex-1 rounded-full bg-line"><div class="bar h-2 rounded-full bg-violet" style="width:{Math.round(v.rate * 100)}%"></div></div>
                    <span class="w-10 text-right">{Math.round(v.rate * 100)}%</span>
                    <span class="w-16 text-right text-muted">{v.seen} vistos</span>
                  </div>
                {/each}
              </div>
            {:else}
              {@render empty('Aún sin datos', 'Guarda unos temas y pulsa "Buscar ahora". Cuando publiques, tus propios resultados también entran aquí (fase 5).', 'Fase 3')}
            {/each}
          </div>
        </section>
      {/if}

      {#if tab === 'pagos'}
        <section class="flex flex-wrap gap-4">
          <div class="{panel} flex min-w-0 flex-[1_1_300px] flex-col gap-2">
            <span class="text-[13px] text-muted">Ganado este mes (estimado)</span>
            <span class="font-display text-4xl font-bold text-ok">{money(earn?.month_estimated ?? 0)}</span>
            <p class="text-[12px] text-muted">Se calcula con el CPM, el mínimo de vistas y el máximo por clip de cada campaña. El cobro real y los retiros se hacen en cada plataforma.</p>
            {#if isAdmin}<button class="{btn} mt-2 self-start" onclick={() => act(() => api('/api/report/send', { method: 'POST' }), 'Informe enviado a Telegram (si está conectado).')}>Enviar informe a Telegram</button>{/if}
            <p class="text-[12px] text-muted">Cada lunes a las 9:00 te llega solo.</p>
          </div>
          <div class="{panel} flex min-w-0 flex-[1_1_260px] flex-col gap-2">
            <h2 class="font-semibold">Por campaña</h2>
            {#each Object.entries(earn?.by_campaign ?? {}) as [k, v] (k)}<div class="flex justify-between text-[13px]"><span>{k}</span><span class="text-ok">{money(v)}</span></div>
            {:else}<p class="text-sm text-muted">Sin datos todavía.</p>{/each}
            <h2 class="mt-3 font-semibold">Por cuenta</h2>
            {#each Object.entries(earn?.by_account ?? {}) as [k, v] (k)}<div class="flex justify-between text-[13px]"><span>{k}</span><span class="text-ok">{money(v)}</span></div>
            {:else}<p class="text-sm text-muted">Sin datos todavía.</p>{/each}
          </div>
          <div class="{panel} flex min-w-0 flex-[1_1_260px] flex-col gap-2">
            <h2 class="font-semibold">Termómetro de la IA</h2>
            <p class="text-[13px] text-muted">¿El puntaje viral acierta? Compara el puntaje de cada clip con sus vistas reales.</p>
            <span class="font-display text-3xl font-bold {earn?.thermometer.spearman == null ? 'text-muted' : earn.thermometer.spearman > 0.3 ? 'text-ok' : earn.thermometer.spearman > 0 ? 'text-warn' : 'text-bad'}">{earn?.thermometer.spearman ?? '—'}</span>
            <span class="text-[12px] text-muted">{earn?.thermometer.samples ?? 0} clips medidos (hacen falta 5) · modelo con {earn?.thermometer.model_samples ?? 0} ejemplos (ajusta pesos desde 30)</span>
            {#if earn?.thermometer.weights}
              {#each Object.entries(earn.thermometer.weights) as [k, v] (k)}<div class="flex justify-between text-[13px]"><span>{partLabel[k] ?? k}</span><span>{v}</span></div>{/each}
            {/if}
          </div>
        </section>
        <section class="{panel} flex flex-col gap-2">
          <h2 class="font-semibold">Libro de jugadas: tus mejores clips</h2>
          {#each earn?.top ?? [] as t, i (i)}
            <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line py-2 text-[13px]">
              <span class="min-w-0 truncate">{t.title} <span class="text-muted">· {t.account}</span></span>
              <span class="shrink-0 text-muted">{t.views.toLocaleString('es-DO')} vistas · <span class="text-ok">{money(t.earnings)}</span>
                {#if t.url}· <a class="text-lilac hover:underline" href={t.url} target="_blank" rel="noopener noreferrer">ver</a>{/if}</span>
            </div>
          {:else}
            {@render empty('Aún no hay clips publicados de verdad', 'Cuando salgas del modo ensayo y publiques, aquí verás vistas, ganancias y qué funciona mejor.', 'Fase 5')}
          {/each}
        </section>
      {/if}

      {#if tab === 'cuentas'}
        <section class="{panel} flex flex-col gap-3">
          <h2 class="font-semibold">Cuentas</h2>
          {#if board?.alerts.length}
            <div class="flex flex-col gap-1 rounded-xl border border-warn/40 bg-warn/10 px-3 py-2 text-sm text-warn" role="status">
              {#each pendingCamps as pc (pc.id)}
                <p>⚠ <button type="button" class="cursor-pointer font-semibold underline hover:text-cyan" onclick={() => openCampaign(pc.id, 'reglas-tuyas')}>{pc.name}</button> espera que marques "Ya las hice" ({pc.handles.join(', ')})</p>
              {/each}
              {#each board.accounts.filter((a) => a.state === 'starving' || a.state === 'stopped') as a (a.id)}<p>⚠ {a.handle}: {a.why}</p>{/each}
            </div>
          {/if}
          {#if board}
            <div class="grid gap-3 md:grid-cols-2">
              {#each board.accounts as a (a.id)}
                <div class="flex flex-col gap-2 rounded-xl border border-[#2A2840] bg-[#191830] p-3.5">
                  <div class="flex items-center justify-between gap-2">
                    <span class="flex min-w-0 items-center gap-2">
                      <span class="rounded-md bg-panel2 px-2 py-0.5 text-xs uppercase text-lilac">{a.platform}</span>
                      <span class="truncate font-semibold">{a.handle}</span>
                    </span>
                    <span class="shrink-0 rounded-full border px-2.5 py-0.5 text-xs font-semibold {STATE_STYLE[a.state]}">{STATE_LABEL[a.state]}</span>
                  </div>
                  <div class="flex flex-wrap items-center gap-1.5 text-xs">
                    <span class="rounded-full border border-cyan/40 bg-cyan/10 px-2 py-0.5 text-cyan">{a.topic ? (TOPIC_NAMES[a.topic] ?? a.topic) : 'Sin tema'}</span>
                    {#each a.campaigns as c (c.id)}
                      <button type="button" class="cursor-pointer rounded-full border border-line px-2 py-0.5 hover:border-cyan hover:text-cyan {c.manual_pending ? 'text-warn' : 'text-muted'}" title={c.manual_pending ? 'Abrir sus tareas manuales' : 'Abrir la campaña'} onclick={() => openCampaign(c.id, c.manual_pending ? 'reglas-tuyas' : undefined)}>{c.name}{c.manual_pending ? ' ⏳' : ''}</button>
                    {:else}
                      <span class="text-muted">Sin campañas de su tema</span>
                    {/each}
                  </div>
                  <div class="flex items-center gap-3">
                    <div class="flex gap-1" aria-label="Subidas de hoy">
                      {#each Array(Math.max(a.cap, a.today_planned)) as _, i (i)}
                        <span class="h-2.5 w-7 rounded-full {i < a.today ? 'bg-ok' : i < a.today_planned ? 'bg-cyan/60' : 'bg-panel2'}"></span>
                      {/each}
                    </div>
                    <span class="text-sm"><b>{a.today}</b> de {a.cap} subidos hoy{a.today_planned > a.today ? ` · ${a.today_planned - a.today} programado` : ''}{a.cap < a.daily_cap ? ` · calentando, sube a ${a.daily_cap}` : ''}</span>
                  </div>
                  <div class="text-sm">
                    {#if a.next}
                      <p>⏰ Próxima subida: <b>{hourText(a.next.at)}</b> {a.next.clip_ready ? '· clip listo ✓' : '· clip editándose'}</p>
                      <p class="truncate text-muted">“{a.next.title}”{a.next.campaign ? ` · ${a.next.campaign}` : ''}</p>
                    {:else if a.next_window}
                      <p>⏰ Próxima ventana: <b>{hourText(a.next_window)}</b> · {a.ready_clips} clip(s) listos para ella</p>
                    {/if}
                    <p class="text-[13px] {a.state === 'ok' || a.state === 'full' ? 'text-muted' : 'text-warn'}">{a.why}</p>
                    {#if a.last_url}
                      <p class="text-[13px] text-muted">Último: <a class="text-cyan underline" href={a.last_url} target="_blank" rel="noopener noreferrer">{hourText(a.last_published_at)}</a></p>
                    {/if}
                  </div>
                </div>
              {/each}
            </div>
          {:else}
            {#each accounts as a (a.id)}
              <div class="flex items-center justify-between rounded-xl border border-[#2A2840] bg-[#191830] px-3 py-2.5">
                <span><span class="mr-2 rounded-md bg-panel2 px-2 py-0.5 text-xs uppercase text-lilac">{a.platform}</span>{a.handle}</span>
                <span class="text-sm {a.status === 'active' ? 'text-ok' : 'text-warn'}">{statusText[a.status] ?? a.status}</span>
              </div>
            {:else}
              <p class="text-sm text-muted">Aún no hay cuentas conectadas.</p>
            {/each}
          {/if}
          {#if isAdmin}
            <div class="flex flex-wrap gap-2">
              <button class={btn} disabled={!overview?.setup?.youtube_app} onclick={() => connect('youtube')}>Conectar YouTube</button>
              <button class={btn} disabled={!overview?.setup?.instagram_app} onclick={() => connect('instagram')}>Conectar Instagram</button>
            </div>
          {/if}
        </section>
        {#if board}
          <section class="{panel} flex flex-col gap-3">
            <h2 class="font-semibold">Temas: qué tienes cubierto</h2>
            <div class="overflow-x-auto">
              <table class="w-full text-sm">
                <thead class="text-left text-xs text-muted"><tr><th class="py-1.5 pr-3">Tema</th><th class="pr-3">Canales</th><th class="pr-3">Campañas unidas</th><th class="pr-3">Clips listos</th><th>Estado</th></tr></thead>
                <tbody>
                  {#each board.topics as t (t.topic)}
                    <tr class="border-t border-[#2A2840] align-top">
                      <td class="py-2 pr-3 font-semibold">{t.name}</td>
                      <td class="py-2 pr-3 text-muted">{t.accounts.join(', ') || '—'}</td>
                      <td class="py-2 pr-3">{t.joined.join(', ') || '—'}</td>
                      <td class="py-2 pr-3">{t.ready_clips}</td>
                      <td class="py-2 {t.covered ? 'text-ok' : 'text-warn'}">{t.covered ? '✓ ' : ''}{t.note}</td>
                    </tr>
                  {/each}
                </tbody>
              </table>
            </div>
          </section>
        {/if}
        {#if isAdmin}
          <section class="{panel} flex flex-col gap-3">
            <h2 class="font-semibold">Enviador de Content Rewards</h2>
            <p class="text-sm text-muted">Envía cada clip publicado a su campaña en pocos minutos (Content Rewards exige hacerlo en 30). Inicia sesión una vez en la ventana que se abre en este PC. Si sale un captcha o caduca la sesión, se detiene y te avisa.</p>
            <button class="{btn} self-start" onclick={() => act(() => api('/api/cr/login', { method: 'POST' }), 'Se abrió la ventana de Content Rewards en este PC: inicia sesión (tienes 10 minutos).')}>Iniciar sesión en Content Rewards</button>
          </section>
        {/if}
        {#if isAdmin}
          <section class="{panel} flex flex-col gap-3">
            <h2 class="font-semibold">Credenciales de las apps de Google y Meta</h2>
            <p class="text-sm text-muted">Se guardan cifradas y ni esta pantalla las vuelve a mostrar.</p>
            <form onsubmit={saveClient} class="grid gap-3 md:grid-cols-4">
              <select bind:value={clientForm.provider} onchange={onProviderChange} class={input}>
                <option value="youtube">Google (YouTube) {overview?.setup?.youtube_app ? '✓' : ''}</option>
                <option value="instagram">Meta (Instagram) {overview?.setup?.instagram_app ? '✓' : ''}</option>
              </select>
              <input placeholder={clientForm.provider === 'instagram' ? 'Identificador de la app' : 'Client ID'} autocomplete="off" bind:value={clientForm.client_id} class={input} />
              <input placeholder={clientForm.provider === 'instagram' ? 'Clave secreta de la app (vacía = conservar la guardada)' : 'Client secret'} type="password" autocomplete="off" bind:value={clientForm.client_secret} class={input} />
              {#if clientForm.provider === 'instagram'}
                <input placeholder="Identificador de configuración (inicio de sesión unificado)" autocomplete="off" inputmode="numeric" bind:value={clientForm.config_id} class="{input} md:col-span-2" />
              {/if}
              <button class={btn}>Guardar</button>
            </form>
          </section>
        {/if}
      {/if}

      {#if tab === 'publicar' && isAdmin}
        <section class="{panel} flex flex-col gap-3">
          <h2 class="font-semibold">Publicar un video</h2>
          <form onsubmit={publish} class="grid gap-3">
            <p class="text-sm text-muted">El video tiene que estar en la carpeta <code>media</code> de ClipForge.</p>
            <select bind:value={pubForm.account_id} class={input} required>
              <option value={0} disabled>Elige la cuenta</option>
              {#each accounts.filter((a) => a.status === 'active') as a (a.id)}
                <option value={a.id}>{a.platform} · {a.handle}</option>
              {/each}
            </select>
            <div class="flex gap-2">
              {#each formats as [value, label] (value)}
                <label class="flex items-center gap-2 rounded-xl border border-line px-3 py-2 text-sm"><input type="radio" bind:group={pubForm.format} {value} /> {label}</label>
              {/each}
            </div>
            <input placeholder="Archivo, por ejemplo clip1.mp4" bind:value={pubForm.video} required maxlength="260" class={input} />
            <input placeholder="Título" bind:value={pubForm.title} required maxlength="100" class={input} />
            <textarea placeholder="Descripción" bind:value={pubForm.description} maxlength="5000" rows="4" class={input}></textarea>
            <button class={btn}>Publicar</button>
          </form>
        </section>
      {/if}

      {#if tab === 'actividad'}
        <section class="{panel} flex flex-col gap-3">
          <h2 class="font-semibold">Trabajos</h2>
          <div class="overflow-x-auto">
            <table class="w-full min-w-[520px] text-left text-[13px]">
              <thead class="text-muted"><tr><th class="py-2 font-medium">#</th><th class="font-medium">Tipo</th><th class="font-medium">Estado</th><th class="font-medium">Intentos</th><th class="font-medium">Error</th><th class="font-medium">Creado</th></tr></thead>
              <tbody>
                {#each jobs as j (j.id)}
                  <tr class="border-t border-line">
                    <td class="py-2.5">{j.id}</td><td>{j.kind}</td>
                    <td class={statusColor[j.status]}>{statusText[j.status] ?? j.status}</td>
                    <td>{j.attempts}</td><td class="max-w-xs truncate text-muted" title={j.last_error ?? ''}>{j.last_error ?? ''}</td>
                    <td class="text-muted">{fmtTime(j.created_at)}</td>
                  </tr>
                {:else}
                  <tr><td colspan="6" class="py-3 text-muted">Sin trabajos todavía.</td></tr>
                {/each}
              </tbody>
            </table>
          </div>
        </section>
        {#if audit}
          <section class="{panel} flex flex-col gap-3">
            <h2 class="font-semibold">Registro de auditoría</h2>
            <p class="text-sm {audit.intact ? 'text-ok' : 'text-bad'}">{audit.intact ? 'Registro íntegro: nadie lo ha modificado.' : 'Atención: el registro fue alterado.'}</p>
            <ul class="divide-y divide-line text-sm">
              {#each audit.events as e (e.id)}
                <li class="flex flex-wrap justify-between gap-2 py-2"><span><span class="text-lilac">{e.action}</span> · {e.actor}</span><span class="text-muted">{fmtTime(e.at)}</span></li>
              {/each}
            </ul>
          </section>
        {/if}
      {/if}

      {#if tab === 'ajustes' && isAdmin}
        <section class="{panel} flex flex-col gap-3">
          <h2 class="font-semibold">Clave de respaldo</h2>
          <p class="text-sm text-muted">Cifra la copia diaria de lo que la app aprende. Guárdala en Bóveda: sin ella no se puede restaurar si formateas.</p>
          {#if backupKey}
            <div class="rounded-xl border border-cyan/30 bg-cyan/10 p-3 text-sm">
              <p class="mb-2 text-cyan">Cópiala ahora en Bóveda; no se vuelve a mostrar.</p>
              <code class="break-all">{backupKey}</code>
              <button class="mt-2 block text-muted hover:text-white" onclick={() => (backupKey = '')}>Ya la guardé</button>
            </div>
          {:else if overview?.setup?.backup_key}
            <p class="text-sm text-ok">Activa. Se hace una copia cifrada cada día.</p>
          {:else}
            <button class="{btn} self-start" onclick={createBackupKey}>Crear clave de respaldo</button>
          {/if}
        </section>

        <section class="{panel} flex flex-col gap-3">
          <h2 class="font-semibold">Avisos por Telegram</h2>
          {#if overview?.setup?.telegram}<p class="text-sm text-ok">Conectado.</p>{/if}
          <form onsubmit={saveTelegram} class="grid gap-3 md:grid-cols-3">
            <input placeholder="Token del bot (de @BotFather)" type="password" autocomplete="off" bind:value={tg.bot_token} required class={input} />
            <input placeholder="Tu chat_id (número)" inputmode="numeric" bind:value={tg.chat_id} required class={input} />
            <button class={btn}>{overview?.setup?.telegram ? 'Cambiar' : 'Conectar'}</button>
          </form>
        </section>

        <section class="{panel} flex flex-col gap-3">
          <h2 class="font-semibold">Almacén para Instagram (Cloudflare R2)</h2>
          <p class="text-sm text-muted">Instagram solo acepta videos desde un enlace público. La app sube cada clip a tu R2 con un enlace temporal y lo borra al publicar.</p>
          {#if r2.configured}<p class="text-sm text-ok">Conectado al bucket {r2.bucket}.</p>{/if}
          <form onsubmit={saveR2} class="grid gap-3 md:grid-cols-2">
            <input placeholder="Account ID (32 caracteres)" autocomplete="off" pattern="[a-f0-9]{'{'}32{'}'}" bind:value={r2Form.account_id} required class={input} />
            <input placeholder="Nombre del bucket" autocomplete="off" pattern="[a-z0-9][a-z0-9\-]{'{'}1,61{'}'}[a-z0-9]" bind:value={r2Form.bucket} required class={input} />
            <input placeholder="Access Key ID" type="password" autocomplete="off" bind:value={r2Form.access_key} required minlength="16" class={input} />
            <input placeholder="Secret Access Key" type="password" autocomplete="off" bind:value={r2Form.secret_key} required minlength="16" class={input} />
            <button class="{btn} md:col-span-2 justify-self-start">{r2.configured ? 'Cambiar' : 'Conectar R2'}</button>
          </form>
        </section>

        <section class="{panel} flex flex-col gap-3">
          <h2 class="font-semibold">Dispositivos con acceso</h2>
          <ul class="divide-y divide-line text-sm">
            {#each devices as d (d.id)}
              <li class="flex items-center justify-between py-2">
                <span>{d.name} <span class="text-muted">· {d.scope === 'admin' ? 'control total' : 'solo ver'}</span></span>
                {#if d.revoked}<span class="text-muted">Revocado</span>
                {:else if d.scope !== 'admin'}
                  <button class="text-bad hover:underline" onclick={() => act(() => api(`/api/devices/${d.id}`, { method: 'DELETE' }), 'Acceso revocado.')}>Revocar</button>
                {/if}
              </li>
            {/each}
          </ul>
          <form onsubmit={addDevice} class="flex flex-wrap gap-2">
            <input placeholder="Nombre, por ejemplo Cel de limo" bind:value={newDevice} required maxlength="60" class="flex-1 {input}" />
            <button class={btn}>Crear acceso de solo ver</button>
          </form>
          {#if createdToken}
            <div class="rounded-xl border border-cyan/30 bg-cyan/10 p-3 text-sm">
              <p class="mb-2 text-cyan">Copia esta llave en el cel ahora; no se vuelve a mostrar.</p>
              <code class="break-all">{createdToken}</code>
              <button class="mt-2 block text-muted hover:text-white" onclick={() => (createdToken = '')}>Ya la copié</button>
            </div>
          {/if}
        </section>
      {/if}

      <footer class="flex flex-wrap gap-3 text-xs text-muted md:hidden">
        <button onclick={logout}>Salir</button>
      </footer>
    </main>
  </div>
{/if}
