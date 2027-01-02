import { cadenceConfig } from "@/config";
import {
  AuthError,
  OFFLINE_MESSAGE,
  SOMETHING_WENT_WRONG,
} from "@/auth/cognito";
import { getIdToken } from "@/auth/session";
import type { StrengthGoal } from "@/state/strengthGoal";
import type {
  Ability,
  ActivityDetail,
  ActivityHistory,
  CheckinReason,
  DotFor,
  EffortRating,
  GoalType,
  Injury,
  PauseDuration,
  Sex,
  SkipReason,
  WorkoutType,
} from "@/state/types";
import type { Progression } from "@/state/planProgression";

/** Calls to the app's server. Later cards add theirs here, not one copy per screen. */

export const NOT_ALLOWED_MESSAGE = "This account can't use Cadence.";
export const PROFILE_CONFLICT_MESSAGE =
  "This email is already linked to another Cadence login.";

type ServerErrorKind = "notAllowed" | "profileConflict" | "other";

const SERVER_ERROR_MESSAGES: Record<ServerErrorKind, string> = {
  notAllowed: NOT_ALLOWED_MESSAGE,
  profileConflict: PROFILE_CONFLICT_MESSAGE,
  other: SOMETHING_WENT_WRONG,
};

function serverErrorKind(status: number, code?: string): ServerErrorKind {
  if (status === 403) return "notAllowed";
  if (status === 409 && code === "profile conflict") return "profileConflict";
  return "other";
}

/** What the server's 409 says about a usage limit (`backend/coach_limits.py` holds the numbers). */
export interface LimitDetails {
  /** The day it lifts, YYYY-MM-DD. */
  availableFrom: string;
  /** Her own limits only: how many jobs in how many days. */
  limit?: number;
  windowDays?: number;
}

/**
 * A server reply that isn't 2xx. 403 means the login isn't Jas's (`notAllowed`);
 * 409 'profile conflict' means her email belongs to another login (`profileConflict`).
 * `code` is the reply's `error` text when it had one, e.g. 'plan exists';
 * `rule` names the week rule a refused move breaks, e.g. 'three_in_a_row';
 * `limitDetails` says when a usage limit's refusal lifts, and its numbers.
 */
export class ServerError extends Error {
  readonly kind: ServerErrorKind;

  constructor(
    readonly status: number,
    readonly code?: string,
    readonly rule?: string,
    readonly limitDetails?: LimitDetails,
  ) {
    const kind = serverErrorKind(status, code);
    super(SERVER_ERROR_MESSAGES[kind]);
    this.name = "ServerError";
    this.kind = kind;
  }
}

/** A server call failed because the login isn't Jas's, clashes with another login or has expired: sign out, don't retry. */
export function loginRefused(e: unknown): boolean {
  return (
    (e instanceof ServerError &&
      (e.kind === "notAllowed" || e.kind === "profileConflict")) ||
    (e instanceof AuthError && e.kind === "signedOut")
  );
}

async function send(
  path: string,
  init: RequestInit,
  forceRefresh: boolean,
): Promise<Response> {
  // The raw ID token: the server's JWT check expects it, and refuses the access token.
  const idToken = await getIdToken(forceRefresh);
  try {
    return await fetch(`${cadenceConfig.apiUrl}${path}`, {
      ...init,
      headers: {
        ...init.headers,
        ...(init.body ? { "Content-Type": "application/json" } : {}),
        Authorization: `Bearer ${idToken}`,
      },
    });
  } catch {
    throw new AuthError("offline", OFFLINE_MESSAGE);
  }
}

