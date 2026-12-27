import { Ionicons } from '@expo/vector-icons';
import React from 'react';
import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import { useTheme } from '@/theme/ThemeProvider';

interface TypographySheetProps {
  visible: boolean;
  onClose: () => void;
}

export function TypographySheet({ visible, onClose }: TypographySheetProps) {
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
            <Text style={[styles.title, { color: colors.primaryInk }]}>Typography & Theme</Text>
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
