import {
  changePlanPace,
  dismissCheckIn,
  fetchCheckIn,
  fetchPaceChange,
  fetchGoalDateEstimate,
  fetchMe,
  fetchPlanGeneration,
  forgetPhonePushToken,
  loginRefused,
  NOT_ALLOWED_MESSAGE,
  PROFILE_CONFLICT_MESSAGE,
  markStrengthDone,
  pausePlan,
  postFeedback,
  rescheduleWorkout,
  setStrengthDays,
  setStrengthGoal,
  resumePlan,
  savePushToken,
  ServerError,
  skipWorkout,
  startCheckIn,
  startPlanGeneration,
  updateMe,
} from '@/api/server';
import { SOMETHING_WENT_WRONG } from '@/auth/cognito';
import { getIdToken } from '@/auth/session';
import { replyWith, replyWithoutJson, restoreFetch } from '@/test-support/cognito';

jest.mock('@/config', () => ({
  cadenceConfig: { ...require('@/test-support/cognito').testConfigModule.cadenceConfig, apiUrl: 'https://api.test' },
}));
jest.mock('@/auth/session', () => ({ getIdToken: jest.fn(async () => 'id-token') }));

beforeEach(() => jest.mocked(getIdToken).mockClear());
afterEach(restoreFetch);

// [A4] The skip the Workout screen sends: a POST of her reason, with her ID token, to the run's own address.
test('skipWorkout posts the reason as JSON to the run and returns the refreshed run', async () => {
  const fake = replyWith(200, { id: 'run 1', status: 'skipped', skipReason: 'too-busy' });

  const reply = await skipWorkout('run 1', 'too-busy');

  expect(reply).toEqual({ id: 'run 1', status: 'skipped', skipReason: 'too-busy' });
  const [url, init] = fake.mock.calls[0];
  expect(url).toMatch(/\/workouts\/run%201\/skip$/);
  expect(init.method).toBe('POST');
  expect(init.headers).toMatchObject({ 'Content-Type': 'application/json', Authorization: 'Bearer id-token' });
  expect(JSON.parse(init.body)).toEqual({ reason: 'too-busy' });
});

test('postFeedback sends her five-step rating and note as JSON with exactly one content-type header', async () => {
  const fake = replyWith(200, { effortRating: 'max_effort', felt: 'hard', note: 'legs fresh', nextUp: null });

  await postFeedback('run-1', 'max_effort', 'legs fresh');

  const [url, init] = fake.mock.calls[0];
  expect(url).toMatch(/\/workouts\/run-1\/feedback$/);
  const contentTypes = Object.keys(init.headers).filter((k) => k.toLowerCase() === 'content-type');
  expect(contentTypes).toHaveLength(1);
  expect(init.headers[contentTypes[0]]).toBe('application/json');
  expect(JSON.parse(init.body)).toEqual({ effortRating: 'max_effort', note: 'legs fresh' });
});

// [A5] A refused skip rejects with the server's status, so the screen can say "can't be skipped any more".
test('skipWorkout rejects a refused skip with a ServerError carrying the status', async () => {
  replyWith(409, { error: "can't skip this run" });

  await expect(skipWorkout('run-1', 'injury')).rejects.toMatchObject({ status: 409 });
  await expect(skipWorkout('run-1', 'injury')).rejects.toBeInstanceOf(ServerError);
});

test('[A8] a settings save is a JSON PATCH to /me with her login, and returns the saved profile', async () => {
  const fake = replyWith(200, { id: 'sub-1', units: 'mi' });

  await expect(updateMe({ units: 'mi', reminderTime: null })).resolves.toEqual({ id: 'sub-1', units: 'mi' });

  const [url, init] = fake.mock.calls[0];
  expect(url).toBe('https://api.test/me');
  expect(init.method).toBe('PATCH');
  expect(init.headers).toMatchObject({ 'Content-Type': 'application/json', Authorization: 'Bearer id-token' });
  expect(JSON.parse(init.body)).toEqual({ units: 'mi', reminderTime: null });
});

