<script lang="ts">
  import { lpModels, lpModelsLabel, lpModelsFraction, ensureLpModels } from '../lpModels.svelte';
</script>

{#if lpModels.state === 'downloading' || lpModels.state === 'missing' || lpModels.state === 'error' || lpModels.state === 'unavailable'}
  <div class="text-[11px] leading-snug {lpModels.state === 'error' ? 'text-red-400' : 'text-zinc-400'}" data-testid="lp-models-progress">
    <div>{lpModelsLabel()}</div>
    {#if lpModels.state === 'downloading'}
      <div class="mt-1.5 h-1.5 w-full rounded bg-zinc-800 overflow-hidden">
        <div class="h-full bg-green-500 transition-[width] duration-300" style="width:{(lpModelsFraction() * 100).toFixed(1)}%"></div>
      </div>
    {:else if lpModels.state === 'error'}
      <button class="mt-1 underline text-zinc-300 hover:text-white" onclick={() => ensureLpModels(true)}>Retry</button>
    {/if}
  </div>
{/if}
