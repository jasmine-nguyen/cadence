import { cadenceConfig } from '@/config';
import { AuthError, OFFLINE_MESSAGE, SOMETHING_WENT_WRONG } from '@/auth/cognito';
import { getIdToken } from '@/auth/session';

/** Calls to the app's server. Later cards add theirs here, not one copy per screen. */

export const NOT_ALLOWED_MESSAGE = "This account can't use Cadence.";

/** A server reply that isn't 2xx. 403 means the login isn't Jas's (`notAllowed`). */
export class ServerError extends Error {
  readonly kind: 'notAllowed' | 'other';

  constructor(readonly status: number) {
    super(status === 403 ? NOT_ALLOWED_MESSAGE : SOMETHING_WENT_WRONG);
    this.name = 'ServerError';
    this.kind = status === 403 ? 'notAllowed' : 'other';
  }
}

async function send(path: string, init: RequestInit, forceRefresh: boolean): Promise<Response> {
  // The raw ID token: the server's JWT check expects it, and refuses the access token.
  const idToken = await getIdToken(forceRefresh);
  try {
    return await fetch(`${cadenceConfig.apiUrl}${path}`, {
      ...init,
      headers: { ...init.headers, Authorization: `Bearer ${idToken}` },
    });
  } catch {
    throw new AuthError('offline', OFFLINE_MESSAGE);
  }
}

/** An authorised call. A 401 refreshes the login once and retries once. */
async function serverFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res = await send(path, init, false);
  if (res.status === 401) res = await send(path, init, true);
  if (!res.ok) throw new ServerError(res.status);
  return (await res.json()) as T;
}

export interface Me {
  id: string;
  email: string;
  timezone: string | null;
  units: string | null;
  reminderTime: string | null;
  shoeThresholdKm: number | null;
  age: number | null;
  weightKg: number | null;
  heightCm: number | null;
  sex: string | null;
}

export function fetchMe(): Promise<Me> {
  return serverFetch<Me>('/me');
}

export interface TodayWorkout {
  id: string;
  title: string;
  sessionType: string | null;
  /** ISO date. */
  date: string;
  minutes: number | null;
  /** The WHY TODAY briefing; null when none was saved. */
  why: string | null;
  status: 'planned' | 'done' | 'missed';
}

/** `GET /today`: 'empty' without a plan, else this Mon–Sun week and today's run (null on a rest day). */
export type TodayReply =
  | { state: 'empty' }
  | {
      state: 'planned';
      week: {
        number: number;
        total: number;
        workoutsDone: number;
        workoutsTotal: number;
        minutesDone: number;
        minutesPlanned: number;
      };
      /** Monday first; dates are ISO. */
      strip: { date: string; isToday: boolean; dot: 'done' | 'today' | 'scheduled' | null }[];
      workout: TodayWorkout | null;
    };

export function fetchToday(): Promise<TodayReply> {
  return serverFetch<TodayReply>('/today');
}
