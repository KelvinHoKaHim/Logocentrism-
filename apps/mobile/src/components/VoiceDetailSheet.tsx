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
import type { VoiceResponse } from '@/api/generated';
import { playPreviewUrl, stopPreviewAudio, unlockPreviewAudio } from '@/audio/webPreviewPlayer';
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
  const [stylePrompt, setStylePrompt] = useState<string>('(calm, measured, natural)');
  const [gender, setGender] = useState<string>('neutral');
  const [ageGroup, setAgeGroup] = useState<string>('middle_aged');
  const [previewing, setPreviewing] = useState<boolean>(false);
  const [savingName, setSavingName] = useState<boolean>(false);
  const customEditedRef = useRef<boolean>(false);

  useEffect(() => {
    if (voice) {
      setName(voice.name);
      const profile = (voice.profile_json ?? {}) as Record<string, unknown>;
      setGender(String(profile.gender ?? 'neutral'));
      setAgeGroup(String(profile.age_group ?? 'middle_aged'));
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
      setPreviewing(false);
    }
  }, [visible]);

  if (!voice) {
    return null;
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
    if (voice.is_starter || !name.trim()) return;
    setSavingName(true);
    try {
      const updated = await apiClient.updateVoice(voice.id, {
        name: name.trim(),
        profile_json: {
          ...(voice.profile_json ?? {}),
          gender,
          age_group: ageGroup,
        },
      });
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
    setPreviewing(true);
    try {
      const text = testSentence.trim() || DEFAULT_SENTENCES[getVoicePrimaryLang(voice)];
      const resp = await apiClient.previewVoice(voice.id, {
        text,
        lang: inferPreviewLang(text, voice),
        style_prompt: stylePrompt,
      });
      await playPreviewUrl(resp.audio_url, () => setPreviewing(false));
    } catch (err) {
      setPreviewing(false);
      reportError('Preview failed', err);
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
                editable={!voice.is_starter}
                style={[
                  styles.nameInput,
                  { color: colors.primaryInk, backgroundColor: colors.canvas, borderColor: colors.border },
                ]}
              />
              {voice.is_starter ? null : (
                <Pressable
                  onPress={() => void handleSaveName()}
                  disabled={savingName}
                  style={[styles.saveSmallBtn, { backgroundColor: colors.primaryInk }]}
                >
                  <Text style={[styles.saveSmallText, { color: colors.canvas }]}>Save</Text>
                </Pressable>
              )}
            </View>

            <Text style={[styles.label, { color: colors.mutedInk }]}>TAGS</Text>
            <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginBottom: 12 }}>
              {(['male', 'female', 'neutral'] as const).map((g) => (
                <Pressable
                  key={g}
                  onPress={() => {
                    if (!voice.is_starter) setGender(g);
                  }}
                  style={[styles.miniChip, { backgroundColor: gender === g ? colors.primaryInk : colors.chipBg }]}
                >
                  <Text style={[styles.miniChipText, { color: gender === g ? colors.canvas : colors.primaryInk }]}>
                    {g}
                  </Text>
                </Pressable>
              ))}
              {(['young', 'middle_aged', 'mature'] as const).map((a) => (
                <Pressable
                  key={a}
                  onPress={() => {
                    if (!voice.is_starter) setAgeGroup(a);
                  }}
                  style={[styles.miniChip, { backgroundColor: ageGroup === a ? colors.primaryInk : colors.chipBg }]}
                >
                  <Text style={[styles.miniChipText, { color: ageGroup === a ? colors.canvas : colors.primaryInk }]}>
                    {a.replace('_', ' ')}
                  </Text>
                </Pressable>
              ))}
            </View>

            <Text style={[styles.label, { color: colors.mutedInk }]}>TEST SENTENCE + STYLE PROMPT</Text>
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
              <TextInput
                value={stylePrompt}
                onChangeText={setStylePrompt}
                placeholder="(calm, measured, natural)"
                placeholderTextColor={colors.mutedInk}
                style={[styles.previewInput, { color: colors.primaryInk }]}
              />
              <View style={styles.previewFooter}>
                <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 6 }}>
                  {SLOTS.map((s) => (
                    <Pressable
                      key={s.key}
                      onPress={() => setStylePrompt(`(${s.key}, natural delivery)`)}
                      style={[
                        styles.miniChip,
                        { backgroundColor: colors.chipBg },
                      ]}
                    >
                      <Text
                        style={[
                          styles.miniChipText,
                          { color: colors.primaryInk },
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

            <Text style={[styles.label, { color: colors.mutedInk }]}>LORA STATUS</Text>
            <Text style={[styles.clipRefText, { color: colors.primaryInk }]}>
              {voice.model_type === 'lora_voxcpm2'
                ? `LoRA adapter v${voice.lora_version ?? 1} (${voice.training_status})`
                : `Zero-shot / ${voice.training_status}`}
            </Text>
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
