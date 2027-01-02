import { Ionicons } from '@expo/vector-icons';
import { router } from 'expo-router';
import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';

import { apiClient } from '@/api/client';
import { getCachedVoices } from '@/api/catalogCache';
import type {
  BookCastResponse,
  BookResponse,
  CharacterCastItemResponse,
  ScriptLineResponse,
  VoiceResponse,
} from '@/api/generated';
import { useAudioPlayer } from '@/audio/AudioPlayerContext';
import { JobProgressMeter } from '@/components/JobProgressMeter';
import { VoicePickerSheet } from '@/components/VoicePickerSheet';
import { VoicePreviewButton } from '@/components/VoicePreviewButton';
import { useVoicePreview } from '@/hooks/useVoicePreview';
import { useTheme } from '@/theme/ThemeProvider';
import { getCharacterAccent } from '@/theme/tokens';
import { formatBookProgress } from '@/utils/bookProgress';

export interface CastAndScriptSheetProps {
  visible: boolean;
  book: BookResponse | null;
  onClose: () => void;
  onRenderStarted: (book: BookResponse) => void;
}

export function CastAndScriptSheet({
  visible,
  book,
  onClose,
  onRenderStarted,
}: CastAndScriptSheetProps) {
  const { colors } = useTheme();
  const { loadChapter } = useAudioPlayer();
  const { playingVoiceId, loadingVoiceId, togglePreview, stopPreview } = useVoicePreview();

  const [tab, setTab] = useState<'cast' | 'script'>('cast');
  const [cast, setCast] = useState<BookCastResponse | null>(null);
  const [voices, setVoices] = useState<VoiceResponse[]>([]);
  const [scriptLines, setScriptLines] = useState<ScriptLineResponse[]>([]);
  const [minorExpanded, setMinorExpanded] = useState<boolean>(false);
  const [pickingChar, setPickingChar] = useState<CharacterCastItemResponse | null>(null);
  const [rendering, setRendering] = useState<boolean>(false);
  const [recasting, setRecasting] = useState<boolean>(false);
  const [recastError, setRecastError] = useState<string | null>(null);
  const [renderProgressBook, setRenderProgressBook] = useState<BookResponse | null>(null);

  useEffect(() => {
    if (!visible) {
      stopPreview();
      return;
    }
    if (!book) return;
    setTab('cast');
    const cachedVoices = getCachedVoices();
    if (cachedVoices) setVoices(cachedVoices);
    void Promise.all([apiClient.getBookCast(book.id), apiClient.listVoices()]).then(
      ([castData, voiceList]) => {
        setCast(castData);
        setVoices(voiceList);
      },
    );
    const ch0 = book.chapters?.[0];
    if (ch0) {
      void apiClient
        .getChapterScript(book.id, ch0.id)
        .then((res) => setScriptLines(res.lines ?? []))
        .catch(() => {
          setScriptLines([]);
        });
    }
  }, [visible, book, stopPreview]);

  useEffect(() => {
    if (!rendering || !book) {
      setRenderProgressBook(null);
      return;
    }
    let cancelled = false;
    const poll = async () => {
      try {
        const latest = await apiClient.getBook(book.id);
        if (!cancelled) setRenderProgressBook(latest);
      } catch {
        // Keep the last known render position if a poll fails.
      }
    };
    void poll();
    const timer = setInterval(() => {
      void poll();
    }, 1000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [rendering, book]);

  if (!book) {
    return null;
  }

  const allCharacters = cast?.characters ?? [];
  const mainCharacters = allCharacters.filter((c, idx) => c.line_count > 2 || idx < 3);
  const minorCharacters = allCharacters.filter((c, idx) => c.line_count <= 2 && idx >= 3);

  const assignedVoiceFor = (char: CharacterCastItemResponse): VoiceResponse | null => {
    if (!char.assigned_voice_id) return null;
    return (
      voices.find((voice) => voice.id === char.assigned_voice_id) ?? {
        id: char.assigned_voice_id,
        name: char.assigned_voice_name ?? 'Assigned voice',
        is_starter: true,
        model_type: 'zero_shot',
        training_status: 'ready',
        created_at: '',
      }
    );
  };

  const handleAssignVoice = async (char: CharacterCastItemResponse, voice: VoiceResponse) => {
    stopPreview();
    setPickingChar(null);
    if (voice.id === char.assigned_voice_id) {
      return;
    }
    setRecasting(true);
    setRecastError(null);
    try {
      const updated = await apiClient.updateCharacterVoice(book.id, char.id, {
        assigned_voice_id: voice.id,
      });
      setCast((prev) => {
        if (!prev) return prev;
        if (updated.is_narrator) {
          return { ...prev, narrator: updated };
        }
        return {
          ...prev,
          characters: (prev.characters ?? []).map((c) => (c.id === updated.id ? updated : c)),
        };
      });
    } catch (err) {
      setRecastError(err instanceof Error ? err.message : String(err));
    } finally {
      setRecasting(false);
    }
  };

  const handleGenerate = async () => {
    setRendering(true);
    try {
      let rendered = await apiClient.renderBook(book.id);
      onRenderStarted(rendered);
      const deadline = Date.now() + 30 * 60 * 1000;
      while (rendered.status === 'rendering' && Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 1000));
        rendered = await apiClient.getBook(book.id);
        onRenderStarted(rendered);
      }
      if (rendered.status !== 'ready') {
        throw new Error('Rendering did not finish.');
      }
      await loadChapter(rendered, 0);
      onClose();
      router.push('/player');
    } catch {
      const fallbackReady: BookResponse = {
        ...book,
        status: 'rendering',
        progress_json: { stage: 'rendering', chapters_done: 0, chapters_total: Math.max(1, book.chapters?.length ?? 1) },
      };
      onRenderStarted(fallbackReady);
      onClose();
    } finally {
      setRendering(false);
    }
  };

  const renderCharCard = (char: CharacterCastItemResponse, pinned?: boolean) => {
    const accent = getCharacterAccent(colors, char.accent_color_idx ?? 0);
    const assignedVoice = assignedVoiceFor(char);
    return (
      <View
        key={char.id}
        style={[
          styles.charCard,
          {
            backgroundColor: colors.canvas,
            borderColor: pinned ? colors.brandAccent : colors.border,
          },
        ]}
      >
        <View style={styles.charTop}>
          <View style={[styles.accentBar, { backgroundColor: pinned ? colors.brandAccent : accent }]} />
          <View style={{ flex: 1 }}>
            <View style={styles.nameRow}>
              <Text style={[styles.charName, { color: colors.primaryInk }]}>
                {char.canonical_name}
              </Text>
              {pinned && (
                <Text style={[styles.pinBadge, { color: colors.brandAccent }]}>NARRATOR</Text>
              )}
              <Text style={[styles.lineCount, { color: colors.mutedInk }]}>
                {char.line_count} lines
              </Text>
            </View>
            {(char.aliases ?? []).length > 0 && (
              <Text style={[styles.aliases, { color: colors.mutedInk }]}>
                aka {char.aliases?.map((a) => `"${a}"`).join(', ')}
              </Text>
            )}
            {char.bio_text ? (
              <Text style={[styles.bio, { color: colors.primaryInk }]}>{char.bio_text}</Text>
            ) : null}
          </View>
        </View>

        <View style={[styles.voiceStrip, { backgroundColor: colors.surface, borderColor: colors.border }]}>
          <View style={{ flex: 1 }}>
            <Text style={[styles.assignedName, { color: colors.primaryInk }]}>
              {char.assigned_voice_name ??
                (char.voice_design_prompt ? 'Auto Voice Design' : 'Unassigned Voice')}
            </Text>
            {char.match_reason ? (
              <Text style={[styles.matchReason, { color: colors.mutedInk }]} numberOfLines={2}>
                {char.match_reason}
              </Text>
            ) : null}
          </View>
          {assignedVoice ? (
            <VoicePreviewButton
              voiceName={assignedVoice.name}
              isPlaying={playingVoiceId === assignedVoice.id}
              isLoading={loadingVoiceId === assignedVoice.id}
              onPress={() => void togglePreview(assignedVoice)}
            />
          ) : null}
          <Pressable
            onPress={() => setPickingChar(char)}
            disabled={recasting}
            style={[styles.changeBtn, { backgroundColor: colors.chipBg, opacity: recasting ? 0.5 : 1 }]}
          >
            <Text style={[styles.changeText, { color: colors.primaryInk }]}>Change</Text>
          </Pressable>
        </View>
      </View>
    );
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
            <View style={{ flex: 1 }}>
              <Text style={[styles.eyebrow, { color: colors.brandAccent }]}>CAST & SCRIPT REVIEW</Text>
              <Text style={[styles.title, { color: colors.primaryInk }]} numberOfLines={1}>
                {book.title}
              </Text>
            </View>
            <Pressable onPress={onClose} hitSlop={8}>
              <Ionicons name="close" size={22} color={colors.mutedInk} />
            </Pressable>
          </View>

          <View style={[styles.segmentRow, { backgroundColor: colors.chipBg }]}>
            {(['cast', 'script'] as const).map((t) => (
              <Pressable
                key={t}
                onPress={() => {
                  stopPreview();
                  setTab(t);
                }}
                style={[styles.segPill, tab === t && { backgroundColor: colors.surface }]}
              >
                <Text
                  style={[
                    styles.segLabel,
                    { color: tab === t ? colors.primaryInk : colors.mutedInk },
                  ]}
                >
                  {t === 'cast' ? 'Cast' : 'Script Preview'}
                </Text>
              </Pressable>
            ))}
          </View>

          <ScrollView style={{ flex: 1 }} contentContainerStyle={{ paddingBottom: 20 }} showsVerticalScrollIndicator={false}>
            {tab === 'cast' ? (
              <>
                {cast?.narrator && renderCharCard(cast.narrator, true)}
                {mainCharacters.map((c) => renderCharCard(c))}

                {minorCharacters.length > 0 && (
                  <View style={[styles.accordion, { borderColor: colors.border }]}>
                    <Pressable
                      onPress={() => setMinorExpanded((prev) => !prev)}
                      style={styles.accordionHeader}
                    >
                      <Text style={[styles.accordionTitle, { color: colors.primaryInk }]}>
                        Minor Characters ({minorCharacters.length})
                      </Text>
                      <Ionicons
                        name={minorExpanded ? 'chevron-up' : 'chevron-down'}
                        size={18}
                        color={colors.mutedInk}
                      />
                    </Pressable>
                    {minorExpanded && minorCharacters.map((c) => renderCharCard(c))}
                  </View>
                )}
              </>
            ) : (
              scriptLines.map((ln) => (
                <View
                  key={ln.id}
                  style={[styles.scriptRow, { borderBottomColor: colors.border }]}
                >
                  <View style={styles.scriptMeta}>
                    <Text style={[styles.scriptSpeaker, { color: colors.brandAccent }]}>
                      #{ln.line_index} · {ln.speaker_name}
                    </Text>
                    <Text style={[styles.scriptDetail, { color: colors.mutedInk }]}>
                      {ln.style_prompt}
                      {' · '}
                      {ln.pause_after_ms}ms
                    </Text>
                    {(ln.scene_bgm_mood || ln.scene_ambience || ln.sfx_cue) && (
                      <Text style={[styles.scriptDetail, { color: colors.brandAccent }]}>
                        {ln.scene_bgm_mood ? `[BGM: ${ln.scene_bgm_mood}] ` : ''}
                        {ln.scene_ambience ? `[AMB: ${ln.scene_ambience}] ` : ''}
                        {ln.sfx_cue ? '[SFX: cue]' : ''}
                      </Text>
                    )}
                  </View>
                  <Text style={[styles.scriptText, { color: colors.primaryInk }]}>
                    {ln.display_text}
                  </Text>
                  {ln.spoken_text !== ln.display_text && (
                    <Text style={[styles.overrideText, { color: colors.mutedInk }]}>
                      Spoken: {ln.spoken_text}
                    </Text>
                  )}
                </View>
              ))
            )}
          </ScrollView>

          <View style={[styles.footer, { borderTopColor: colors.border }]}>
            {recastError ? (
              <Text style={[styles.renderProgress, { color: colors.danger }]}>{recastError}</Text>
            ) : null}
            {recasting ? (
              <Text style={[styles.renderProgress, { color: colors.primaryInk }]}>
                Recasting this voice and regenerating only that character…
              </Text>
            ) : null}
            {rendering ? (
              <>
                <Text style={[styles.renderProgress, { color: colors.primaryInk }]}>
                  {formatBookProgress(
                    renderProgressBook ?? {
                      status: 'rendering',
                      progress_json: {
                        stage: 'rendering',
                        chapters_done: 0,
                        chapters_total: Math.max(1, book.chapters?.length ?? 1),
                      },
                    },
                  ).pipelineText}
                </Text>
                <JobProgressMeter
                  display={formatBookProgress(
                    renderProgressBook ?? {
                      status: 'rendering',
                      progress_json: {
                        stage: 'rendering',
                        chapters_done: 0,
                        chapters_total: Math.max(1, book.chapters?.length ?? 1),
                      },
                    },
                  )}
                />
              </>
            ) : null}
            {book.status === 'ready' ? (
              <Pressable
                onPress={onClose}
                disabled={recasting}
                style={[styles.cta, { backgroundColor: colors.brandAccent, opacity: recasting ? 0.7 : 1 }]}
              >
                {recasting ? (
                  <ActivityIndicator color="#FFFFFF" />
                ) : (
                  <Text style={styles.ctaText}>Done</Text>
                )}
              </Pressable>
            ) : (
              <Pressable
                onPress={() => void handleGenerate()}
                disabled={rendering || recasting}
                style={[styles.cta, { backgroundColor: colors.brandAccent }]}
              >
                {rendering ? (
                  <ActivityIndicator color="#FFFFFF" />
                ) : (
                  <Text style={styles.ctaText}>Generate Audiobook (Ch. 1 Priority)</Text>
                )}
              </Pressable>
            )}
          </View>

          <VoicePickerSheet
            visible={pickingChar !== null}
            characterName={pickingChar?.canonical_name ?? ''}
            currentVoiceId={pickingChar?.assigned_voice_id ?? null}
            voices={voices}
            playingVoiceId={playingVoiceId}
            loadingVoiceId={loadingVoiceId}
            onPreviewVoice={(voice) => void togglePreview(voice)}
            onSelectVoice={(voice) => {
              if (pickingChar) void handleAssignVoice(pickingChar, voice);
            }}
            onClose={() => {
              stopPreview();
              setPickingChar(null);
            }}
          />
        </Pressable>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'flex-end' },
  sheet: {
    height: '88%',
    borderTopLeftRadius: 24,
    borderTopRightRadius: 24,
    borderWidth: 1,
    paddingHorizontal: 20,
    paddingTop: 10,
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
    gap: 10,
  },
  eyebrow: { fontSize: 10, fontWeight: '700', letterSpacing: 1 },
  title: { fontSize: 20, fontWeight: '700' },
  segmentRow: {
    flexDirection: 'row',
    borderRadius: 12,
    padding: 3,
    marginBottom: 14,
  },
  segPill: { flex: 1, alignItems: 'center', paddingVertical: 8, borderRadius: 10 },
  segLabel: { fontSize: 13, fontWeight: '600' },
  charCard: {
    borderWidth: 1,
    borderRadius: 16,
    padding: 13,
    marginBottom: 10,
    gap: 10,
  },
  charTop: { flexDirection: 'row', gap: 10 },
  accentBar: { width: 3, borderRadius: 2 },
  nameRow: { flexDirection: 'row', alignItems: 'center', gap: 8, flexWrap: 'wrap' },
  charName: { fontSize: 16, fontWeight: '700' },
  pinBadge: { fontSize: 10, fontWeight: '700', letterSpacing: 0.7 },
  lineCount: { fontSize: 11, fontWeight: '600', marginLeft: 'auto' },
  aliases: { fontSize: 11, fontStyle: 'italic', marginTop: 2 },
  bio: { fontSize: 13, lineHeight: 19, marginTop: 4 },
  voiceStrip: {
    flexDirection: 'row',
    alignItems: 'center',
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    gap: 10,
  },
  assignedName: { fontSize: 13, fontWeight: '700' },
  matchReason: { fontSize: 11, marginTop: 2 },
  changeBtn: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 999 },
  changeText: { fontSize: 12, fontWeight: '700' },
  accordion: { borderWidth: 1, borderRadius: 14, padding: 12, marginTop: 4 },
  accordionHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  accordionTitle: { fontSize: 14, fontWeight: '700' },
  scriptRow: {
    paddingVertical: 11,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  scriptMeta: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 4 },
  scriptSpeaker: { fontSize: 11, fontWeight: '700', textTransform: 'uppercase' },
  scriptDetail: { fontSize: 11 },
  scriptText: { fontSize: 14, lineHeight: 20 },
  overrideText: { fontSize: 12, fontStyle: 'italic', marginTop: 3 },
  footer: {
    borderTopWidth: StyleSheet.hairlineWidth,
    paddingTop: 12,
    paddingBottom: 28,
    gap: 10,
  },
  renderProgress: {
    fontSize: 13,
    lineHeight: 18,
    fontWeight: '600',
    textAlign: 'center',
  },
  cta: { borderRadius: 14, paddingVertical: 14, alignItems: 'center' },
  ctaText: { color: '#FFFFFF', fontSize: 15, fontWeight: '700' },
});
