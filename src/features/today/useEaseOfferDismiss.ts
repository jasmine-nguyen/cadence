import { useState } from 'react';
import { dismissEaseOffer, type TodayReply } from '@/api/server';
import { useServerChange } from '@/features/useServerChange';

/** The route never refuses, so one text for a refusal and any other failure. */
const DISMISS_FAILED = "Couldn't hide this. Try again.";

/**
 * "Not now" on Today's ease-the-plan card. Once saved, `hidden` is true for the reply on screen (`today`) with no
 * reload: the next reply already says no, and one that offers it again (2 more hard ratings) shows it. A failure
 * reloads Today, as the save may have landed with its reply lost.
 */
export function useEaseOfferDismiss(today: TodayReply | null) {
  const [hiddenFor, setHiddenFor] = useState<TodayReply | null>(null);
  const { run, busy } = useServerChange(undefined, { reloadOn: 'failure' });

  const dismiss = () => {
    const shown = today;
    void run(
      async () => {
        await dismissEaseOffer();
        setHiddenFor(shown);
      },
      DISMISS_FAILED,
      DISMISS_FAILED,
    );
  };

  return { hidden: hiddenFor !== null && today === hiddenFor, dismiss, busy };
}
