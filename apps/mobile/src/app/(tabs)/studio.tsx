import { Ionicons } from '@expo/vector-icons';
import * as DocumentPicker from 'expo-document-picker';
import { router } from 'expo-router';
import React, { useCallback, useEffect, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { apiClient } from '@/api/client';
import type { BookResponse } from '@/api/generated';
import { useAuth } from '@/auth/AuthProvider';
import { CastAndScriptSheet } from '@/components/CastAndScriptSheet';
import {
  ImportSettingsSheet,
  type SelectedSourceFile,
} from '@/components/ImportSettingsSheet';
import { SignInButton } from '@/components/SignInButton';
import { useRealtimeUpdates } from '@/hooks/useRealtimeUpdates';
import { useTheme } from '@/theme/ThemeProvider';
import { CHROME_TYPE } from '@/theme/typography';

const PIPELINE_STEPS = ['parsing', 'directing', 'awaiting_cast_review', 'rendering', 'ready'] as const;

export default function StudioScreen() {
  const { colors } = useTheme();
  const { canSaveUserData, session } = useAuth();
  const [books, setBooks] = useState<BookResponse[]>([]);
  const [pickedFile, setPickedFile] = useState<SelectedSourceFile | null>(null);
  const [selectedBookForCast, setSelectedBookForCast] = useState<BookResponse | null>(null);

  const loadBooks = useCallback(async () => {
    const list = await apiClient.listBooks();
    setBooks(list);
  }, []);

  useEffect(() => {
    void loadBooks();
  }, [loadBooks, session?.access_token]);

  useRealtimeUpdates(
    useCallback(
      (evt) => {
        if (evt.table === 'books' || evt.table === 'chapters') {
          void loadBooks();
        }
      },
      [loadBooks],
    ),
  );

  const hasInProgressBooks = books.some((book) =>
    ['uploaded', 'parsing', 'directing', 'rendering'].includes(book.status),
  );
  useEffect(() => {
    if (!hasInProgressBooks) return;
    const timer = setInterval(() => {
      void loadBooks();
    }, 2500);
    return () => clearInterval(timer);
  }, [hasInProgressBooks, loadBooks]);

  const requireSignInToSave = (): boolean => {
    if (canSaveUserData) return true;
    router.push('/login');
    return false;
  };

  const handlePickDocument = async () => {
    if (!requireSignInToSave()) return;
    const res = await DocumentPicker.getDocumentAsync({
      type: ['application/pdf', 'application/epub+zip'],
      copyToCacheDirectory: true,
    });
    if (res.canceled || !res.assets?.[0]) return;
    const asset = res.assets[0];
    const fmt: 'pdf' | 'epub' = asset.name.toLowerCase().endsWith('.pdf') ? 'pdf' : 'epub';
    setPickedFile({
      uri: asset.uri,
      name: asset.name,
      format: fmt,
      sizeBytes: asset.size,
    });
  };

  const handleLoadSampleBook = () => {
    if (!requireSignInToSave()) return;
    const demoKey =
      books.find((b) => b.source_r2_key.endsWith('.epub'))?.source_r2_key ??
      'uploads/00000000-0000-4000-8000-000000000001/00000000-0000-4000-8000-00000000d001/source.epub';
    setPickedFile({
      uri: `${apiClient.baseUrl}/v1/local-storage/${demoKey}`,
      name: 'Victoria_Harbour_Nocturne.epub',
      format: 'epub',
      sizeBytes: 42_000,
    });
  };

  const needsCasting = books.filter((b) => b.status === 'awaiting_cast_review');
  const inProgress = books.filter((b) =>
    ['uploaded', 'parsing', 'directing', 'rendering'].includes(b.status),
  );

  return (
    <SafeAreaView style={[styles.root, { backgroundColor: colors.canvas }]} edges={['top']}>
      <ScrollView contentContainerStyle={styles.content} showsVerticalScrollIndicator={false}>
        <View style={styles.header}>
          <Text style={[CHROME_TYPE.screenTitle, { color: colors.primaryInk }]}>Studio</Text>
          <SignInButton />
        </View>
        <Text style={[CHROME_TYPE.body, { color: colors.mutedInk, marginTop: 4, marginBottom: 18 }]}>
          Import a book to run whole-book directing, character bios, and auto-casting.
        </Text>
        {!canSaveUserData ? (
          <Pressable
            onPress={() => router.push('/login')}
            accessibilityRole="button"
            accessibilityLabel="Sign in to save books"
            style={[styles.signInBanner, { backgroundColor: colors.activeLineFill, borderColor: colors.brandAccent }]}
          >
            <Text style={[styles.signInBannerTitle, { color: colors.primaryInk }]}>
              Sign in to save books
            </Text>
            <Text style={[styles.signInBannerBody, { color: colors.mutedInk }]}>
              Uploaded books stay on your account after reload. Demo titles remain available without
              an account.
            </Text>
          </Pressable>
        ) : null}

        {/* Top dashed dropzone */}
        <Pressable
          onPress={() => void handlePickDocument()}
          style={[
            styles.dropzone,
            { backgroundColor: colors.surface, borderColor: colors.brandAccent },
          ]}
        >
          <View style={[styles.dropIcon, { backgroundColor: colors.activeLineFill }]}>
            <Ionicons name="cloud-upload-outline" size={26} color={colors.brandAccent} />
          </View>
          <Text style={[styles.dropTitle, { color: colors.primaryInk }]}>
            Import PDF or EPUB
          </Text>
          <Text style={[styles.dropSub, { color: colors.mutedInk }]}>
            Supports EN, Mandarin, Cantonese & HK code-switching
          </Text>
          <Pressable
            onPress={(e) => {
              e.stopPropagation();
              handleLoadSampleBook();
            }}
            style={[styles.sampleLink, { backgroundColor: colors.chipBg }]}
          >
            <Text style={[styles.sampleLinkText, { color: colors.primaryInk }]}>
              Try Sample Bilingual EPUB
            </Text>
          </Pressable>
        </Pressable>

        {/* Needs Casting pinned cards */}
        {needsCasting.length > 0 && (
          <View style={styles.section}>
            <Text style={[CHROME_TYPE.sectionTitle, { color: colors.primaryInk, marginBottom: 10 }]}>
              Needs Casting ({needsCasting.length})
            </Text>
            {needsCasting.map((book) => (
              <Pressable
                key={book.id}
                onPress={() => setSelectedBookForCast(book)}
                style={[
                  styles.castCard,
                  { backgroundColor: colors.surface, borderColor: colors.brandAccent },
                ]}
              >
                <View style={{ flex: 1 }}>
                  <Text style={[styles.cardEyebrow, { color: colors.brandAccent }]}>
                    READY TO CAST
                  </Text>
                  <Text style={[styles.cardTitle, { color: colors.primaryInk }]} numberOfLines={1}>
                    {book.title}
                  </Text>
                  <Text style={[styles.cardMeta, { color: colors.mutedInk }]}>
                    {book.mode} · {book.primary_lang.toUpperCase()}
                  </Text>
                </View>
                <View style={[styles.reviewBtn, { backgroundColor: colors.brandAccent }]}>
                  <Text style={styles.reviewBtnText}>Review Cast</Text>
                </View>
              </Pressable>
            ))}
          </View>
        )}

        {/* Live In-Progress Queue */}
        <View style={styles.section}>
          <Text style={[CHROME_TYPE.sectionTitle, { color: colors.primaryInk, marginBottom: 10 }]}>
            In-Progress Queue
          </Text>
          {inProgress.length === 0 ? (
            <View style={[styles.emptyBox, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <Text style={[styles.emptyText, { color: colors.mutedInk }]}>
                No books currently directing or rendering.
              </Text>
            </View>
          ) : (
            inProgress.map((book) => {
              const progress = (book.progress_json ?? {}) as Record<string, unknown>;
              const done = Number(progress.chapters_done ?? 0);
              const total = Math.max(1, Number(progress.chapters_total ?? 1));
              const stepIdx = PIPELINE_STEPS.indexOf(
                book.status as (typeof PIPELINE_STEPS)[number],
              );
              const ratio = Math.min(1, Math.max(0.12, done / total));
              return (
                <View
                  key={book.id}
                  style={[styles.queueCard, { backgroundColor: colors.surface, borderColor: colors.border }]}
                >
                  <View style={styles.queueHeader}>
                    <Text style={[styles.cardTitle, { color: colors.primaryInk, flex: 1 }]} numberOfLines={1}>
                      {book.title}
                    </Text>
                    <Text style={[styles.stageBadge, { color: colors.brandAccent }]}>
                      {book.status.replace(/_/g, ' ')}
                    </Text>
                  </View>
                  <Text style={[styles.cardMeta, { color: colors.mutedInk, marginTop: 4 }]}>
                    Parsing → Directing ({done}/{total}) → Bios → Auto-Casting
                  </Text>
                  <View style={[styles.track, { backgroundColor: colors.chipBg }]}>
                    <View
                      style={[
                        styles.fill,
                        { backgroundColor: colors.brandAccent, width: `${Math.round(ratio * 100)}%` },
                      ]}
                    />
                  </View>
                  <Text style={[styles.stepMeta, { color: colors.mutedInk }]}>
                    Stage {Math.max(1, stepIdx + 1)} of {PIPELINE_STEPS.length}
                  </Text>
                </View>
              );
            })
          )}
        </View>
      </ScrollView>

      <ImportSettingsSheet
        visible={pickedFile !== null}
        file={pickedFile}
        onClose={() => setPickedFile(null)}
        onBookCreated={(book) => {
          setBooks((prev) => [book, ...prev.filter((b) => b.id !== book.id)]);
        }}
      />

      <CastAndScriptSheet
        visible={selectedBookForCast !== null}
        book={selectedBookForCast}
        onClose={() => setSelectedBookForCast(null)}
        onRenderStarted={(updated) => {
          setBooks((prev) => prev.map((b) => (b.id === updated.id ? updated : b)));
        }}
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  content: { paddingHorizontal: 18, paddingTop: 12, paddingBottom: 170 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
  },
  signInBanner: {
    borderWidth: 1,
    borderRadius: 14,
    padding: 14,
    marginBottom: 16,
    gap: 4,
  },
  signInBannerTitle: { fontSize: 14, fontWeight: '700' },
  signInBannerBody: { fontSize: 12, lineHeight: 17 },
  dropzone: {
    borderWidth: 1.5,
    borderStyle: 'dashed',
    borderRadius: 20,
    paddingVertical: 26,
    paddingHorizontal: 18,
    alignItems: 'center',
    marginBottom: 22,
  },
  dropIcon: {
    width: 54,
    height: 54,
    borderRadius: 27,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 10,
  },
  dropTitle: { fontSize: 17, fontWeight: '700', marginBottom: 4 },
  dropSub: { fontSize: 12, textAlign: 'center', marginBottom: 12 },
  sampleLink: { paddingHorizontal: 14, paddingVertical: 7, borderRadius: 999 },
  sampleLinkText: { fontSize: 12, fontWeight: '600' },
  section: { marginBottom: 22 },
  castCard: {
    flexDirection: 'row',
    alignItems: 'center',
    borderWidth: 1,
    borderRadius: 16,
    padding: 14,
    gap: 12,
    marginBottom: 10,
  },
  cardEyebrow: { fontSize: 10, fontWeight: '700', letterSpacing: 1, marginBottom: 2 },
  cardTitle: { fontSize: 15, fontWeight: '700' },
  cardMeta: { fontSize: 12, marginTop: 2 },
  reviewBtn: { paddingHorizontal: 14, paddingVertical: 9, borderRadius: 999 },
  reviewBtnText: { color: '#FFFFFF', fontSize: 12, fontWeight: '700' },
  emptyBox: {
    borderWidth: 1,
    borderRadius: 14,
    padding: 18,
    alignItems: 'center',
  },
  emptyText: { fontSize: 13 },
  queueCard: {
    borderWidth: 1,
    borderRadius: 16,
    padding: 14,
    marginBottom: 10,
  },
  queueHeader: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  stageBadge: { fontSize: 11, fontWeight: '700', textTransform: 'uppercase' },
  track: { height: 6, borderRadius: 999, overflow: 'hidden', marginTop: 10 },
  fill: { height: '100%', borderRadius: 999 },
  stepMeta: { fontSize: 11, marginTop: 6 },
});
