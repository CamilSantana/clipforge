<script lang="ts">
  import {
    api, type Board, type BoardAccount, type ControlResult, type DeliveryGroup, type PlatformId, type SourceId, type WorksFor,
  } from '#lib/api.ts';
  import { count, hourText, money, TOPIC_NAMES } from '#lib/format.ts';

  type Props = {
    board: Board;
    deliveries: DeliveryGroup[];
    isAdmin: boolean;
    canConnect: Record<PlatformId, boolean>;
    act: (fn: () => Promise<unknown>, ok: string | (() => string)) => Promise<void>;
    connect: (provider: string) => void;
    openCampaign: (id: number, anchor?: string) => void;
  };
  let { board, deliveries, isAdmin, canConnect, act, connect, openCampaign }: Props = $props();

  const MODES: { id: WorksFor; label: string }[] = [
    { id: 'contentrewards', label: 'Content Rewards' },
    { id: 'clipeamos', label: 'Clipeamos' },
    { id: 'both', label: 'Las dos' },
  ];
  const SOURCE_NAME: Record<string, string> = { contentrewards: 'Content Rewards', clipeamos: 'Clipeamos' };
  const SOURCE_DOT: Record<string, string> = { contentrewards: 'bg-violet', clipeamos: 'bg-cyan' };
  const STATE: Record<BoardAccount['state'], { label: string; style: string }> = {
    ok: { label: 'Trabajando', style: 'text-ok border-ok/40 bg-ok/10' },
    full: { label: 'Hecho por hoy', style: 'text-ok border-ok/40 bg-ok/10' },
    idle: { label: 'Sin campaña', style: 'text-warn border-warn/40 bg-warn/10' },
    waiting: { label: 'Te espera', style: 'text-warn border-warn/40 bg-warn/10' },
    starving: { label: 'Sin clips listos', style: 'text-warn border-warn/40 bg-warn/10' },
    paused: { label: 'En pausa', style: 'text-muted border-line bg-panel2' },
    stopped: { label: 'Frenada', style: 'text-bad border-bad/40 bg-bad/10' },
    off: { label: 'Parada', style: 'text-bad border-bad/40 bg-bad/10' },
  };

  // ---------- filtros y selección ----------
  let platform = $state<'all' | PlatformId>('all');
  let source = $state<'all' | SourceId>('all');
  let status = $state<'all' | 'working' | 'attention' | 'paused'>('all');
  let selected = $state<number[]>([]);
  let open = $state<number | null>(null);
  let confirming = $state<number | null>(null);
  let copied = $state<number | null>(null);
  let busy = $state(false);

  const inStatus = (a: BoardAccount) =>
    status === 'all' || (status === 'working' ? a.state === 'ok' || a.state === 'full'
      : status === 'paused' ? a.state === 'paused' : !['ok', 'full', 'paused'].includes(a.state));
  const visible = $derived(board.accounts.filter((a) =>
    (platform === 'all' || a.platform === platform)
    && (source === 'all' || a.works_for === 'both' || a.works_for === source) && inStatus(a)));
  // Solo se actúa sobre lo que se ve: una cuenta marcada y luego filtrada no cambia a escondidas.
  const chosen = $derived(visible.filter((a) => selected.includes(a.id)).map((a) => a.id));
  const allChosen = $derived(visible.length > 0 && chosen.length === visible.length);
  const toDeliver = $derived(deliveries.reduce((n, g) => n + g.items.length, 0));

  const pendingCampaigns = $derived.by(() => {
    const out = new Map<number, { id: number; name: string; handles: string[] }>();
    for (const a of board.accounts) {
      if (a.state !== 'waiting') continue;
      for (const c of a.campaigns.filter((x) => x.manual_pending)) {
        const entry = out.get(c.id) ?? { id: c.id, name: c.name, handles: [] };
        entry.handles.push(a.handle);
        out.set(c.id, entry);
      }
    }
    return [...out.values()];
  });
  const reconnect = $derived(board.accounts.filter((a) => a.status !== 'active'));

  // ---------- acciones ----------
  /** Hace el cambio y cuenta cuántas subidas ya programadas se soltaron por él. */
  async function change(path: string, body: unknown, ok: string) {
    if (busy) return;
    busy = true;
    let released = 0;
    try {
      await act(async () => {
        released = (await api<ControlResult>(path, { method: 'POST', body: JSON.stringify(body) })).released ?? 0;
      }, () => (released ? `${ok} Solté ${released} subida(s) programada(s); sus clips quedan libres para otra cuenta.` : ok));
    } finally {
      busy = false;
    }
  }
  const setAccount = (id: number, settings: Record<string, unknown>, ok: string) => change(`/api/accounts/${id}/settings`, settings, ok);
  const setMany = (settings: Record<string, unknown>, ok: string) =>
    change('/api/accounts/bulk', { account_ids: chosen, settings }, `${chosen.length} cuenta(s): ${ok}`);
  const modeText = (m: WorksFor) => (m === 'both' ? 'trabaja para las dos webs a la vez.' : `trabaja solo para ${SOURCE_NAME[m]}.`);

  function toggle(id: number) {
    selected = selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id];
  }
  async function disconnect(a: BoardAccount) {
    confirming = null;
    await change(`/api/accounts/${a.id}/disconnect`, {}, `${a.handle} desconectada de ClipForge.`);
  }
  async function copy(id: number, url: string) {
    await act(() => navigator.clipboard.writeText(url), 'Enlace copiado.');
    copied = id;
  }
  const delivered = (id: number) =>
    act(() => api(`/api/publications/${id}/delivered`, { method: 'POST' }), 'Marcado como entregado en Clipeamos.');

  const value = (e: Event) => (e.currentTarget as HTMLSelectElement).value;
  const options = (base: number[], current: number) => [...new Set([...base, current])].sort((x, y) => x - y);
  const gapText = (m: number) => (m % 60 ? `${m} min` : `${m / 60} h`);

  const panel = 'rounded-[18px] border border-line bg-panel p-5';
  const select = 'min-h-11 rounded-xl border border-line bg-ink px-3 text-sm outline-none focus:border-violet';
  const ghost = 'min-h-11 rounded-xl border border-line px-4 text-sm font-medium hover:border-lilac disabled:opacity-40';
