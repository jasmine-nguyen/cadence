import { heartRateCheck, heartRateValues } from '@/state/heartRate';

// The two boxes as typed → the hint under them and what's saved (undefined: nothing, while the hint shows).
test.each<[string, string, string | null, ReturnType<typeof heartRateValues>]>([
  ['', '', null, null],
  ['  ', ' ', null, null],
  ['153', '169', null, { lthrBpm: 153, maxHrBpm: 169 }],
  [' 100 ', '230', null, { lthrBpm: 100, maxHrBpm: 230 }],
  ['220', '221', null, { lthrBpm: 220, maxHrBpm: 221 }],
  ['119', '120', null, { lthrBpm: 119, maxHrBpm: 120 }],
  ['153', '', 'Enter both, or leave both empty', undefined],
  ['', '169', 'Enter both, or leave both empty', undefined],
  ['99', '169', 'Enter a threshold from 100 to 220', undefined],
  ['221', '229', 'Enter a threshold from 100 to 220', undefined],
  ['153', '119', 'Enter a max from 120 to 230', undefined],
  ['153', '231', 'Enter a max from 120 to 230', undefined],
  ['169', '169', 'Threshold must be below max', undefined],
  ['170', '169', 'Threshold must be below max', undefined],
  ['150.5', '169', 'Enter a whole number', undefined],
  ['153', '169,0', 'Enter a whole number', undefined],
  ['abc', '', 'Enter a whole number', undefined],
  ['١٥٣', '169', 'Enter a whole number', undefined],
])('threshold %p, max %p', (lthr, maxHr, problem, values) => {
  expect(heartRateCheck(lthr, maxHr)?.message ?? null).toBe(problem);
  expect(heartRateValues(lthr, maxHr)).toEqual(values);
});
