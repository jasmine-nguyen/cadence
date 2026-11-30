import { cadenceConfig } from '@/config';
import { AuthError, OFFLINE_MESSAGE, SOMETHING_WENT_WRONG } from '@/auth/cognito';
import { getIdToken } from '@/auth/session';
import type {
  Ability,
  ActivityDetail,
  ActivityHistory,
  CheckinReason,
  FeltRating,
  GoalType,
  Injury,
  PauseDuration,
  Sex,
  SkipReason,
} from '@/state/types';

/** Calls to the app's server. Later cards add theirs here, not one copy per screen. */

export const NOT_ALLOWED_MESSAGE = "This account can't use Cadence.";

/**
 * A server reply that isn't 2xx. 403 means the login isn't Jas's (`notAllowed`).
 * `code` is the reply's `error` text when it had one, e.g. 'plan exists'.
 */
export class ServerError extends Error {
  readonly kind: 'notAllowed' | 'other';

  constructor(
    readonly status: number,
    readonly code?: string,
  ) {
    super(status === 403 ? NOT_ALLOWED_MESSAGE : SOMETHING_WENT_WRONG);
    this.name = 'ServerError';
    this.kind = status === 403 ? 'notAllowed' : 'other';
  }
}

/** A server call failed because the login isn't Jas's or has expired: sign out, don't retry. */
export function loginRefused(e: unknown): boolean {
  return (
    (e instanceof ServerError && e.kind === 'notAllowed') ||
    (e instanceof AuthError && e.kind === 'signedOut')
  );
}

async function send(path: string, init: RequestInit, forceRefresh: boolean): Promise<Response> {
  // The raw ID token: the server's JWT check expects it, and refuses the access token.
  const idToken = await getIdToken(forceRefresh);
  try {
    return await fetch(`${cadenceConfig.apiUrl}${path}`, {
      ...init,
      headers: {
        ...init.headers,
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        Authorization: `Bearer ${idToken}`,
      },
    });
  } catch {
    throw new AuthError('offline', OFFLINE_MESSAGE);
  }
}

/** An authorised call. A 401 refreshes the login once and retries once. */
async function serverFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res = await send(path, init, false);
  if (res.status === 401) res = await send(path, init, true);
  if (!res.ok) throw new ServerError(res.status, await errorCode(res));
  return (await res.json()) as T;
}

/** The `error` text of a refused reply; none when the body isn't JSON (e.g. API Gateway's own errors). */
async function errorCode(res: Response): Promise<string | undefined> {
  try {
    const body: unknown = await res.json();
    // A refusal with a `code` (e.g. 'adjusted_tonight') names it there; others in `error`.
    const { code, error } = (body as { code?: unknown; error?: unknown } | null) ?? {};
    if (typeof code === 'string') return code;
    return typeof error === 'string' ? error : undefined;
  } catch {
    return undefined;
  }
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
  runningBackground: Ability | null;
  runsPerWeekNow: number | null;
  /** Null until onboarding saved them; [] = none. */
  injuries: Injury[] | null;
}

export function fetchMe(): Promise<Me> {
  return serverFetch<Me>('/me');
}

/** The settings `PATCH /me` saves; `reminderTime` is 'HH:MM', null = off. */
export type SettingsChange = Partial<Pick<Me, 'units' | 'reminderTime' | 'shoeThresholdKm'>>;

/** Saves the given settings; replies with the whole profile, like `fetchMe`. */
export function updateMe(change: SettingsChange): Promise<Me> {
  return serverFetch<Me>('/me', { method: 'PATCH', body: JSON.stringify(change) });
}

export function fetchActivities(): Promise<ActivityHistory> {
  return serverFetch<ActivityHistory>('/activities');
}

