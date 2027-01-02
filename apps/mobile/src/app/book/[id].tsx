import { Ionicons } from '@expo/vector-icons';
import { Image } from 'expo-image';
import { router, useLocalSearchParams } from 'expo-router';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
  type ScrollViewInstance,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { apiClient } from '@/api/client';
import { getCachedBooks } from '@/api/catalogCache';
import type { BookResponse, ChapterSummaryResponse } from '@/api/generated';
import { useAuth } from '@/auth/AuthProvider';
import { useAudioPlayer } from '@/audio/AudioPlayerContext';
import { useListeningProgress } from '@/audio/ListeningProgressProvider';
import { getTrackPlayer } from '@/audio/trackPlayerService';
import { deleteOfflineBook } from '@/audio/offlineManager';
import { CastAndScriptSheet } from '@/components/CastAndScriptSheet';
import { DeleteBookSheet } from '@/components/DeleteBookSheet';
import { useRealtimeUpdates } from '@/hooks/useRealtimeUpdates';
import { useTheme } from '@/theme/ThemeProvider';
import { CHROME_TYPE } from '@/theme/typography';
import {
  advanceDeleteConfirm,
  canShowDeleteBook,
  type DeleteConfirmStep,
} from '@/utils/bookDelete';
import { isChapterRendered } from '@/utils/chapterSelect';
import {
  chapterListScrollKey,
  chapterReadPercent,
  formatChapterReadLabel,
  isChapterFullyRead,
  lastChapterIndexForBook,
} from '@/utils/listeningProgress';
import { formatTimeMs } from '@/utils/syncSearch';

