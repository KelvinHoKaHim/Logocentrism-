import React, { createContext, useContext, useMemo, useState } from 'react';
import { useColorScheme } from 'react-native';

import { DARK_COLORS, LIGHT_COLORS, type ThemeColors, type ThemeMode } from './tokens';
import { DEFAULT_READER_FONT_SIZE, type ReaderFontStyle } from './typography';

interface ThemeContextValue {
  mode: ThemeMode;
  colors: ThemeColors;
  isDark: boolean;
  readerFontStyle: ReaderFontStyle;
  readerFontSize: number;
  setModeOverride: (mode: ThemeMode | null) => void;
  toggleTheme: () => void;
  setReaderFontStyle: (style: ReaderFontStyle) => void;
  setReaderFontSize: (size: number) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const systemScheme = useColorScheme();
  const [modeOverride, setModeOverride] = useState<ThemeMode | null>(null);
  const [readerFontStyle, setReaderFontStyle] = useState<ReaderFontStyle>('serif');
  const [readerFontSize, setReaderFontSize] = useState<number>(DEFAULT_READER_FONT_SIZE);

  const mode: ThemeMode = modeOverride ?? (systemScheme === 'dark' ? 'dark' : 'light');
  const colors = mode === 'dark' ? DARK_COLORS : LIGHT_COLORS;

  const value = useMemo<ThemeContextValue>(
    () => ({
      mode,
      colors,
      isDark: mode === 'dark',
      readerFontStyle,
      readerFontSize,
      setModeOverride,
      toggleTheme: () => setModeOverride(mode === 'dark' ? 'light' : 'dark'),
      setReaderFontStyle,
      setReaderFontSize: (next: number) => setReaderFontSize(Math.min(24, Math.max(15, next))),
    }),
    [mode, colors, readerFontStyle, readerFontSize],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) {
    throw new Error('useTheme must be used inside ThemeProvider');
  }
  return ctx;
}
