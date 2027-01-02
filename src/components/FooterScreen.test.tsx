import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { Keyboard, KeyboardAvoidingView, ScrollView, Text, TextInput } from 'react-native';
import { FooterScreen } from '@/components/FooterScreen';
import { pressableLabelled } from '@/test-support/rendered';
import { unmountAfterTest } from '@/test-support/unmountAfterTest';

const hasTestID = (id: string) => (n: TestRenderer.ReactTestInstance) => n.props.testID === id;

// Verify's New password field scrolls while the Verify button stays outside the scroll, lifted above the keyboard.
test('the body scrolls and the footer sits after it, both inside a keyboard-avoiding view', () => {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <FooterScreen footer={<Text testID="footer">Verify</Text>}>
        <Text testID="field">New password</Text>
      </FooterScreen>,
    );
  });
  const lift = tree.root.findByType(KeyboardAvoidingView);
  const scroll = lift.findByType(ScrollView);
  expect(scroll.findAll(hasTestID('field')).length).toBeGreaterThan(0);
  expect(scroll.findAll(hasTestID('footer'))).toHaveLength(0);
  expect(lift.findAll(hasTestID('footer')).length).toBeGreaterThan(0);
  // The lift already makes room; the scroll's own keyboard insets would double the gap.
  expect(scroll.props.automaticallyAdjustKeyboardInsets).toBe(false);
});

// Jas's other bug: the strength choices sat below the fold with nothing to say the page scrolled.
test('More below shows while there is more to scroll to, scrolls down on a tap, and goes at the end', () => {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <FooterScreen moreBelowHint footer={<Text>Continue</Text>}>
        <Text>Your run goal</Text>
      </FooterScreen>,
    );
  });
  const scroll = tree.root.findByType(ScrollView);
  const scrollTo = jest.fn();
  scroll.instance.scrollTo = scrollTo;
  const hint = () => pressableLabelled(tree.root, 'More below');
  const measure = (body: number, content: number) =>
    act(() => {
      scroll.props.onLayout({ nativeEvent: { layout: { height: body } } });
      scroll.props.onContentSizeChange(300, content);
    });

  measure(500, 500);
  expect(hint()).toBeUndefined();
  measure(500, 900);
  act(() => hint().props.onPress());
  expect(scrollTo).toHaveBeenCalledWith({ y: 400 });
  act(() => scroll.props.onScroll({ nativeEvent: { contentOffset: { y: 400 } } }));
  expect(hint()).toBeUndefined();
});

// Jas's bug: on a small phone the focused field (Height, New password) sat behind the footer and keyboard.
describe('when the keyboard opens', () => {
  const FOOTER_TOP = 500;
  let keyboardDidShow: () => void;

  function renderWithFieldAt(fieldTop: number, fieldHeight = 48) {
    jest.spyOn(Keyboard, 'addListener').mockImplementation(((_event: string, handler: () => void) => {
      keyboardDidShow = handler;
      return { remove: jest.fn() };
    }) as unknown as typeof Keyboard.addListener);
    jest.spyOn(TextInput.State, 'currentlyFocusedInput').mockReturnValue({
      measureInWindow: (cb: (x: number, y: number, w: number, h: number) => void) => cb(0, fieldTop, 300, fieldHeight),
    } as unknown as ReturnType<typeof TextInput.State.currentlyFocusedInput>);
    let tree!: TestRenderer.ReactTestRenderer;
    act(() => {
      tree = TestRenderer.create(
        <FooterScreen footer={<Text>Verify</Text>}>
          <Text>New password</Text>
        </FooterScreen>,
      );
    });
    const { root } = unmountAfterTest(tree);
    const footer = root.find((n) => n.props.collapsable === false && n.instance != null);
    footer.instance.measureInWindow = (cb: (x: number, y: number) => void) => cb(0, FOOTER_TOP);
    const scroll = root.findByType(ScrollView);
    // The test setup's scroll view shares one scrollTo mock across instances: give this one its own.
    const scrollTo = jest.fn();
    scroll.instance.scrollTo = scrollTo;
    return { scroll, scrollTo };
  }

  afterEach(() => jest.restoreAllMocks());

  test('a focused field hidden behind the footer is scrolled up just clear of it', () => {
    const { scroll, scrollTo } = renderWithFieldAt(480);
    act(() => scroll.props.onScroll({ nativeEvent: { contentOffset: { y: 40 } } }));
    act(() => keyboardDidShow());
    // Field bottom 528 + 28 gap − footer top 500 = 56 more, on top of the 40 already scrolled.
    expect(scrollTo).toHaveBeenCalledWith({ y: 96 });
  });

  test('a focused field already clear of the footer leaves the scroll where it is', () => {
    const { scrollTo } = renderWithFieldAt(300);
    act(() => keyboardDidShow());
    expect(scrollTo).not.toHaveBeenCalled();
  });
});