export function fetchActivity(id: string): Promise<ActivityDetail> {
  return serverFetch<ActivityDetail>(`/activities/${encodeURIComponent(id)}`);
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

/** What COROS recorded for today's done run. */
export interface TodayResult {
  distanceKm: number | null;
  durationS: number | null;
  /** Missing without a distance (e.g. an indoor run). */
  avgPaceSPerKm?: number;
}

/** Where she left off: the counts cover the whole plan, not this week. */
export interface TodayPaused {
  /** ISO date; null if it wasn't saved. */
  pausedOn: string | null;
  week: number;
  weeksTotal: number;
  planWorkoutsDone: number;
  planWorkoutsTotal: number;
  /** Runs done in a row before today. */
  streak: number;
}

interface TodayWeekReply {
  week: {
    number: number;
    total: number;
    workoutsDone: number;
    workoutsTotal: number;
    minutesDone: number;
    minutesPlanned: number;
  };
  /** Monday first; dates are ISO. No dots while paused. */
  strip: { date: string; isToday: boolean; dot: 'done' | 'today' | 'scheduled' | null }[];
  /** The plan's goal date, ISO; null for a plan without one. */
  targetDate: string | null;
}

/** Whether the missed-runs check-in is due (the bell's badge); null without an active plan. */
export type CheckInState = { due: boolean; missedInARow: number } | null;

/**
 * `GET /today`: 'empty' without a plan, else this Mon–Sun week and today's run (null on a rest day).
 * An active plan's reply also says whether the missed-runs check-in is due.
 */
export type TodayReply =
  | { state: 'empty' }
  | (TodayWeekReply & { state: 'planned'; workout: TodayWorkout | null; checkIn: CheckInState })
  | (TodayWeekReply & { state: 'completed'; workout: TodayWorkout; result: TodayResult; checkIn: CheckInState })
  | (TodayWeekReply & { state: 'paused'; workout: null; paused: TodayPaused });

export function fetchToday(): Promise<TodayReply> {
  return serverFetch<TodayReply>('/today');
}

/** One block of a run, rebuilt from the steps sent to the watch. A block done once has `repeat` 1. */
export interface WorkoutStepBlock {
  header: 'warmup' | 'repeat' | 'cooldown' | 'plain';
  repeat: number;
  steps: {
    kind: 'run' | 'walk';
    /** easy / steady / hard; null for a step Cadence didn't name. */
    effort: string | null;
    durationS: number;
    hrLow: number | null;
    hrHigh: number | null;
  }[];
}

/** `GET /workouts/{id}`: one of her plan's runs. */
export interface WorkoutDetailReply {
  id: string;
  title: string;
  /** ISO date. */
  date: string;
  sessionType: string | null;
  status: 'planned' | 'done' | 'missed' | 'skipped';
  skipReason: SkipReason | null;
  minutes: number | null;
  distanceKm: number | null;
  week: { number: number; total: number };
  /** Planned, today or later, active plan. */
  canSkip: boolean;
  /** Planned, today, already synced to the watch. */
  onWatchToday: boolean;
  blocks: WorkoutStepBlock[];
}

export function fetchWorkout(id: string): Promise<WorkoutDetailReply> {
  return serverFetch<WorkoutDetailReply>(`/workouts/${encodeURIComponent(id)}`);
}

/** `POST /workouts/{id}/skip`: marks the run skipped with her reason; replies with the refreshed run. */
export function skipWorkout(id: string, reason: SkipReason): Promise<WorkoutDetailReply> {
  return serverFetch<WorkoutDetailReply>(`/workouts/${encodeURIComponent(id)}/skip`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason }),
  });
}

/** One day of the plan; a rest day has no title, minutes or distance. */
export interface PlanReplyDay {
  /** ISO date. */
  date: string;
  kind: 'run' | 'walk' | 'long' | 'rest';
  title: string | null;
  minutes: number | null;
  /** What COROS recorded; only for a done run. */
  distanceKm: number | null;
  status: 'done' | 'today' | 'upcoming' | 'skipped' | 'onhold';
}

/** `GET /plan` with a plan: Mon–Sun weeks (more than weeksTotal after a resume) and whole-plan counts. */
export interface PlanReply {
  goalType: GoalType;
  status: 'active' | 'paused';
  /** ISO date; null when active or not saved. */
  pausedOn: string | null;
  /** Her local date, ISO. */
  today: string;
  /** The goal date, ISO; null for a plan without one. */
  targetDate: string | null;
  /** Some of her runs now fall after the goal date (e.g. after a resume). */
  pastTarget: boolean;
  /** 1-based, into `weeks`. */
  currentWeek: number;
  totals: {
    weeksDone: number;
    weeksTotal: number;
    sessionsDone: number;
    sessionsTotal: number;
    minutesDone: number;
    minutesPlanned: number;
  };
  /** `title` is null for weeks with no saved name. */
  weeks: { number: number; title: string | null; phase: string | null; deload: boolean; days: PlanReplyDay[] }[];
}

