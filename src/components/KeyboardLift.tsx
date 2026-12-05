import React from 'react';
import { KeyboardAvoidingView, Platform, StyleProp, ViewStyle } from 'react-native';

interface KeyboardLiftProps {
  children: React.ReactNode;
  style?: StyleProp<ViewStyle>;
  /**
   * Points of the bottom allowed to sit behind the open keyboard. A sheet passes the home-bar inset
   * its own padding adds, so its button isn't left floating that far above the keyboard.
   */
  hiddenBehindKeyboard?: number;
}

/** Fills its parent and shrinks from the bottom while the keyboard is open, so what sits last stays above it. */
export function KeyboardLift({ children, style, hiddenBehindKeyboard = 0 }: KeyboardLiftProps) {
  return (
    <KeyboardAvoidingView
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      keyboardVerticalOffset={-hiddenBehindKeyboard}
      style={[{ flex: 1 }, style]}
    >
      {children}
    </KeyboardAvoidingView>
  );
}
