import Constants from 'expo-constants';

/** The server address and login service IDs, from `app.json` `extra.cadence` (none is secret). */
const raw = (Constants.expoConfig?.extra?.cadence ?? {}) as Partial<
  Record<'apiUrl' | 'userPoolId' | 'userPoolClientId', string>
>;

const userPoolId = raw.userPoolId ?? '';

export const cadenceConfig = {
  apiUrl: (raw.apiUrl ?? '').replace(/\/+$/, ''),
  userPoolId,
  userPoolClientId: raw.userPoolClientId ?? '',
  /** The pool id starts with its region, e.g. `ap-southeast-2_abc`. */
  region: userPoolId.split('_')[0] ?? '',
};

export function isConfigured(): boolean {
  return Boolean(cadenceConfig.apiUrl && cadenceConfig.userPoolId && cadenceConfig.userPoolClientId);
}
