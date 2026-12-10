<script lang="ts">
  // Mascota Clipy. Su cara cambia según el estado del motor.
  let { mood = 'idle', size = 52 }: { mood?: 'idle' | 'working' | 'paused' | 'alert'; size?: number } = $props();
  const eye = $derived(mood === 'alert' ? '#F87171' : mood === 'paused' ? '#A09DB8' : '#22D3EE');
</script>

<svg class:float={mood !== 'paused'} width={size} height={size} viewBox="0 0 64 64" role="img" aria-label="Clipy, la mascota">
  <path d="M12 22 L18 6 L26 18 Z" fill="#7C5CFF" />
  <path d="M52 22 L46 6 L38 18 Z" fill="#7C5CFF" />
  <circle cx="32" cy="34" r="22" fill="#ECEAF6" />
  {#if mood === 'paused'}
    <path d="M19 32h10M35 32h10" stroke="#0B0B12" stroke-width="3" stroke-linecap="round" />
    <text x="46" y="14" font-size="10" fill="#A78BFA" font-family="sans-serif">z</text>
  {:else}
    <circle cx="24" cy="32" r="6" fill="#0B0B12" />
    <circle cx="40" cy="32" r="6" fill="#0B0B12" />
    <circle cx="25.5" cy="30.5" r="2" fill={eye} />
    <circle cx="41.5" cy="30.5" r="2" fill={eye} />
  {/if}
  {#if mood === 'alert'}
    <path d="M27 45 Q32 40 37 45" stroke="#0B0B12" stroke-width="2" fill="none" />
  {:else}
    <path d="M29 41 L32 44 L35 41" stroke="#0B0B12" stroke-width="2" fill="none" />
  {/if}
  <path d="M24 48h16" stroke="#0B0B12" stroke-width="2" stroke-dasharray="2 2" />
</svg>
