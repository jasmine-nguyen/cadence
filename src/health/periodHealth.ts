import {
  CategoryValueMenstrualFlow,
  queryCategorySamples,
  requestAuthorization,
} from '@kingstinct/react-native-healthkit';
import { isoDate } from '@/state/dates';

// The only file that talks to Apple Health. Cadence reads menstrual flow and nothing else, and never writes.
const MENSTRUAL_FLOW = 'HKCategoryTypeIdentifierMenstrualFlow';

/** One menstrual-flow entry from Health: her local day, the flow, and whether she marked it as a cycle's first day. */
export interface MenstrualFlowSample {
  /** ISO local date. */
  day: string;
  flow: 'none' | 'unspecified' | 'light' | 'medium' | 'heavy';
  cycleStart: boolean;
}

const FLOWS: Record<CategoryValueMenstrualFlow, MenstrualFlowSample['flow']> = {
  [CategoryValueMenstrualFlow.unspecified]: 'unspecified',
  [CategoryValueMenstrualFlow.light]: 'light',
  [CategoryValueMenstrualFlow.medium]: 'medium',
  [CategoryValueMenstrualFlow.heavy]: 'heavy',
  [CategoryValueMenstrualFlow.none]: 'none',
};

/**
 * Asks iOS to read menstrual flow (iOS shows its sheet only the first time). iOS never says whether reading was
 * allowed: a refusal just reads as no entries.
 */
export async function requestPeriodAccess(): Promise<void> {
  await requestAuthorization({ toRead: [MENSTRUAL_FLOW] });
}

/** Her menstrual-flow entries since `since`, in whatever order Health returns them. Health data: never log them. */
export async function readMenstrualFlow(since: Date): Promise<MenstrualFlowSample[]> {
  const samples = await queryCategorySamples(MENSTRUAL_FLOW, { limit: 0, filter: { date: { startDate: since } } });
  return samples.map((sample) => ({
    day: isoDate(sample.startDate),
    flow: FLOWS[sample.value] ?? 'unspecified',
    cycleStart: sample.metadata?.HKMenstrualCycleStart === true,
  }));
}
