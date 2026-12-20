/**
 * The Plan week list's drag-to-reschedule as plain state: a touch is first a press (a tap, a scroll, or a long
 * press still waiting), then maybe a drag. The screen keeps the side effects (timers, measuring, saving).
 *
 * Every end path (release, terminate, interrupt) returns idle, whatever the phase: a touch can end or be taken in
 * many ways (a lost release, iOS cancelling it, a tab switch, the app leaving the front), and none may leave the
 * screen stuck in drag mode. Only a release while dragging is a drop, so any other end saves nothing.
 */

/** A finger moving further than this (pt) from where it went down isn't a tap, and can't start a long press. */
export const TAP_SLOP_PX = 10;

export type DragSession =
  | { phase: 'idle' }
  | { phase: 'pressing'; touch: number; startY: number; index: number; canDrag: boolean }
  | { phase: 'dragging'; touch: number; from: number; target: number };

export type DragEvent =
  /** A new touch on row `index`; `canDrag` when a long press there may pick its run up. */
  | { type: 'press'; touch: number; pageY: number; index: number; canDrag: boolean }
  /** The finger is over row `index` at `pageY`. */
  | { type: 'moved'; pageY: number; index: number }
  /** The long press of touch `touch` has waited and measured: it starts the drag if that touch still may. */
  | { type: 'longPressReady'; touch: number }
  /** The finger lifted over row `index`. */
  | { type: 'release'; pageY: number; index: number }
  /** The touch was taken or cancelled. */
  | { type: 'terminate' }
  /** Ended from outside the touch: a new touch elsewhere, leaving the tab or the app leaving the front. */
  | { type: 'interrupt' };

export type DragOutcome = { kind: 'tap'; index: number } | { kind: 'drop'; from: number; to: number } | null;

const IDLE: DragSession = { phase: 'idle' };

export function isDragging(state: DragSession): state is Extract<DragSession, { phase: 'dragging' }> {
  return state.phase === 'dragging';
}

/** The next state for `event`, and what a release meant (a tap or a drop to check with `dropMove`). */
export function stepDrag(state: DragSession, event: DragEvent): { state: DragSession; outcome: DragOutcome } {
  const none = (next: DragSession) => ({ state: next, outcome: null });
  switch (event.type) {
    case 'press':
      return none({ phase: 'pressing', touch: event.touch, startY: event.pageY, index: event.index, canDrag: event.canDrag });
    case 'moved':
      if (state.phase === 'pressing' && state.canDrag && Math.abs(event.pageY - state.startY) > TAP_SLOP_PX) {
        return none({ ...state, canDrag: false });
      }
      if (state.phase === 'dragging' && state.target !== event.index) return none({ ...state, target: event.index });
      return none(state);
    case 'longPressReady':
      if (state.phase === 'pressing' && state.touch === event.touch && state.canDrag) {
        return none({ phase: 'dragging', touch: state.touch, from: state.index, target: state.index });
      }
      return none(state);
    case 'release':
      if (state.phase === 'dragging') return { state: IDLE, outcome: { kind: 'drop', from: state.from, to: state.target } };
      if (state.phase === 'pressing' && Math.abs(event.pageY - state.startY) <= TAP_SLOP_PX) {
        return { state: IDLE, outcome: { kind: 'tap', index: event.index } };
      }
      return none(IDLE);
    case 'terminate':
    case 'interrupt':
      return none(IDLE);
  }
}
