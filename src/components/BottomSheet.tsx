import React, { useEffect, useRef } from 'react';
import { Modal, View, Pressable, Animated, StyleSheet, StyleProp, ViewStyle, useWindowDimensions } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { centredColumn, colors, contentWidth, radius as radii, shadows, spacing } from '@/theme';
import { KeyboardLift } from './KeyboardLift';
import { ScreenScroll } from './Screen';

/** Room kept between the status area (the outer screen's floating time badge, the notch) and a full-height sheet. */
const SHEET_TOP_GAP = 24;

interface SheetFrameProps {
  /** A tap on the dimmed backdrop. */
  onDismiss: () => void;
  /** The backdrop's fade (BottomSheet's); fully dimmed without one. */
  backdropOpacity?: Animated.Value;
  /** Extra panel style, e.g. BottomSheet's slide-up transform. */
  panelStyle?: Animated.WithAnimatedValue<StyleProp<ViewStyle>>;
  children: React.ReactNode;
}

/**
 * A bottom sheet's layout inside BottomSheet's Modal: the rounded panel at the bottom, above the
 * keyboard, stopping below the status area, centred and width-capped on a wide screen. Contents
 * that don't fit (a short screen, the keyboard open) scroll; contents that fit draw as before.
 */
function SheetFrame({ onDismiss, backdropOpacity, panelStyle, children }: SheetFrameProps) {
  const insets = useSafeAreaInsets();
  return (
    // Lifts the panel above the keyboard (Shoes' fields); the backdrop still fills the screen.
    <KeyboardLift
      style={[styles.root, { paddingTop: insets.top + SHEET_TOP_GAP }]}
      hiddenBehindKeyboard={insets.bottom}
    >
      <Animated.View style={[StyleSheet.absoluteFill, styles.backdrop, { opacity: backdropOpacity ?? 1 }]}>
        <Pressable style={StyleSheet.absoluteFill} onPress={onDismiss} accessibilityLabel="Dismiss" />
      </Animated.View>
      <Animated.View style={[styles.sheet, shadows.sheet, { paddingBottom: insets.bottom + 22 }, panelStyle]}>
        <View style={styles.handle} />
        {/* KeyboardLift already makes room: the scroll's own keyboard insets would double the gap. */}
        <ScreenScroll style={styles.body} bounces={false} automaticallyAdjustKeyboardInsets={false}>
          {children}
        </ScreenScroll>
      </Animated.View>
    </KeyboardLift>
  );
}

interface BottomSheetProps {
  visible: boolean;
  onDismiss: () => void;
  /** Once a closing sheet has slid away: a route that is only this sheet leaves then (How did it feel). */
  onClosed?: () => void;
  children: React.ReactNode;
}

/**
 * Lightweight bottom-sheet primitive: a dimmed backdrop that fades in and a
 * rounded panel that slides up from the bottom. Swappable for
 * `@gorhom/bottom-sheet` later without changing call sites.
 */
export function BottomSheet({ visible, onDismiss, onClosed, children }: BottomSheetProps) {
  const { height } = useWindowDimensions();
  const translateY = useRef(new Animated.Value(height)).current;
  const backdrop = useRef(new Animated.Value(0)).current;
  // Keep the Modal mounted through the exit animation.
  const [mounted, setMounted] = React.useState(visible);

  useEffect(() => {
    if (visible) {
      setMounted(true);
      Animated.parallel([
        Animated.timing(backdrop, { toValue: 1, duration: 200, useNativeDriver: true }),
        Animated.spring(translateY, {
          toValue: 0,
          useNativeDriver: true,
          damping: 24,
          stiffness: 260,
          mass: 0.9,
        }),
      ]).start();
    } else if (mounted) {
      Animated.parallel([
        Animated.timing(backdrop, { toValue: 0, duration: 180, useNativeDriver: true }),
        Animated.timing(translateY, { toValue: height, duration: 220, useNativeDriver: true }),
      ]).start(({ finished }) => {
        if (!finished) return;
        setMounted(false);
        onClosed?.();
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible]);

  if (!mounted) return null;

  return (
    <Modal transparent visible={mounted} onRequestClose={onDismiss} animationType="none">
      <SheetFrame onDismiss={onDismiss} backdropOpacity={backdrop} panelStyle={{ transform: [{ translateY }] }}>
        {children}
      </SheetFrame>
    </Modal>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, justifyContent: 'flex-end' },
  backdrop: { backgroundColor: 'rgba(26,27,38,0.6)' },
  sheet: {
    backgroundColor: colors.bgElevated,
    borderTopLeftRadius: radii.sheet,
    borderTopRightRadius: radii.sheet,
    paddingHorizontal: 24,
    paddingTop: 12,
    // Shrinks to the room left under the status area and above the keyboard; the body then scrolls.
    flexShrink: 1,
    // Full width on a phone; a centred panel on the Duo's inner screen.
    ...centredColumn(contentWidth.sheet),
  },
  handle: {
    width: 40,
    height: 5,
    borderRadius: 3,
    backgroundColor: '#3a3c52',
    alignSelf: 'center',
    marginBottom: spacing.xl + 2,
  },
  // Its contents' height when they fit, less when the panel has to shrink.
  body: { flexGrow: 0, flexShrink: 1 },
});
