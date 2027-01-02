import type { StrengthDetailReply } from '@/api/server';
import { strengthViewFromReply } from '@/features/workout/strengthView';
import { legDay } from '@/test-support/strengthDay';

const doneDay = (results: StrengthDetailReply['results']) =>
  strengthViewFromReply(legDay({ status: 'done', canSkip: false, canMarkDone: false, results }));

// Her done leg day as the GM2 recorded it: the warm-up has no heart rate or scores, the squat all three scores and a
// set without a reading, the rope row no balance score, and the last exercise only 0 heart rates and one score.
const results: StrengthDetailReply['results'] = {
  minutes: 32,
  volumeKg: 1240,
  calories: 210,
  exercises: [
    {
      id: 201, title: 'Jumping Jack', scores: null,
      sets: [{ targetReps: 20, reps: null, weightKg: 0, maxHeartRate: null }],
    },
    {
      id: 202, title: 'Barbell Back Squat', scores: { control: 4, balance: 5, steadiness: 3 },
      sets: [
        { targetReps: 10, reps: 10, weightKg: 8, maxHeartRate: 142 },
        { targetReps: 10, reps: 10, weightKg: 8, maxHeartRate: 150 },
        { targetReps: 10, reps: 8, weightKg: 8, maxHeartRate: null },
      ],
    },
    {
      id: 204, title: 'Rope Row', scores: { control: 5, balance: null, steadiness: 4 },
      sets: [{ targetReps: 12, reps: 12, weightKg: 10, maxHeartRate: 131 }],
    },
    {
      id: 205, title: 'Cable Crunch', scores: { control: 3, balance: null, steadiness: null },
      sets: [{ targetReps: 12, reps: 12, weightKg: 6, maxHeartRate: 0 }],
    },
  ],
};

describe('strengthViewFromReply on a done day', () => {
  it('puts the calories beside the length and volume, only when the GM2 recorded them', () => {
    expect(doneDay(results).meta).toBe('Strength · 32 min · 1,240 kg lifted · 210 kcal');
    for (const calories of [0, null, undefined]) {
      expect(doneDay({ ...results!, calories }).meta).toBe('Strength · 32 min · 1,240 kg lifted');
    }
  });

  it("notes under each exercise its top set heart rate and form scores, hiding what wasn't recorded", () => {
    expect(doneDay(results).exercises.map((exercise) => exercise.note)).toEqual([
      undefined,
      'Top heart rate 150 bpm · Control 4 · Balance 5 · Steadiness 3',
      'Top heart rate 131 bpm · Control 5 · Steadiness 4',
      'Control 3',
    ]);

    // An older server sends none of them: no notes.
    const older: StrengthDetailReply['results'] = {
      minutes: 32,
      volumeKg: 80,
      exercises: [{ id: 202, title: 'Barbell Back Squat', sets: [{ targetReps: 10, reps: 10, weightKg: 8 }] }],
    };
    expect(doneDay(older).exercises.map((exercise) => exercise.note)).toEqual([undefined]);
  });
});
