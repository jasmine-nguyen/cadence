import React, { useEffect, useRef } from 'react';
import { Keyboard, ScrollView, ScrollViewProps, TextInput, View } from 'react-native';
import { ScreenScroll } from './Screen';
import { KeyboardLift } from './KeyboardLift';

interface FooterScreenProps {
  header?: React.ReactNode;
  footer: React.ReactNode;
  children: React.ReactNode;
  contentContainerStyle?: ScrollViewProps['contentContainerStyle'];
}

/**
 * Space below the focused typing line once it's scrolled into view: covers a text box's own
 * padding and border under that line (16pt in TextField) plus a 12pt gap above the footer.
 */
const FIELD_GAP = 28;

/**
 * A scrolling body with a footer (the main button) under it. While the keyboard is open the body
 * shrinks, the footer sits just above the keyboard, and the focused field is scrolled up clear of
 * the footer. Goes inside the caller's `Screen`.
 */
export function FooterScreen({ header, footer, children, contentContainerStyle }: FooterScreenProps) {
  const scrollRef = useRef<React.ComponentRef<typeof ScrollView>>(null);
  const footerRef = useRef<React.ComponentRef<typeof View>>(null);
  const scrollY = useRef(0);

  // Fires again when the focus moves to a field with another keyboard (code pad → New password).
  useEffect(() => {
    const sub = Keyboard.addListener('keyboardDidShow', () => {
      const input = TextInput.State.currentlyFocusedInput();
      if (!input || !footerRef.current) return;
      footerRef.current.measureInWindow((_x, footerTop) => {
        input.measureInWindow((_ix, inputTop, _w, inputHeight) => {
          const hiddenBy = inputTop + inputHeight + FIELD_GAP - footerTop;
          if (hiddenBy > 0) scrollRef.current?.scrollTo({ y: scrollY.current + hiddenBy });
        });
      });
    });
    return () => sub.remove();
  }, []);

  return (
    <KeyboardLift>
      {header}
      {/* KeyboardLift already makes room: the scroll's own keyboard insets would double the gap. */}
      <ScreenScroll
        ref={scrollRef}
        style={{ flex: 1 }}
        contentContainerStyle={contentContainerStyle}
        automaticallyAdjustKeyboardInsets={false}
        scrollEventThrottle={16}
        onScroll={(e) => {
          scrollY.current = e.nativeEvent.contentOffset.y;
        }}
      >
        {children}
      </ScreenScroll>
      <View ref={footerRef} collapsable={false}>
        {footer}
      </View>
    </KeyboardLift>
  );
}
