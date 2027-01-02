import { Ionicons } from '@expo/vector-icons';
import { router } from 'expo-router';
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { useAudioPlayer } from '@/audio/AudioPlayerContext';
import { useTheme } from '@/theme/ThemeProvider';

export function MiniPlayer() {
  const { colors } = useTheme();
  const {
    activeBook,
    manifest,
    activeLineIndex,
    isPlaying,
    chapterLoading,
    playbackError,
    togglePlayPause,
    skipByMs,
  } = useAudioPlayer();

  if (!activeBook) {
    return null;
  }

  const activeSnippet = chapterLoading
    ? 'Loading chapter audio…'
    : playbackError
      ? playbackError
      : (manifest.lines[Math.max(0, activeLineIndex)]?.display_text ??
        activeBook.chapters?.[0]?.title ??
        'Tap to resume listening');

  return (
    <Pressable
      onPress={() => router.push('/player')}
      style={[
        styles.container,
        {
          backgroundColor: colors.surface,
          borderColor: colors.border,
          shadowColor: colors.primaryInk,
        },
      ]}
      accessibilityRole="button"
      accessibilityLabel={`Open player for ${activeBook.title}`}
    >
      <View style={[styles.coverThumb, { backgroundColor: colors.brandAccent }]}>
        <Ionicons name="book" size={16} color="#FFFFFF" />
      </View>

      <View style={styles.textWrap}>
        <Text style={[styles.title, { color: colors.primaryInk }]} numberOfLines={1}>
          {activeBook.title}
        </Text>
        <Text style={[styles.snippet, { color: colors.mutedInk }]} numberOfLines={1}>
          {activeSnippet}
        </Text>
      </View>

      <View style={styles.controls}>
        <Pressable
          onPress={(e) => {
            e.stopPropagation();
            void skipByMs(-15000);
          }}
          hitSlop={8}
          style={styles.iconBtn}
          accessibilityLabel="Rewind 15 seconds"
        >
          <Ionicons name="play-back" size={18} color={colors.primaryInk} />
          <Text style={[styles.skipLabel, { color: colors.mutedInk }]}>15</Text>
        </Pressable>

        <Pressable
          onPress={(e) => {
            e.stopPropagation();
            void togglePlayPause();
          }}
          hitSlop={8}
          style={[styles.playBtn, { backgroundColor: colors.brandAccent }]}
          accessibilityLabel={isPlaying ? 'Pause' : 'Play'}
        >
          <Ionicons name={isPlaying ? 'pause' : 'play'} size={18} color="#FFFFFF" />
        </Pressable>
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  container: {
    flexDirection: 'row',
    alignItems: 'center',
    marginHorizontal: 14,
    marginBottom: 8,
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: 18,
    borderWidth: 1,
    shadowOffset: { width: 0, height: 6 },
    shadowOpacity: 0.08,
    shadowRadius: 14,
    elevation: 6,
  },
  coverThumb: {
    width: 38,
    height: 38,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
    marginRight: 10,
  },
  textWrap: {
    flex: 1,
    marginRight: 8,
  },
  title: {
    fontSize: 13,
    fontWeight: '600',
    marginBottom: 1,
  },
  snippet: {
    fontSize: 12,
  },
  controls: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  iconBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 1,
    paddingHorizontal: 4,
  },
  skipLabel: {
    fontSize: 10,
    fontWeight: '600',
  },
  playBtn: {
    width: 34,
    height: 34,
    borderRadius: 17,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
