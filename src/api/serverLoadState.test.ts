import { serverLoadState, type LoadState } from '@/api/serverLoadState';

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
