import React from 'react';
import { ScrollViewProps, View } from 'react-native';
import { ScreenScroll } from './Screen';
import { KeyboardLift } from './KeyboardLift';

interface FooterScreenProps {
  header?: React.ReactNode;
  footer: React.ReactNode;
  children: React.ReactNode;
  contentContainerStyle?: ScrollViewProps['contentContainerStyle'];
}

/**
 * A scrolling body with a footer (the main button) under it. While the keyboard is open the body
 * shrinks and the footer sits just above the keyboard. Goes inside the caller's `Screen`.
 */
export function FooterScreen({ header, footer, children, contentContainerStyle }: FooterScreenProps) {
  return (
    <KeyboardLift>
      {header}
      {/* KeyboardLift already makes room: the scroll's own keyboard insets would double the gap. */}
      <ScreenScroll style={{ flex: 1 }} contentContainerStyle={contentContainerStyle} automaticallyAdjustKeyboardInsets={false}>
        {children}
      </ScreenScroll>
      <View>{footer}</View>
    </KeyboardLift>
  );
}