</script>

{#snippet toggleSwitch(on: boolean, label: string, run: () => void)}
  <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={busy || !isAdmin} onclick={run}
    class="relative h-8 w-14 shrink-0 rounded-full transition-colors disabled:cursor-default {on ? 'bg-ok' : 'bg-line'}">
    <span class="absolute top-1 left-1 size-6 rounded-full bg-white transition-transform {on ? 'translate-x-6' : ''}"></span>
  </button>
{/snippet}

{#snippet badge(id: string)}
  <span class="grid size-10 shrink-0 place-items-center rounded-xl text-sm font-bold text-ink {id === 'youtube' ? 'bg-[#F87171]' : 'bg-[#C084FC]'}" title={id}>{id === 'youtube' ? 'YT' : 'IG'}</span>
{/snippet}

{#snippet numbers(items: [string, string][])}
  <dl class="grid grid-cols-3 gap-2">
    {#each items as [name, n] (name)}
      <div class="flex min-w-0 flex-col-reverse"><dt class="text-xs text-muted">{name}</dt><dd class="truncate font-display text-xl font-bold">{n}</dd></div>
    {/each}
  </dl>
{/snippet}

<section class="grid gap-4 xl:grid-cols-2" aria-label="Interruptores generales">
  <div class="{panel} flex flex-col gap-3">
    <h2 class="font-display text-xl font-bold">Dónde subimos</h2>
    <div class="grid gap-3 sm:grid-cols-2">
      {#each board.summary.platforms as p (p.id)}
        <div class="flex flex-col gap-3 rounded-2xl border p-4 {p.on ? 'border-ok/40 bg-ok/5' : 'border-line bg-panel2'}">
          <div class="flex items-center gap-3">
            {@render badge(p.id)}
            <div class="min-w-0 flex-1">
              <p class="text-lg font-semibold">{p.name}</p>
              <p class="text-[13px] {!p.on || !p.ready ? 'text-warn' : 'text-muted'}">{!p.on ? 'Apagado' : !p.ready ? (p.id === 'instagram' ? 'Falta conectar R2' : 'Falta configurar') : `${p.working} de ${p.accounts} cuentas trabajando`}</p>
            </div>
            {@render toggleSwitch(p.on, `Subir a ${p.name}`, () => change('/api/control', { platforms: { [p.id]: !p.on } }, `${p.name} ${p.on ? 'apagado' : 'encendido'}.`))}
          </div>
          {@render numbers([['Subidos hoy', count(p.today)], ['Programados', count(p.scheduled)], ['Vistas', count(p.views)]])}
        </div>
      {/each}
    </div>
  </div>
  <div class="{panel} flex flex-col gap-3">
    <h2 class="font-display text-xl font-bold">Para quién trabajamos</h2>
    <div class="grid gap-3 sm:grid-cols-2">
      {#each board.summary.sources as s (s.id)}
        <div class="flex flex-col gap-3 rounded-2xl border p-4 {s.on ? 'border-ok/40 bg-ok/5' : 'border-line bg-panel2'}">
          <div class="flex items-center gap-3">
            <span class="size-3 shrink-0 rounded-full {SOURCE_DOT[s.id]}"></span>
            <div class="min-w-0 flex-1">
              <p class="text-lg font-semibold">{s.name}</p>
              <p class="text-[13px] {s.on ? 'text-muted' : 'text-warn'}">{s.on ? `${s.accounts} cuentas · ${s.campaigns} campañas unidas` : 'Apagado'}</p>
            </div>
            {@render toggleSwitch(s.on, `Trabajar para ${s.name}`, () => change('/api/control', { sources: { [s.id]: !s.on } }, `${s.name} ${s.on ? 'apagado' : 'encendido'}.`))}
          </div>
          {@render numbers([['Publicados', count(s.published)], ['Vistas', count(s.views)], ['Estimado', money(s.earned)]])}
        </div>
      {/each}
    </div>
  </div>
</section>

{#if reconnect.length || pendingCampaigns.length || board.accounts.some((a) => a.state === 'stopped')}
  <section class="flex flex-col gap-2 rounded-[18px] border border-warn/50 bg-warn/10 p-5" role="status">
    <h2 class="text-lg font-semibold text-warn">Necesita que hagas algo</h2>
    {#if reconnect.length}
      <div class="flex flex-wrap items-center justify-between gap-3">
        <p>{reconnect.length === 1 ? 'Una cuenta perdió el permiso y no sube nada' : `${reconnect.length} cuentas perdieron el permiso y no suben nada`}: {reconnect.map((a) => a.handle).join(', ')}.</p>
        {#if isAdmin}
          <div class="flex gap-2">
            {#each ['youtube', 'instagram'] as const as p (p)}
              {#if reconnect.some((a) => a.platform === p)}<button class={ghost} onclick={() => connect(p)}>Reconectar {p === 'youtube' ? 'YouTube' : 'Instagram'}</button>{/if}
            {/each}
          </div>
        {/if}
      </div>
    {/if}
    {#each pendingCampaigns as c (c.id)}
      <p><button type="button" class="font-semibold underline hover:text-cyan" onclick={() => openCampaign(c.id, 'reglas-tuyas')}>{c.name}</button> espera que marques "Ya las hice" ({c.handles.join(', ')}).</p>
    {/each}
    {#each [...new Set(board.accounts.filter((a) => a.state === 'stopped').map((a) => a.why))] as why (why)}<p>{why}</p>{/each}
  </section>
{/if}

{#if toDeliver}
  <section class="{panel} flex flex-col gap-3">
    <div>
      <h2 class="font-display text-xl font-bold">Por entregar en Clipeamos <span class="text-warn">({toDeliver})</span></h2>
      <p class="text-sm text-muted">Ya están publicados. Clipeamos solo deja entregar desde su web: copia el enlace, pégalo en la campaña y márcalo aquí.</p>
    </div>
    {#each deliveries as g (g.campaign_id)}
      <div class="flex flex-col gap-2 rounded-2xl border border-line bg-panel2 p-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="text-lg font-semibold">{g.campaign}</h3>
          {#if g.url}<a class="text-sm text-cyan underline" href={g.url} target="_blank" rel="noopener noreferrer">Abrir la campaña</a>{/if}
        </div>
        {#each g.items as d (d.id)}
          <div class="flex flex-wrap items-center gap-3 border-t border-line pt-2">
            <div class="min-w-0 flex-1 basis-60">
              <p class="truncate font-medium">{d.title}</p>
              <p class="text-[13px] text-muted">{d.account} · {hourText(d.published_at)}{#if d.url} · <a class="text-lilac hover:underline" href={d.url} target="_blank" rel="noopener noreferrer">ver</a>{/if}</p>
            </div>
            {#if d.url}<button class={ghost} onclick={() => copy(d.id, d.url!)}>{copied === d.id ? 'Copiado ✓' : 'Copiar enlace'}</button>{/if}
            {#if isAdmin}<button class={ghost} onclick={() => delivered(d.id)}>Ya lo entregué</button>{/if}
          </div>
        {/each}
      </div>
    {/each}
  </section>
{/if}

<section class="{panel} flex flex-col gap-4">
  <div class="flex flex-wrap items-center justify-between gap-3">
    <h2 class="font-display text-xl font-bold">Cuentas <span class="text-muted">({visible.length}{visible.length === board.accounts.length ? '' : ` de ${board.accounts.length}`})</span></h2>
    <div class="flex flex-wrap gap-2">
      <select class={select} bind:value={platform} aria-label="Filtrar por plataforma">
        <option value="all">Todas las plataformas</option><option value="youtube">YouTube</option><option value="instagram">Instagram</option>
      </select>
      <select class={select} bind:value={source} aria-label="Filtrar por web de campañas">
        <option value="all">Las dos webs</option><option value="contentrewards">Content Rewards</option><option value="clipeamos">Clipeamos</option>
      </select>
      <select class={select} bind:value={status} aria-label="Filtrar por estado">
        <option value="all">Cualquier estado</option><option value="working">Trabajando</option><option value="attention">Paradas o sin clips</option><option value="paused">En pausa</option>
      </select>
    </div>
  </div>

  {#if isAdmin && board.accounts.length}
    <div class="flex flex-wrap items-center gap-2 rounded-2xl border px-4 py-3 {chosen.length ? 'border-violet bg-violet/10' : 'border-line bg-panel2'}">
      <label class="flex min-h-11 items-center gap-2.5 pr-2">
        <input type="checkbox" class="size-5 accent-violet" checked={allChosen} onchange={() => (selected = allChosen ? [] : visible.map((a) => a.id))} />
        <span class="font-medium">{chosen.length ? `${chosen.length} elegida(s)` : 'Elegir todas'}</span>
      </label>
      {#if chosen.length}
        {#each MODES as m (m.id)}<button class={ghost} disabled={busy} onclick={() => setMany({ works_for: m.id }, modeText(m.id))}>{m.label}</button>{/each}
        <button class={ghost} disabled={busy} onclick={() => setMany({ paused: true }, 'en pausa.')}>Pausar</button>
        <button class={ghost} disabled={busy} onclick={() => setMany({ paused: false }, 'reanudadas.')}>Reanudar</button>
        <select class={select} disabled={busy} aria-label="Clips al día para las elegidas" value=""
          onchange={(e) => { const n = Number(value(e)); (e.currentTarget as HTMLSelectElement).value = ''; setMany({ daily_cap: n }, `${n} clip(s) al día como máximo.`); }}>
          <option value="" disabled>Clips al día</option>
          {#each [1, 2, 3, 4, 5, 6, 8, 10] as n (n)}<option value={n}>{n} al día</option>{/each}
        </select>
      {:else}
        <span class="text-sm text-muted">Marca varias cuentas para cambiarlas de una vez.</span>
      {/if}
    </div>
  {/if}

  <div class="grid items-start gap-4 lg:grid-cols-2">
    {#each visible as a (a.id)}
      <article class="flex min-w-0 flex-col gap-3.5 rounded-2xl border bg-[#191830] p-4 {selected.includes(a.id) ? 'border-violet' : 'border-[#2A2840]'}">
        <div class="flex flex-wrap items-center gap-3 sm:flex-nowrap">
          {#if isAdmin}<input type="checkbox" class="size-5 shrink-0 accent-violet" checked={selected.includes(a.id)} onchange={() => toggle(a.id)} aria-label="Elegir {a.handle}" />{/if}
          {@render badge(a.platform)}
          <div class="min-w-0 flex-1 basis-40">
            <h3 class="truncate text-lg font-semibold">{a.handle}</h3>
            <p class="truncate text-[13px] text-muted">{a.topic ? (TOPIC_NAMES[a.topic] ?? a.topic) : 'Sin tema: toma de todo'} · {a.language === 'en' ? 'inglés' : 'español'}</p>
          </div>
          <span class="shrink-0 rounded-full border px-3 py-1 text-[13px] font-semibold {STATE[a.state].style}">{STATE[a.state].label}</span>
        </div>

        {#if isAdmin}
          <div class="grid grid-cols-[1.35fr_1fr_1fr] gap-1 rounded-xl border border-line bg-ink p-1" role="radiogroup" aria-label="Para quién trabaja {a.handle}">
            {#each MODES as m (m.id)}
              <button type="button" role="radio" aria-checked={a.works_for === m.id} disabled={busy}
                class="min-h-11 rounded-lg px-1 text-sm font-semibold {a.works_for === m.id ? 'bg-violet text-white' : 'text-muted hover:text-white'}"
                onclick={() => a.works_for !== m.id && setAccount(a.id, { works_for: m.id }, `${a.handle} ${modeText(m.id)}`)}>{m.label}</button>
            {/each}
          </div>
        {/if}

        <div class="flex flex-col gap-1.5 text-sm">
          {#each board.summary.sources.filter((s) => a.works_for === 'both' || a.works_for === s.id) as s (s.id)}
            {@const t = a.totals.by_source[s.id]}
            {@const camps = a.campaigns.filter((c) => c.source === s.id)}
            <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span class="size-2 shrink-0 rounded-full {SOURCE_DOT[s.id]}"></span>
              <span class="font-medium">{s.name}</span>
              <span class="text-muted">{!s.on ? 'apagado arriba' : t ? `${t.published} publicados · ${count(t.views)} vistas · ${money(t.earned)}` : 'sin publicar aún'}</span>
              {#each camps as c (c.id)}
                <button type="button" class="max-w-full truncate rounded-full border border-line px-2.5 py-0.5 text-[13px] hover:border-cyan hover:text-cyan {c.manual_pending ? 'text-warn' : 'text-muted'}"
                  onclick={() => openCampaign(c.id, c.manual_pending ? 'reglas-tuyas' : undefined)}>{c.name}{c.manual_pending ? ' ⏳' : ''}</button>
              {:else}
                {#if s.on}<span class="text-[13px] text-muted">· sin campañas de su tema</span>{/if}
              {/each}
            </div>
          {/each}
        </div>

        <div class="flex flex-col gap-1">
          <p class="text-[15px]"><b>{a.today}</b> de {a.cap} subidos hoy{a.today_planned > a.today ? ` · ${a.today_planned - a.today} programado(s)` : ''}{a.cap < a.daily_cap ? ` · calentando hasta ${a.daily_cap}` : ''}</p>
          {#if a.next}
            <p class="truncate text-[15px]">Próxima: <b>{hourText(a.next.at)}</b> <span class="text-muted">“{a.next.title}”{a.next.campaign ? ` · ${a.next.campaign}` : ''}</span></p>
          {:else if a.next_window}
            <p class="text-[15px]">Próxima hora buena: <b>{hourText(a.next_window)}</b> <span class="text-muted">· {a.ready_clips} clip(s) listos</span></p>
          {/if}
          <p class="text-sm {a.state === 'ok' || a.state === 'full' || a.state === 'paused' ? 'text-muted' : 'text-warn'}">{a.why}</p>
          {#if a.last_url}<p class="text-[13px] text-muted">Último: <a class="text-cyan underline" href={a.last_url} target="_blank" rel="noopener noreferrer">{hourText(a.last_published_at)}</a></p>{/if}
        </div>

        {#if isAdmin}
          <div class="mt-auto flex flex-wrap gap-2">
            {#if a.status !== 'active' && (a.platform === 'youtube' || a.platform === 'instagram')}
              <button class="min-h-11 rounded-xl bg-violet px-4 text-sm font-semibold hover:bg-lilac" onclick={() => connect(a.platform)}>Reconectar</button>
            {/if}
            <button class={ghost} disabled={busy} onclick={() => setAccount(a.id, { paused: !a.paused }, a.paused ? `${a.handle} reanudada.` : `${a.handle} en pausa.`)}>{a.paused ? 'Reanudar' : 'Pausar'}</button>
            <button class={ghost} aria-expanded={open === a.id} onclick={() => { open = open === a.id ? null : a.id; confirming = null; }}>{open === a.id ? 'Cerrar ajustes' : 'Ajustes'}</button>
          </div>
          {#if open === a.id}
            <div class="grid gap-3 rounded-xl border border-line bg-panel2 p-3.5 sm:grid-cols-2">
              <label class="flex flex-col gap-1 text-sm">Clips al día
                <select class={select} disabled={busy} value={a.daily_cap} onchange={(e) => setAccount(a.id, { daily_cap: Number(value(e)) }, 'Tope diario guardado.')}>
                  {#each options([0, 1, 2, 3, 4, 5, 6, 8, 10], a.daily_cap) as n (n)}<option value={n}>{n ? `${n} como máximo` : 'Ninguno'}</option>{/each}
                </select></label>
              <label class="flex flex-col gap-1 text-sm">Espera entre clips
                <select class={select} disabled={busy} value={a.min_gap_minutes} onchange={(e) => setAccount(a.id, { min_gap_minutes: Number(value(e)) }, 'Separación guardada.')}>
                  {#each options([60, 120, 180, 240, 360], a.min_gap_minutes) as n (n)}<option value={n}>{gapText(n)}</option>{/each}
                </select></label>
              <label class="flex flex-col gap-1 text-sm">Tema del canal
                <select class={select} disabled={busy} value={a.topic ?? 'none'} onchange={(e) => setAccount(a.id, { topic: value(e) }, 'Tema guardado.')}>
                  <option value="none">Sin tema (todo)</option>
                  {#each Object.entries(TOPIC_NAMES) as [k, v] (k)}<option value={k}>{v}</option>{/each}
                </select></label>
              <label class="flex flex-col gap-1 text-sm">Idioma
                <select class={select} disabled={busy} value={a.language} onchange={(e) => setAccount(a.id, { language: value(e) }, 'Idioma guardado.')}>
                  <option value="en">Inglés</option><option value="es">Español</option>
                </select></label>
              <div class="flex items-center justify-between gap-3 text-sm sm:col-span-2">
                <span>Autopiloto <span class="text-muted">· elige clip y hora solo</span></span>
                {@render toggleSwitch(a.autopilot, `Autopiloto de ${a.handle}`, () => setAccount(a.id, { autopilot: !a.autopilot }, `Autopiloto ${a.autopilot ? 'apagado' : 'encendido'} en ${a.handle}.`))}
              </div>
              <div class="flex flex-wrap items-center gap-2 border-t border-line pt-3 text-sm sm:col-span-2">
                {#if confirming === a.id}
                  <span class="basis-full">¿Quitar {a.handle}? Se borra su permiso guardado y se sueltan sus subidas. Los videos ya publicados no se tocan y puedes volver a conectarla.</span>
                  <button class="min-h-11 rounded-xl bg-bad px-4 font-semibold text-ink" onclick={() => disconnect(a)}>Sí, desconectar</button>
                  <button class={ghost} onclick={() => (confirming = null)}>No</button>
                {:else}
                  <button class="min-h-11 text-bad hover:underline" onclick={() => (confirming = a.id)}>Desconectar esta cuenta</button>
                {/if}
              </div>
            </div>
          {/if}
        {/if}
      </article>
    {:else}
      <p class="text-muted">{board.accounts.length ? 'Ninguna cuenta cumple esos filtros.' : 'Aún no hay cuentas conectadas.'}</p>
    {/each}
  </div>

  {#if isAdmin}
    <div class="flex flex-wrap gap-2">
      <button class={ghost} disabled={!canConnect.youtube} onclick={() => connect('youtube')}>+ Conectar YouTube</button>
      <button class={ghost} disabled={!canConnect.instagram} onclick={() => connect('instagram')}>+ Conectar Instagram</button>
    </div>
  {/if}
</section>
