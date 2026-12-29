import React, { useEffect, useRef, useState } from 'react';
import { StyleSheet } from 'react-native';
import { BottomSheet, Button, FieldLabel, SegmentedControl, SheetDismiss, SheetHeader, Text, TextField } from '@/components';
import { Dumbbell, Watch } from '@/components/icons';
import { loginRefused, saveAccount, type AccountService } from '@/api/server';
import { accountErrorMessage, SERVICE_NAMES, SERVICE_REGIONS } from '@/features/connectedAccounts';
import { useStore } from '@/state/store';
import { alpha, colors } from '@/theme';

// The server's limits (backend/app_api.py `put_account`): it refuses anything past them.
const EMAIL_MAX_CHARS = 254;
const PASSWORD_MAX_CHARS = 128;

// COROS signs in on any region but then refuses every read on the wrong one, so Save can't tell her yet.
const COROS_REGION_NOTE =
  "Choose the region you signed up to COROS with. If your runs don't reach your watch, come back and try another one.";

interface ConnectedAccountSheetProps {
  /** The service whose login she's connecting or replacing; null closes the sheet. */
  service: AccountService | null;
  connected: boolean;
  onDismiss: () => void;
  /** After the server signed in with the login and saved it. */
  onSaved: () => void;
}

/**
 * Connect (or replace) her COROS or Speediance login. Save waits while the server tries a real sign-in (up to about
 * 15 s); a failure shows here and the sheet stays open. The login is never shown again once saved.
 */
export function ConnectedAccountSheet({ service, connected, onDismiss, onSaved }: ConnectedAccountSheetProps) {
  const { signOut } = useStore();
  const shown = service ?? 'coros'; // keeps the sheet's content while it slides away
  const name = SERVICE_NAMES[shown];
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [region, setRegion] = useState(SERVICE_REGIONS[shown][0]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // State updates land a render later: a second tap in the same frame would start a second save.
  const saving = useRef(false);

  // A fresh form each time it opens: nothing typed is kept.
  useEffect(() => {
    setEmail('');
    setPassword('');
    setRegion(SERVICE_REGIONS[shown][0]);
    setError(null);
  }, [service, shown]);

  const canSave = email.trim() !== '' && password !== '' && !busy;

  const save = async () => {
    if (saving.current) return;
    saving.current = true;
    setBusy(true);
    setError(null);
    try {
      await saveAccount(shown, { email: email.trim(), password, region });
      onSaved();
    } catch (e) {
      if (loginRefused(e)) {
        await signOut();
        return;
      }
      setError(accountErrorMessage(shown, e));
    } finally {
      saving.current = false;
      setBusy(false);
    }
  };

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
          {COROS_REGION_NOTE}
        </Text>
      )}

      {error && (
        <Text variant="bodySmall" color="red" style={styles.error}>
          {error}
        </Text>
      )}

      <Button label="Save" onPress={() => void save()} loading={busy} disabled={!canSave} style={styles.cta} />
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
