/**
 * Editorial Studio Design Tokens (docs/APP_SPEC.md Section 9.1).
 * Never invent conflicting color hexes.
 */

export type ThemeMode = 'light' | 'dark';

export interface ThemeColors {
  canvas: string;
  surface: string;
  primaryInk: string;
  mutedInk: string;
  brandAccent: string;
  activeLineFill: string;
  border: string;
  chipBg: string;
  overlayBg: string;
  characterAccents: readonly [string, string, string, string, string, string];
  success: string;
  danger: string;
}

export const LIGHT_COLORS: ThemeColors = {
  canvas: '#F8F6F1',
  surface: '#FFFFFF',
  primaryInk: '#18181B',
  mutedInk: '#6B6D76',
  brandAccent: '#C85A32',
  activeLineFill: '#F2E8DF',
  border: 'rgba(24, 24, 27, 0.08)',
  chipBg: 'rgba(24, 24, 27, 0.05)',
  overlayBg: 'rgba(24, 24, 27, 0.4)',
  // 6 muted literary tones: Slate Blue, Sage, Ochre, Plum, Teal, Clay
  characterAccents: ['#4A6FA5', '#4F7D63', '#B38336', '#7D5A82', '#3D7A80', '#A65D4F'],
  success: '#4F7D63',
  danger: '#A65D4F',
};

export const DARK_COLORS: ThemeColors = {
  canvas: '#111214',
  surface: '#1B1D21',
  primaryInk: '#F4F4F5',
  mutedInk: '#8E919B',
  brandAccent: '#E07148',
  activeLineFill: '#27221E',
  border: 'rgba(244, 244, 245, 0.10)',
  chipBg: 'rgba(244, 244, 245, 0.08)',
  overlayBg: 'rgba(0, 0, 0, 0.65)',
  // +15% lightness variants for Night Ink contrast
  characterAccents: ['#6E91C2', '#6CA384', '#CFA35B', '#9D7BA2', '#5C9EA5', '#C27E71'],
  success: '#6CA384',
  danger: '#C27E71',
};

export function getCharacterAccent(colors: ThemeColors, accentColorIdx: number): string {
  const safeIdx = Math.abs(accentColorIdx) % colors.characterAccents.length;
  return colors.characterAccents[safeIdx] ?? colors.characterAccents[0];
}
