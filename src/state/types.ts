import type { Progression } from './planProgression';
import type { StrengthGoal } from './strengthGoal';

export type Sex = 'female' | 'male' | 'na';
export type Ability = 'getting-back' | 'new' | 'occasional';
export type GoalType = '5k' | 'habit' | '10k';
export type Injury = 'none' | 'knee' | 'shin' | 'ankle' | 'hip';

export interface OnboardingState {
  step: 1 | 2 | 3;
  /** `lthr`/`maxHr`: a valid heart-rate pair, else both undefined. */
  profile: { age?: number; weight?: number; height?: number; sex?: Sex; lthr?: number; maxHr?: number };
  background: { ability?: Ability; frequency?: 0 | 1 | 2 | 3; injuries: Injury[] };
  goal: {
    type?: GoalType;
    targetDate?: string;
    /** Her first day (ISO): undefined until the estimate offers the days, then the earliest unless she picks one. */
    startDate?: string;
    runDaysPerWeek?: number;
    strengthDaysPerWeek?: number;
    /** Each strength session's length in minutes (20, 30 or 45). */
    strengthSessionMinutes?: number;
    /** What she wants from strength; only used with strength days. */
    strengthGoal?: StrengthGoal;
    /** "What matters most right now?": how fast the plan ramps. */
    progression?: Progression;
    /** The longest any run may be, in minutes; null: no cap. */
    maxRunMin?: number | null;
  };
  /** Set by Plan's New plan: the build replaces her current plan. Cleared by every other way into onboarding. */
  replacePlan?: boolean;
}

export interface AuthState {
  /** `checking` until the stored login has been looked up on start. */
  status: 'checking' | 'signedOut' | 'signedIn';
  email: string;
  /** Memory only: the password typed at login for an unconfirmed account, to log in once the code confirms the account. */
  pendingPassword?: string;
}

/** The designed Today variants. `finished` = the plan's final session is done. */
export type TodayState = 'planned' | 'paused' | 'completed' | 'empty' | 'error' | 'finished';

/** What a day's strip dot stands for. */
export type DotFor = 'run' | 'strength';

export interface WeekDay {
  weekday: string;
  date: number;
  /** status dot under the day, if any */
  dot?: 'scheduled' | 'today' | 'done';
  /** The session behind the dot; unset without a dot, on seeded data and from older servers (shown as a run). */
  dotFor?: DotFor;
  isToday?: boolean;
  /** ISO date; unset on seeded data. */
  isoDate?: string;
}

export interface PlanProgress {
  workoutsDone: number;
  workoutsTotal: number;
  distanceDone: number;
  distanceTotal: number;
  streak: number;
}

export interface PlanState {
  currentWeek: number;
  totalWeeks: number;
  status: 'active' | 'paused' | 'finished' | 'none';
  /** The goal this plan was built for. Owned by the plan, not the onboarding
   *  answers, which "What's next?" rewrites for the next plan. */
  goalType: GoalType;
  progress: PlanProgress;
  week: WeekDay[];
}

export type StepKind = 'walk' | 'run';

export interface IntervalStep {
  /** "Easy walk": the step's effort and kind. */
  name: string;
  /** Its length and heart-rate band, "5 min · 90–120 bpm"; the length alone without her heart-rate values. */
  detail: string;
  kind: StepKind;
}

export interface WorkoutBlock {
  index: number;
  title?: string;
  /** header strip style */
  header: 'warmup' | 'repeat' | 'plain';
  repeat?: number;
  steps: IntervalStep[];
  dimmed?: boolean;
}

export interface Workout {
  id: string;
  title: string;
  dateLabel: string;
  distanceLabel: string;
  durationLabel: string;
  why: string;
  weather: { temp: string; summary: string; detail: string };
}

export type SkipReason = 'not-up-to-it' | 'too-busy' | 'injury';

// --- Plan / Calendar ---------------------------------------------------------
export type SessionType = 'run' | 'walk' | 'long' | 'rest';
export type SessionStatus = 'done' | 'today' | 'upcoming' | 'missed' | 'skipped' | 'onhold';