test.each([
  ['savePushToken', savePushToken, '/me/push-token', 'PUT'],
  ['forgetPhonePushToken', forgetPhonePushToken, '/me/push-token/forget', 'POST'],
] as const)(
  '%s sends this phone\'s token as JSON with her login and takes the empty 204 reply',
  async (_name, call, path, method) => {
    const token = 'ExponentPushToken[phone]';
    const fake = jest.fn().mockResolvedValue({
      ok: true,
      status: 204,
      json: async () => {
        throw new SyntaxError('Unexpected end of JSON input');
      },
    });
    globalThis.fetch = fake as unknown as typeof fetch;

    await expect(call(token)).resolves.toBeUndefined();

    const [url, init] = fake.mock.calls[0];
    expect(url).toBe(`https://api.test${path}`);
    expect(init.method).toBe(method);
    expect(init.headers).toMatchObject({ Authorization: 'Bearer id-token' });
    expect(JSON.parse(init.body)).toEqual({ token });
  },
);

test('a refused forget is never retried with a refreshed login: after sign out\'s wait it could be the next person\'s', async () => {
  const fake = replyWith(401, {});

  await expect(forgetPhonePushToken('ExponentPushToken[phone]')).rejects.toMatchObject({ status: 401 });

  expect(fake).toHaveBeenCalledTimes(1);
  expect(jest.mocked(getIdToken).mock.calls).toEqual([[false]]);
});

test('other calls refresh the login once and retry a 401', async () => {
  const fake = replyWith(401, {});

  await expect(savePushToken('ExponentPushToken[phone]')).rejects.toMatchObject({ status: 401 });

  expect(fake).toHaveBeenCalledTimes(2);
  expect(jest.mocked(getIdToken).mock.calls).toEqual([[false], [true]]);
});

const planGenerationBody = {
  profile: { age: 34, sex: 'female' as const },
  background: { ability: 'new' as const, runsPerWeekNow: 2, injuries: ['knee' as const] },
  goal: {
    type: '5k' as const,
    runDays: 4,
    strengthDays: 0,
    progression: 'habit' as const,
    maxRunMin: 45,
    targetDate: '2027-03-07',
    startDate: '2026-12-23',
    strengthSessionMinutes: 30,
    strengthGoal: 'tone' as const,
  },
};

// Pause, Resume and Build my plan reach the real plan with her login, and return the server's reply as is.
test.each([
  ['pausePlan', () => pausePlan('2weeks'), '/plan/pause', 'POST', { duration: '2weeks' }],
  ['resumePlan', () => resumePlan(), '/plan/resume', 'POST', undefined],
  ['startPlanGeneration', () => startPlanGeneration(planGenerationBody), '/plan/generate', 'POST', planGenerationBody],
  ['fetchPlanGeneration', () => fetchPlanGeneration(), '/plan/generate', undefined, undefined],
  ['fetchGoalDateEstimate', () => fetchGoalDateEstimate(planGenerationBody), '/plan/estimate', 'POST', planGenerationBody],
  // [A6] The check-in screen's three calls.
  ['startCheckIn', () => startCheckIn('injury'), '/check-in', 'POST', { reason: 'injury' }],
  ['dismissCheckIn', () => dismissCheckIn(), '/check-in/dismiss', 'POST', undefined],
  ['fetchCheckIn', () => fetchCheckIn(), '/check-in', undefined, undefined],
  // [A5] Mark done on Today's strength card.
  ['markStrengthDone', () => markStrengthDone('legs-1'), '/workouts/legs-1/done', 'POST', undefined],
  // Plan's pace change and its progress.
  ['changePlanPace', () => changePlanPace('habit', null), '/plan/pace', 'POST', { progression: 'habit', maxRunMin: null }],
  ['fetchPaceChange', () => fetchPaceChange(), '/plan/pace', undefined, undefined],
  // Plan's Add strength sheet saves the days a week, the session length and her goal together.
  ['setStrengthDays', () => setStrengthDays(2, 20, 'tone'), '/plan/strength-days', 'POST',
    { strengthDays: 2, sessionMinutes: 20, strengthGoal: 'tone' }],
  // Plan's Strength goal sheet: the server refuses leg days with any goal but tone.
  ['setStrengthGoal to tone', () => setStrengthGoal('tone'), '/plan/strength-goal', 'POST',
    { strengthGoal: 'tone', addLegDays: true }],
  ['setStrengthGoal to running', () => setStrengthGoal('running'), '/plan/strength-goal', 'POST',
    { strengthGoal: 'running', addLegDays: false }],
])('%s calls the plan with her login and returns the reply', async (_name, call, path, method, body) => {
  const reply = { status: 'active', today: '2026-11-30', resumedFrom: '2026-12-01' };
  const fake = replyWith(200, reply);

  await expect(call()).resolves.toEqual(reply);

  const [url, init] = fake.mock.calls[0];
  expect(url).toBe(`https://api.test${path}`);
  expect(init.method).toBe(method);
  expect(init.headers).toMatchObject({ Authorization: 'Bearer id-token' });
  expect(init.body ? JSON.parse(init.body) : undefined).toEqual(body);
});

