/**
 * Her threshold (LTHR) and max heart rate as typed in onboarding step 1 or Settings → Heart rate. Saved only as a
 * pair: both whole bpm with threshold below max, or both empty (effort targets).
 */

/** The ranges the server takes (`backend/workout_steps.py`'s `LTHR_RANGE_BPM`/`MAX_HR_RANGE_BPM`); change both together. */
export const HEART_RATE_LIMITS = {
  lthr: { min: 100, max: 220 },
  maxHr: { min: 120, max: 230 },
};

/** Where to find the numbers, under the boxes in onboarding and Settings. */
export const HEART_RATE_NOTE = "From your watch's heart-rate zones. Leave both empty to train by feel.";

/** The note for Settings' sheet: with a pair saved, "leave both empty" would read as keeping them, so it says to clear them. */
export function heartRateNote(hasSaved: boolean): string {
  return hasSaved ? "From your watch's heart-rate zones. Clear both boxes to train by feel instead." : HEART_RATE_NOTE;
}

export interface HeartRatePair {
  lthrBpm: number;
  maxHrBpm: number;
}

/** A box's text: 'blank', a whole number, or 'bad' (decimals included: never rounded, so what she sees is saved). */
function readBpm(text: string): number | 'blank' | 'bad' {
  const t = text.trim();
  if (!t) return 'blank';
  return /^[0-9]+$/.test(t) ? Number(t) : 'bad';
}

const inRange = (n: number, { min, max }: { min: number; max: number }) => n >= min && n <= max;

/** The hint under the pair and which box (threshold, max) is at fault, or null when it can be saved (both blank included). */
export function heartRateCheck(
  lthrText: string,
  maxText: string,
): { message: string; lthr: boolean; maxHr: boolean } | null {
  const lthr = readBpm(lthrText);
  const maxHr = readBpm(maxText);
  if (lthr === 'bad' || maxHr === 'bad') return { message: 'Enter a whole number', lthr: lthr === 'bad', maxHr: maxHr === 'bad' };
  const { lthr: lthrLimit, maxHr: maxLimit } = HEART_RATE_LIMITS;
  if (lthr !== 'blank' && !inRange(lthr, lthrLimit))
    return { message: `Enter a threshold from ${lthrLimit.min} to ${lthrLimit.max}`, lthr: true, maxHr: false };
  if (maxHr !== 'blank' && !inRange(maxHr, maxLimit))
    return { message: `Enter a max from ${maxLimit.min} to ${maxLimit.max}`, lthr: false, maxHr: true };
  if ((lthr === 'blank') !== (maxHr === 'blank'))
    return { message: 'Enter both, or leave both empty', lthr: lthr === 'blank', maxHr: maxHr === 'blank' };
  if (lthr !== 'blank' && maxHr !== 'blank' && lthr >= maxHr)
    return { message: 'Threshold must be below max', lthr: true, maxHr: true };
  return null;
}

/** The hint to show under the pair, or null when it can be saved (both blank included). */
export function heartRateProblem(lthrText: string, maxText: string): string | null {
  return heartRateCheck(lthrText, maxText)?.message ?? null;
}

/** The pair to save, null when both are blank, or undefined while `heartRateProblem` has a hint. */
export function heartRateValues(lthrText: string, maxText: string): HeartRatePair | null | undefined {
  if (heartRateProblem(lthrText, maxText) !== null) return undefined;
  if (!lthrText.trim()) return null;
  return { lthrBpm: Number(lthrText.trim()), maxHrBpm: Number(maxText.trim()) };
}
