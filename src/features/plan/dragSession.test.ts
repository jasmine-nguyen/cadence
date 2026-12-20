import { DragEvent, DragSession, isDragging, stepDrag } from './dragSession';

const IDLE: DragSession = { phase: 'idle' };

/** Runs the events in order from idle; returns the final state and the last event's outcome. */
function run(...events: DragEvent[]) {
  return events.reduce((acc, e) => stepDrag(acc.state, e), { state: IDLE, outcome: null } as ReturnType<typeof stepDrag>);
}

const press = (canDrag = true): DragEvent => ({ type: 'press', touch: 1, pageY: 100, index: 2, canDrag });
const ready = (touch = 1): DragEvent => ({ type: 'longPressReady', touch });
const moved = (pageY: number, index: number): DragEvent => ({ type: 'moved', pageY, index });
const release = (pageY: number, index: number): DragEvent => ({ type: 'release', pageY, index });

describe('stepDrag', () => {
  it('a press released within the slop is a tap on the row under the finger', () => {
    expect(run(press(), moved(105, 2), release(108, 2))).toEqual({ state: IDLE, outcome: { kind: 'tap', index: 2 } });
  });

  it('a long press, a move and a release drop the run on the row it was over', () => {
    const dragging = run(press(), ready());
    expect(isDragging(dragging.state)).toBe(true);
    expect(run(press(), ready(), moved(220, 4), release(220, 4))).toEqual({
      state: IDLE,
      outcome: { kind: 'drop', from: 2, to: 4 },
    });
  });

  it.each<[string, DragEvent[]]>([
    ['moved past the slop first', [press(), moved(115, 2), ready()]],
    ['a row that can\'t be dragged', [press(false), ready()]],
    ['an older touch', [press(), ready(0)]],
    ['after the release', [press(), release(100, 2), ready()]],
    ['after an interrupt while pressing', [press(), { type: 'interrupt' }, ready()]],
  ])('a long press ready %s never starts a drag', (_name, events) => {
    expect(isDragging(run(...events).state)).toBe(false);
  });

  it.each<[string, DragEvent[]]>([
    ['terminated while dragging', [press(), ready(), moved(220, 4), { type: 'terminate' }]],
    ['interrupted while dragging', [press(), ready(), moved(220, 4), { type: 'interrupt' }]],
    ['interrupted while pressing', [press(), { type: 'interrupt' }]],
    ['released after a swipe', [press(), moved(200, 3), release(200, 3)]],
    ['released while idle', [release(100, 2)]],
  ])('%s ends idle with nothing to do', (_name, events) => {
    expect(run(...events)).toEqual({ state: IDLE, outcome: null });
  });
});
