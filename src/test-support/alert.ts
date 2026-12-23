import { Alert } from 'react-native';

/** Fakes `Alert.alert`, showing nothing. Returns the spy: expect on it, then `mockRestore()` it after the test. */
export function mockAlert() {
  return jest.spyOn(Alert, 'alert').mockImplementation(() => {});
}