/** An authorised call. A 401 refreshes the login once and retries once, unless `retryOn401` is false. */
async function serverFetch<T>(
  path: string,
  init: RequestInit = {},
  retryOn401 = true,
): Promise<T> {
  let res = await send(path, init, false);
  if (res.status === 401 && retryOn401) res = await send(path, init, true);
  if (!res.ok) {
    const { error, rule, limitDetails } = await errorFields(res);
    throw new ServerError(res.status, error, rule, limitDetails);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/**
 * The `error` and `rule` texts of a refused reply, and a usage limit's details; none when the body isn't JSON (e.g.
 * API Gateway's own errors).
 */
async function errorFields(
  res: Response,
): Promise<{ error?: string; rule?: string; limitDetails?: LimitDetails }> {
  const text = (v: unknown) => (typeof v === "string" ? v : undefined);
  const number = (v: unknown) => (typeof v === "number" ? v : undefined);
  try {
    const body = (await res.json()) as {
      code?: unknown;
      error?: unknown;
      rule?: unknown;
      availableFrom?: unknown;
      limit?: unknown;
      windowDays?: unknown;
    } | null;
    const availableFrom = text(body?.availableFrom);
    // A refusal with a `code` (e.g. 'adjusted_tonight') names it there; others in `error`.
    return {
      error: text(body?.code) ?? text(body?.error),
      rule: text(body?.rule),
      limitDetails: availableFrom
        ? { availableFrom, limit: number(body?.limit), windowDays: number(body?.windowDays) }
        : undefined,
    };
  } catch {
    return {};
  }
}

export interface Me {
  id: string;
  email: string;
  timezone: string | null;
  units: string | null;
  dailyReminder: boolean;
  /** 'HH:MM'; kept while the reminder is off; null = never picked. */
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
  /** UTC ISO time of the last successful watch sync; null = never. */
  corosSyncedAt: string | null;
  /** A new plan's watch sync is still to come (Today and Settings say "Sending…"). */
  watchSyncPending: boolean;
  /** Threshold and max heart rate (bpm): both set, or both null (effort targets). */
  lthrBpm: number | null;
  maxHrBpm: number | null;
}

export function fetchMe(): Promise<Me> {
  return serverFetch<Me>("/me");
}

/**
 * The settings `PATCH /me` saves; `reminderTime` 'HH:MM' turns the reminder on at that time, null turns it off (the
 * time is kept). `lthrBpm` and `maxHrBpm` go together: both numbers, or both null to clear.
 */
export type SettingsChange = Partial<
  Pick<Me, "units" | "reminderTime" | "shoeThresholdKm" | "lthrBpm" | "maxHrBpm">
>;

/** Saves the given settings; replies with the whole profile, like `fetchMe`. */
export function updateMe(change: SettingsChange): Promise<Me> {
  return serverFetch<Me>("/me", {
    method: "PATCH",
    body: JSON.stringify(change),
  });
}

/** Register this phone for the daily reminder (its Expo push token). */
export function savePushToken(token: string): Promise<void> {
  return serverFetch<void>("/me/push-token", {
    method: "PUT",
    body: JSON.stringify({ token }),
  });
}

/**
 * Stop reminders to this phone only (sign out): her other phones keep theirs. No 401 retry: its refresh could run
 * after sign out's wait, as the next person's login.
 */
export function forgetPhonePushToken(token: string): Promise<void> {
  return serverFetch<void>(
    "/me/push-token/forget",
    { method: "POST", body: JSON.stringify({ token }) },
    false,
  );
}

export function fetchActivities(): Promise<ActivityHistory> {
  return serverFetch<ActivityHistory>("/activities");
}

export function fetchActivity(id: string): Promise<ActivityDetail> {
  return serverFetch<ActivityDetail>(`/activities/${encodeURIComponent(id)}`);
}

/** A metric the server can't show yet (not enough data): the app draws it locked. */
export type Locked = { dataReady: false };

export interface InsightsReply {
  /** Her local date (ISO); "this week" is the Monday–Sunday around it. */
  today: string;
  /** This week's plan runs (skipped ones left out), planned runs done in a row, and plan runs done so far. */
  consistency: Locked | { dataReady: true; done: number; total: number; streak: number; doneInPlan: number };
  /** Km of every done run. `deltaPct` is null when this week or last week has none. */
  weeklyVolume:
    | Locked
    | { dataReady: true; km: number; lastWeekKm: number; deltaPct: number | null; weeks: [number, number, number] };
  /**
   * Share of this week's easy-intent running time with an average heart rate in the easy band. Locked says why:
   * no easy run with a heart rate yet this week, or no heart-rate values saved (an older server sends no reason).
   */
  easyEffort: (Locked & { reason?: "no_runs" | "no_heart_rate" }) | { dataReady: true; pct: number };
  /** Latest resting HR and HRV of the last 7 days; readiness is null without data today or yesterday. */
  recovery:
    | Locked
    | {
        dataReady: true;
        restHr: number | null;
        hrv: number | null;
        readiness: "good_to_go" | "take_it_easy" | null;
      };
  /** Her latest saved 5-min benchmark distance (whole metres) and the one before it (null with one result). */
  benchmark: Locked | { dataReady: true; metres: number; previousMetres: number | null };
  /** Her current shoes and their km (starting km + done runs from `startDate`); locked before she adds a pair. */
  shoe: Locked | { dataReady: true; name: string; km: number; startDate: string };
  /** Her strength progress from saved GM2 sets, in kg; locked before her first saved session (an older server leaves it out). */
  strength?: (Locked & { reason?: "no_sessions" }) | StrengthProgress;
}

/** Her first session of an exercise against her best set since (weight 0: bodyweight). */
export interface StrengthGain {
  exerciseId: number;
  title: string;
  from: { weightKg: number; reps: number };
  to: { weightKg: number; reps: number };
  weeks: number;
}

export interface StrengthProgress {
  dataReady: true;
  sessionsThisWeek: number;
  volumeKgThisWeek: number;
  /** Mon–Sun weeks (`start`: the Monday) and calendar months (`month`: YYYY-MM), oldest first. */
  weeks: { start: string; volumeKg: number; sessions: number }[];
  months: { month: string; volumeKg: number; sessions: number }[];
  /** Biggest first; empty until an exercise has enough sessions and has gone up. */
  gains: StrengthGain[];
  /** More sessions of one exercise before a gain can show; 0 once one has enough. */
  sessionsNeeded: number;
  readyExercises: number;
}

export function fetchInsights(): Promise<InsightsReply> {
  return serverFetch<InsightsReply>("/insights");
}

export interface TodayWorkout {
  id: string;
  /** "walk" for a walk she added (never running); missing on older servers: a run. */
  type?: WorkoutType;
  title: string;
  sessionType: string | null;
  /** ISO date. */
  date: string;
  minutes: number | null;
  /** Planned km; set for a run she added by distance. */
  distanceKm: number | null;
  /** The WHY TODAY briefing; null when none was saved. */
  why: string | null;
  status: "planned" | "done" | "missed";
  /** A run outside the plan (one she added, or a stray run saved done) on a day with no plan run. */
  adHoc?: boolean;
  /** Its watch steps, as `GET /workouts/{id}` sends them; [] when they can't be read; missing on older servers. */
  blocks?: WorkoutStepBlock[];
  /** Run easy all through (easy, walk-run, long easy): it gets the how-it-should-feel tips. Missing on older servers. */
  easySession?: boolean;
}

/** What COROS recorded for today's done run. */
export interface TodayResult {
  distanceKm: number | null;
  durationS: number | null;
  /** Missing without a distance (e.g. an indoor run). */
  avgPaceSPerKm?: number;
  /** Her five-step rating; missing until she gives one, and on older servers. */
  effortRating?: EffortRating;
  /** The nearest of the old three ratings: what an older server sends alone. */
  felt?: 'easy' | 'just_right' | 'hard';
  /** The coach's line after this run, in her units. Missing on older servers. */
  coachMessage?: string;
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

/** One GM2 exercise of a strength day, in speediance-cli's plan format: weight in kg (0 = bodyweight), rest in seconds. */
export interface StrengthExercise {
  id: number;
  title: string;
  sets: { reps: number; weight: number; mode: number; rest: number }[];
}

/**
 * One of her strength days. `exercises` is empty until the coach has written the workout. `past`: a day gone by
 * that's still planned (done comes from her Mark done or the machine's session with the exact sent name; never called missed), shown muted.
 */
export interface StrengthDay {
  id: string;
  title: string;
  status: "done" | "today" | "upcoming" | "skipped" | "onhold" | "past";
  exercises: StrengthExercise[];
  /** Plan only: a past day she can still mark done (the last 7 days, active plan). */
  canMarkDone?: boolean;
}

interface TodayWeekReply {
  /** UTC ISO time of the last successful watch sync; null = never. */
  corosSyncedAt?: string | null;
  /** A new plan's watch sync is still to come (Today says "Sending…"). */
  watchSyncPending?: boolean;
  week: {
    number: number;
    total: number;
    workoutsDone: number;
    workoutsTotal: number;
    minutesDone: number;
    minutesPlanned: number;
  };
  /** Monday first; dates are ISO. No dots while paused. */
  strip: {
    date: string;
    isToday: boolean;
    dot: "done" | "today" | "scheduled" | null;
    /** What the dot stands for; null without one, missing on older servers. */
    dotFor?: DotFor | null;
  }[];
  /** The plan's goal date, ISO; null for a plan without one. */
  targetDate: string | null;
  /** Today's strength day (to do or done); null on other days, once skipped and while paused. */
  strength?: StrengthDay | null;
}

/** Whether the missed-runs check-in is due (the bell's badge); null without an active plan. */
export type CheckInState = { due: boolean; missedInARow: number } | null;

/** What `GET /today` adds on an active plan (planned and completed days). */
type TodayActivePlanReply = TodayWeekReply & {
  checkIn: CheckInState;
  /** Show the "ease the plan?" card: 2 of her last 3 rated runs felt hard. */
  easeOffer: boolean;
};

/**
 * `GET /today`: 'empty' without a plan, else this Mon–Sun week and today's run (null on a rest day).
 * An active plan's reply also says whether the missed-runs check-in is due, and whether to show the
 * "ease the plan?" card (`easeOffer`).
 */
export type TodayReply =
  | { state: "empty" }
  | (TodayActivePlanReply & { state: "planned"; workout: TodayWorkout | null })
  | (TodayActivePlanReply & { state: "completed"; workout: TodayWorkout; result: TodayResult })
  | (TodayWeekReply & { state: "paused"; workout: null; paused: TodayPaused });

export function fetchToday(): Promise<TodayReply> {
  return serverFetch<TodayReply>("/today");
}

/** One block of a run, rebuilt from the steps sent to the watch. A block done once has `repeat` 1. */
export interface WorkoutStepBlock {
  header: "warmup" | "repeat" | "cooldown" | "plain";
  repeat: number;
  steps: {
    kind: "run" | "walk";
    /** easy / steady / hard; null for a step Cadence didn't name. */
    effort: string | null;
    /** Null for a distance step. */
    durationS: number | null;
    /** Metres, for a distance step (a run she added by distance). */
    distanceM?: number;
    hrLow: number | null;
    hrHigh: number | null;
  }[];
}

/** `GET /workouts/{id}`: one of her plan's runs, or a run or walk she added. */
export interface WorkoutDetailReply {
  id: string;
  /** "walk" for a walk she added (never running); missing on older servers: a run. */
  type?: WorkoutType;
  title: string;
  /** ISO date. */
  date: string;
  sessionType: string | null;
  status: "planned" | "done" | "missed" | "skipped";
  skipReason: SkipReason | null;
  minutes: number | null;
  distanceKm: number | null;
  /** Null for a run she added. */
  week: { number: number; total: number } | null;
  /** Planned, today or later, active plan (or a run she added). */
  canSkip: boolean;
  /** Planned, today, already synced to the watch. */
  onWatchToday: boolean;
  blocks: WorkoutStepBlock[];
  /** Run easy all through (easy, walk-run, long easy): it gets the how-it-should-feel tips. Missing on older servers. */
  easySession?: boolean;
  /** Its WHY TODAY line: why the nightly check eased it, else its saved line. Missing on older servers. */
  why?: string | null;
}

export function fetchWorkout(id: string): Promise<WorkoutDetailReply> {
  return serverFetch<WorkoutDetailReply>(`/workouts/${encodeURIComponent(id)}`);
}

/** `GET /workouts/{id}` with a strength day's id: the day with what she can still do. */
export interface StrengthDetailReply extends StrengthDay {
  /** ISO date. */
  date: string;
  week: { number: number; total: number };
  /** The session's length. */
  minutes: number;
  /** The coach's WHY TODAY line. */
  why: string | null;
  /** Planned, today or later, active plan. */
  canSkip: boolean;
  /** Planned, today or the last 7 days, active plan. */
  canMarkDone: boolean;
  /** What she lifted, once the nightly check read it from the GM2; null before (older servers leave it out). */
  results?: StrengthResults | null;
  /** Exercise id → why its weight or reps changed since last time, on a day not done yet; left out with none. */
  progress?: Record<string, string>;
}

/** What she did in a strength session on the GM2, in kg, exercises and sets in order. */
export interface StrengthResults {
  /** The session's length; null when the GM2 didn't say. */
  minutes: number | null;
  /** The session's total volume. */
  volumeKg: number | null;
  /** The session's calories; null (or left out by an older server): not recorded. */
  calories?: number | null;
  exercises: {
    id: number;
    title: string;
    /** The exercise's form scores as the GM2 gives them (scale unconfirmed); a score null: not recorded; null (or
     * left out by an older server): none recorded. */
    scores?: { control: number | null; balance: number | null; steadiness: number | null } | null;
    /** `reps` null: the machine didn't count them (a bodyweight exercise). `maxHeartRate`: the set's top heart rate
     * in whole bpm; null (or left out by an older server): no reading. */
    sets: { targetReps: number | null; reps: number | null; weightKg: number; maxHeartRate?: number | null }[];
  }[];
}

export function fetchStrengthDay(id: string): Promise<StrengthDetailReply> {
  return serverFetch<StrengthDetailReply>(`/workouts/${encodeURIComponent(id)}`);
}

/** `GET /strength/exercises/{id}`: one exercise's history from her saved GM2 sets, in kg (weight 0: bodyweight). */
export interface ExerciseHistoryReply {
  id: number;
  title: string;
  /** Her best set (heaviest, then most reps); null while no set has counted reps. */
  best: { weightKg: number; reps: number; date: string } | null;
  /** Each session's best set, oldest first (sessions with counted reps only). */
  points: { date: string; weightKg: number; reps: number }[];
  /** Her last few sessions, newest first; `reps` null: the machine didn't count them. */
  recent: { workoutId: string; date: string; sets: { reps: number | null; weightKg: number }[] }[];
  /** More sessions before a gain can show; 0 once she has enough. */
  sessionsNeeded: number;
}

/** A 404 when she has never done it. */
export function fetchExerciseHistory(id: string): Promise<ExerciseHistoryReply> {
  return serverFetch<ExerciseHistoryReply>(`/strength/exercises/${encodeURIComponent(id)}`);
}

export type WeatherCondition = 'clear' | 'partly-cloudy' | 'cloudy' | 'fog' | 'drizzle' | 'rain' | 'snow' | 'storm';

/** The Melbourne forecast at her planned run time (her reminder time, else 6pm). */
export interface WeatherReply {
  /** ISO date. */
  date: string;
  /** 'HH:00', the forecast hour. */
  time: string;
  tempC: number;
  /** Percent. */
  rainChance: number;
  condition: WeatherCondition;
}

/** `GET /weather/{date}`: 404 outside the 7-day window, 503 when the weather service fails. */
export function fetchWeather(date: string): Promise<WeatherReply> {
  return serverFetch<WeatherReply>(`/weather/${encodeURIComponent(date)}`);
}

/** `POST /workouts/{id}/skip`: marks the run (or strength day) skipped with her reason; replies with it refreshed. */
function postSkip<T>(id: string, reason: SkipReason): Promise<T> {
  return serverFetch<T>(`/workouts/${encodeURIComponent(id)}/skip`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

/** Skips her run; replies with the refreshed run. */
export function skipWorkout(id: string, reason: SkipReason): Promise<WorkoutDetailReply> {
  return postSkip<WorkoutDetailReply>(id, reason);
}

/** Skips her strength day (the same address as a run's skip); replies with the refreshed day. */
export function skipStrengthDay(id: string, reason: SkipReason): Promise<StrengthDay> {
  return postSkip<StrengthDay>(id, reason);
}

/** `POST /workouts/{id}/done`: marks her strength day (today or the past week) done; replies with the refreshed day. */
export function markStrengthDone(id: string): Promise<StrengthDay> {
  return serverFetch<StrengthDay>(`/workouts/${encodeURIComponent(id)}/done`, { method: "POST" });
}

/** One day of the plan; a rest day has no title, minutes or distance. */
export interface PlanReplyDay {
  /** The run's workout id; null on a rest day. */
  id?: string | null;
  /** ISO date. */
  date: string;
  kind: "run" | "walk" | "long" | "rest";
  title: string | null;
  minutes: number | null;
  /** What COROS recorded; only for a done run. */
  distanceKm: number | null;
  status: "done" | "today" | "upcoming" | "missed" | "skipped" | "onhold";
  /** Runs outside the plan that day: ones she added (planned or done) and stray runs saved done. */
  extras: PlanReplyExtra[];
  /** Her strength day; null (or missing) on a day without one. */
  strength?: StrengthDay | null;
  /** Today's week strip dot, by `GET /today`'s rule; missing from older servers. */
  dot?: "done" | "today" | "scheduled" | null;
  /** What the dot stands for; null without one, missing from older servers. */
  dotFor?: DotFor | null;
}

/** A run outside the plan on a Plan day. */
export interface PlanReplyExtra {
  id: string;
  /** "walk" for a walk she added (never running); missing on older servers: a run. */
  type?: WorkoutType;
  title: string;
  minutes: number | null;
  /** Planned, or what COROS recorded once done. */
  distanceKm: number | null;
  status: "done" | "today" | "upcoming";
}

/** `GET /plan` with a plan: Mon–Sun weeks (more than weeksTotal after a resume) and whole-plan counts. */
export interface PlanReply {
  goalType: GoalType;
  status: "active" | "paused";
  /** ISO date; null when active or not saved. */
  pausedOn: string | null;
  /** Her local date, ISO. */
  today: string;
  /** The goal date, ISO; null for a plan without one. */
  targetDate: string | null;
  /** Some of her runs now fall after the goal date (e.g. after a resume). */
  pastTarget: boolean;
  /** ISO: the first day a run she moves or adds can still reach the watch (tomorrow, or the day after from 10pm). */
  earliestChangeDate: string;
  /** ISO: the plan's first day; an added run can't go before it. */
  firstPlanDay: string;
  /** ISO: the plan's last day; an added run can't go after it. */
  lastPlanDay: string;
  /** 1-based, into `weeks`. */
  currentWeek: number;
  runDaysPerWeek: number;
  strengthDaysPerWeek: number;
  /** Each strength session's length: 20, 30 or 45 minutes. */
  strengthSessionMinutes: number;
  /** What she wants from strength; plans made before it was asked are 'running'. */
  strengthGoal: StrengthGoal;
  /** How fast the plan ramps; plans made before it was asked are 'balanced'. */
  progression: Progression;
  /** The longest any run may be, in minutes; null: no cap. */
  maxRunMin: number | null;
  totals: {
    weeksDone: number;
    weeksTotal: number;
    sessionsDone: number;
    sessionsTotal: number;
    minutesDone: number;
    minutesPlanned: number;
  };
  /** `title` is null for weeks with no saved name. */
  weeks: {
    number: number;
    title: string | null;
    phase: string | null;
    deload: boolean;
    days: PlanReplyDay[];
    /** Plan runs done and planned that Mon–Sun week, as `GET /today`'s `week`; missing from older servers. */
    workoutsDone?: number;
    workoutsTotal?: number;
  }[];
}

/** `POST /workouts/{id}/reschedule`'s reply: when the watch catches up (the app reloads the plan itself). */
export interface RescheduleReply {
  watchUpdate: "tonight" | "tomorrow_night";
  /** ISO date the watch still shows a moved run on (already synced, too late to update); null when none. */
  stillOnWatch: string | null;
}

/**
 * Moves her planned run to `date` (ISO) in its week, swapping with a planned run already there. A 409 whose body
 * has a `rule` broke the week's rules; any other 409 or a 404 means the run changed meanwhile.
 */
export function rescheduleWorkout(
  id: string,
  date: string,
): Promise<RescheduleReply> {
  return serverFetch<RescheduleReply>(
    `/workouts/${encodeURIComponent(id)}/reschedule`,
    {
      method: "POST",
      body: JSON.stringify({ date }),
    },
  );
}

export function fetchPlan(): Promise<PlanReply | { state: "none" }> {
  return serverFetch<PlanReply | { state: "none" }>("/plan");
}

/** `POST /plan/pause`'s reply. `pausedOn`: ISO, the first day off. */
export interface PauseReply {
  status: "paused";
  pausedOn: string;
}

/** Leg days a resume's moved runs landed beside (ISO dates): made upper body and core, taken off, or already sent. */
export interface ResumedLegDays {
  madeUpperCore: string[];
  removed: string[];
  alreadySent: string[];
}

/**
 * `POST /plan/resume`'s reply. ISO dates: the day runs start again, her today, the plan's first day, and `legDays`
 * only when a moved run changed a leg day.
 */
export interface ResumeReply {
  status: "active";
  resumedFrom: string;
  today: string;
  firstPlanDay: string;
  legDays?: ResumedLegDays;
}

/** `POST /plan/pause`: pauses the active plan from today; replies with the pause day. */
export function pausePlan(duration: PauseDuration): Promise<PauseReply> {
  return serverFetch<PauseReply>("/plan/pause", {
    method: "POST",
    body: JSON.stringify({ duration }),
  });
}

/** `POST /plan/resume`: moves the remaining runs later; `resumedFrom` is the ISO day they start again. */
export function resumePlan(): Promise<ResumeReply> {
  return serverFetch<ResumeReply>("/plan/resume", {
    method: "POST",
  });
}

/** What `POST /plan/strength-days` changed. `firstDay`: ISO, the first day it could change. */
export interface StrengthChange {
  added: number;
  removed: number;
  /** Plan weeks with too few free days for every strength day. */
  weeksShort: number;
  firstDay: string;
  /** The session length changed: days from `firstDay` get sessions of the new length. */
  lengthChanged: boolean;
  /** New exercises (new days, or the new length) are being written now. */
  exercisesPending: boolean;
}

/** `POST /plan/strength-days`'s reply: the saved count and session length, and what changed. */
export interface StrengthDaysReply {
  strengthDaysPerWeek: number;
  strengthSessionMinutes: number;
  strengthChange: StrengthChange;
}

/**
 * `POST /plan/strength-days`: sets the active plan's strength days a week, session length and goal; replies with what
 * changed. A 409's `code` says why it was refused (nothing saved).
 */
export function setStrengthDays(
  strengthDays: number,
  sessionMinutes: number,
  strengthGoal: StrengthGoal,
): Promise<StrengthDaysReply> {
  return serverFetch<StrengthDaysReply>("/plan/strength-days", {
    method: "POST",
    body: JSON.stringify({ strengthDays, sessionMinutes, strengthGoal }),
  });
}

/** `POST /plan/strength-goal`'s reply. `firstDay`: ISO, the first day whose workout can follow the new goal. */
export interface StrengthGoalReply {
  strengthGoal: StrengthGoal;
  /** False when the goal was already this one. */
  changed: boolean;
  /**
   * Upper body and core days turned into a light leg day: `added` of the `weeks` that had none and a day to turn.
   * Null when not asked for.
   */
  legDays: { added: number; weeks: number } | null;
  firstDay: string;
  /** Workouts for the new goal are being written now. */
  exercisesPending: boolean;
  /** They needed writing but that couldn't start: her days keep their workouts for now. */
  exercisesNotStarted: boolean;
}

/**
 * `POST /plan/strength-goal`: sets the active plan's strength goal (never its strength days' dates or session length).
 * It also turns one upper body and core day into a light leg day in each week without one where her runs leave room,
 * the same goal saved again included.
 * A 409's `code` says why it was refused (nothing saved).
 */
export function setStrengthGoal(strengthGoal: StrengthGoal): Promise<StrengthGoalReply> {
  return serverFetch<StrengthGoalReply>("/plan/strength-goal", {
    method: "POST",
    body: JSON.stringify({ strengthGoal, addLegDays: true }),
  });
}

/** What `POST /plan/hold-week` did to next plan week (`weekStart`: ISO, its first day). */
export interface HoldWeekChange {
  shortened: number;
  weekStart: string;
  /** Next week was already at or under this week's level: nothing changed. */
  alreadyHeld: boolean;
}

/** `POST /plan/hold-week`'s reply: what changed and when the watch catches up. */
export interface HoldWeekReply {
  holdWeek: HoldWeekChange;
  watchUpdate: RescheduleReply["watchUpdate"];
}

/**
 * `POST /plan/hold-week` ("Ease next week only"): shortens next plan week's runs to this week's level. A 409's `code`
 * says why it was refused (nothing saved).
 */
export function holdNextWeek(): Promise<HoldWeekReply> {
  return serverFetch<HoldWeekReply>("/plan/hold-week", { method: "POST" });
}

/** A run or walk she added, as saved. */
export interface AddedRun {
  id: string;
  /** ISO date. */
  date: string;
  type: WorkoutType;
  title: string;
  minutes: number | null;
  distanceKm: number | null;
}

/** `POST /workouts` body: the session's day, its kind (none: a run) and either its minutes or its km. */
export type AddRunBody = { id: string; date: string; type?: WorkoutType } & (
  { minutes: number } | { distanceKm: number }
);

/** `POST /workouts`: adds her own easy run or walk. The app makes the id, so a retry with the same body is a safe repeat. */
export function addRun(body: AddRunBody): Promise<AddedRun> {
  return serverFetch<AddedRun>("/workouts", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** A day her period started, as logged. Health data: never log it. */
export interface PeriodStart {
  id: string;
  /** ISO date. */
  date: string;
}

/** Where her period starts come from now, for all her phones: logged in Cadence, or synced from Apple Health. */
export type PeriodSource = "app" | "health";

/** Her latest logged starts, newest first. */
export interface PeriodStartsReply {
  starts: PeriodStart[];
  source: PeriodSource;
}

const PERIOD_STARTS_PATH = "/period-starts";

export function fetchPeriodStarts(): Promise<PeriodStartsReply> {
  return serverFetch<PeriodStartsReply>(PERIOD_STARTS_PATH);
}

/** Connect (`health`) or disconnect (`app`) Apple Health; saved starts stay either way. */
export function setPeriodSource(source: PeriodSource): Promise<void> {
  return serverFetch<void>(`${PERIOD_STARTS_PATH}/source`, { method: "PUT", body: JSON.stringify({ source }) });
}

/**
 * Sends Health's starts of the last year (ISO, never empty: an empty list may only mean permission was turned off).
 * The server replaces a hand-logged start within a week and drops Health starts missing from the list.
 */
export function syncHealthPeriodStarts(dates: string[]): Promise<void> {
  return serverFetch<void>(`${PERIOD_STARTS_PATH}/health`, { method: "PUT", body: JSON.stringify({ dates }) });
}

/** Log a start: today (her time zone) without a date. 409 when that day is already logged. */
export function addPeriodStart(date?: string): Promise<void> {
  return serverFetch<void>(PERIOD_STARTS_PATH, {
    method: "POST",
    body: JSON.stringify(date ? { date } : {}),
  });
}

/** Fix a start's date, keeping its id. 409 when that day is already logged. */
export function changePeriodStart(id: string, date: string): Promise<void> {
  return serverFetch<void>(`${PERIOD_STARTS_PATH}/${encodeURIComponent(id)}`, {
    method: "PUT",
    body: JSON.stringify({ date }),
  });
}

export function deletePeriodStart(id: string): Promise<void> {
  return serverFetch<void>(`${PERIOD_STARTS_PATH}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

/** Her current pair of shoes. `km` = `startingKm` + her done runs from `startDate` (ISO). */
export interface Shoe {
  id: string;
  name: string;
  startingKm: number;
  startDate: string;
  km: number;
}

/** `GET /shoes/current` and `POST /shoes`: null before she adds a pair. */
export interface ShoeReply {
  shoe: Shoe | null;
}

export function fetchCurrentShoe(): Promise<ShoeReply> {
  return serverFetch<ShoeReply>("/shoes/current");
}

/** Start a new pair from today (her time zone), retiring the current one. `startingKm` is what it has already run. */
export function replaceShoe(name: string, startingKm: number): Promise<ShoeReply> {
  return serverFetch<ShoeReply>("/shoes", {
    method: "POST",
    body: JSON.stringify({ name, startingKm }),
  });
}

export type AccountService = "coros" | "speediance";

/** One connected account: never the login itself. `connectedAt` is an ISO time, null when not connected. */
export interface AccountConnection {
  connected: boolean;
  connectedAt: string | null;
}

/** `GET /me/accounts` and `PUT /me/accounts/{service}`. */
export type AccountsReply = Record<AccountService, AccountConnection>;

export interface AccountLogin {
  email: string;
  password: string;
  /** COROS: eu | us | asia | cn. Speediance: Global | EU. */
  region: string;
}

export function fetchAccounts(): Promise<AccountsReply> {
  return serverFetch<AccountsReply>("/me/accounts");
}

/**
 * Replace her COROS or Speediance login. The server signs in with it first (up to about 15 s) and saves nothing
 * when that fails: a 422 whose code is 'login refused', 'wrong region' (COROS), 'login timed out' or 'service unavailable'.
 */
export function saveAccount(service: AccountService, login: AccountLogin): Promise<AccountsReply> {
  return serverFetch<AccountsReply>(`/me/accounts/${service}`, {
    method: "PUT",
    body: JSON.stringify(login),
  });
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
  effortRating: EffortRating;
  note: string | null;
  nextUp: FeedbackNextUp | null;
}

/** Save how her done run felt. Saving again overwrites it. `hurts` left out: what she said before stays. */
export function postFeedback(
  workoutId: string,
  effortRating: EffortRating,
  note: string | null,
  hurts?: boolean,
): Promise<FeedbackReply> {
  return serverFetch<FeedbackReply>(
    `/workouts/${encodeURIComponent(workoutId)}/feedback`,
    {
      method: "POST",
      body: JSON.stringify({ effortRating, note, hurts }),
    },
  );
}

/**
 * `POST /plan/generate`'s body: her onboarding answers. `POST /plan/estimate` takes the same body.
 */
export interface PlanGenerationStart {
  /** `lthrBpm`/`maxHrBpm` together or neither (left out: her saved values stay). */
  profile: {
    age?: number;
    weightKg?: number;
    heightCm?: number;
    sex?: Sex;
    lthrBpm?: number;
    maxHrBpm?: number;
  };
  background: {
    ability?: Ability;
    runsPerWeekNow?: number;
    injuries: Exclude<Injury, "none">[];
  };
  goal: {
    type?: GoalType;
    runDays?: number;
    strengthDays: number;
    progression: Progression;
    /** Null: no cap. */
    maxRunMin: number | null;
    /** Her goal date (a Sunday, ISO); null: the goal's default length. */
    targetDate: string | null;
    /** Her first day (ISO; the server moves one that's become too early up to the earliest); null: the first Monday. */
    startDate: string | null;
    strengthSessionMinutes: number;
    strengthGoal: StrengthGoal;
    /** Only true from Plan's New plan: replace her current plan once the new one is saved (else a current plan is 409). */
    replacePlan?: boolean;
  };
}

export type PlanGenerationStep =
  "analysing" | "paces" | "scheduling" | "syncing";

/** Her latest plan build; `status` 'none' before she has started one. */
export interface PlanGenerationReply {
  id?: string;
  status: "none" | "running" | "done" | "failed";
  step?: PlanGenerationStep;
}

/** Starts building a plan in the background. Refused with a 409 coded 'plan exists' or 'already building'. */
export function startPlanGeneration(
  body: PlanGenerationStart,
): Promise<PlanGenerationReply> {
  return serverFetch<PlanGenerationReply>("/plan/generate", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function fetchPlanGeneration(): Promise<PlanGenerationReply> {
  return serverFetch<PlanGenerationReply>("/plan/generate");
}

/**
 * Roughly when the plan would be ready at her pace (a guide: the build still follows the pace rules). ISO dates;
 * `readyBy` null past 26 weeks; with no goal date `fits` is always true. `faster`: the next quicker pace that's
 * ready sooner.
 */
export interface GoalDateEstimate {
  /** Week 1's Monday. */
  startDate: string;
  /** Her first day: her start day moved up to the earliest, else `startDate`. */
  firstDay: string;
  /** The days a start can be picked from. */
  earliestStartDate: string;
  latestStartDate: string;
  latestTargetDate: string;
  readyBy: string | null;
  fits: boolean;
  weeksLate: number;
  faster: { progression: Progression; readyBy: string | null; fits: boolean } | null;
}

export function fetchGoalDateEstimate(body: PlanGenerationStart): Promise<GoalDateEstimate> {
  return serverFetch<GoalDateEstimate>("/plan/estimate", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** Her planned runs from tomorrow to 7 days out, before or after a check-in re-plan. */
export interface CheckInWeek {
  runs: number;
  easyRuns: number;
}

/** Her newest check-in re-plan; `before`/`after` once it's done. Never carries her reason. */
export interface CheckInRun {
  status: "running" | "done" | "failed";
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
export type CheckInRefusal =
  | "not_due"
  | "adjusted_tonight"
  | "plan_building"
  | "running"
  | "pace_change_running";

export function fetchCheckIn(): Promise<CheckInReply> {
  return serverFetch<CheckInReply>("/check-in");
}

/** "Adjust my plan": starts the coach's re-plan in the background; follow it with `fetchCheckIn`. */
export function startCheckIn(
  reason: CheckinReason,
): Promise<{ id: string; status: "running" }> {
  return serverFetch<{ id: string; status: "running" }>("/check-in", {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

/** Her newest pace change (`GET /plan/pace`); `status` 'none' before any. */
export type PaceChangeReply =
  | { status: "none" }
  | {
      id: string;
      status: "running" | "done" | "failed";
      progression: Progression;
      /** Null: no cap. */
      maxRunMin: number | null;
      /** Once done: the first re-planned day (ISO). */
      fromDate?: string;
      /** Once done: this week's and the first re-planned week's planned running minutes. */
      before?: { weekRunMin: number };
      after?: { weekRunMin: number };
      /** Once done: how many days the goal date moved (0, 7 or 14), and the new date (ISO) when it moved. */
      goalShiftDays?: number;
      newTargetDate?: string;
    };

/**
 * `POST /plan/pace`: starts the coach's re-plan from next Monday at this pace and cap (null: no cap); follow it
 * with `fetchPaceChange`. A 409's `code` says why it was refused (nothing started).
 */
export function changePlanPace(
  progression: Progression,
  maxRunMin: number | null,
): Promise<{ id: string; status: "running" }> {
  return serverFetch<{ id: string; status: "running" }>("/plan/pace", {
    method: "POST",
    body: JSON.stringify({ progression, maxRunMin }),
  });
}

export function fetchPaceChange(): Promise<PaceChangeReply> {
  return serverFetch<PaceChangeReply>("/plan/pace");
}

/**
 * Whether her plan at a picked pace (from next Monday) would still make its goal date: a rough guide for the pace
 * sheet. `readyBy`: the Sunday she'd be ready (ISO), null past 26 weeks.
 */
export type PaceEstimate =
  | { hasGoalDate: false }
  | { hasGoalDate: true; fits: boolean; weeksLate: number; readyBy: string | null };

export function fetchPaceEstimate(progression: Progression): Promise<PaceEstimate> {
  return serverFetch<PaceEstimate>("/plan/pace/estimate", {
    method: "POST",
    body: JSON.stringify({ progression }),
  });
}

/** "I'm fine — keep it as is": these misses no longer bring up the check-in. */
export function dismissCheckIn(): Promise<{ checkIn: CheckInState }> {
  return serverFetch<{ checkIn: CheckInState }>("/check-in/dismiss", {
    method: "POST",
  });
}

/** "Not now" on Today's "ease the plan?" card: hidden until 2 more hard ratings. */
export function dismissEaseOffer(): Promise<{ easeOffer: boolean }> {
  return serverFetch<{ easeOffer: boolean }>("/today/ease-offer/dismiss", {
    method: "POST",
  });
}