export interface PlanDay {
  weekday: string;
  date: number;
  type: SessionType;
  title: string;
  meta: string;
  status: SessionStatus;
  /** Planned/actual distance. Preferred over parsing `meta` when present. */
  distanceKm?: number;
  /** The server's workout id (null on a rest day); unset on seeded data. */
  id?: string | null;
  /** ISO date; unset on seeded data. */
  isoDate?: string;
  /** A run she added that day, not done yet: tapping the day opens it in Workout Detail. */
  addedRunId?: string;
  /** The done run outside the plan a rest day shows: tapping the day opens its activity page. */
  doneExtraId?: string;
  /** Her strength day on a day with no run (the day stays a rest day for runs: no run can be moved onto it). */
  strength?: {
    /** Tapping the day opens its page. */
    id: string;
    title: string;
    meta: string;
    status: SessionStatus | 'past';
    /** She can still mark this past strength day done on its page (the last 7 days, active plan). */
    canMarkDone?: boolean;
  };
}

export interface PlanWeek {
  index: number;
  title: string;
  /** e.g. "In progress" | "Goal week" */
  chip?: 'inprogress' | 'goal';
  /** day-pip states for the multi-week overview */
  pips: ('done' | 'today' | 'goal' | 'upcoming' | 'rest')[];
  days: PlanDay[];
}

/** One end of the journey (first or final session) on the Plan · Finished screen. */
export interface JourneyPoint {
  weekLabel: string;
  dateLabel: string;
  title: string;
  distanceKm: number;
}

/** Everything the Plan · Finished screen shows, derived from the plan weeks. */
export interface JourneySummary {
  goalType: GoalType;
  goalTitle: string;
  weeksCompleted: number;
  weeksTotal: number;
  sessionsCompleted: number;
  totalKm: number;
  first: JourneyPoint | null;
  last: JourneyPoint | null;
}

// --- Activities --------------------------------------------------------------
export interface Split {
  label: string;
  /** 0–1 relative bar width */
  ratio: number;
  time: string;
  /** partial final split renders cyan */
  partial?: boolean;
}

/** What a session outside strength is; a plan's walk-run is a run. */
export type WorkoutType = 'run' | 'walk';

export interface Activity {
  id: string;
  title: string;
  type: WorkoutType;
  dateLabel: string;
  distance: string;
  movingTime: string;
  avgPace: string;
  avgHr: string;
  /** Her rating on the watch's five steps; missing until she gives one. */
  effortRating?: EffortRating;
  splits: Split[];
}

/** The Activities list from the server: totals, then done runs by month, newest first, in `units`. */
export interface ActivityHistory {
  units: Units;
  /** totalKm is always km (kept for older builds); totalDistance is in `units`. */
  summary: { runs: number; totalKm: string; totalDistance: string; movingTime: string };
  months: { label: string; activities: Activity[] }[];
}

/** One run's page from the server: distance, pace and splits in `units`. */
export type ActivityDetail = Activity & {
  units: Units;
  /** Her feedback's note, and whether she said something hurts: only to reopen her feedback (older servers leave them out). */
  note?: string | null;
  hurts?: boolean;
};

// --- Settings ----------------------------------------------------------------
export type Units = 'km' | 'mi';

export interface SettingsState {
  dailyReminder: boolean;
  reminderTime: string;
  units: Units;
  shoeThresholdKm: number;
  /** Threshold and max heart rate (bpm): both set, or both null (effort targets). */
  lthrBpm: number | null;
  maxHrBpm: number | null;
  /** UTC ISO time of the last successful watch sync; null = never. */
  corosSyncedAt: string | null;
  /** The server's `watchSyncPending`: a new plan's watch sync is still to come. */
  watchSyncPending: boolean;
}

/** The COROS watch's five-step effort scale, lightest to hardest. */
export type EffortRating = 'very_light' | 'light' | 'moderate' | 'hard' | 'max_effort';
export type CheckinReason = 'busy' | 'low-energy' | 'injury';
export type PauseDuration = '1week' | '2weeks' | 'until-resume';
