import { anyFirstLoadFailed, reloadFailed, serverLoadState, type LoadState } from '@/api/serverLoadState';

type Reply = { state: 'empty' } | { months: string[] };

const failed = new Error('network down');
const isEmptyReply = (d: Reply) => 'state' in d || d.months.length === 0;

describe('serverLoadState', () => {
  it.each<[string, Reply | null, Error | null, ((d: Reply) => boolean) | undefined, LoadState]>([
    ['nothing loaded yet shows loading', null, null, isEmptyReply, 'loading'],
    ['a failed first load shows the error', null, failed, isEmptyReply, 'error'],
    ['stale data stays on screen when a reload fails', { months: ['2026-11'] }, failed, isEmptyReply, 'ready'],
    ['an empty-state reply shows the empty view', { state: 'empty' }, null, isEmptyReply, 'empty'],
    ['an empty list shows the empty view', { months: [] }, null, isEmptyReply, 'empty'],
    ['data with no empty check is ready', { months: [] }, null, undefined, 'ready'],
  ])('%s', (_name, data, error, isEmpty, expected) => {
    expect(serverLoadState({ data, error }, isEmpty)).toBe(expected);
  });
});

describe('reloadFailed', () => {
  it.each<[string, Reply | null, Error | null, boolean]>([
    ['no data yet and no error: nothing to warn about', null, null, false],
    ['a failed first load is the full error view, not the banner', null, failed, false],
    ['data on hand from a good load: no warning', { months: ['2026-11'] }, null, false],
    ['data on hand and the latest reload failed: warn over the stale data', { months: ['2026-11'] }, failed, true],
  ])('%s', (_name, data, error, expected) => {
    expect(reloadFailed({ data, error })).toBe(expected);
  });
});

describe('anyFirstLoadFailed', () => {
  const loading = { data: null, error: null };
  const firstLoadFailed = { data: null, error: failed };
  const staleShown = { data: { months: ['2026-11'] }, error: failed };
  it.each<[string, { data: unknown; error: Error | null }[], boolean]>([
    ['both loads still loading: no banner', [loading, loading], false],
    ['only the second load (period starts) failed: banner', [loading, firstLoadFailed], true],
    ['only the first load (shoes) failed: banner', [firstLoadFailed, loading], true],
    ['both loads failed: banner', [firstLoadFailed, firstLoadFailed], true],
    ['a failed reload still showing old data: no banner', [loading, staleShown], false],
    ['no loads: no banner', [], false],
  ])('%s', (_name, results, expected) => {
    expect(anyFirstLoadFailed(results)).toBe(expected);
  });
});
