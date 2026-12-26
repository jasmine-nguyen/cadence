import type { PlanReply } from '@/api/server';

/** One day of `GET /plan`'s week, as the server sends it. */
export type ReplyDay = PlanReply['weeks'][number]['days'][number];

/** A rest day still to come. */
export const restDay = (date: string): ReplyDay => ({
  date, kind: 'rest', title: null, minutes: null, distanceKm: null, status: 'upcoming', extras: [],
});

/** A plan run on `date`, still to come. */
export const runDay = (date: string, overrides: Partial<ReplyDay> = {}): ReplyDay => ({
  ...restDay(date), id: date, kind: 'run', title: 'Easy run', minutes: 25, ...overrides,
});
