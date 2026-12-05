import type { ViewStyle } from 'react-native';

/**
 * Window widths where the layout changes. Only the iPhone Duo's inner screen (951 pt, landscape)
 * is `wide`: every other iPhone runs portrait (Pro Max 440, the Duo's outer screen 466).
 */
export const breakpoints = { wide: 700 } as const;

/** Most a centred column grows to on a wide screen; wider than any portrait iPhone, so those are unchanged. */
export const contentWidth = { form: 480, sheet: 560, page: 640 } as const;

/** A column that fills the width up to `maxWidth`, then sits centred. */
export function centredColumn(maxWidth: number): ViewStyle {
  return { width: '100%', maxWidth, alignSelf: 'center' };
}

/** Spacing scale (4px base) + screen padding + radii from the handoff. */
export const spacing = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 20,
  xxl: 26,
} as const;

/** Screen horizontal padding: 26 for form screens, 20 for Today / Detail. */
export const screenPadding = {
  form: 26,
  content: 20,
} as const;

export const radius = {
  input: 14,
  listRow: 13,
  card: 16,
  cardLarge: 20,
  cardXL: 22,
  pill: 20,
  cta: 16,
  ctaFloating: 38,
  sheet: 26,
  chip: 20,
  full: 999,
} as const;

/** Home-indicator bar (135×5, radius 3). */
export const homeIndicator = {
  width: 135,
  height: 5,
  radius: 3,
} as const;

export const shadows = {
  /** Primary cyan CTA glow. */
  ctaGlow: {
    shadowColor: '#2ac3de',
    shadowOffset: { width: 0, height: 10 },
    shadowOpacity: 0.32,
    shadowRadius: 20,
    elevation: 8,
  },
  goldGlow: {
    shadowColor: '#e0af68',
    shadowOffset: { width: 0, height: 10 },
    shadowOpacity: 0.32,
    shadowRadius: 20,
    elevation: 8,
  },
  sheet: {
    shadowColor: '#000',
    shadowOffset: { width: 0, height: -20 },
    shadowOpacity: 0.5,
    shadowRadius: 30,
    elevation: 20,
  },
} as const;
