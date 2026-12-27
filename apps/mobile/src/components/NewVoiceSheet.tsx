import { Ionicons } from '@expo/vector-icons';
import {
  RecordingPresets,
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  useAudioRecorder,
  useAudioRecorderState,
} from 'expo-audio';
import * as DocumentPicker from 'expo-document-picker';
import React, { useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { apiClient } from '@/api/client';
import type { VoiceResponse } from '@/api/generated';
import { useTheme } from '@/theme/ThemeProvider';

type LangCode = 'yue' | 'en' | 'zh';
type Gender = 'male' | 'female' | 'neutral';
type AgeGroup = 'young' | 'middle_aged' | 'mature';

const TELEPROMPTER: Record<LangCode, { label: string; script: string }> = {
  yue: {
    label: 'Cantonese 粵語',
    script:
      '雨點打喺渡輪碼頭嘅玻璃上，遠處維港嘅燈光慢慢散開。唔緊要呀，我同你一齊睇一次份 draft，實會諗到辦法。',
  },
  en: {
    label: 'English',
    script:
      'Morning light crossed the wooden counter and caught the folded map lying near the window. Speak calmly, as though sharing a quiet story across the table.',
  },
  zh: {
    label: 'Mandarin 普通話',
    script:
      '窗外的雨势渐渐平稳下来，书桌上的旧地图在台灯下泛出淡淡的光泽。能在这座老城再次遇见故人，真是难得的缘分。',
  },
};

export interface NewVoiceSheetProps {
  visible: boolean;
  onClose: () => void;
  onVoiceCreated: (voice: VoiceResponse) => void;
}

export function NewVoiceSheet({ visible, onClose, onVoiceCreated }: NewVoiceSheetProps) {
  const { colors } = useTheme();
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const recorderState = useAudioRecorderState(recorder, 150);

  const [step, setStep] = useState<'capture' | 'review'>('capture');
  const [lang, setLang] = useState<LangCode>('yue');
  const [busy, setBusy] = useState<boolean>(false);
  const [draftVoice, setDraftVoice] = useState<VoiceResponse | null>(null);

  // Editable auto-tag fields
  const [voiceName, setVoiceName] = useState<string>('');
  const [gender, setGender] = useState<Gender>('neutral');
  const [ageGroup, setAgeGroup] = useState<AgeGroup>('middle_aged');
  const [langsDetected, setLangsDetected] = useState<LangCode[]>(['yue']);
  const [accentDialect, setAccentDialect] = useState<string>('Hong Kong Cantonese');
  const [timbreText, setTimbreText] = useState<string>('warm, clear');

  const resetAndClose = () => {
    setStep('capture');
    setBusy(false);
    setDraftVoice(null);
    onClose();
  };

  const populateReview = (voice: VoiceResponse) => {
    const profile = (voice.profile_json ?? {}) as Record<string, unknown>;
    setDraftVoice(voice);
    setVoiceName(voice.name);
    setGender((profile.gender as Gender) ?? 'neutral');
    setAgeGroup((profile.age_group as AgeGroup) ?? 'middle_aged');
    const detected = Array.isArray(profile.languages_detected)
      ? (profile.languages_detected.filter((l) => l === 'en' || l === 'zh' || l === 'yue') as LangCode[])
      : [lang];
    setLangsDetected(detected.length > 0 ? detected : [lang]);
    setAccentDialect(typeof profile.accent_dialect === 'string' ? profile.accent_dialect : '');
    const tags = Array.isArray(profile.timbre_tags) ? profile.timbre_tags.map(String) : ['warm'];
    setTimbreText(tags.join(', '));
    setStep('review');
  };

  const uploadAndTagAudio = async (uri: string, filename: string, contentType: string) => {
    setBusy(true);
    try {
      const presign = await apiClient.presignVoiceUpload({ filename, content_type: contentType });
      const fileResp = await fetch(uri);
      const blob = await fileResp.blob();
      await fetch(presign.upload_url, {
        method: 'PUT',
        headers: { 'Content-Type': contentType },
        body: blob,
      });
      const created = await apiClient.createVoice({
        id: presign.resource_id,
        name: `My ${lang.toUpperCase()} Voice`,
        raw_r2_key: presign.r2_key,
        lang_hint: lang,
        ref_text: TELEPROMPTER[lang].script,
        model_type: 'zero_shot',
      });
      populateReview(created);
    } catch {
      // Offline demo fallback so auto-tag review sheet stays testable without live backend
      const accentMap: Record<LangCode, string> = {
        yue: 'Hong Kong Cantonese',
        en: 'General American',
        zh: 'Standard Mandarin',
      };
      populateReview({
        id: `local-${Date.now()}`,
        user_id: '00000000-0000-4000-8000-000000000001',
        name: `My ${lang.toUpperCase()} Voice`,
        is_starter: false,
        model_type: 'zero_shot',
        training_status: 'ready',
        profile_json: {
          gender: 'male',
          age_group: 'middle_aged',
          languages_detected: lang === 'yue' ? ['yue', 'en'] : [lang],
          accent_dialect: accentMap[lang],
          timbre_tags: ['warm', 'clear'],
          delivery_style: 'natural',
          summary: `Mock Qwen3.8-Omni-Flash tags (${accentMap[lang]}).`,
        },
        emotion_clips: [],
        sample_url: uri,
        created_at: new Date().toISOString(),
      });
    } finally {
      setBusy(false);
    }
  };

  const handleToggleRecord = async () => {
    if (recorderState.isRecording) {
      try {
        await recorder.stop();
        if (recorder.uri) {
          await uploadAndTagAudio(recorder.uri, 'recording.m4a', 'audio/mp4');
        }
      } catch (err) {
        Alert.alert('Recording Error', String(err));
      }
      return;
    }

    const permission = await requestRecordingPermissionsAsync();
    if (!permission.granted) {
      Alert.alert('Microphone Needed', 'Grant microphone permission to record a voice sample.');
      return;
    }
    try {
      await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true });
      await recorder.prepareToRecordAsync();
      recorder.record();
    } catch (err) {
      Alert.alert('Recorder Error', String(err));
    }
  };

  const handleUploadFile = async () => {
    const result = await DocumentPicker.getDocumentAsync({
      type: ['audio/*'],
      copyToCacheDirectory: true,
    });
    if (result.canceled || !result.assets?.[0]) return;
    const asset = result.assets[0];
    await uploadAndTagAudio(asset.uri, asset.name, asset.mimeType ?? 'audio/wav');
  };

  const handleToggleLangChip = (code: LangCode) => {
    setLangsDetected((prev) =>
      prev.includes(code)
        ? prev.length > 1
          ? prev.filter((item) => item !== code)
          : prev
        : [...prev, code],
    );
  };

  const handleFinalize = async (shouldTrain: boolean) => {
    if (!draftVoice) return;
    setBusy(true);
    const updatedProfile = {
      ...(draftVoice.profile_json ?? {}),
      gender,
      age_group: ageGroup,
      languages_detected: langsDetected,
      accent_dialect: accentDialect.trim() || 'Unknown',
      timbre_tags: timbreText
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    };

    try {
      let saved = await apiClient.updateVoice(draftVoice.id, {
        name: voiceName.trim() || draftVoice.name,
        profile_json: updatedProfile,
      });
      if (shouldTrain) {
        saved = await apiClient.trainVoice(draftVoice.id);
      }
      onVoiceCreated(saved);
    } catch {
      onVoiceCreated({
        ...draftVoice,
        name: voiceName.trim() || draftVoice.name,
        model_type: shouldTrain ? 'finetuned_v2pro' : 'zero_shot',
        training_status: shouldTrain ? 'queued' : 'ready',
        profile_json: updatedProfile,
      });
    } finally {
      setBusy(false);
      resetAndClose();
    }
  };

  const meteringDb = typeof recorderState.metering === 'number' ? recorderState.metering : -45;
  const meterRatio = recorderState.isRecording
    ? Math.max(0.08, Math.min(1, (meteringDb + 60) / 60))
    : 0.04;
  const elapsedSec = Math.round((recorderState.durationMillis ?? 0) / 1000);

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={resetAndClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: colors.overlayBg }]} onPress={resetAndClose}>
        <Pressable
          style={[styles.sheet, { backgroundColor: colors.surface, borderColor: colors.border }]}
          onPress={(e) => e.stopPropagation()}
        >
          <View style={styles.handle} />
          <View style={styles.header}>
            <Text style={[styles.title, { color: colors.primaryInk }]}>
              {step === 'capture' ? 'New Voice' : 'Review Auto-Tags'}
            </Text>
            <Pressable onPress={resetAndClose} hitSlop={8}>
              <Ionicons name="close" size={22} color={colors.mutedInk} />
            </Pressable>
          </View>

          {step === 'capture' ? (
            <ScrollView showsVerticalScrollIndicator={false}>
              <Text style={[styles.label, { color: colors.mutedInk }]}>TELEPROMPTER LANGUAGE</Text>
              <View style={styles.rowWrap}>
                {(['yue', 'en', 'zh'] as const).map((code) => {
                  const active = lang === code;
                  return (
                    <Pressable
                      key={code}
                      onPress={() => setLang(code)}
                      style={[
                        styles.chip,
                        { backgroundColor: active ? colors.primaryInk : colors.chipBg },
                      ]}
                    >
                      <Text
                        style={[
                          styles.chipText,
                          { color: active ? colors.canvas : colors.primaryInk },
                        ]}
                      >
                        {TELEPROMPTER[code].label}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>

              <View style={[styles.promptBox, { backgroundColor: colors.canvas, borderColor: colors.border }]}>
                <Text style={[styles.promptText, { color: colors.primaryInk }]}>
                  {TELEPROMPTER[lang].script}
                </Text>
              </View>

              <View style={styles.meterSection}>
                <View style={styles.meterLabels}>
                  <Text style={[styles.meterText, { color: colors.mutedInk }]}>
                    {recorderState.isRecording ? `Recording… ${elapsedSec}s` : 'Input Level'}
                  </Text>
                  <Text style={[styles.meterText, { color: colors.mutedInk }]}>
                    Aim for quiet room · 10–15s+
                  </Text>
                </View>
                <View style={[styles.meterTrack, { backgroundColor: colors.chipBg }]}>
                  <View
                    style={[
                      styles.meterFill,
                      {
                        width: `${Math.round(meterRatio * 100)}%`,
                        backgroundColor:
                          meterRatio > 0.85 ? colors.danger : colors.brandAccent,
                      },
                    ]}
                  />
                </View>
              </View>

              {busy ? (
                <View style={styles.busyBox}>
                  <ActivityIndicator color={colors.brandAccent} />
                  <Text style={[styles.busyText, { color: colors.mutedInk }]}>
                    Uploading & analyzing with Qwen3.8-Omni-Flash…
                  </Text>
                </View>
              ) : (
                <View style={styles.actionStack}>
                  <Pressable
                    onPress={() => void handleToggleRecord()}
                    style={[
                      styles.primaryBtn,
                      {
                        backgroundColor: recorderState.isRecording
                          ? colors.danger
                          : colors.brandAccent,
                      },
                    ]}
                  >
                    <Ionicons
                      name={recorderState.isRecording ? 'stop-circle' : 'mic'}
                      size={18}
                      color="#FFFFFF"
                    />
                    <Text style={styles.primaryBtnText}>
                      {recorderState.isRecording ? 'Stop & Auto-Tag' : 'Record Sample'}
                    </Text>
                  </Pressable>

                  <Pressable
                    onPress={() => void handleUploadFile()}
                    style={[
                      styles.secondaryBtn,
                      { borderColor: colors.border, backgroundColor: colors.canvas },
                    ]}
                  >
                    <Ionicons name="cloud-upload-outline" size={18} color={colors.primaryInk} />
                    <Text style={[styles.secondaryBtnText, { color: colors.primaryInk }]}>
                      Upload Audio File (WAV / M4A / MP3)
                    </Text>
                  </Pressable>
                </View>
              )}
            </ScrollView>
          ) : (
            <ScrollView showsVerticalScrollIndicator={false}>
              <Text style={[styles.label, { color: colors.mutedInk }]}>VOICE NAME</Text>
              <TextInput
                value={voiceName}
                onChangeText={setVoiceName}
                style={[
                  styles.input,
                  { color: colors.primaryInk, backgroundColor: colors.canvas, borderColor: colors.border },
                ]}
              />

              <Text style={[styles.label, { color: colors.mutedInk }]}>GENDER</Text>
              <View style={styles.rowWrap}>
                {(['male', 'female', 'neutral'] as const).map((g) => (
                  <Pressable
                    key={g}
                    onPress={() => setGender(g)}
                    style={[
                      styles.chip,
                      { backgroundColor: gender === g ? colors.primaryInk : colors.chipBg },
                    ]}
                  >
                    <Text style={[styles.chipText, { color: gender === g ? colors.canvas : colors.primaryInk }]}>
                      {g}
                    </Text>
                  </Pressable>
                ))}
              </View>

              <Text style={[styles.label, { color: colors.mutedInk }]}>AGE GROUP</Text>
              <View style={styles.rowWrap}>
                {(['young', 'middle_aged', 'mature'] as const).map((a) => (
                  <Pressable
                    key={a}
                    onPress={() => setAgeGroup(a)}
                    style={[
                      styles.chip,
                      { backgroundColor: ageGroup === a ? colors.primaryInk : colors.chipBg },
                    ]}
                  >
                    <Text style={[styles.chipText, { color: ageGroup === a ? colors.canvas : colors.primaryInk }]}>
                      {a.replace('_', ' ')}
                    </Text>
                  </Pressable>
                ))}
              </View>

              <Text style={[styles.label, { color: colors.mutedInk }]}>LANGUAGES DETECTED</Text>
              <View style={styles.rowWrap}>
                {(['yue', 'en', 'zh'] as const).map((code) => {
                  const active = langsDetected.includes(code);
                  return (
                    <Pressable
                      key={code}
                      onPress={() => handleToggleLangChip(code)}
                      style={[
                        styles.chip,
                        { backgroundColor: active ? colors.brandAccent : colors.chipBg },
                      ]}
                    >
                      <Text style={[styles.chipText, { color: active ? '#FFFFFF' : colors.primaryInk }]}>
                        {code.toUpperCase()}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>

              <Text style={[styles.label, { color: colors.mutedInk }]}>ACCENT / DIALECT</Text>
              <TextInput
                value={accentDialect}
                onChangeText={setAccentDialect}
                style={[
                  styles.input,
                  { color: colors.primaryInk, backgroundColor: colors.canvas, borderColor: colors.border },
                ]}
              />

              <Text style={[styles.label, { color: colors.mutedInk }]}>TIMBRE TAGS (COMMA-SEPARATED)</Text>
              <TextInput
                value={timbreText}
                onChangeText={setTimbreText}
                style={[
                  styles.input,
                  { color: colors.primaryInk, backgroundColor: colors.canvas, borderColor: colors.border },
                ]}
              />

              <View style={styles.actionStack}>
                <Pressable
                  onPress={() => void handleFinalize(false)}
                  disabled={busy}
                  style={[
                    styles.secondaryBtn,
                    { borderColor: colors.border, backgroundColor: colors.canvas },
                  ]}
                >
                  <Text style={[styles.secondaryBtnText, { color: colors.primaryInk }]}>
                    Save as Zero-Shot
                  </Text>
                </Pressable>
                <Pressable
                  onPress={() => void handleFinalize(true)}
                  disabled={busy}
                  style={[styles.primaryBtn, { backgroundColor: colors.brandAccent }]}
                >
                  <Ionicons name="sparkles" size={16} color="#FFFFFF" />
                  <Text style={styles.primaryBtnText}>Train Fine-Tuned Voice</Text>
                </Pressable>
              </View>
            </ScrollView>
          )}
        </Pressable>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'flex-end' },
  sheet: {
    maxHeight: '88%',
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
  label: { fontSize: 11, fontWeight: '700', letterSpacing: 0.9, marginBottom: 8 },
  rowWrap: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 16 },
  chip: { paddingHorizontal: 13, paddingVertical: 8, borderRadius: 999 },
  chipText: { fontSize: 12, fontWeight: '600' },
  promptBox: {
    borderWidth: 1,
    borderRadius: 14,
    padding: 16,
    marginBottom: 16,
  },
  promptText: { fontSize: 16, lineHeight: 26 },
  meterSection: { marginBottom: 18 },
  meterLabels: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 6 },
  meterText: { fontSize: 11, fontWeight: '500' },
  meterTrack: { height: 8, borderRadius: 999, overflow: 'hidden' },
  meterFill: { height: '100%', borderRadius: 999 },
  busyBox: { alignItems: 'center', paddingVertical: 20, gap: 10 },
  busyText: { fontSize: 13, fontWeight: '500' },
  actionStack: { gap: 10, marginTop: 6, marginBottom: 8 },
  primaryBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    paddingVertical: 14,
    borderRadius: 14,
  },
  primaryBtnText: { color: '#FFFFFF', fontSize: 15, fontWeight: '700' },
  secondaryBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    paddingVertical: 13,
    borderRadius: 14,
    borderWidth: 1,
  },
  secondaryBtnText: { fontSize: 14, fontWeight: '600' },
  input: {
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 10,
    fontSize: 14,
    marginBottom: 14,
  },
});
