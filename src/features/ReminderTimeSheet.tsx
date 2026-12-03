import React from 'react';
import { PickListSheet } from '@/features/PickListSheet';
import { displayTime } from '@/state/settings';

/** 5:00 AM to 9:45 PM in 15-minute steps, as Settings shows them. */
const TIMES = Array.from({ length: (22 - 5) * 4 }, (_, i) => {
  const time = displayTime(`${5 + Math.floor(i / 4)}:${(i % 4) * 15}`);
  return { value: time, label: time };
});

interface ReminderTimeSheetProps {
  visible: boolean;
  /** The time shown now, e.g. '6:00 PM'. */
  selected: string;
  onDismiss: () => void;
  onPick: (time: string) => void;
}

/** Reminder-time bottom sheet: tap a time to save it. */
export function ReminderTimeSheet({ visible, selected, onDismiss, onPick }: ReminderTimeSheetProps) {
  return (
    <PickListSheet
      visible={visible}
      title="Reminder time"
      options={TIMES}
      selected={selected}
      onDismiss={onDismiss}
      onPick={onPick}
    />
  );
}
