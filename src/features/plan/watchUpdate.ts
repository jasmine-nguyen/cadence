import type { RescheduleReply } from '@/api/server';

/** When the watch catches up with a plan change, from a reply's `watchUpdate`: "tonight" or "tomorrow night". */
export function watchUpdateWhen(watchUpdate: RescheduleReply['watchUpdate']): string {
  return watchUpdate === 'tonight' ? 'tonight' : 'tomorrow night';
}
