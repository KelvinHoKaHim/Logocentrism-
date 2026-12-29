import { Ionicons } from '@expo/vector-icons';
import React, { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { apiClient } from '@/api/client';
import type { EmotionClipResponse, VoiceResponse } from '@/api/generated';
import { playPreviewUrl, stopPreviewAudio, unlockPreviewAudio } from '@/audio/webPreviewPlayer';
import { WaveformTrimmer } from '@/components/WaveformTrimmer';
import { useTheme } from '@/theme/ThemeProvider';

type EmotionSlot = 'neutral' | 'warm' | 'tense' | 'sad' | 'excited';
type PreviewLang = 'en' | 'zh' | 'yue';

const SLOTS: { key: EmotionSlot; label: string; required?: boolean }[] = [
  { key: 'neutral', label: 'Neutral', required: true },
  { key: 'warm', label: 'Warm' },
  { key: 'tense', label: 'Tense' },
  { key: 'sad', label: 'Sad' },
  { key: 'excited', label: 'Excited' },
];

const DEFAULT_SENTENCES: Record<PreviewLang, string> = {
  en: 'Rain drummed against the ferry terminal glass, and the harbor bell rang twice.',
  yue: '雨點打喺渡輪碼頭嘅玻璃上，remember to check the draft.',
  zh: '细雨打在江边的窗棂上，远处的夜航船缓缓靠岸。',
};

const ALL_DEFAULT_SENTENCES = new Set(Object.values(DEFAULT_SENTENCES));
const CJK_RE = /[\u4e00-\u9fff]/;
const CANTONESE_MARKER_RE = /[喺嘅唔佢咗咩嚟哋咁冇係畀諗睇聽講]/;

function getVoicePrimaryLang(voice: VoiceResponse): PreviewLang {
  const profile = (voice.profile_json ?? {}) as Record<string, unknown>;
  const langs = Array.isArray(profile.languages_detected) ? profile.languages_detected : [];
  if (langs.includes('yue')) return 'yue';
  if (langs.includes('zh')) return 'zh';
  return 'en';
}

function inferPreviewLang(text: string, voice: VoiceResponse): PreviewLang {
  if (CANTONESE_MARKER_RE.test(text)) return 'yue';
  if (CJK_RE.test(text)) {
    const primary = getVoicePrimaryLang(voice);
    return primary === 'yue' ? 'yue' : 'zh';
  }
  return 'en';
}

export interface VoiceDetailSheetProps {
  visible: boolean;
  voice: VoiceResponse | null;
  onClose: () => void;
  onVoiceUpdated: (voice: VoiceResponse) => void;
}

export function VoiceDetailSheet({
  visible,
  voice,
  onClose,
  onVoiceUpdated,
}: VoiceDetailSheetProps) {
  const { colors } = useTheme();
  const [name, setName] = useState<string>('');
  const [testSentence, setTestSentence] = useState<string>(DEFAULT_SENTENCES.yue);
  const [testSlot, setTestSlot] = useState<EmotionSlot>('neutral');
  const [previewing, setPreviewing] = useState<boolean>(false);
  const [playingSlot, setPlayingSlot] = useState<EmotionSlot | null>(null);
  const [editingSlot, setEditingSlot] = useState<EmotionSlot | null>(null);
  const [savingName, setSavingName] = useState<boolean>(false);
  const customEditedRef = useRef<boolean>(false);

  useEffect(() => {
    if (voice) {
      setName(voice.name);
      setEditingSlot(null);
      setPlayingSlot(null);
      if (!customEditedRef.current) {
        setTestSentence(DEFAULT_SENTENCES[getVoicePrimaryLang(voice)]);
      }
    }
    return () => {
      stopPreviewAudio();
    };
  }, [voice]);

  useEffect(() => {
    if (!visible) {
      stopPreviewAudio();
      setPlayingSlot(null);
      setPreviewing(false);
    }
  }, [visible]);

  if (!voice) {
    return null;
  }

  const clipBySlot = new Map<string, EmotionClipResponse>();
  for (const clip of voice.emotion_clips ?? []) {
    clipBySlot.set(clip.slot, clip);
  }

  const reportError = (title: string, err: unknown) => {
    const msg = err instanceof Error ? err.message : String(err);
    if (Platform.OS === 'web') {
      window.alert(`${title}: ${msg}`);
    } else {
      Alert.alert(title, msg);
    }
  };

  const handleSaveName = async () => {
    if (!name.trim()) return;
    setSavingName(true);
    try {
      const updated = await apiClient.updateVoice(voice.id, { name: name.trim() });
      onVoiceUpdated(updated);
    } catch {
      onVoiceUpdated({ ...voice, name: name.trim() });
    } finally {
      setSavingName(false);
    }
  };

  const handlePreview = async () => {
    // Unlock iOS Safari audio synchronously inside the tap gesture before awaiting network calls.
    unlockPreviewAudio();
    setPlayingSlot(null);
    setPreviewing(true);
    try {
      const text = testSentence.trim() || DEFAULT_SENTENCES[getVoicePrimaryLang(voice)];
      const resp = await apiClient.previewVoice(voice.id, {
        text,
        lang: inferPreviewLang(text, voice),
        emotion_slot: testSlot,
        speed_factor: 1.0,
      });
      await playPreviewUrl(resp.audio_url, () => setPreviewing(false));
    } catch (err) {
      setPreviewing(false);
      reportError('Preview failed', err);
    }
  };

  const handleToggleSlotClip = async (slot: EmotionSlot, clip: EmotionClipResponse) => {
    if (playingSlot === slot) {
      stopPreviewAudio();
      setPlayingSlot(null);
      return;
    }
    if (!clip.audio_url) {
      reportError('Clip unavailable', 'No reference audio file found for this emotion slot.');
      return;
    }
    unlockPreviewAudio();
    setPreviewing(false);
    setPlayingSlot(slot);
    try {
      await playPreviewUrl(clip.audio_url, () => setPlayingSlot(null));
    } catch (err) {
      setPlayingSlot(null);
      reportError('Clip playback failed', err);
    }
  };

  const handleClipSaved = (savedClip: EmotionClipResponse) => {
    const existing = (voice.emotion_clips ?? []).filter((c) => c.slot !== savedClip.slot);
    onVoiceUpdated({
      ...voice,
      emotion_clips: [...existing, savedClip],
    });
    setEditingSlot(null);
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
            <Text style={[styles.title, { color: colors.primaryInk }]}>Voice Detail</Text>
            <Pressable onPress={onClose} hitSlop={8}>
              <Ionicons name="close" size={22} color={colors.mutedInk} />
            </Pressable>
          </View>

          <ScrollView showsVerticalScrollIndicator={false}>
            <Text style={[styles.label, { color: colors.mutedInk }]}>VOICE NAME</Text>
            <View style={styles.nameRow}>
              <TextInput
                value={name}
                onChangeText={setName}
                style={[
                  styles.nameInput,
                  { color: colors.primaryInk, backgroundColor: colors.canvas, borderColor: colors.border },
                ]}
              />
              <Pressable
                onPress={() => void handleSaveName()}
                disabled={savingName}
                style={[styles.saveSmallBtn, { backgroundColor: colors.primaryInk }]}
              >
                <Text style={[styles.saveSmallText, { color: colors.canvas }]}>Save</Text>
              </Pressable>
            </View>

            <Text style={[styles.label, { color: colors.mutedInk }]}>TEST SENTENCE PREVIEW</Text>
            <View style={[styles.previewBox, { backgroundColor: colors.canvas, borderColor: colors.border }]}>
              <TextInput
                value={testSentence}
                onChangeText={(txt) => {
                  customEditedRef.current = !ALL_DEFAULT_SENTENCES.has(txt);
                  setTestSentence(txt);
                }}
                multiline
                style={[styles.previewInput, { color: colors.primaryInk }]}
              />
              <View style={styles.previewFooter}>
                <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
                  {SLOTS.map((s) => (
                    <Pressable
                      key={s.key}
                      onPress={() => setTestSlot(s.key)}
                      style={[
                        styles.miniChip,
                        { backgroundColor: testSlot === s.key ? colors.brandAccent : colors.chipBg },
                      ]}
                    >
                      <Text
                        style={[
                          styles.miniChipText,
                          { color: testSlot === s.key ? '#FFFFFF' : colors.primaryInk },
                        ]}
                      >
                        {s.label}
                      </Text>
                    </Pressable>
                  ))}
                </ScrollView>
                <Pressable
                  onPress={() => void handlePreview()}
                  style={[styles.playPreviewBtn, { backgroundColor: colors.brandAccent }]}
                  accessibilityLabel="Preview test sentence"
                >
                  {previewing ? (
                    <ActivityIndicator size="small" color="#FFFFFF" />
                  ) : (
                    <Ionicons name="play" size={16} color="#FFFFFF" />
                  )}
                </Pressable>
              </View>
            </View>

            <Text style={[styles.label, { color: colors.mutedInk }]}>
              EMOTION REFERENCE BANK ({clipBySlot.size}/5)
            </Text>

            {SLOTS.map((slot) => {
              const clip = clipBySlot.get(slot.key);
              const isEditing = editingSlot === slot.key;
              const isPlayingClip = playingSlot === slot.key;
              return (
                <View
                  key={slot.key}
                  style={[styles.slotCard, { backgroundColor: colors.canvas, borderColor: colors.border }]}
                >
                  <View style={styles.slotHeader}>
                    <View style={styles.slotTitleWrap}>
                      <View
                        style={[
                          styles.slotDot,
                          { backgroundColor: clip ? colors.success : colors.mutedInk },
                        ]}
                      />
                      <Text style={[styles.slotName, { color: colors.primaryInk }]}>
                        {slot.label}
                        {slot.required ? ' [Required]' : ''}
                      </Text>
                    </View>
                    <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
                      {clip?.audio_url && (
                        <Pressable
                          onPress={() => void handleToggleSlotClip(slot.key, clip)}
                          style={[
                            styles.trimToggle,
                            {
                              backgroundColor: isPlayingClip ? colors.brandAccent : colors.chipBg,
                              flexDirection: 'row',
                              alignItems: 'center',
                              gap: 4,
                            },
                          ]}
                          accessibilityLabel={`${isPlayingClip ? 'Stop' : 'Play'} ${slot.label} clip`}
                        >
                          <Ionicons
                            name={isPlayingClip ? 'stop' : 'play'}
                            size={12}
                            color={isPlayingClip ? '#FFFFFF' : colors.primaryInk}
                          />
                          <Text
                            style={[
                              styles.trimToggleText,
                              { color: isPlayingClip ? '#FFFFFF' : colors.primaryInk },
                            ]}
                          >
                            {isPlayingClip ? 'Stop' : 'Play'}
                          </Text>
                        </Pressable>
                      )}
                      <Pressable
                        onPress={() => setEditingSlot(isEditing ? null : slot.key)}
                        style={[styles.trimToggle, { backgroundColor: colors.chipBg }]}
                      >
                        <Text style={[styles.trimToggleText, { color: colors.primaryInk }]}>
                          {isEditing ? 'Close' : clip ? 'Trim / Edit' : 'Add Clip'}
                        </Text>
                      </Pressable>
                    </View>
                  </View>

                  {clip && !isEditing && (
                    <Text style={[styles.clipRefText, { color: colors.mutedInk }]} numberOfLines={2}>
                      {clip.ref_lang.toUpperCase()} · {(clip.duration_ms / 1000).toFixed(1)}s — {clip.ref_text}
                    </Text>
                  )}

                  {isEditing && (
                    <WaveformTrimmer
                      voiceId={voice.id}
                      slot={slot.key}
                      initialClip={clip}
                      onSaved={handleClipSaved}
                      onCancel={() => setEditingSlot(null)}
                    />
                  )}
                </View>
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
    marginBottom: 14,
  },
  title: { fontSize: 20, fontWeight: '700' },
  label: { fontSize: 11, fontWeight: '700', letterSpacing: 0.9, marginBottom: 8, marginTop: 4 },
  nameRow: { flexDirection: 'row', gap: 8, marginBottom: 14 },
  nameInput: {
    flex: 1,
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
  },
  saveSmallBtn: {
    paddingHorizontal: 16,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  saveSmallText: { fontSize: 13, fontWeight: '700' },
  previewBox: {
    borderWidth: 1,
    borderRadius: 14,
    padding: 12,
    marginBottom: 18,
    gap: 10,
  },
  previewInput: { fontSize: 14, lineHeight: 20, minHeight: 42 },
  previewFooter: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  miniChip: { paddingHorizontal: 10, paddingVertical: 5, borderRadius: 999 },
  miniChipText: { fontSize: 11, fontWeight: '600' },
  playPreviewBtn: {
    width: 34,
    height: 34,
    borderRadius: 17,
    alignItems: 'center',
    justifyContent: 'center',
  },
  slotCard: {
    borderWidth: 1,
    borderRadius: 14,
    padding: 12,
    marginBottom: 10,
  },
  slotHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  slotTitleWrap: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  slotDot: { width: 8, height: 8, borderRadius: 4 },
  slotName: { fontSize: 14, fontWeight: '600' },
  trimToggle: { paddingHorizontal: 11, paddingVertical: 5, borderRadius: 999 },
  trimToggleText: { fontSize: 11, fontWeight: '600' },
  clipRefText: { fontSize: 12, marginTop: 6, lineHeight: 17 },
});
