import { Ionicons } from '@expo/vector-icons';
import { Image } from 'expo-image';
import { FlashList, type FlashListRef } from '@shopify/flash-list';
import * as Haptics from 'expo-haptics';
import { router } from 'expo-router';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  View,
  type GestureResponderEvent,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { apiClient } from '@/api/client';
import type { CharacterCastItemResponse, SyncManifestLine } from '@/api/generated';
import { useAudioPlayer, type SleepTimerMinutes } from '@/audio/AudioPlayerContext';
import { ChapterTocSheet } from '@/components/ChapterTocSheet';
import { FixLineSheet } from '@/components/FixLineSheet';
import { TypographySheet } from '@/components/TypographySheet';
import { useTheme } from '@/theme/ThemeProvider';
import { getCharacterAccent } from '@/theme/tokens';
import { CHROME_TYPE, getReaderTextStyle } from '@/theme/typography';
import { formatTimeMs } from '@/utils/syncSearch';

const SPEEDS = [0.75, 1.0, 1.25, 1.5, 2.0];
const SLEEP_OPTIONS: SleepTimerMinutes[] = [null, 15, 30, 60];

export default function PlayerScreen() {
  const { colors, readerFontStyle, readerFontSize } = useTheme();
  const {
    activeBook,
    activeChapterIndex,
    manifest,
    activeLineIndex,
    isPlaying,
    positionMs,
    durationMs,
    playbackRate,
    sleepTimerMinutes,
    chapterLoading,
    playbackError,
    loadChapter,
    refreshManifest,
    togglePlayPause,
    seekToMs,
    skipByMs,
    skipToPreviousChapter,
    skipToNextChapter,
    canSkipPreviousChapter,
    canSkipNextChapter,
    setPlaybackRate,
    setSleepTimer,
    bgmVolume,
    bgmMuted,
    hasBgmStem,
    setBgmVolume,
    setBgmMuted,
  } = useAudioPlayer();

  const [viewMode, setViewMode] = useState<'cover' | 'text'>('text');
  const [autoScrollPaused, setAutoScrollPaused] = useState<boolean>(false);
  const [tocVisible, setTocVisible] = useState<boolean>(false);
  const [typoVisible, setTypoVisible] = useState<boolean>(false);
  const [editingLine, setEditingLine] = useState<SyncManifestLine | null>(null);
  const [castList, setCastList] = useState<CharacterCastItemResponse[]>([]);
  const [scrubberWidth, setScrubberWidth] = useState<number>(300);

  const listRef = useRef<FlashListRef<SyncManifestLine>>(null);

  useEffect(() => {
    if (!activeBook) return;
    void apiClient.getBookCast(activeBook.id).then((cast) => {
      const items: CharacterCastItemResponse[] = [];
      if (cast.narrator) items.push(cast.narrator);
      if (cast.characters) items.push(...cast.characters);
      setCastList(items);
    });
  }, [activeBook]);

  // Smooth auto-scroll active line to viewPosition 0.35 when not paused by manual drag
  useEffect(() => {
    if (viewMode !== 'text' || autoScrollPaused || activeLineIndex < 0) return;
    if (activeLineIndex >= manifest.lines.length) return;
    try {
      listRef.current?.scrollToIndex({
        index: activeLineIndex,
        animated: true,
        viewPosition: 0.35,
      });
    } catch {
      // Ignore before initial layout measurement completes
    }
  }, [activeLineIndex, autoScrollPaused, viewMode, manifest.lines.length]);

  const handleSyncToAudio = useCallback(() => {
    setAutoScrollPaused(false);
    if (activeLineIndex >= 0 && activeLineIndex < manifest.lines.length) {
      listRef.current?.scrollToIndex({
        index: activeLineIndex,
        animated: true,
        viewPosition: 0.35,
      });
    }
  }, [activeLineIndex, manifest.lines.length]);

  const handleCycleSpeed = () => {
    const idx = SPEEDS.indexOf(playbackRate);
    const next = SPEEDS[(idx + 1) % SPEEDS.length];
    void setPlaybackRate(next);
  };

  const handleCycleSleep = () => {
    const idx = SLEEP_OPTIONS.indexOf(sleepTimerMinutes);
    setSleepTimer(SLEEP_OPTIONS[(idx + 1) % SLEEP_OPTIONS.length]);
  };

  const handleScrub = (event: GestureResponderEvent) => {
    if (scrubberWidth <= 0) return;
    const ratio = Math.max(0, Math.min(1, event.nativeEvent.locationX / scrubberWidth));
    void seekToMs(ratio * durationMs);
  };

  const readerTextStyle = getReaderTextStyle(readerFontStyle, readerFontSize);
  const progressRatio = durationMs > 0 ? Math.min(1, positionMs / durationMs) : 0;
  const chapters = activeBook?.chapters ?? [];
  const activeChapterTitle =
    chapters.find((c) => c.chapter_index === activeChapterIndex)?.title ?? 'Chapter 1';

  const renderLine = useCallback(
    ({ item, index }: { item: SyncManifestLine; index: number }) => {
      const prev = index > 0 ? manifest.lines[index - 1] : null;
      const isSpeakerTurn =
        !prev || prev.character_id !== item.character_id || prev.speaker_name !== item.speaker_name;
      const isActive = index === activeLineIndex;
      const isFictionTurn = activeBook?.mode === 'fiction' && isSpeakerTurn && !item.is_narrator;
      const accent = getCharacterAccent(colors, item.accent_color_idx);

      return (
        <Pressable
          onPress={() => void seekToMs(item.start_ms)}
          onLongPress={() => {
            void Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Medium);
            setEditingLine(item);
          }}
          delayLongPress={500}
          style={[
            styles.lineRow,
            isActive && { backgroundColor: colors.activeLineFill },
            isFictionTurn && { marginTop: 14 },
          ]}
        >
          {isFictionTurn && (
            <View style={styles.speakerHeader}>
              <View style={[styles.speakerBar, { backgroundColor: accent }]} />
              <Text style={[CHROME_TYPE.speakerLabel, { color: accent }]}>
                {item.speaker_name}
              </Text>
              <Text style={[styles.emotionPill, { color: colors.mutedInk }]}>
                {item.style_prompt}
              </Text>
            </View>
          )}
          <View style={styles.lineTextWrap}>
            {!item.is_narrator && activeBook?.mode === 'fiction' && (
              <View style={[styles.turnStripe, { backgroundColor: accent }]} />
            )}
            <Text style={[readerTextStyle, { color: colors.primaryInk, flex: 1 }]}>
              {item.display_text}
            </Text>
          </View>
        </Pressable>
      );
    },
    [manifest.lines, activeLineIndex, activeBook?.mode, colors, readerTextStyle, seekToMs],
  );

  if (!activeBook) {
    return (
      <SafeAreaView style={[styles.root, { backgroundColor: colors.canvas }]} edges={['top', 'bottom']}>
        <View style={[styles.topBar, { borderBottomColor: colors.border }]}>
          <Pressable onPress={() => router.back()} hitSlop={10} accessibilityLabel="Close player">
            <Ionicons name="chevron-down" size={26} color={colors.primaryInk} />
          </Pressable>
          <Text style={[styles.chapterLabel, { color: colors.primaryInk }]}>Player</Text>
          <View style={{ width: 26 }} />
        </View>
        <View style={styles.coverPane}>
          <Text style={[styles.coverTitle, { color: colors.primaryInk }]}>Choose a book from Library</Text>
          <Text style={[styles.coverHint, { color: colors.mutedInk }]}>
            Open a sample or one of your books to start listening.
          </Text>
          <Pressable
            onPress={() => router.push('/library')}
            style={[styles.syncPill, { backgroundColor: colors.primaryInk, position: 'relative', marginTop: 16 }]}
          >
            <Text style={[styles.syncPillText, { color: colors.canvas }]}>Go to Library</Text>
          </Pressable>
        </View>
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={[styles.root, { backgroundColor: colors.canvas }]} edges={['top', 'bottom']}>
      {/* Top Bar */}
      <View style={[styles.topBar, { borderBottomColor: colors.border }]}>
        <Pressable onPress={() => router.back()} hitSlop={10} accessibilityLabel="Close player">
          <Ionicons name="chevron-down" size={26} color={colors.primaryInk} />
        </Pressable>

        <Pressable onPress={() => setTocVisible(true)} style={styles.chapterDropdown}>
          <Text style={[styles.chapterLabel, { color: colors.primaryInk }]} numberOfLines={1}>
            {activeChapterTitle}
          </Text>
          <Ionicons name="chevron-down" size={14} color={colors.mutedInk} />
        </Pressable>

        <Pressable onPress={() => setTypoVisible(true)} hitSlop={10} accessibilityLabel="Typography settings">
          <Text style={[styles.aaBtn, { color: colors.primaryInk }]}>Aa</Text>
        </Pressable>
      </View>

      {/* Cover | Text Segmented Pill */}
      <View style={styles.segmentWrap}>
        <View style={[styles.segmentBg, { backgroundColor: colors.chipBg }]}>
          {(['cover', 'text'] as const).map((mode) => {
            const active = viewMode === mode;
            return (
              <Pressable
                key={mode}
                onPress={() => setViewMode(mode)}
                style={[styles.segPill, active && { backgroundColor: colors.surface }]}
              >
                <Text
                  style={[
                    styles.segLabel,
                    { color: active ? colors.primaryInk : colors.mutedInk },
                  ]}
                >
                  {mode === 'cover' ? 'Cover' : 'Text'}
                </Text>
              </Pressable>
            );
          })}
        </View>
      </View>

      {/* Main Content */}
      <View style={styles.canvas}>
        {viewMode === 'cover' ? (
          <View style={styles.coverPane}>
            <View style={[styles.coverArt, { backgroundColor: colors.brandAccent }]}>
              {activeBook?.cover_url ? (
                <Image
                  source={{ uri: activeBook.cover_url }}
                  style={styles.coverImage}
                  contentFit="cover"
                />
              ) : (
                <>
                  <Ionicons name="book" size={72} color="#FFFFFF" />
                  <Text style={styles.coverLang}>
                    {activeBook?.primary_lang?.toUpperCase() ?? 'YUE'}
                  </Text>
                </>
              )}
            </View>
            <Text style={[styles.coverTitle, { color: colors.primaryInk }]}>
              {activeBook?.title ?? 'Audiobook Studio'}
            </Text>
            <Text style={[styles.coverAuthor, { color: colors.mutedInk }]}>
              {activeBook?.author ?? 'Studio Edition'}
            </Text>
            <Text style={[styles.coverHint, { color: colors.mutedInk }]}>
              Switch to Text mode to follow line-synced narration and long-press any line to fix it.
            </Text>
          </View>
        ) : (
          <>
            <FlashList
              ref={listRef}
              data={manifest.lines}
              keyExtractor={(item) => item.line_id}
              renderItem={renderLine}
              contentContainerStyle={styles.listContent}
              onScrollBeginDrag={() => setAutoScrollPaused(true)}
              showsVerticalScrollIndicator={false}
            />
            {autoScrollPaused && (
              <Pressable
                onPress={handleSyncToAudio}
                style={[styles.syncPill, { backgroundColor: colors.primaryInk }]}
              >
                <Text style={[styles.syncPillText, { color: colors.canvas }]}>
                  ↓ Sync to audio
                </Text>
              </Pressable>
            )}
          </>
        )}
      </View>

      {/* Bottom Transport Dock */}
      <View style={[styles.dock, { backgroundColor: colors.surface, borderTopColor: colors.border }]}>
        <Pressable
          onLayout={(e) => setScrubberWidth(e.nativeEvent.layout.width)}
          onPress={handleScrub}
          style={styles.scrubberHit}
        >
          <View style={[styles.scrubberTrack, { backgroundColor: colors.chipBg }]}>
            <View
              style={[
                styles.scrubberFill,
                { backgroundColor: colors.brandAccent, width: `${Math.round(progressRatio * 100)}%` },
              ]}
            />
          </View>
        </Pressable>

        {chapterLoading ? (
          <View style={styles.statusRow}>
            <ActivityIndicator size="small" color={colors.brandAccent} />
            <Text style={[styles.statusText, { color: colors.mutedInk }]}>Loading chapter audio…</Text>
          </View>
        ) : playbackError ? (
          <Text style={[styles.statusText, { color: colors.danger }]}>{playbackError}</Text>
        ) : null}

        <View style={styles.timeRow}>
          <Text style={[styles.timeText, { color: colors.mutedInk }]}>
            {formatTimeMs(positionMs)}
          </Text>
          <Text style={[styles.timeText, { color: colors.mutedInk }]}>
            -{formatTimeMs(Math.max(0, durationMs - positionMs))}
          </Text>
        </View>

        <View style={styles.auxRow}>
          <Pressable onPress={handleCycleSpeed} style={styles.auxBtn}>
            <Text style={[styles.auxText, { color: colors.primaryInk }]}>
              {playbackRate.toFixed(2).replace(/\.00$/, '')}×
            </Text>
          </Pressable>
          <Pressable onPress={handleCycleSleep} style={styles.auxBtn}>
            <Ionicons
              name="moon-outline"
              size={18}
              color={sleepTimerMinutes ? colors.brandAccent : colors.primaryInk}
            />
            <Text
              style={[
                styles.auxSub,
                { color: sleepTimerMinutes ? colors.brandAccent : colors.mutedInk },
              ]}
            >
              {sleepTimerMinutes ? `${sleepTimerMinutes}m` : 'Off'}
            </Text>
          </Pressable>
        </View>

        <View style={styles.transportRow}>
          <Pressable
            onPress={() => void skipToPreviousChapter()}
            disabled={!canSkipPreviousChapter || chapterLoading}
            hitSlop={8}
            style={[styles.skipBtn, (!canSkipPreviousChapter || chapterLoading) && styles.skipDisabled]}
            accessibilityLabel="Previous chapter"
            accessibilityState={{ disabled: !canSkipPreviousChapter || chapterLoading }}
          >
            <Ionicons name="play-skip-back" size={22} color={colors.primaryInk} />
          </Pressable>

          <Pressable onPress={() => void skipByMs(-15000)} hitSlop={8} style={styles.skipBtn}>
            <Ionicons name="play-back" size={24} color={colors.primaryInk} />
            <Text style={[styles.skipNum, { color: colors.mutedInk }]}>15s</Text>
          </Pressable>

          <Pressable
            onPress={() => void togglePlayPause()}
            style={[styles.mainPlayBtn, { backgroundColor: colors.brandAccent }]}
          >
            <Ionicons name={isPlaying ? 'pause' : 'play'} size={28} color="#FFFFFF" />
          </Pressable>

          <Pressable onPress={() => void skipByMs(30000)} hitSlop={8} style={styles.skipBtn}>
            <Ionicons name="play-forward" size={24} color={colors.primaryInk} />
            <Text style={[styles.skipNum, { color: colors.mutedInk }]}>30s</Text>
          </Pressable>

          <Pressable
            onPress={() => void skipToNextChapter()}
            disabled={!canSkipNextChapter || chapterLoading}
            hitSlop={8}
            style={[styles.skipBtn, (!canSkipNextChapter || chapterLoading) && styles.skipDisabled]}
            accessibilityLabel="Next chapter"
            accessibilityState={{ disabled: !canSkipNextChapter || chapterLoading }}
          >
            <Ionicons name="play-skip-forward" size={22} color={colors.primaryInk} />
          </Pressable>
        </View>
      </View>

      <ChapterTocSheet
        visible={tocVisible}
        chapters={chapters}
        activeChapterIndex={activeChapterIndex}
        onSelectChapter={(idx) => {
          if (activeBook) void loadChapter(activeBook, idx, { resume: true });
        }}
        onClose={() => setTocVisible(false)}
      />

      <TypographySheet
        visible={typoVisible}
        onClose={() => setTypoVisible(false)}
        bgmVolume={bgmVolume}
        bgmMuted={bgmMuted}
        hasBgmStem={hasBgmStem}
        onBgmVolumeChange={setBgmVolume}
        onBgmMutedChange={setBgmMuted}
      />

      <FixLineSheet
        visible={editingLine !== null}
        line={editingLine}
        characters={castList}
        currentManifest={manifest}
        onClose={() => setEditingLine(null)}
        onRegenerated={(nextManifest, audioUrl) => {
          void refreshManifest(nextManifest, audioUrl);
        }}
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  topBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 18,
    paddingVertical: 10,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  chapterDropdown: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    maxWidth: '68%',
  },
  chapterLabel: {
    fontSize: 14,
    fontWeight: '600',
  },
  aaBtn: {
    fontSize: 17,
    fontWeight: '700',
  },
  segmentWrap: {
    alignItems: 'center',
    paddingVertical: 10,
  },
  segmentBg: {
    flexDirection: 'row',
    borderRadius: 999,
    padding: 3,
    width: 180,
  },
  segPill: {
    flex: 1,
    alignItems: 'center',
    paddingVertical: 6,
    borderRadius: 999,
  },
  segLabel: {
    fontSize: 13,
    fontWeight: '600',
  },
  canvas: {
    flex: 1,
  },
  listContent: {
    paddingHorizontal: 16,
    paddingTop: 8,
    paddingBottom: 60,
  },
  lineRow: {
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderRadius: 12,
    marginBottom: 4,
  },
  speakerHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    marginBottom: 4,
  },
  speakerBar: {
    width: 14,
    height: 2,
    borderRadius: 1,
  },
  emotionPill: {
    fontSize: 10,
    fontWeight: '500',
    textTransform: 'lowercase',
  },
  lineTextWrap: {
    flexDirection: 'row',
    alignItems: 'stretch',
  },
  turnStripe: {
    width: 3,
    borderRadius: 2,
    marginRight: 10,
  },
  syncPill: {
    position: 'absolute',
    bottom: 16,
    alignSelf: 'center',
    paddingHorizontal: 16,
    paddingVertical: 9,
    borderRadius: 999,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.18,
    shadowRadius: 8,
    elevation: 5,
  },
  syncPillText: {
    fontSize: 13,
    fontWeight: '600',
  },
  coverPane: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 32,
  },
  coverArt: {
    width: 220,
    height: 280,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 24,
    overflow: 'hidden',
  },
  coverImage: {
    width: '100%',
    height: '100%',
  },
  coverLang: {
    marginTop: 12,
    color: 'rgba(255,255,255,0.9)',
    fontSize: 12,
    fontWeight: '700',
    letterSpacing: 1.4,
  },
  coverTitle: {
    fontSize: 22,
    fontWeight: '700',
    textAlign: 'center',
    marginBottom: 6,
  },
  coverAuthor: {
    fontSize: 15,
    marginBottom: 14,
  },
  coverHint: {
    fontSize: 13,
    textAlign: 'center',
    lineHeight: 19,
  },
  dock: {
    paddingHorizontal: 22,
    paddingTop: 12,
    paddingBottom: 14,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  scrubberHit: {
    paddingVertical: 10,
  },
  scrubberTrack: {
    height: 5,
    borderRadius: 999,
    overflow: 'hidden',
  },
  scrubberFill: {
    height: '100%',
    borderRadius: 999,
  },
  statusRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginBottom: 8,
  },
  statusText: {
    fontSize: 12,
    fontWeight: '600',
    marginBottom: 8,
  },
  timeRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    marginBottom: 10,
  },
  timeText: {
    fontSize: 12,
    fontWeight: '500',
  },
  auxRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 8,
  },
  transportRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  auxBtn: {
    minWidth: 44,
    alignItems: 'center',
  },
  auxText: {
    fontSize: 14,
    fontWeight: '700',
  },
  auxSub: {
    fontSize: 10,
    fontWeight: '600',
    marginTop: 1,
  },
  skipBtn: {
    alignItems: 'center',
  },
  skipDisabled: {
    opacity: 0.35,
  },
  skipNum: {
    fontSize: 10,
    fontWeight: '600',
  },
  mainPlayBtn: {
    width: 62,
    height: 62,
    borderRadius: 31,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
