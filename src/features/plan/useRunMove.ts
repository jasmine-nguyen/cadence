import { rescheduleWorkout, RescheduleReply, ServerError } from '@/api/server';
import { watchUpdateWhen } from '@/features/plan/watchUpdate';
import { useServerChange } from '@/features/useServerChange';
import { weekdayName } from '@/state/dates';

// The server's week-rule codes, in her words.
const RULE_MESSAGES: Record<string, string> = {
  three_in_a_row: 'That would make three run days in a row. Try another day.',
  hard_sessions: 'That would put two hard sessions in one week. Try another day.',
  strength_next_to_run: 'That would put leg strength next to a run. Try another day.',
  one_per_date: 'That day already has a session. Try another day.',
  split: "That would change your week's run days. Try another day.",
};

/** The note after a saved move: when the watch catches up, and a day it still shows the old run on. */
function watchNote(reply: RescheduleReply): string {
  const note = `Your watch updates ${watchUpdateWhen(reply.watchUpdate)} at 10pm.`;
  if (!reply.stillOnWatch) return note;
  const weekday = weekdayName(reply.stillOnWatch);
  return `${note} Your watch still shows this run on ${weekday}: ignore it.`;
}

function refusedMoveMessage(refusal: ServerError): string {
  if (!refusal.rule) return 'This run has just changed.';
  return RULE_MESSAGES[refusal.rule] ?? "That move breaks your week's rules. Try another day.";
}

/**
 * Plan's drag-to-move save, through `useServerChange`: Today and the plan (`onChanged`) reload after any outcome
 * but a refused login, as a failed move's reply may be lost after the server saved it. `move` resolves with the
 * watch note once saved, else null; `onFailed` runs as soon as the call fails (before the reload).
 */
export function useRunMove(onChanged: () => void) {
  const { run } = useServerChange(onChanged);

  return async (workoutId: string, date: string, onFailed: () => void): Promise<string | null> => {
    let note: string | null = null;
    await run(
      async () => {
        try {
          note = watchNote(await rescheduleWorkout(workoutId, date));
        } catch (e) {
          onFailed();
          // A 404 means the run was replaced meanwhile: refused, like a changed run's 409.
          throw e instanceof ServerError && e.status === 404 ? new ServerError(409, e.code) : e;
        }
      },
      refusedMoveMessage,
      "Couldn't move your run. Try again.",
    );
    return note;
  };
}
