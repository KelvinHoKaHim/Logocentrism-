import { Ionicons } from '@expo/vector-icons';
import { Image } from 'expo-image';
import { router } from 'expo-router';
import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { apiClient } from '@/api/client';
import { getCachedBooks } from '@/api/catalogCache';
import { isRetiredHarborLightsBook } from '@/api/demoData';
import type { BookResponse } from '@/api/generated';
import { useAuth } from '@/auth/AuthProvider';
import { useAudioPlayer } from '@/audio/AudioPlayerContext';
import { useListeningProgress } from '@/audio/ListeningProgressProvider';
import { getTrackPlayer } from '@/audio/trackPlayerService';
import { downloadM4bOffline, isBookAvailableOffline } from '@/audio/offlineManager';
import { JobProgressMeter } from '@/components/JobProgressMeter';
import { SignInButton } from '@/components/SignInButton';
import { useRealtimeUpdates } from '@/hooks/useRealtimeUpdates';
import { useTheme } from '@/theme/ThemeProvider';
import { CHROME_TYPE } from '@/theme/typography';
import { formatBookProgress } from '@/utils/bookProgress';
import { formatTimeMs } from '@/utils/syncSearch';

type ShelfFilter = 'all' | 'ready' | 'rendering' | 'offline';

const FILTERS: { key: ShelfFilter; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'ready', label: 'Ready' },
  { key: 'rendering', label: 'Rendering' },
  { key: 'offline', label: 'Offline' },
];

