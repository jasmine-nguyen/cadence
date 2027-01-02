import { queryCategorySamples, requestAuthorization } from '@kingstinct/react-native-healthkit';
import { readMenstrualFlow, requestPeriodAccess } from '@/health/periodHealth';

jest.mock('@kingstinct/react-native-healthkit', () => ({
  // Apple's raw values (HKCategoryValueMenstrualFlow).
  CategoryValueMenstrualFlow: { unspecified: 1, light: 2, medium: 3, heavy: 4, none: 5 },
  requestAuthorization: jest.fn(async () => true),
  queryCategorySamples: jest.fn(async () => []),
}));
const mockAuthorize = jest.mocked(requestAuthorization);
const mockQuery = jest.mocked(queryCategorySamples);

beforeEach(() => jest.clearAllMocks());

// [A1] iOS is asked for menstrual flow only, read only: nothing else from Health, nothing written.
test('connecting asks iOS to read menstrual flow and nothing else, and to write nothing', async () => {
  await requestPeriodAccess();

  expect(mockAuthorize.mock.calls).toEqual([[{ toRead: ['HKCategoryTypeIdentifierMenstrualFlow' as const] }]]);
});

// [A2] every entry since the day asked for, mapped to her local day, the flow and her cycle-start mark.
test('the flow read returns every entry since the day asked, as her local day, flow and cycle-start mark', async () => {
  const since = new Date(2025, 10, 15);
  mockQuery.mockResolvedValueOnce([
    { startDate: new Date(2026, 11, 1, 0, 0), value: 3, metadata: { HKMenstrualCycleStart: true } },
    { startDate: new Date(2026, 11, 2, 23, 30), value: 4, metadata: { HKMenstrualCycleStart: false } },
    { startDate: new Date(2026, 11, 3, 8, 0), value: 5, metadata: {} },
    { startDate: new Date(2026, 11, 4, 8, 0), value: 1 },
    { startDate: new Date(2026, 11, 5, 8, 0), value: 2 },
  ] as unknown as Awaited<ReturnType<typeof queryCategorySamples>>);

  const samples = await readMenstrualFlow(since);

  expect(mockQuery).toHaveBeenCalledTimes(1);
  const [type, options] = mockQuery.mock.calls[0];
  expect(type).toBe('HKCategoryTypeIdentifierMenstrualFlow');
  expect(options.filter?.date).toEqual({ startDate: since });
  expect(options.limit).toBeLessThanOrEqual(0); // all of them: a cut list would read as starts deleted in Health
  expect(samples).toEqual([
    { day: '2026-12-01', flow: 'medium', cycleStart: true },
    { day: '2026-12-02', flow: 'heavy', cycleStart: false },
    { day: '2026-12-03', flow: 'none', cycleStart: false },
    { day: '2026-12-04', flow: 'unspecified', cycleStart: false },
    { day: '2026-12-05', flow: 'light', cycleStart: false },
  ]);
});