// A refused build says why (a plan exists vs. one already running); a non-JSON error body still rejects cleanly.
test.each([
  ['a 409 plan exists', 409, () => replyWith(409, { error: 'plan exists' }), 'plan exists'],
  ['a 409 already building', 409, () => replyWith(409, { error: 'already building' }), 'already building'],
  ['a non-JSON 500', 500, () => replyWithoutJson(500), undefined],
])('a build start refused with %s rejects with its status and code', async (_kind, status, reply, code) => {
  reply();

  const error = await startPlanGeneration(planGenerationBody).catch((e: unknown) => e);

  expect(error).toBeInstanceOf(ServerError);
  expect(error).toMatchObject({ status });
  expect((error as ServerError).code).toBe(code);
});

// [Q1] /me's refusals as the server sends them: only a 403 or the exact 409 'profile conflict' end the login.
test.each([
  ['a 409 profile conflict', 409, { error: 'profile conflict' }, PROFILE_CONFLICT_MESSAGE, true],
  ['a 403', 403, { message: 'Forbidden' }, NOT_ALLOWED_MESSAGE, true],
  ['a 409 with another error', 409, { error: 'plan exists' }, SOMETHING_WENT_WRONG, false],
  ['a 500 saying profile conflict', 500, { error: 'profile conflict' }, SOMETHING_WENT_WRONG, false],
])('fetchMe answered with %s rejects with its own message and says whether the login is refused', async (_kind, status, body, message, refused) => {
  replyWith(status, body);

  const error = await fetchMe().catch((e: unknown) => e);

  expect(error).toBeInstanceOf(ServerError);
  expect(error).toMatchObject({ status, message });
  expect(loginRefused(error)).toBe(refused);
});

// [A7] A refused check-in names why in `code`, so the screen can say "check in again tomorrow".
test('a refused check-in rejects with the refusal code, not the generic error', async () => {
  replyWith(409, { error: "can't check in", code: 'adjusted_tonight' });

  const error = await startCheckIn('busy').catch((e: unknown) => e);

  expect(error).toMatchObject({ status: 409, code: 'adjusted_tonight' });
});

test("a move refused for the week's rules rejects with its code and rule", async () => {
  replyWith(409, { error: "breaks the week's rules", rule: 'three_in_a_row' });

  const error = await rescheduleWorkout('run-1', '2026-12-03').catch((e: unknown) => e);

  expect(error).toBeInstanceOf(ServerError);
  expect(error).toMatchObject({ status: 409, code: "breaks the week's rules", rule: 'three_in_a_row' });
});

test('a refused resume rejects with a ServerError carrying the 409', async () => {
  replyWith(409, { error: "can't resume" });

  await expect(resumePlan()).rejects.toMatchObject({ status: 409 });
  await expect(resumePlan()).rejects.toBeInstanceOf(ServerError);
});