export default function LibraryScreen() {
  const { colors, isDark, toggleTheme } = useTheme();
  const { session, loading: authLoading } = useAuth();
  const { activeBook, positionMs, durationMs, isPlaying, togglePlayPause, loadChapter } =
    useAudioPlayer();
  const { snapshot, ensureReady } = useListeningProgress();
  const [resuming, setResuming] = useState(false);

  const [books, setBooks] = useState<BookResponse[]>(() => getCachedBooks() ?? []);
  const [booksLoaded, setBooksLoaded] = useState<boolean>(() => getCachedBooks() !== null);
  const [filter, setFilter] = useState<ShelfFilter>('all');
  const [downloadingId, setDownloadingId] = useState<string | null>(null);
  const [offlineIds, setOfflineIds] = useState<Record<string, boolean>>({});

  const refreshBooks = useCallback(async () => {
    const list = await apiClient.listBooks();
    setBooks(list.filter((book) => !isRetiredHarborLightsBook(book)));
    const map: Record<string, boolean> = {};
    for (const book of list) {
      map[book.id] = isBookAvailableOffline(book.id);
    }
    setOfflineIds(map);
    setBooksLoaded(true);
  }, []);

  useEffect(() => {
    if (authLoading) return;
    void refreshBooks();
  }, [authLoading, refreshBooks, session?.access_token]);

  useRealtimeUpdates(
    useCallback(
      (evt) => {
        if (evt.table === 'books' || evt.table === 'chapters') {
          void refreshBooks();
        }
      },
      [refreshBooks],
    ),
  );

  const hasInProgressBooks = books.some((book) =>
    ['uploaded', 'parsing', 'directing', 'rendering'].includes(book.status),
  );
  useEffect(() => {
    if (!hasInProgressBooks) return;
    const timer = setInterval(() => {
      void refreshBooks();
    }, 2500);
    return () => clearInterval(timer);
  }, [hasInProgressBooks, refreshBooks]);

  const visibleBooks = books.filter((book) => {
    if (filter === 'ready') return book.status === 'ready';
    if (filter === 'rendering') {
      return book.status === 'rendering' || book.status === 'directing' || book.status === 'parsing';
    }
    if (filter === 'offline') return Boolean(offlineIds[book.id]);
    return true;
  });

  const handleOpenBook = (book: BookResponse) => {
    router.push(`/book/${book.id}`);
  };

  const handleOfflineDownload = async (book: BookResponse) => {
    if (!book.m4b_url) {
      Alert.alert('Offline Export', 'Demo chapter is already cached in-memory for instant preview.');
      return;
    }
    try {
      setDownloadingId(book.id);
      await downloadM4bOffline(book.id, book.m4b_url);
      setOfflineIds((prev) => ({ ...prev, [book.id]: true }));
    } catch (err) {
      Alert.alert('Download Failed', String(err));
    } finally {
      setDownloadingId(null);
    }
  };

  const lastBook = snapshot.last
    ? (books.find((book) => book.id === snapshot.last?.book_id) ?? null)
    : null;
  const heroBook = activeBook ?? lastBook ?? books[0] ?? null;
  const heroPositionMs =
    activeBook && durationMs > 0 ? positionMs : (snapshot.last?.position_ms ?? 0);
  const heroDurationMs =
    activeBook && durationMs > 0 ? durationMs : (snapshot.last?.duration_ms ?? 0);
  const heroProgress = heroDurationMs > 0 ? Math.min(1, heroPositionMs / heroDurationMs) : 0;

  const handleResumeListening = async () => {
    (getTrackPlayer() as { unlock?: () => void } | null)?.unlock?.();
    if (activeBook) {
      await togglePlayPause();
      return;
    }
    setResuming(true);
    try {
      const readySnapshot = await ensureReady();
      const last = readySnapshot.last;
      if (!last) {
        if (heroBook) handleOpenBook(heroBook);
        return;
      }
      const book = books.find((item) => item.id === last.book_id) ?? (await apiClient.getBook(last.book_id));
      await loadChapter(book, last.chapter_index, { resume: true, autoplay: true });
      router.push('/player');
    } catch {
      if (heroBook) handleOpenBook(heroBook);
    } finally {
      setResuming(false);
    }
  };

  return (
    <SafeAreaView style={[styles.root, { backgroundColor: colors.canvas }]} edges={['top']}>
      <ScrollView contentContainerStyle={styles.scrollContent} showsVerticalScrollIndicator={false}>
        <View style={styles.header}>
          <Text style={[CHROME_TYPE.screenTitle, { color: colors.primaryInk }]}>Library</Text>
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
            <SignInButton />
            <Pressable
              onPress={toggleTheme}
              style={[styles.themeBtn, { backgroundColor: colors.surface, borderColor: colors.border }]}
              accessibilityLabel="Toggle light or dark theme"
            >
              <Ionicons
                name={isDark ? 'sunny-outline' : 'moon-outline'}
                size={18}
                color={colors.primaryInk}
              />
            </Pressable>
          </View>
        </View>

        <ScrollView
          horizontal
          showsHorizontalScrollIndicator={false}
          contentContainerStyle={styles.filterRow}
        >
          {FILTERS.map((f) => {
            const active = filter === f.key;
            return (
              <Pressable
                key={f.key}
                onPress={() => setFilter(f.key)}
                style={[
                  styles.chip,
                  {
                    backgroundColor: active ? colors.primaryInk : colors.surface,
                    borderColor: colors.border,
                  },
                ]}
              >
                <Text
                  style={[
                    styles.chipText,
                    { color: active ? colors.canvas : colors.primaryInk },
                  ]}
                >
                  {f.label}
                </Text>
              </Pressable>
            );
          })}
        </ScrollView>

        {heroBook && (
          <Pressable
            onPress={() => handleOpenBook(heroBook)}
            style={[
              styles.heroCard,
              { backgroundColor: colors.surface, borderColor: colors.border },
            ]}
          >
            <View style={[styles.heroCover, { backgroundColor: colors.brandAccent }]}>
              {heroBook.cover_url ? (
                <Image
                  source={{ uri: heroBook.cover_url }}
                  style={styles.heroCoverImage}
                  contentFit="cover"
                />
              ) : (
                <>
                  <Ionicons name="headset" size={30} color="#FFFFFF" />
                  <Text style={styles.heroLangBadge}>{heroBook.primary_lang.toUpperCase()}</Text>
                </>
              )}
            </View>
            <View style={styles.heroBody}>
              <Text style={[styles.heroEyebrow, { color: colors.brandAccent }]}>
                CONTINUE LISTENING
              </Text>
              <Text style={[styles.heroTitle, { color: colors.primaryInk }]} numberOfLines={2}>
                {heroBook.title}
              </Text>
              <Text style={[styles.heroAuthor, { color: colors.mutedInk }]} numberOfLines={1}>
                {heroBook.author ?? 'Audiobook Studio'}
              </Text>
              <View style={[styles.progressTrack, { backgroundColor: colors.chipBg }]}>
                <View
                  style={[
                    styles.progressFill,
                    {
                      backgroundColor: colors.brandAccent,
                      width: `${Math.round(heroProgress * 100)}%`,
                    },
                  ]}
                />
              </View>
              <View style={styles.heroMetaRow}>
                <Text style={[styles.metaText, { color: colors.mutedInk }]}>
                  {formatTimeMs(heroPositionMs)} / {formatTimeMs(heroDurationMs)}
                </Text>
                <Pressable
                  onPress={(e) => {
                    e.stopPropagation();
                    void handleResumeListening();
                  }}
                  style={[styles.heroPlayBtn, { backgroundColor: colors.brandAccent }]}
                >
                  <Ionicons name={isPlaying ? 'pause' : 'play'} size={14} color="#FFFFFF" />
                  <Text style={styles.heroPlayLabel}>
                    {resuming ? 'Loading' : isPlaying ? 'Pause' : 'Resume'}
                  </Text>
                </Pressable>
              </View>
            </View>
          </Pressable>
        )}

        <Text style={[CHROME_TYPE.sectionTitle, styles.shelfHeading, { color: colors.primaryInk }]}>
          Your Shelf
        </Text>

        {!booksLoaded ? (
          <View style={styles.loadingShelf}>
            <ActivityIndicator size="large" color={colors.brandAccent} />
          </View>
        ) : null}

        <View style={styles.grid}>
          {visibleBooks.map((book, idx) => {
            const offline = Boolean(offlineIds[book.id]);
            const isRendering = book.status === 'rendering' || book.status === 'directing';
            const isInProgress = ['uploaded', 'parsing', 'directing', 'rendering'].includes(
              book.status,
            );
            const display = isInProgress ? formatBookProgress(book) : null;
            const cardAccent = colors.characterAccents[idx % colors.characterAccents.length];

            return (
              <Pressable
                key={book.id}
                onPress={() => handleOpenBook(book)}
                style={[
                  styles.gridCard,
                  { backgroundColor: colors.surface, borderColor: colors.border },
                ]}
              >
                <View style={[styles.bookCover, { backgroundColor: cardAccent }]}>
                  {book.cover_url ? (
                    <Image
                      source={{ uri: book.cover_url }}
                      style={styles.bookCoverImage}
                      contentFit="cover"
                    />
                  ) : (
                    <Ionicons name="book-outline" size={28} color="#FFFFFF" />
                  )}
                  {offline && (
                    <View style={styles.offlineBadge}>
                      <Ionicons name="checkmark-circle" size={14} color="#FFFFFF" />
                    </View>
                  )}
                  {isRendering && (
                    <View style={styles.renderingBadge}>
                      <ActivityIndicator size="small" color="#FFFFFF" />
                    </View>
                  )}
                </View>

                <Text style={[styles.gridTitle, { color: colors.primaryInk }]} numberOfLines={2}>
                  {book.title}
                </Text>
                <Text style={[styles.gridMeta, { color: colors.mutedInk }]} numberOfLines={1}>
                  {book.mode === 'fiction' ? 'Fiction' : 'Non-Fiction'} · {book.chapters?.length ?? 0} ch
                </Text>
                {display ? (
                  <>
                    <Text
                      style={[styles.progressPosition, { color: colors.primaryInk }]}
                      numberOfLines={3}
                    >
                      {display.positionText}
                    </Text>
                    <JobProgressMeter display={display} />
                  </>
                ) : null}

                <View style={styles.gridFooter}>
                  <Text style={[styles.statusText, { color: colors.brandAccent }]}>
                    {book.status.replace(/_/g, ' ')}
                  </Text>
                  <Pressable
                    onPress={(e) => {
                      e.stopPropagation();
                      void handleOfflineDownload(book);
                    }}
                    hitSlop={6}
                  >
                    {downloadingId === book.id ? (
                      <ActivityIndicator size="small" color={colors.mutedInk} />
                    ) : (
                      <Ionicons
                        name={offline ? 'cloud-done-outline' : 'cloud-download-outline'}
                        size={16}
                        color={colors.mutedInk}
                      />
                    )}
                  </Pressable>
                </View>
              </Pressable>
            );
          })}
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  scrollContent: {
    paddingHorizontal: 18,
    paddingTop: 12,
    paddingBottom: 170,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 14,
  },
  themeBtn: {
    width: 38,
    height: 38,
    borderRadius: 19,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  filterRow: {
    gap: 8,
    paddingBottom: 16,
  },
  chip: {
    paddingHorizontal: 14,
    paddingVertical: 7,
    borderRadius: 999,
    borderWidth: 1,
  },
  chipText: {
    fontSize: 13,
    fontWeight: '600',
  },
  heroCard: {
    flexDirection: 'row',
    borderRadius: 20,
    borderWidth: 1,
    padding: 14,
    marginBottom: 22,
    gap: 14,
  },
  heroCover: {
    width: 92,
    height: 124,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    overflow: 'hidden',
  },
  heroCoverImage: {
    width: '100%',
    height: '100%',
  },
  heroLangBadge: {
    marginTop: 8,
    fontSize: 10,
    fontWeight: '700',
    color: 'rgba(255,255,255,0.9)',
    letterSpacing: 1,
  },
  heroBody: {
    flex: 1,
    justifyContent: 'space-between',
  },
  heroEyebrow: {
    fontSize: 10,
    fontWeight: '700',
    letterSpacing: 1.1,
  },
  heroTitle: {
    fontSize: 18,
    fontWeight: '700',
    lineHeight: 23,
  },
  heroAuthor: {
    fontSize: 13,
  },
  progressTrack: {
    height: 5,
    borderRadius: 999,
    overflow: 'hidden',
    marginVertical: 6,
  },
  progressFill: {
    height: '100%',
    borderRadius: 999,
  },
  heroMetaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  metaText: {
    fontSize: 12,
    fontWeight: '500',
  },
  heroPlayBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 999,
  },
  heroPlayLabel: {
    color: '#FFFFFF',
    fontSize: 12,
    fontWeight: '600',
  },
  shelfHeading: {
    marginBottom: 12,
  },
  loadingShelf: {
    alignItems: 'center',
    paddingVertical: 28,
  },
  grid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 12,
  },
  gridCard: {
    width: '48%',
    borderRadius: 18,
    borderWidth: 1,
    padding: 12,
  },
  bookCover: {
    height: 148,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 10,
    overflow: 'hidden',
  },
  bookCoverImage: {
    width: 92,
    height: 128,
    borderRadius: 8,
  },
  offlineBadge: {
    position: 'absolute',
    top: 8,
    right: 8,
    backgroundColor: 'rgba(0,0,0,0.45)',
    borderRadius: 999,
    padding: 3,
  },
  renderingBadge: {
    position: 'absolute',
    bottom: 8,
    right: 8,
    backgroundColor: 'rgba(0,0,0,0.5)',
    borderRadius: 999,
    padding: 4,
  },
  gridTitle: {
    fontSize: 14,
    fontWeight: '600',
    marginBottom: 2,
  },
  gridMeta: {
    fontSize: 12,
    marginBottom: 8,
  },
  progressPosition: {
    fontSize: 11,
    lineHeight: 15,
    fontWeight: '600',
    marginBottom: 6,
  },
  gridFooter: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  statusText: {
    fontSize: 10,
    fontWeight: '700',
    textTransform: 'uppercase',
  },
});
