import React, { useEffect, useRef } from 'react';
import {
  Modal,
  View,
  Pressable,
  Animated,
  PanResponder,
  GestureResponderHandlers,
  StyleSheet,
  StyleProp,
  ViewStyle,
  useWindowDimensions,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { centredColumn, colors, contentWidth, radius as radii, shadows, spacing } from '@/theme';
import { KeyboardLift } from './KeyboardLift';
import { ScreenScroll } from './Screen';

/** Room kept between the status area (the outer screen's floating time badge, the notch) and a full-height sheet. */
const SHEET_TOP_GAP = 24;

/** Letting go of the handle closes the sheet past this drag down (pt), or on a downward flick this fast (pt per ms). */
const CLOSE_DRAG_PX = 80;
const CLOSE_FLICK_SPEED = 0.5;

const PANEL_PADDING_TOP = 12;

interface SheetFrameProps {
  /** A tap on the dimmed backdrop. */
  onDismiss: () => void;
  /** The backdrop's fade (BottomSheet's); fully dimmed without one. */
  backdropOpacity?: Animated.Value;
  /** Extra panel style, e.g. BottomSheet's slide-up transform. */
  panelStyle?: Animated.WithAnimatedValue<StyleProp<ViewStyle>>;
  /** The handle's drag-to-close touches. */
  handleTouches: GestureResponderHandlers;
  children: React.ReactNode;
}

/**
 * A bottom sheet's layout inside BottomSheet's Modal: the rounded panel at the bottom, above the
 * keyboard, stopping below the status area, centred and width-capped on a wide screen. Contents
 * that don't fit (a short screen, the keyboard open) scroll; contents that fit draw as before.
 */
function SheetFrame({ onDismiss, backdropOpacity, panelStyle, handleTouches, children }: SheetFrameProps) {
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
        <View testID="sheet-handle" style={styles.handleArea} {...handleTouches}>
          <View style={styles.handle} />
        </View>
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
 * rounded panel that slides up from the bottom. Dragging its handle down closes it. Swappable for
 * `@gorhom/bottom-sheet` later without changing call sites.
 */
export function BottomSheet({ visible, onDismiss, onClosed, children }: BottomSheetProps) {
  const { height } = useWindowDimensions();
  const translateY = useRef(new Animated.Value(height)).current;
  const backdrop = useRef(new Animated.Value(0)).current;
  // Keep the Modal mounted through the exit animation.
  const [mounted, setMounted] = React.useState(visible);

  const slideOpen = () =>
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

  // The PanResponder is made once, so it reads the latest props through a ref.
  const latest = useRef({ visible, onDismiss, slideOpen });
  latest.current = { visible, onDismiss, slideOpen };
  // A closing sheet ignores the handle: moving it would cut its slide away short and leave it on screen.
  const endDrag = (close: boolean) => {
    if (!latest.current.visible) return;
    // Slides back first: closing takes over from there, and a sheet its owner keeps open isn't left half down.
    latest.current.slideOpen();
    if (close) latest.current.onDismiss();
  };
  const pan = useRef(
    PanResponder.create({
      onStartShouldSetPanResponder: () => latest.current.visible,
      onPanResponderMove: (_, { dy }) => {
        if (latest.current.visible) translateY.setValue(Math.max(0, dy));
      },
      onPanResponderRelease: (_, { dy, vy }) =>
        endDrag(dy > CLOSE_DRAG_PX || (dy > 0 && vy > CLOSE_FLICK_SPEED)),
      onPanResponderTerminate: () => endDrag(false),
    }),
  ).current;

  useEffect(() => {
    if (visible) {
      setMounted(true);
      slideOpen();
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
      <SheetFrame
        onDismiss={onDismiss}
        backdropOpacity={backdrop}
        panelStyle={{ transform: [{ translateY }] }}
        handleTouches={pan.panHandlers}
      >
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
    paddingTop: PANEL_PADDING_TOP,
    // Shrinks to the room left under the status area and above the keyboard; the body then scrolls.
    flexShrink: 1,
    // Full width on a phone; a centred panel on the Duo's inner screen.
    ...centredColumn(contentWidth.sheet),
  },
  // Full width and up to the panel's top edge, so the thin bar is easy to grab.
  handleArea: {
    marginTop: -PANEL_PADDING_TOP,
    marginHorizontal: -24,
    paddingTop: PANEL_PADDING_TOP,
    paddingBottom: spacing.xl + 2,
  },
  handle: {
    width: 40,
    height: 5,
    borderRadius: 3,
    backgroundColor: '#3a3c52',
    alignSelf: 'center',
  },
  // Its contents' height when they fit, less when the panel has to shrink.
  body: { flexGrow: 0, flexShrink: 1 },
});
