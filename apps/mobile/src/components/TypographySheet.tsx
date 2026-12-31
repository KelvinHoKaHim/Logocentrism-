import { Ionicons } from '@expo/vector-icons';
import React from 'react';
import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import { useTheme } from '@/theme/ThemeProvider';

interface TypographySheetProps {
  visible: boolean;
  onClose: () => void;
  bgmVolume?: number;
  bgmMuted?: boolean;
  hasBgmStem?: boolean;
  onBgmVolumeChange?: (volume: number) => void;
  onBgmMutedChange?: (muted: boolean) => void;
}

export function TypographySheet({
  visible,
  onClose,
  bgmVolume = 0.35,
  bgmMuted = false,
  hasBgmStem = false,
  onBgmVolumeChange,
  onBgmMutedChange,
}: TypographySheetProps) {
  const {
    colors,
    isDark,
    toggleTheme,
    readerFontStyle,
    setReaderFontStyle,
    readerFontSize,
    setReaderFontSize,
  } = useTheme();

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: colors.overlayBg }]} onPress={onClose}>
        <Pressable
          style={[styles.sheet, { backgroundColor: colors.surface, borderColor: colors.border }]}
          onPress={(e) => e.stopPropagation()}
        >
          <View style={styles.handle} />
          <View style={styles.header}>
            <Text style={[styles.title, { color: colors.primaryInk }]}>Aa & Audio Mix</Text>
            <Pressable onPress={onClose} hitSlop={8}>
              <Ionicons name="close" size={22} color={colors.mutedInk} />
            </Pressable>
          </View>

          <Text style={[styles.label, { color: colors.mutedInk }]}>TYPEFACE</Text>
          <View style={styles.segmentRow}>
            {(['serif', 'sans'] as const).map((style) => {
              const active = readerFontStyle === style;
              return (
                <Pressable
                  key={style}
                  onPress={() => setReaderFontStyle(style)}
                  style={[
                    styles.segBtn,
                    { backgroundColor: active ? colors.primaryInk : colors.chipBg },
                  ]}
                >
                  <Text
                    style={[
                      styles.segText,
                      { color: active ? colors.canvas : colors.primaryInk },
                    ]}
                  >
                    {style === 'serif' ? 'Literary Serif' : 'Clean Sans'}
                  </Text>
                </Pressable>
              );
            })}
          </View>

          <Text style={[styles.label, { color: colors.mutedInk }]}>
            FONT SIZE ({readerFontSize.toFixed(1)} pt)
          </Text>
          <View style={styles.sizeRow}>
            <Pressable
              onPress={() => setReaderFontSize(readerFontSize - 1)}
              style={[styles.sizeBtn, { backgroundColor: colors.chipBg }]}
            >
              <Text style={[styles.sizeBtnText, { color: colors.primaryInk }]}>A−</Text>
            </Pressable>
            <Pressable
              onPress={() => setReaderFontSize(readerFontSize + 1)}
              style={[styles.sizeBtn, { backgroundColor: colors.chipBg }]}
            >
              <Text style={[styles.sizeBtnText, { color: colors.primaryInk }]}>A+</Text>
            </Pressable>
          </View>

          <Pressable
            onPress={toggleTheme}
            style={[styles.themeRow, { borderColor: colors.border, backgroundColor: colors.canvas }]}
          >
            <Text style={[styles.themeLabel, { color: colors.primaryInk }]}>
              {isDark ? 'Night Ink (Dark)' : 'Warm Paper (Light)'}
            </Text>
            <Ionicons
              name={isDark ? 'moon' : 'sunny'}
              size={18}
              color={colors.brandAccent}
            />
          </Pressable>

          <Text style={[styles.label, { color: colors.mutedInk, marginTop: 18 }]}>AUDIO MIX</Text>
          <Pressable
            onPress={() => onBgmMutedChange?.(!bgmMuted)}
            disabled={!hasBgmStem}
            style={[
              styles.themeRow,
              {
                borderColor: colors.border,
                backgroundColor: colors.canvas,
                opacity: hasBgmStem ? 1 : 0.55,
              },
            ]}
          >
            <Text style={[styles.themeLabel, { color: colors.primaryInk }]}>
              {bgmMuted || !hasBgmStem ? 'BGM muted' : 'BGM on'}
            </Text>
            <Ionicons
              name={bgmMuted || !hasBgmStem ? 'volume-mute' : 'musical-notes'}
              size={18}
              color={colors.brandAccent}
            />
          </Pressable>
          <Text style={[styles.label, { color: colors.mutedInk, marginTop: 14 }]}>
            BGM VOLUME ({Math.round(bgmVolume * 100)}%)
          </Text>
          <View style={styles.sizeRow}>
            {[0, 0.25, 0.5, 0.75, 1].map((level) => {
              const active = Math.abs(bgmVolume - level) < 0.02 && !bgmMuted;
              return (
                <Pressable
                  key={level}
                  disabled={!hasBgmStem}
                  onPress={() => {
                    onBgmMutedChange?.(false);
                    onBgmVolumeChange?.(level);
                  }}
                  style={[
                    styles.sizeBtn,
                    { backgroundColor: active ? colors.primaryInk : colors.chipBg },
                  ]}
                >
                  <Text
                    style={[
                      styles.sizeBtnText,
                      { color: active ? colors.canvas : colors.primaryInk, fontSize: 12 },
                    ]}
                  >
                    {Math.round(level * 100)}
                  </Text>
                </Pressable>
              );
            })}
          </View>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'flex-end' },
  sheet: {
    borderTopLeftRadius: 24,
    borderTopRightRadius: 24,
    borderWidth: 1,
    paddingHorizontal: 20,
    paddingTop: 10,
    paddingBottom: 34,
  },
  handle: {
    width: 40,
    height: 4,
    borderRadius: 999,
    backgroundColor: 'rgba(128,128,128,0.35)',
    alignSelf: 'center',
    marginBottom: 14,
  },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 16,
  },
  title: { fontSize: 19, fontWeight: '700' },
  label: { fontSize: 11, fontWeight: '700', letterSpacing: 0.9, marginBottom: 8 },
  segmentRow: { flexDirection: 'row', gap: 10, marginBottom: 18 },
  segBtn: { flex: 1, paddingVertical: 11, borderRadius: 12, alignItems: 'center' },
  segText: { fontSize: 14, fontWeight: '600' },
  sizeRow: { flexDirection: 'row', gap: 10, marginBottom: 18 },
  sizeBtn: { flex: 1, paddingVertical: 12, borderRadius: 12, alignItems: 'center' },
  sizeBtnText: { fontSize: 16, fontWeight: '700' },
  themeRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 13,
  },
  themeLabel: { fontSize: 15, fontWeight: '600' },
});
