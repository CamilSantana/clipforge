// Nombres y formatos que comparten las pantallas.
export const TOPIC_NAMES: Record<string, string> = {
  gaming: 'Gaming', streamers: 'Streamers y podcasts', music: 'Música', sports: 'Deportes', film: 'Cine y series',
  business: 'Negocios y finanzas', tech: 'Tecnología', anime: 'Anime', general: 'General',
};

export const PUB_STATUS: Record<string, string> = {
  pending: 'programada', publishing: 'subiendo', published: 'publicada', simulated: 'ensayo', failed: 'falló',
  cancelled: 'cancelada', released: 'se reprograma',
};

export const money = (n: number | null | undefined, d = 2) =>
  n === null || n === undefined ? '—' : `$${n.toLocaleString('es-DO', { minimumFractionDigits: d, maximumFractionDigits: d })}`;

export const count = (n: number) => n.toLocaleString('es-DO');

export function hourText(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  const today = new Date();
  const tomorrow = new Date();
  tomorrow.setDate(today.getDate() + 1);
  const day = d.toDateString() === today.toDateString() ? 'hoy'
    : d.toDateString() === tomorrow.toDateString() ? 'mañana'
    : d.toLocaleDateString('es-DO', { weekday: 'short', day: 'numeric' });
  return `${day} ${d.toLocaleTimeString('es-DO', { hour: 'numeric', minute: '2-digit' })}`;
}
