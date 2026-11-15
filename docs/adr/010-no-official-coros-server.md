# 010: No official COROS server

**Status:** Accepted 2026-11-15 (Jas). Replaces the part of ADR-005 (and the
2026-10-03 decision) that said reads use COROS's official MCP server.

## Context

Cadence needs Jas's cycle phase, sleep and HRV to adjust for her period or a bad
night. COROS offers two ways in:

- **The official MCP server** (`mcp.coros.com`). Its password sign-in (OAuth +
  PKCE) worked from AWS in Sydney and kept the phone app logged in (2026-10-03).
  But every read reply is plain prose, not JSON, even after three rounds of JSON
  decoding (2026-11-14). Six reads were tried:

  | Tool | Reply length (chars) |
  | --- | --- |
  | `queryMenstruationCycles` | about 3218 |
  | `querySleepOverview` | 354 |
  | `querySleepHrv` | 284 |
  | `queryRecoveryStatus` | 97 |
  | `queryTrainingLoadAssessment` | 658 |
  | `queryDailyHealthData` | 190 |

  It has also once replied with text that read like instructions to an AI.
- **The community library `cygnusb/coros-mcp`**, already used for activities,
  daily records and the calendar. It returns structured records. Its sleep read
  needs its mobile (phone-app style) login, which logged the COROS phone app out
  (2026-10-02). It has no cycle read.

Options considered:

1. Pick the numbers out of the official server's prose, with strict checks and a
   safe fallback. Breaks whenever COROS rewords a reply, and means feeding
   untrusted text through a parser.
2. Use coros-mcp's records where it has the same data (sleep, HRV), keeping the
   official server only for cycle. Sleep still needs the mobile login; cycle
   still means parsing prose.
3. Ask COROS for a structured (JSON) version of the replies. No timeline, so
   nothing to build on now.

Tools the official server listed on 2026-11-14 (names only, kept as history):

- Activities: `queryActivityLapData`, `queryCustomActivityLapData`,
  `getActivityDetail`, `querySportRecords`, `downloadActivityFitFiles`,
  `queryActivityFitFileDownloadUrls`
- Health: `queryDailyHealthData`, `querySleepOverview`, `querySleepHrv`,
  `queryMenstruationCycles`, `queryRecoveryStatus`, `queryTrainingLoadAssessment`,
  `queryFitnessAssessmentOverview`, `queryAvgHeartRate`, `queryRestingHeartRate`,
  `queryStressLevel`, `queryHealthCheckTimeSeries`, `queryStressTimeSeries`
- Calendar and workouts: `createScheduledWorkout`, `queryScheduledWorkoutDetails`,
  `updateScheduledWorkout`, `queryTrainingSchedule`, `createSingleWorkout`,
  `queryWorkoutDetails`, `queryWorkoutLibrary`, `scheduleWorkout`,
  `updateWorkoutDetails` (no delete)
- Training plans: `createTrainingPlan`, `queryTrainingPlanDetails`,
  `queryTrainingPlanLibrary`, `updateTrainingPlan`
- Other: `queryDevices`, `queryUserInfo`, `uploadRouteFile`

## Decision

- Cadence never calls `mcp.coros.com`.
- All COROS reads and writes go through coros-mcp's web login, using structured
  records only: activities, sleep-HRV and its baseline (the single HRV source),
  resting HR, training load and its ratio, and the calendar.
- Cycle and sleep aren't read from COROS. coros-mcp's mobile login is never used.
- The official-server sign-in code and its spike mode were deleted in the same
  change; git history keeps them.

## Consequences

- Period-aware coaching relies on Jas's period edits in the app (ADR-009), not
  on COROS's cycle data.
- Sleep isn't used: the coach prompt keeps "Sleep data is not available".
- The card for one reply decoder for the official server (CAD-56) is no longer
  needed. The cycle-aware (CAD-26) and fatigue/HRV/sleep-aware (CAD-27) cards
  drop their COROS cycle and sleep inputs.
- No new read cards: nothing is left to read.
- Revisit if COROS publishes structured replies, or if coros-mcp gains a sleep
  read that works with the web login.

## Samples

### `queryMenstruationCycles`

Reconstructed from Jas's notes (2026-11-14), not raw output. Every digit and
date is hidden; the header line and phase words aren't reproduced.

```text
<fixed header line>

Date | Phase
######## | <phase>
######## | <phase>
######## | <phase>
...
```

Sleep and sleep-HRV weren't sampled: they're no longer read.
