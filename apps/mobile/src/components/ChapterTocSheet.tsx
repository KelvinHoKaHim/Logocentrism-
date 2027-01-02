import { Ionicons } from '@expo/vector-icons';
import React from 'react';
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import type { ChapterSummaryResponse } from '@/api/generated';
import { useTheme } from '@/theme/ThemeProvider';
import { isChapterRendered } from '@/utils/chapterSelect';
import { formatTimeMs } from '@/utils/syncSearch';

interface ChapterTocSheetProps {
  visible: boolean;
  chapters: ChapterSummaryResponse[];
  activeChapterIndex: number;
  onSelectChapter: (chapterIndex: number) => void;
  onClose: () => void;
}

export function ChapterTocSheet({
  visible,
  chapters,
  activeChapterIndex,
  onSelectChapter,
  onClose,
}: ChapterTocSheetProps) {
  const { colors } = useTheme();

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: colors.overlayBg }]} onPress={onClose}>
        <Pressable
          style={[styles.sheet, { backgroundColor: colors.surface, borderColor: colors.border }]}
          onPress={(e) => e.stopPropagation()}
        >
          <View style={styles.handle} />
          <View style={styles.header}>
            <Text style={[styles.title, { color: colors.primaryInk }]}>Chapters</Text>
            <Pressable onPress={onClose} hitSlop={8}>
              <Ionicons name="close" size={22} color={colors.mutedInk} />
            </Pressable>
          </View>
          <ScrollView style={{ maxHeight: 380 }}>
            {chapters.map((ch) => {
              const active = ch.chapter_index === activeChapterIndex;
              const rendered = isChapterRendered(ch);
              return (
                <Pressable
                  key={ch.id}
                  disabled={!rendered}
                  onPress={() => {
                    if (!rendered) return;
                    onSelectChapter(ch.chapter_index);
                    onClose();
                  }}
                  accessibilityState={{ disabled: !rendered }}
                  style={[
                    styles.row,
                    {
                      backgroundColor: active ? colors.activeLineFill : 'transparent',
                      borderBottomColor: colors.border,
                      opacity: rendered ? 1 : 0.45,
                    },
                  ]}
                >
                  <View style={{ flex: 1 }}>
                    <Text
                      style={[
                        styles.chTitle,
                        { color: rendered ? colors.primaryInk : colors.mutedInk },
                      ]}
                    >
                      {ch.title}
                    </Text>
                    <Text style={[styles.chMeta, { color: colors.mutedInk }]}>
                      {rendered
                        ? ch.duration_ms
                          ? formatTimeMs(ch.duration_ms)
                          : ch.status
                        : 'Not rendered yet'}
                    </Text>
                  </View>
                  {active && rendered && (
                    <Ionicons name="volume-high" size={18} color={colors.brandAccent} />
                  )}
                </Pressable>
              );
            })}
          </ScrollView>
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
    paddingBottom: 32,
  },
  handle: {
    width: 40,
    height: 4,
    borderRadius: 999,
    backgroundColor: 'rgba(128,128,128,0.35)',
    alignSelf: 'center',
    marginBottom: 12,
  },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 12,
  },
  title: { fontSize: 19, fontWeight: '700' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: 14,
    paddingHorizontal: 10,
    borderRadius: 12,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  chTitle: { fontSize: 15, fontWeight: '600' },
  chMeta: { fontSize: 12, marginTop: 2 },
});
