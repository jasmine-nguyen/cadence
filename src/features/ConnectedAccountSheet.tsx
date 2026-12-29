import React, { useEffect, useRef, useState } from 'react';
import { StyleSheet } from 'react-native';
import { BottomSheet, Button, FieldLabel, SegmentedControl, SheetDismiss, SheetHeader, Text, TextField } from '@/components';
import { CheckDisc, Dumbbell, Watch } from '@/components/icons';
import { loginRefused, saveAccount, type AccountService } from '@/api/server';
import { accountErrorMessage, SERVICE_NAMES, SERVICE_REGIONS } from '@/features/connectedAccounts';
import { useStore } from '@/state/store';
import { alpha, colors } from '@/theme';

// The server's limits (backend/app_api.py `put_account`): it refuses anything past them.
const EMAIL_MAX_CHARS = 254;
const PASSWORD_MAX_CHARS = 128;

interface ConnectedAccountSheetProps {
  /** The service whose login she's connecting or replacing; null closes the sheet. */
  service: AccountService | null;
  connected: boolean;
  onDismiss: () => void;
  /** After the server signed in with the login and saved it; the sheet stays open to say so. */
  onSaved: () => void;
}

/**
 * Connect (or replace) her COROS or Speediance login. Check and save waits while the server tries a real sign-in (up to
 * about 15 s), then says "Connection verified", or what went wrong. The login is never shown again once saved.
 */
export function ConnectedAccountSheet({ service, connected, onDismiss, onSaved }: ConnectedAccountSheetProps) {
  const { signOut } = useStore();
  const lastService = useRef<AccountService>('coros');
  if (service) lastService.current = service;
  const shown = lastService.current; // keeps the sheet's content while it slides away
  const name = SERVICE_NAMES[shown];
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [region, setRegion] = useState(SERVICE_REGIONS[shown][0]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [verified, setVerified] = useState(false);
  // State updates land a render later: a second tap in the same frame would start a second save.
  const saving = useRef(false);
  // Counts openings: a check that answers after she closed the sheet never shows its result on the next one.
  const opening = useRef(0);

  // A fresh form each time it opens: nothing typed is kept.
  useEffect(() => {
    setEmail('');
    setPassword('');
    setRegion(SERVICE_REGIONS[shown][0]);
    setError(null);
    opening.current += 1;
    if (service) setVerified(false); // a closing sheet keeps its message until it's gone
  }, [service, shown]);

  const canSave = email.trim() !== '' && password !== '' && !busy;

  const save = async () => {
    if (saving.current) return;
    saving.current = true;
    const startedIn = opening.current;
    setBusy(true);
    setError(null);
    try {
      await saveAccount(shown, { email: email.trim(), password, region });
      onSaved();
      if (opening.current === startedIn) {
        setPassword('');
        setVerified(true);
      }
    } catch (e) {
      if (loginRefused(e)) {
        await signOut();
        return;
      }
      if (opening.current === startedIn) setError(accountErrorMessage(shown, e));
    } finally {
      saving.current = false;
      setBusy(false);
    }
  };

  if (verified) {
    return (
      <BottomSheet visible={service !== null} onDismiss={onDismiss}>
        <SheetHeader
          icon={<CheckDisc size={28} />}
          tileColor={alpha.greenFill}
          title="Connection verified"
          copy={`Cadence signed in to ${name} and saved your login.`}
        />
        <Button label="Done" onPress={onDismiss} style={styles.cta} />
      </BottomSheet>
    );
  }

  return (
    <BottomSheet visible={service !== null} onDismiss={onDismiss}>
      <SheetHeader
        icon={
          shown === 'coros' ? (
            <Watch size={24} color={colors.accentCyan} strokeWidth={1.8} />
          ) : (
            <Dumbbell size={24} color={colors.accentCyan} strokeWidth={1.8} />
          )
        }
        tileColor={alpha.cyanTile}
        title={`${connected ? 'Replace' : 'Connect'} ${name}`}
        copy={`Cadence signs in to ${name} to check it works before saving. It's stored encrypted and never shown again.`}
      />

      <TextField
        label="Email"
        value={email}
        onChangeText={setEmail}
        keyboardType="email-address"
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="off"
        maxLength={EMAIL_MAX_CHARS}
        style={styles.field}
      />
      <TextField
        label="Password"
        secure
        value={password}
        onChangeText={setPassword}
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="off"
        maxLength={PASSWORD_MAX_CHARS}
        style={styles.field}
      />
      <FieldLabel label="Region" />
      <SegmentedControl
        options={SERVICE_REGIONS[shown].map((r) => ({ value: r, label: r === r.toLowerCase() ? r.toUpperCase() : r }))}
        value={region}
        onChange={setRegion}
      />
      {shown === 'coros' && (
        <Text variant="meta" color="textSecondary" style={styles.regionNote}>
          Choose the region you signed up to COROS with.
        </Text>
      )}

      {error && (
        <Text variant="bodySmall" color="red" style={styles.error}>
          {error}
        </Text>
      )}

      <Button label="Check and save" onPress={() => void save()} loading={busy} disabled={!canSave} style={styles.cta} />
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  field: { marginBottom: 16 },
  regionNote: { marginTop: 10 },
  error: { marginTop: 14 },
  cta: { marginTop: 18, marginBottom: 4 },
});
