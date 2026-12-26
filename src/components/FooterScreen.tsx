import React, { useEffect, useRef, useState } from 'react';
import { Keyboard, Pressable, ScrollView, ScrollViewProps, StyleSheet, TextInput, View } from 'react-native';
import { ScreenScroll } from './Screen';
import { KeyboardLift } from './KeyboardLift';
import { Text } from './Text';
import { ChevronDown } from './icons';
import { colors, radius } from '@/theme';

interface FooterScreenProps {
  header?: React.ReactNode;
  footer: React.ReactNode;
  children: React.ReactNode;
  contentContainerStyle?: ScrollViewProps['contentContainerStyle'];
  /** Show a "More below" button over the body's end while it has more to scroll to. */
  moreBelowHint?: boolean;
}

/**
 * Space below the focused typing line once it's scrolled into view: covers a text box's own
 * padding and border under that line (16pt in TextField) plus a 12pt gap above the footer.
 */
const FIELD_GAP = 28;

/** Less than this left to scroll (the body's own bottom padding) hides nothing worth a hint. */
const MORE_BELOW_MIN = 32;

/**
 * A scrolling body with a footer (the main button) under it. While the keyboard is open the body
 * shrinks, the footer sits just above the keyboard, and the focused field is scrolled up clear of
 * the footer. With `moreBelowHint`, a "More below" button shows until she's near the end.
 * Goes inside the caller's `Screen`.
 */
export function FooterScreen({ header, footer, children, contentContainerStyle, moreBelowHint }: FooterScreenProps) {
  const scrollRef = useRef<React.ComponentRef<typeof ScrollView>>(null);
  const footerRef = useRef<React.ComponentRef<typeof View>>(null);
  const scrollY = useRef(0);
  const bodyHeight = useRef(0);
  const contentHeight = useRef(0);
  const [moreBelow, setMoreBelow] = useState(false);
  // Until both heights are measured nothing counts as hidden.
  const checkMoreBelow = () => {
    if (!moreBelowHint) return;
    const hidden = contentHeight.current - bodyHeight.current - scrollY.current;
    setMoreBelow(bodyHeight.current > 0 && hidden > MORE_BELOW_MIN);
  };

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
          checkMoreBelow();
        }}
        onLayout={(e) => {
          bodyHeight.current = e.nativeEvent.layout.height;
          checkMoreBelow();
        }}
        onContentSizeChange={(_width, height) => {
          contentHeight.current = height;
          checkMoreBelow();
        }}
      >
        {children}
      </ScreenScroll>
      {moreBelow ? (
        // No height of its own: it floats over the body's last lines, so showing it never moves the page.
        <View style={styles.moreAnchor} pointerEvents="box-none">
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="More below"
            hitSlop={8}
            onPress={() => scrollRef.current?.scrollTo({ y: scrollY.current + bodyHeight.current * 0.8 })}
            style={styles.more}
          >
            <Text variant="meta" weight="600">
              More below
            </Text>
            <ChevronDown size={16} color={colors.text} strokeWidth={2} />
          </Pressable>
        </View>
      ) : null}
      <View ref={footerRef} collapsable={false}>
        {footer}
      </View>
    </KeyboardLift>
  );
}

const styles = StyleSheet.create({
  moreAnchor: { height: 0, alignItems: 'center', zIndex: 1 },
  more: {
    position: 'absolute',
    bottom: 10,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingVertical: 8,
    paddingHorizontal: 14,
    borderRadius: radius.pill,
    borderWidth: 1,
    borderColor: colors.stroke,
    backgroundColor: colors.cardInset,
  },
});