export default function BookDetailScreen() {
  const { colors } = useTheme();
  const { id } = useLocalSearchParams<{ id: string }>();
  const { canSaveUserData } = useAuth();
  const { loadChapter, unloadBook } = useAudioPlayer();
  const { snapshot, ready: progressReady, getChapterProgress, ensureReady } =
    useListeningProgress();
  const [book, setBook] = useState<BookResponse | null>(
    () => getCachedBooks()?.find((item) => item.id === id) ?? null,
  );
  const scrollRef = useRef<ScrollViewInstance>(null);
  const chaptersBlockY = useRef(0);
  const chapterOffsets = useRef<Record<number, number>>({});
  const positionedScrollKey = useRef<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openingChapter, setOpeningChapter] = useState<number | null>(null);
  const [deleteStep, setDeleteStep] = useState<DeleteConfirmStep>('idle');
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [castVisible, setCastVisible] = useState(false);

  const refreshBook = useCallback(async () => {
    if (!id) return;
    try {
      const next = await apiClient.getBook(id);
      setBook(next);
      setError(null);
    } catch (err) {
      setError(String(err));
    }
  }, [id]);

  useEffect(() => {
    const cached = getCachedBooks()?.find((item) => item.id === id) ?? null;
    if (cached) setBook(cached);
    void refreshBook();
  }, [id, refreshBook]);

  useRealtimeUpdates(
    useCallback(
      (evt) => {
        if (evt.table === 'books' || evt.table === 'chapters') {
          void refreshBook();
        }
      },
      [refreshBook],
    ),
  );

  const hasUnrenderedChapters = Boolean(
    book?.chapters?.some((chapter) => !isChapterRendered(chapter)),
  );
  useEffect(() => {
    if (!hasUnrenderedChapters) return;
    const timer = setInterval(() => {
      void refreshBook();
    }, 2500);
    return () => clearInterval(timer);
  }, [hasUnrenderedChapters, refreshBook]);

  const positionChapterList = useCallback(() => {
    if (!book || !progressReady) return;
    const scrollKey = chapterListScrollKey(book.id, snapshot);
    if (positionedScrollKey.current === scrollKey) return;
    const targetIndex = lastChapterIndexForBook(book.id, book.chapters ?? [], snapshot);
    const rowY = chapterOffsets.current[targetIndex];
    if (rowY === undefined) return;
    scrollRef.current?.scrollTo({
      y: Math.max(0, chaptersBlockY.current + rowY - 12),
      animated: false,
    });
    positionedScrollKey.current = scrollKey;
  }, [book, progressReady, snapshot]);

  useEffect(() => {
    positionedScrollKey.current = null;
    chapterOffsets.current = {};
  }, [id]);

  useEffect(() => {
    positionChapterList();
  }, [positionChapterList, book?.chapters?.length]);

  const handleSelectChapter = async (chapter: ChapterSummaryResponse) => {
    if (!book || !isChapterRendered(chapter)) return;
    (getTrackPlayer() as { unlock?: () => void } | null)?.unlock?.();
    setOpeningChapter(chapter.chapter_index);
    try {
      await ensureReady();
      await loadChapter(book, chapter.chapter_index, { resume: true, autoplay: true });
      router.push('/player');
    } finally {
      setOpeningChapter(null);
    }
  };

  const showDelete = Boolean(book && canSaveUserData && canShowDeleteBook(book));
  const canRecast = Boolean(
    book &&
      showDelete &&
      (book.status === 'ready' || book.status === 'awaiting_cast_review'),
  );

  const handleDeleteAction = (action: 'start' | 'continue' | 'confirm' | 'cancel') => {
    if (action === 'confirm') {
      const next = advanceDeleteConfirm(deleteStep, action);
      if (next.shouldDelete) {
        void confirmDeleteBook();
      }
      return;
    }
    const next = advanceDeleteConfirm(deleteStep, action);
    setDeleteStep(next.step);
    if (action === 'cancel') {
      setDeleteError(null);
    }
  };

  const confirmDeleteBook = async () => {
    if (!book) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await apiClient.deleteBook(book.id);
      deleteOfflineBook(book.id);
      await unloadBook(book.id);
      setDeleteStep('idle');
      router.replace('/(tabs)/library');
    } catch (err) {
      setDeleteError(String(err));
      setDeleteStep('idle');
    } finally {
      setDeleting(false);
    }
  };

  const description = book?.description?.trim() ?? '';
  const catalogDescription = book?.description_source === 'catalog';

  return (
    <SafeAreaView style={[styles.root, { backgroundColor: colors.canvas }]} edges={['top']}>
      <View style={styles.topBar}>
        <Pressable
          onPress={() => router.back()}
          hitSlop={10}
          accessibilityLabel="Back to library"
          style={styles.backBtn}
        >
          <Ionicons name="chevron-back" size={24} color={colors.primaryInk} />
        </Pressable>
        <Text style={[styles.topTitle, { color: colors.primaryInk }]}>Book</Text>
        <View style={{ width: 32 }} />
      </View>

      {!book && !error ? (
        <View style={styles.centered}>
          <ActivityIndicator size="large" color={colors.brandAccent} />
        </View>
      ) : error && !book ? (
        <View style={styles.centered}>
          <Text style={[CHROME_TYPE.body, { color: colors.mutedInk, textAlign: 'center' }]}>
            {error}
          </Text>
        </View>
      ) : book ? (
        <ScrollView
          ref={scrollRef}
          contentContainerStyle={styles.content}
          showsVerticalScrollIndicator={false}
        >
          <View style={styles.hero}>
            <View style={[styles.cover, { backgroundColor: colors.brandAccent }]}>
              {book.cover_url ? (
                <Image
                  source={{ uri: book.cover_url }}
                  style={styles.coverImage}
                  contentFit="cover"
                  accessibilityLabel={`${book.title} cover`}
                />
              ) : (
                <Ionicons name="book-outline" size={42} color="#FFFFFF" />
              )}
            </View>
            <View style={styles.heroText}>
              <Text style={[styles.title, { color: colors.primaryInk }]}>{book.title}</Text>
              <Text style={[styles.author, { color: colors.mutedInk }]}>
                {book.author ?? 'Unknown author'}
              </Text>
              <Text style={[styles.meta, { color: colors.brandAccent }]}>
                {book.mode === 'fiction' ? 'Fiction' : 'Non-Fiction'} ·{' '}
                {book.primary_lang.toUpperCase()} · {book.status.replace(/_/g, ' ')}
              </Text>
            </View>
          </View>

          <Text style={[CHROME_TYPE.sectionTitle, { color: colors.primaryInk, marginBottom: 8 }]}>
            Description
          </Text>
          {description ? (
            <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              {catalogDescription ? (
                <Text style={[styles.catalogNote, { color: colors.mutedInk }]}>
                  From a public catalog listing for this title
                </Text>
              ) : null}
              <Text style={[CHROME_TYPE.body, { color: colors.primaryInk }]}>{description}</Text>
            </View>
          ) : (
            <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <Text style={[CHROME_TYPE.body, { color: colors.mutedInk }]}>
                No description is available for this book.
              </Text>
            </View>
          )}

          <Text
            style={[
              CHROME_TYPE.sectionTitle,
              { color: colors.primaryInk, marginTop: 22, marginBottom: 8 },
            ]}
          >
            Chapters
          </Text>
          {(book.chapters ?? []).length === 0 ? (
            <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <Text style={[CHROME_TYPE.body, { color: colors.mutedInk }]}>
                Chapters will appear here after the book is parsed.
              </Text>
            </View>
          ) : (
            <View
              onLayout={(event) => {
                chaptersBlockY.current = event.nativeEvent.layout.y;
                positionChapterList();
              }}
            >
            {(book.chapters ?? []).map((chapter) => {
              const rendered = isChapterRendered(chapter);
              const opening = openingChapter === chapter.chapter_index;
              const progress = getChapterProgress(book.id, chapter.id);
              const percent = chapterReadPercent(progress, chapter.duration_ms);
              const fullyRead = isChapterFullyRead(progress, chapter.duration_ms);
              return (
                <Pressable
                  key={chapter.id}
                  disabled={!rendered || openingChapter !== null}
                  onPress={() => void handleSelectChapter(chapter)}
                  onLayout={(event) => {
                    chapterOffsets.current[chapter.chapter_index] = event.nativeEvent.layout.y;
                    positionChapterList();
                  }}
                  accessibilityRole="button"
                  accessibilityState={{ disabled: !rendered }}
                  accessibilityLabel={
                    rendered
                      ? `Play ${chapter.title}, ${formatChapterReadLabel(percent)}`
                      : `${chapter.title} is not rendered yet`
                  }
                  style={[
                    styles.chapterRow,
                    {
                      backgroundColor: colors.surface,
                      borderColor: colors.border,
                      opacity: rendered ? 1 : 0.45,
                    },
                  ]}
                >
                  <View style={{ flex: 1 }}>
                    <Text
                      style={[
                        styles.chapterTitle,
                        { color: rendered ? colors.primaryInk : colors.mutedInk },
                      ]}
                    >
                      {chapter.title}
                    </Text>
                    <Text style={[styles.chapterMeta, { color: colors.mutedInk }]}>
                      {rendered
                        ? `${formatChapterReadLabel(percent)}${
                            chapter.duration_ms ? ` · ${formatTimeMs(chapter.duration_ms)}` : ''
                          }`
                        : 'Not rendered yet'}
                    </Text>
                  </View>
                  {fullyRead ? (
                    <View
                      style={[styles.readCheck, { borderColor: colors.success }]}
                      accessibilityLabel={`${chapter.title} fully read`}
                    >
                      <Ionicons name="checkmark" size={14} color={colors.success} />
                    </View>
                  ) : null}
                  {opening ? (
                    <ActivityIndicator size="small" color={colors.brandAccent} />
                  ) : (
                    <Ionicons
                      name={rendered ? 'play-circle-outline' : 'lock-closed-outline'}
                      size={22}
                      color={rendered ? colors.brandAccent : colors.mutedInk}
                    />
                  )}
                </Pressable>
              );
            })}
            </View>
          )}

          {canRecast ? (
            <Pressable
              onPress={() => setCastVisible(true)}
              accessibilityRole="button"
              accessibilityLabel="Recast voices"
              style={[styles.recastBtn, { backgroundColor: colors.brandAccent }]}
            >
              <Ionicons name="mic-outline" size={16} color="#FFFFFF" />
              <Text style={styles.recastBtnText}>Recast voices</Text>
            </Pressable>
          ) : null}

          {showDelete ? (
            <Pressable
              onPress={() => handleDeleteAction('start')}
              accessibilityRole="button"
              accessibilityLabel="Delete this book"
              style={[styles.deleteBtn, { borderColor: colors.danger }]}
            >
              <Ionicons name="trash-outline" size={16} color={colors.danger} />
              <Text style={[styles.deleteBtnText, { color: colors.danger }]}>Delete book</Text>
            </Pressable>
          ) : null}
          {deleteError ? (
            <Text style={[styles.deleteError, { color: colors.danger }]}>{deleteError}</Text>
          ) : null}
        </ScrollView>
      ) : null}

      {book ? (
        <CastAndScriptSheet
          visible={castVisible}
          book={book}
          onClose={() => setCastVisible(false)}
          onRenderStarted={(updated) => {
            setBook(updated);
            setCastVisible(false);
          }}
        />
      ) : null}

      {book ? (
        <DeleteBookSheet
          step={deleteStep}
          bookTitle={book.title}
          deleting={deleting}
          onContinue={() => handleDeleteAction('continue')}
          onConfirm={() => handleDeleteAction('confirm')}
          onCancel={() => handleDeleteAction('cancel')}
        />
      ) : null}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  topBar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 10,
  },
  backBtn: { width: 32, height: 32, alignItems: 'center', justifyContent: 'center' },
  topTitle: { fontSize: 16, fontWeight: '700' },
  centered: { flex: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 24 },
  content: { paddingHorizontal: 18, paddingBottom: 170 },
  hero: { flexDirection: 'row', gap: 16, marginBottom: 22 },
  cover: {
    width: 112,
    height: 156,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
    overflow: 'hidden',
  },
  coverImage: { width: '100%', height: '100%' },
  heroText: { flex: 1, justifyContent: 'center', gap: 6 },
  title: { fontSize: 22, fontWeight: '700', lineHeight: 28 },
  author: { fontSize: 14 },
  meta: { fontSize: 12, fontWeight: '700', textTransform: 'uppercase' },
  card: { borderWidth: 1, borderRadius: 16, padding: 14, gap: 8 },
  catalogNote: { fontSize: 11, fontWeight: '600', letterSpacing: 0.2 },
  chapterRow: {
    flexDirection: 'row',
    alignItems: 'center',
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 14,
    paddingVertical: 14,
    marginBottom: 10,
    gap: 12,
  },
  chapterTitle: { fontSize: 15, fontWeight: '600' },
  chapterMeta: { fontSize: 12, marginTop: 3 },
  readCheck: {
    width: 22,
    height: 22,
    borderRadius: 11,
    borderWidth: 1.5,
    alignItems: 'center',
    justifyContent: 'center',
  },
  recastBtn: {
    marginTop: 22,
    borderRadius: 14,
    paddingVertical: 14,
    alignItems: 'center',
    justifyContent: 'center',
    flexDirection: 'row',
    gap: 8,
  },
  recastBtnText: { color: '#FFFFFF', fontSize: 15, fontWeight: '700' },
  deleteBtn: {
    marginTop: 28,
    borderWidth: 1,
    borderRadius: 999,
    paddingVertical: 12,
    paddingHorizontal: 16,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
  },
  deleteBtnText: { fontSize: 14, fontWeight: '700' },
  deleteError: { fontSize: 13, marginTop: 10, textAlign: 'center' },
});
