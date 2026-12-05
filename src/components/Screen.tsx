import React, { useEffect, useImperativeHandle, useRef } from 'react';
import { Keyboard, StyleSheet, View, ViewStyle, ScrollView, ScrollViewProps, useWindowDimensions } from 'react-native';
import { SafeAreaView, Edge, useSafeAreaInsets } from 'react-native-safe-area-context';
import { breakpoints, centredColumn, colors, contentWidth } from '@/theme';

/**
 * Keeps a screen's top block (header, title, close button) clear of the right-hand safe area.
 * On the iPhone Duo's outer screen the clock and Wi-Fi badge floats there, over the top of the
 * screen, and a tap on it opens Control Center. Other iPhones have none in portrait: nothing moves.
 */
export function useTopRightClearance(): ViewStyle {
  return { marginRight: useSafeAreaInsets().right };
}

// The smallest top inset of any portrait iPhone (the SE's status bar; notched phones are 44+).
const MIN_STATUS_BAR_INSET = 20;

/**
 * Top padding for a header that paints its own background up to the screen's edge: the top inset
 * plus `extra`. The iPhone Duo's outer screen reports a top inset of 0, which would put the header
 * against the edge, so the inset is never less than a status bar. Other iPhones are unchanged.
 */
export function useHeaderTopPadding(extra: number): number {
  return Math.max(useSafeAreaInsets().top, MIN_STATUS_BAR_INSET) + extra;
}

/**
 * True on a wide window: the iPhone Duo's inner screen (landscape). Switch styles on it, never
 * which components render or their keys, so folding and unfolding keeps typed text and place.
 */
export function useWideScreen(): boolean {
  return useWindowDimensions().width >= breakpoints.wide;
}

interface ScreenProps {
  children: React.ReactNode;
  /** Background token (defaults to screen `bg`). */
  background?: keyof typeof colors;
  edges?: readonly Edge[];
  style?: ViewStyle;
}

/**
 * Full-bleed screen container that respects safe areas (status bar + home
 * indicator). Header bars that draw their own background pass `edges` without
 * `top` and paint the notch area themselves.
 */
export function Screen({ children, background = 'bg', edges = ['top', 'bottom'], style }: ScreenProps) {
  return (
    <SafeAreaView style={[styles.root, { backgroundColor: colors[background] }, style]} edges={edges}>
      {/* Capped wider than any portrait iPhone: only the Duo's inner screen sees a centred column. */}
      <View style={[styles.column, centredColumn(contentWidth.form)]}>{children}</View>
    </SafeAreaView>
  );
}

interface ScreenScrollProps extends ScrollViewProps {
  children: React.ReactNode;
  ref?: React.Ref<React.ComponentRef<typeof ScrollView>>;
  /** Scroll to the end when the keyboard opens: for a form whose main button is its last item (Login). */
  keepEndAboveKeyboard?: boolean;
  /** Centre the contents while they fit, scroll once they don't (a short screen): Generating, Logged. */
  centered?: boolean;
}

/**
 * Scrollable body with sensible defaults for these screens. It makes room for the keyboard so a
 * focused field isn't hidden under it (a caller can turn that off).
 */
export function ScreenScroll({
  children,
  contentContainerStyle,
  ref,
  keepEndAboveKeyboard,
  centered,
  ...rest
}: ScreenScrollProps) {
  const scrollRef = useRef<React.ComponentRef<typeof ScrollView>>(null);
  useImperativeHandle(ref, () => scrollRef.current!);

  useEffect(() => {
    if (!keepEndAboveKeyboard) return;
    const sub = Keyboard.addListener('keyboardDidShow', () => scrollRef.current?.scrollToEnd());
    return () => sub.remove();
  }, [keepEndAboveKeyboard]);

  return (
    <ScrollView
      ref={scrollRef}
      showsVerticalScrollIndicator={false}
      keyboardShouldPersistTaps="handled"
      automaticallyAdjustKeyboardInsets
      contentContainerStyle={centered ? [styles.centered, contentContainerStyle] : contentContainerStyle}
      {...rest}
    >
      {children}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
  },
  column: { flex: 1 },
  // flexGrow, not flex: 1, so taller contents still scroll.
  centered: { flexGrow: 1, justifyContent: 'center' },
});
