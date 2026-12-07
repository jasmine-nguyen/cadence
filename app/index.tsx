import { useEffect } from 'react';
import { Redirect } from 'expo-router';
import { Screen } from '@/components';
import { restoreSession } from '@/auth/session';
import { useStore } from '@/state/store';

/** App entry: a stored login goes straight to Today, otherwise to Login. */
export default function Index() {
  const { auth, setAuth, checkAccount } = useStore();

  useEffect(() => {
    if (auth.status !== 'checking') return;
    restoreSession()
      .then((session) => {
        if (!session) return setAuth({ status: 'signedOut', email: '' });
        setAuth({ status: 'signedIn', email: session.email });
        // Offline at start: keep trying, or her settings stay defaults all session.
        void checkAccount({ untilOnline: true });
      })
      .catch(() => setAuth({ status: 'signedOut', email: '' }));
  }, [auth.status, setAuth, checkAccount]);

  // The plain background while checking, so Login never flashes.
  if (auth.status === 'checking') return <Screen>{null}</Screen>;
  return <Redirect href={auth.status === 'signedIn' ? '/(tabs)' : '/login'} />;
}
