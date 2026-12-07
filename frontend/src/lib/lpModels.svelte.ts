// LivePortrait model files (about 860 MB) for Generate's Live and Image modes. They are downloaded
// only once one of those modes is enabled in Settings; this store starts that download and tracks it.
import { experimental } from './experimental.svelte';

export type LpModelsState = 'unknown' | 'ready' | 'missing' | 'downloading' | 'error' | 'unavailable';

export const lpModels = $state<{ state: LpModelsState; done: number; total: number; error: string | null }>({
  state: 'unknown', done: 0, total: 0, error: null,
});

let timer: ReturnType<typeof setTimeout> | null = null;

async function call(path: string, method: 'GET' | 'POST'): Promise<void> {
  try {
    const r = await fetch(path, { method });
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    Object.assign(lpModels, await r.json());
  } catch (e: any) {
    lpModels.state = 'error';
    lpModels.error = e.message;
  }
}

function poll(): void {
  if (timer) clearTimeout(timer);
  timer = setTimeout(async () => {
    timer = null;
    await call('/api/generate/models', 'GET');
    if (lpModels.state === 'downloading') poll();
  }, 500);
}

export function lpModelsWanted(): boolean {
  return experimental.generateLive || experimental.generateImage;
}

// Check the files and, if a Generate image mode is enabled, download what is missing.
// Safe to call repeatedly. `retry` also restarts after a failed download.
export async function ensureLpModels(retry = false): Promise<void> {
  if (!lpModelsWanted() || lpModels.state === 'downloading') return;
  await call('/api/generate/models', 'GET');
  if (lpModels.state === 'missing' || (retry && lpModels.state === 'error')) {
    await call('/api/generate/models/download', 'POST');
  }
  if ((lpModels.state as LpModelsState) === 'downloading') poll();
}

export function lpModelsLabel(): string {
  const mb = (n: number) => Math.round(n / 1e6);
  switch (lpModels.state) {
    case 'downloading':
      return lpModels.total ? `Downloading models… ${mb(lpModels.done)} of ${mb(lpModels.total)} MB` : 'Starting model download…';
    case 'missing': return 'Models not downloaded yet';
    case 'error': return `Model download failed: ${lpModels.error ?? 'unknown error'}`;
    case 'unavailable': return 'This build cannot run the LivePortrait renderer';
    default: return '';
  }
}

export function lpModelsFraction(): number {
  return lpModels.total ? Math.min(1, lpModels.done / lpModels.total) : 0;
}
