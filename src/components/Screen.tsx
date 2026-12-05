import React, { useEffect, useImperativeHandle, useRef } from 'react';
import { Keyboard, StyleSheet, ViewStyle, ScrollView, ScrollViewProps } from 'react-native';
import { SafeAreaView, Edge, useSafeAreaInsets } from 'react-native-safe-area-context';
import { colors } from '@/theme';

/**
 * Keeps a screen's top block (header, title, close button) clear of the right-hand safe area.
 * On the iPhone Duo's outer screen the clock and Wi-Fi badge floats there, over the top of the
 * screen, and a tap on it opens Control Center. Other iPhones have none in portrait: nothing moves.
 */
export function useTopRightClearance(): ViewStyle {
  return { marginRight: useSafeAreaInsets().right };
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
      {children}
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
  // flexGrow, not flex: 1, so taller contents still scroll.
  centered: { flexGrow: 1, justifyContent: 'center' },
});
