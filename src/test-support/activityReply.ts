import type { ActivityDetail, EffortRating } from '@/state/types';

/** A past run as `GET /activities/{id}` sends it, rated or (left out) not yet. */
export const activityReply = (effortRating?: EffortRating): ActivityDetail => ({
  id: 'run-42', title: 'Easy run', type: 'run', dateLabel: 'Tue 8 Dec', distance: '3.10 km', movingTime: '30:00',
  avgPace: '9:40 /km', avgHr: '130', splits: [], units: 'km', ...(effortRating ? { effortRating } : {}),
});
