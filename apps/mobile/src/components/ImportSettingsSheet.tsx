import { Ionicons } from '@expo/vector-icons';
import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { apiClient } from '@/api/client';
import type { BookResponse } from '@/api/generated';
import { useTheme } from '@/theme/ThemeProvider';

export interface SelectedSourceFile {
  uri: string | null;
  name: string;
  format: 'pdf' | 'epub';
  sizeBytes?: number;
}

export interface ImportSettingsSheetProps {
  visible: boolean;
  file: SelectedSourceFile | null;
  onClose: () => void;
  onBookCreated: (book: BookResponse) => void;
}

type BookMode = 'fiction' | 'nonfiction';
type LangCode = 'yue' | 'en' | 'zh';
type CantoneseRegister = 'literary_yue' | 'adapted_yue';
type SoundscapeMode = 'clean' | 'audio_drama';
type TtsEngine = 'voxcpm2' | 'doubao_pro';
type PacingPreset = 'measured' | 'balanced' | 'brisk';
type CastScope = 'full' | 'leads_only';

function isAbortError(err: unknown): boolean {
  if (!(err instanceof Error)) return false;
  return err.name === 'AbortError' || err.message.toLowerCase().includes('aborted');
}

async function recoverCreatedBook(
  bookId: string | null | undefined,
  err: unknown,
): Promise<BookResponse | null> {
  if (!bookId || !isAbortError(err)) return null;
  const listed = await apiClient.listBooks();
  return listed.find((book) => book.id === bookId) ?? null;
}