export function fetchPlan(): Promise<PlanReply | { state: 'none' }> {
  return serverFetch<PlanReply | { state: 'none' }>('/plan');
}

/** `POST /plan/pause`: pauses the active plan from today; replies with the refreshed plan. */
export function pausePlan(duration: PauseDuration): Promise<PlanReply> {
  return serverFetch<PlanReply>('/plan/pause', { method: 'POST', body: JSON.stringify({ duration }) });
}

/** `POST /plan/resume`: moves the remaining runs later; `resumedFrom` is the ISO day they start again. */
export function resumePlan(): Promise<PlanReply & { resumedFrom: string }> {
  return serverFetch<PlanReply & { resumedFrom: string }>('/plan/resume', { method: 'POST' });
}

/** Her next live planned run, for the screen after a save. */
export interface FeedbackNextUp {
  /** ISO date. */
  date: string;
  title: string;
  minutes: number | null;
}

/** `POST /workouts/{id}/feedback`: what was saved, plus her next run (null when there's none). */
export interface FeedbackReply {
  felt: FeltRating;
  note: string | null;
  nextUp: FeedbackNextUp | null;
}

/** Save how her done run felt. Saving again overwrites it. */
export function postFeedback(workoutId: string, felt: FeltRating, note: string | null): Promise<FeedbackReply> {
  return serverFetch<FeedbackReply>(`/workouts/${encodeURIComponent(workoutId)}/feedback`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ felt, note }),
  });
}

/**
 * `POST /plan/generate`'s body: her onboarding answers. No target date (the goal's default length);
 * the app always sends 0 strength days until ADR-007.
 */
export interface PlanGenerationStart {
  profile: { age?: number; weightKg?: number; heightCm?: number; sex?: Sex };
  background: { ability?: Ability; runsPerWeekNow?: number; injuries: Exclude<Injury, 'none'>[] };
  goal: { type?: GoalType; runDays?: number; strengthDays: number };
}

export type PlanGenerationStep = 'analysing' | 'paces' | 'scheduling' | 'syncing';

/** Her latest plan build; `status` 'none' before she has started one. */
export interface PlanGenerationReply {
  id?: string;
  status: 'none' | 'running' | 'done' | 'failed';
  step?: PlanGenerationStep;
  /** False when the plan saved but COROS didn't take it; the nightly check adds the week. */
  watchSynced?: boolean;
}

/** Starts building a plan in the background. Refused with a 409 coded 'plan exists' or 'already building'. */
export function startPlanGeneration(body: PlanGenerationStart): Promise<PlanGenerationReply> {
  return serverFetch<PlanGenerationReply>('/plan/generate', { method: 'POST', body: JSON.stringify(body) });
}

export function fetchPlanGeneration(): Promise<PlanGenerationReply> {
  return serverFetch<PlanGenerationReply>('/plan/generate');
}

/** Her planned runs from tomorrow to 7 days out, before or after a check-in re-plan. */
export interface CheckInWeek {
  runs: number;
  easyRuns: number;
}

/** Her newest check-in re-plan; `before`/`after` once it's done. Never carries her reason. */
export interface CheckInRun {
  status: 'running' | 'done' | 'failed';
  before?: CheckInWeek;
  after?: CheckInWeek;
  /** Once done: how many days the goal date moved (0, 7 or 14), and the new date (ISO) when it moved. */
  goalShiftDays?: number;
  newTargetDate?: string;
}

export interface CheckInReply {
  checkIn: CheckInState;
  latest: CheckInRun | null;
}

/** Why a check-in couldn't start (a 409's code). */
export type CheckInRefusal = 'not_due' | 'adjusted_tonight' | 'plan_building' | 'running';

export function fetchCheckIn(): Promise<CheckInReply> {
  return serverFetch<CheckInReply>('/check-in');
}

/** "Adjust my plan": starts the coach's re-plan in the background; follow it with `fetchCheckIn`. */
export function startCheckIn(reason: CheckinReason): Promise<{ id: string; status: 'running' }> {
  return serverFetch<{ id: string; status: 'running' }>('/check-in', {
    method: 'POST',
    body: JSON.stringify({ reason }),
  });
}

/** "I'm fine — keep it as is": these misses no longer bring up the check-in. */
export function dismissCheckIn(): Promise<{ checkIn: CheckInState }> {
  return serverFetch<{ checkIn: CheckInState }>('/check-in/dismiss', { method: 'POST' });
}
