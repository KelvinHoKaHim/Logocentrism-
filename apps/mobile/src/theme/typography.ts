import { Platform, type TextStyle } from 'react-native';

export type ReaderFontStyle = 'serif' | 'sans';

export const UI_FONT_FAMILY = Platform.select({
  ios: 'System',
  android: 'Roboto',
  default: 'System',
});

export const READER_SERIF_FONT = Platform.select({
  ios: 'New York',
  android: 'serif',
  default: 'Georgia',
});

export const READER_SANS_FONT = Platform.select({
  ios: 'PingFang HK',
  android: 'sans-serif',
  default: 'System',
});

export const DEFAULT_READER_FONT_SIZE = 18.5;
export const READER_LINE_HEIGHT_MULTIPLIER = 1.75;

export function getReaderTextStyle(
  fontStyle: ReaderFontStyle,
  fontSize: number = DEFAULT_READER_FONT_SIZE,
): TextStyle {
  return {
    fontFamily: fontStyle === 'serif' ? READER_SERIF_FONT : READER_SANS_FONT,
    fontSize,
    lineHeight: Math.round(fontSize * READER_LINE_HEIGHT_MULTIPLIER * 10) / 10,
  };
}

export const CHROME_TYPE = {
  screenTitle: {
    fontSize: 28,
    fontWeight: '700' as const,
    letterSpacing: -0.4,
  },
  sectionTitle: {
    fontSize: 17,
    fontWeight: '600' as const,
    letterSpacing: -0.2,
  },
  body: {
    fontSize: 15,
    fontWeight: '400' as const,
    lineHeight: 22,
  },
  caption: {
    fontSize: 12,
    fontWeight: '500' as const,
    letterSpacing: 0.2,
  },
  speakerLabel: {
    fontSize: 11,
    fontWeight: '700' as const,
    letterSpacing: 1.0,
    textTransform: 'uppercase' as const,
  },
};