export function ImportSettingsSheet({
  visible,
  file,
  onClose,
  onBookCreated,
}: ImportSettingsSheetProps) {
  const { colors } = useTheme();
  const [title, setTitle] = useState<string>('');
  const [author, setAuthor] = useState<string>('');
  const [mode, setMode] = useState<BookMode>('fiction');
  const [primaryLang, setPrimaryLang] = useState<LangCode>('yue');
  const [cantoneseRegister, setCantoneseRegister] =
    useState<CantoneseRegister>('adapted_yue');
  const [soundscapeMode, setSoundscapeMode] = useState<SoundscapeMode>('audio_drama');
  const [ttsEngine, setTtsEngine] = useState<TtsEngine>('voxcpm2');
  const [pacing, setPacing] = useState<PacingPreset>('balanced');
  const [castScope, setCastScope] = useState<CastScope>('full');
  const [skipFootnotes, setSkipFootnotes] = useState<boolean>(true);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!file) return;
    const stem = file.name.replace(/\.(epub|pdf)$/i, '').replace(/[_-]+/g, ' ').trim();
    setTitle(stem || 'Imported Book');
    setAuthor('');
  }, [file]);

  if (!file) {
    return null;
  }

  const sizeMb = Math.max(0.2, (file.sizeBytes ?? 850_000) / (1024 * 1024));
  const estChapters = Math.max(1, Math.min(80, Math.round(sizeMb * 6)));
  const estCostNum = +(0.12 + estChapters * 0.08).toFixed(2);
  const estCostUsd = estCostNum.toFixed(2);
  const exceedsCostAlert = estCostNum > 3.0;
  const estMinutes = Math.max(2, Math.round(estChapters * 1.4));

  const handleAnalyze = async () => {
    setSubmitting(true);
    setErrorMsg(null);
    try {
      if (!file.uri) {
        throw new Error('No source file was selected.');
      }

      const contentType =
        file.format === 'epub' ? 'application/epub+zip' : 'application/pdf';
      const presign = await apiClient.presignBookUpload({
        source_format: file.format,
        content_type: contentType,
      });
      const resp = await fetch(file.uri);
      const blob = await resp.blob();
      const putResp = await fetch(presign.upload_url, {
        method: 'PUT',
        headers: { 'Content-Type': contentType },
        body: blob,
      });
      if (!putResp.ok) {
        throw new Error(`Upload failed (HTTP ${putResp.status}).`);
      }

      const createBody = {
        id: presign.resource_id,
        title: title.trim() || 'Imported Book',
        author: author.trim() || null,
        source_r2_key: presign.r2_key,
        source_format: file.format,
        mode,
        soundscape_mode: soundscapeMode,
        tts_engine: ttsEngine,
        primary_lang: primaryLang,
        cantonese_register:
          primaryLang === 'en' ? 'literary_yue' : cantoneseRegister,
        settings_json: {
          pacing_preset: pacing,
          cast_scope: castScope,
          footnote_mode: skipFootnotes ? 'skip' : 'inline',
        },
      };
      let created: BookResponse;
      try {
        created = await apiClient.createBook(createBody);
      } catch (createErr) {
        const recovered = await recoverCreatedBook(presign.resource_id, createErr);
        if (!recovered) {
          throw createErr;
        }
        created = recovered;
      }
      onBookCreated(created);
      onClose();
    } catch (err) {
      const raw = err instanceof Error ? err.message : String(err);
      if (raw.includes('API 401')) {
        setErrorMsg('Sign in to save this book to your account, then try again.');
      } else {
        setErrorMsg(raw);
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: colors.overlayBg }]} onPress={onClose}>
        <Pressable
          style={[styles.sheet, { backgroundColor: colors.surface, borderColor: colors.border }]}
          onPress={(e) => e.stopPropagation()}
        >
          <View style={styles.handle} />
          <View style={styles.header}>
            <Text style={[styles.title, { color: colors.primaryInk }]}>Import Settings</Text>
            <Pressable onPress={onClose} hitSlop={8}>
              <Ionicons name="close" size={22} color={colors.mutedInk} />
            </Pressable>
          </View>

          <ScrollView showsVerticalScrollIndicator={false}>
            <View style={[styles.fileBadge, { backgroundColor: colors.activeLineFill }]}>
              <Ionicons name="document-text-outline" size={16} color={colors.brandAccent} />
              <Text style={[styles.fileBadgeText, { color: colors.primaryInk }]} numberOfLines={1}>
                {file.name} ({file.format.toUpperCase()})
              </Text>
            </View>

            <Text style={[styles.label, { color: colors.mutedInk }]}>TITLE</Text>
            <TextInput
              value={title}
              onChangeText={setTitle}
              style={[
                styles.input,
                { color: colors.primaryInk, backgroundColor: colors.canvas, borderColor: colors.border },
              ]}
            />

            <Text style={[styles.label, { color: colors.mutedInk }]}>AUTHOR (OPTIONAL)</Text>
            <TextInput
              value={author}
              onChangeText={setAuthor}
              placeholder="Detected automatically when present"
              placeholderTextColor={colors.mutedInk}
              style={[
                styles.input,
                { color: colors.primaryInk, backgroundColor: colors.canvas, borderColor: colors.border },
              ]}
            />

            <Text style={[styles.label, { color: colors.mutedInk }]}>MODE</Text>
            <View style={[styles.segmentRow, { backgroundColor: colors.chipBg }]}>
              {(['fiction', 'nonfiction'] as const).map((m) => (
                <Pressable
                  key={m}
                  onPress={() => setMode(m)}
                  style={[styles.segPill, mode === m && { backgroundColor: colors.surface }]}
                >
                  <Text
                    style={[
                      styles.segText,
                      { color: mode === m ? colors.primaryInk : colors.mutedInk },
                    ]}
                  >
                    {m === 'fiction' ? 'Fiction (Multi-Voice)' : 'Non-Fiction'}
                  </Text>
                </Pressable>
              ))}
            </View>

            <Text style={[styles.label, { color: colors.mutedInk }]}>SOUNDSCAPE</Text>
            <View style={[styles.segmentRow, { backgroundColor: colors.chipBg }]}>
              {(['audio_drama', 'clean'] as const).map((m) => (
                <Pressable
                  key={m}
                  onPress={() => setSoundscapeMode(m)}
                  style={[styles.segPill, soundscapeMode === m && { backgroundColor: colors.surface }]}
                >
                  <Text
                    style={[
                      styles.segText,
                      { color: soundscapeMode === m ? colors.primaryInk : colors.mutedInk },
                    ]}
                  >
                    {m === 'audio_drama' ? 'Audio Drama' : 'Clean Voice'}
                  </Text>
                </Pressable>
              ))}
            </View>

            <Text style={[styles.label, { color: colors.mutedInk }]}>ENGINE</Text>
            <View style={[styles.segmentRow, { backgroundColor: colors.chipBg }]}>
              {([
                ['voxcpm2', 'Studio Standard'],
                ['doubao_pro', 'Doubao Studio Pro'],
              ] as const).map(([code, label]) => (
                <Pressable
                  key={code}
                  onPress={() => setTtsEngine(code)}
                  style={[styles.segPill, ttsEngine === code && { backgroundColor: colors.surface }]}
                >
                  <Text
                    style={[
                      styles.segText,
                      { color: ttsEngine === code ? colors.primaryInk : colors.mutedInk },
                    ]}
                  >
                    {label}
                  </Text>
                </Pressable>
              ))}
            </View>
            {ttsEngine === 'voxcpm2' && (
              <Text style={[styles.estimateMeta, { color: colors.mutedInk, marginBottom: 12 }]}>
                English and Mandarin use VoxCPM. Cantonese uses GPT-SoVITS.
              </Text>
            )}
            {ttsEngine === 'doubao_pro' && (
              <Text style={[styles.estimateMeta, { color: colors.brandAccent, marginBottom: 12 }]}>
                Cloud Pro costs extra. Doubao stays on for every language in this book.
              </Text>
            )}

            <Text style={[styles.label, { color: colors.mutedInk }]}>PRIMARY LANGUAGE</Text>
            <View style={styles.chipRow}>
              {([
                ['yue', 'Cantonese (YUE)'],
                ['en', 'English (EN)'],
                ['zh', 'Mandarin (ZH)'],
              ] as const).map(([code, label]) => (
                <Pressable
                  key={code}
                  onPress={() => setPrimaryLang(code)}
                  style={[
                    styles.chip,
                    { backgroundColor: primaryLang === code ? colors.primaryInk : colors.chipBg },
                  ]}
                >
                  <Text
                    style={[
                      styles.chipText,
                      { color: primaryLang === code ? colors.canvas : colors.primaryInk },
                    ]}
                  >
                    {label}
                  </Text>
                </Pressable>
              ))}
            </View>

            {primaryLang !== 'en' && (
              <>
                <Text style={[styles.label, { color: colors.mutedInk }]}>CANTONESE REGISTER</Text>
                <View style={styles.chipRow}>
                  {([
                    ['literary_yue', '粵讀書面語 (Literary)'],
                    ['adapted_yue', '自然粵語對白 (Adapted)'],
                  ] as const).map(([reg, label]) => (
                    <Pressable
                      key={reg}
                      onPress={() => setCantoneseRegister(reg)}
                      style={[
                        styles.chip,
                        {
                          backgroundColor:
                            cantoneseRegister === reg ? colors.brandAccent : colors.chipBg,
                        },
                      ]}
                    >
                      <Text
                        style={[
                          styles.chipText,
                          { color: cantoneseRegister === reg ? '#FFFFFF' : colors.primaryInk },
                        ]}
                      >
                        {label}
                      </Text>
                    </Pressable>
                  ))}
                </View>
              </>
            )}

            <Text style={[styles.label, { color: colors.mutedInk }]}>
              {mode === 'fiction' ? 'CAST SCOPE' : 'PACING PRESET'}
            </Text>
            {mode === 'fiction' ? (
              <View style={styles.chipRow}>
                {([
                  ['full', 'Full Cast'],
                  ['leads_only', 'Leads + Narrator'],
                ] as const).map(([scope, label]) => (
                  <Pressable
                    key={scope}
                    onPress={() => setCastScope(scope)}
                    style={[
                      styles.chip,
                      { backgroundColor: castScope === scope ? colors.primaryInk : colors.chipBg },
                    ]}
                  >
                    <Text
                      style={[
                        styles.chipText,
                        { color: castScope === scope ? colors.canvas : colors.primaryInk },
                      ]}
                    >
                      {label}
                    </Text>
                  </Pressable>
                ))}
              </View>
            ) : (
              <View style={styles.chipRow}>
                {(['measured', 'balanced', 'brisk'] as const).map((preset) => (
                  <Pressable
                    key={preset}
                    onPress={() => setPacing(preset)}
                    style={[
                      styles.chip,
                      { backgroundColor: pacing === preset ? colors.primaryInk : colors.chipBg },
                    ]}
                  >
                    <Text
                      style={[
                        styles.chipText,
                        { color: pacing === preset ? colors.canvas : colors.primaryInk },
                      ]}
                    >
                      {preset}
                    </Text>
                  </Pressable>
                ))}
              </View>
            )}

            <Pressable
              onPress={() => setSkipFootnotes((prev) => !prev)}
              style={[styles.toggleRow, { backgroundColor: colors.canvas, borderColor: colors.border }]}
            >
              <Text style={[styles.toggleLabel, { color: colors.primaryInk }]}>
                Skip footnotes & citations
              </Text>
              <Ionicons
                name={skipFootnotes ? 'checkbox' : 'square-outline'}
                size={20}
                color={skipFootnotes ? colors.brandAccent : colors.mutedInk}
              />
            </Pressable>

            <View
              style={[
                styles.estimateCard,
                {
                  backgroundColor: colors.canvas,
                  borderColor: exceedsCostAlert ? colors.brandAccent : colors.border,
                },
              ]}
            >
              <Text style={[styles.estimateTitle, { color: colors.primaryInk }]}>
                {exceedsCostAlert ? 'Estimated Processing · Cost Alert' : 'Estimated Processing'}
              </Text>
              <Text
                style={[
                  styles.estimateMeta,
                  { color: exceedsCostAlert ? colors.brandAccent : colors.mutedInk },
                ]}
              >
                {exceedsCostAlert
                  ? `~${estChapters} chapters · ~${estMinutes} min · Est. $${estCostUsd} USD (exceeds $3.00 alert guardrail)`
                  : `~${estChapters} chapters · ~${estMinutes} min directing & rendering · Est. $${estCostUsd} USD (under $3.00 alert guardrail)`}
              </Text>
            </View>

            {errorMsg ? (
              <Text style={[styles.errorText, { color: colors.danger }]}>{errorMsg}</Text>
            ) : null}

            <Pressable
              onPress={() => void handleAnalyze()}
              disabled={submitting}
              style={[styles.cta, { backgroundColor: colors.brandAccent }]}
            >
              {submitting ? (
                <ActivityIndicator color="#FFFFFF" />
              ) : (
                <Text style={styles.ctaText}>Analyze & Direct Book</Text>
              )}
            </Pressable>
          </ScrollView>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'flex-end' },
  sheet: {
    maxHeight: '90%',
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
    marginBottom: 12,
  },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 12,
  },
  title: { fontSize: 20, fontWeight: '700' },
  fileBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 10,
    marginBottom: 14,
  },
  fileBadgeText: { fontSize: 13, fontWeight: '600', flex: 1 },
  label: { fontSize: 11, fontWeight: '700', letterSpacing: 0.9, marginBottom: 8 },
  input: {
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
    marginBottom: 14,
  },
  segmentRow: {
    flexDirection: 'row',
    borderRadius: 12,
    padding: 3,
    marginBottom: 14,
  },
  segPill: { flex: 1, alignItems: 'center', paddingVertical: 8, borderRadius: 10 },
  segText: { fontSize: 12, fontWeight: '600' },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 14 },
  chip: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 999 },
  chipText: { fontSize: 12, fontWeight: '600' },
  toggleRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 11,
    marginBottom: 14,
  },
  toggleLabel: { fontSize: 14, fontWeight: '500' },
  estimateCard: {
    borderWidth: 1,
    borderRadius: 12,
    padding: 12,
    marginBottom: 16,
  },
  estimateTitle: { fontSize: 13, fontWeight: '700', marginBottom: 4 },
  estimateMeta: { fontSize: 12, lineHeight: 17 },
  errorText: { fontSize: 13, lineHeight: 18, marginBottom: 12 },
  cta: { borderRadius: 14, paddingVertical: 14, alignItems: 'center' },
  ctaText: { color: '#FFFFFF', fontSize: 15, fontWeight: '700' },
});
