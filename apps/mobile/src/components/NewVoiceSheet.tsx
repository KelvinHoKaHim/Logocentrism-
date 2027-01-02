import { Ionicons } from '@expo/vector-icons';
import {
  RecordingPresets,
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  useAudioRecorder,
  useAudioRecorderState,
} from 'expo-audio';
import * as DocumentPicker from 'expo-document-picker';
import React, { useEffect, useState } from 'react';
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
import type { VoiceResponse, VoiceSampleResponse } from '@/api/generated';
import { playPreviewUrl, stopPreviewAudio, unlockPreviewAudio } from '@/audio/webPreviewPlayer';
import { useTheme } from '@/theme/ThemeProvider';
import {
  contentTypeForVoiceSample,
  voiceSampleDocumentPickerOptions,
} from '@/utils/voiceSamplePicker';

type LangCode = 'yue' | 'en' | 'zh';
type CaptureMode = 'library' | 'record';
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
  const [captureMode, setCaptureMode] = useState<CaptureMode>('library');
  const [lang, setLang] = useState<LangCode>('yue');
  const [customTranscript, setCustomTranscript] = useState<string>('');
  const [busy, setBusy] = useState<boolean>(false);
  const [draftVoice, setDraftVoice] = useState<VoiceResponse | null>(null);
  const [playingKey, setPlayingKey] = useState<string | null>(null);
  const [datasetClipCount, setDatasetClipCount] = useState<number>(0);
  const [datasetSamples, setDatasetSamples] = useState<VoiceSampleResponse[]>([]);

  // Editable auto-tag & auto-transcript fields
  const [voiceName, setVoiceName] = useState<string>('');
  const [gender, setGender] = useState<Gender>('neutral');
  const [ageGroup, setAgeGroup] = useState<AgeGroup>('middle_aged');
  const [langsDetected, setLangsDetected] = useState<LangCode[]>(['yue']);
  const [accentDialect, setAccentDialect] = useState<string>('Hong Kong Cantonese');
  const [timbreText, setTimbreText] = useState<string>('warm, clear');
  const [editedRefText, setEditedRefText] = useState<string>('');
  const [initialRefText, setInitialRefText] = useState<string>('');

  useEffect(() => {
    if (!visible) {
      stopPreviewAudio();
      setPlayingKey(null);
    }
  }, [visible]);

  const notify = (title: string, message: string) => {
    if (Platform.OS === 'web') {
      window.alert(`${title}: ${message}`);
    } else {
      Alert.alert(title, message);
    }
  };

  const resetAndClose = () => {
    stopPreviewAudio();
    setPlayingKey(null);
    setStep('capture');
    setBusy(false);
    setDraftVoice(null);
    setDatasetClipCount(0);
    setDatasetSamples([]);
    setCustomTranscript('');
    setEditedRefText('');
    setInitialRefText('');
    onClose();
  };

  const applyDatasetSamples = (voice: VoiceResponse, samples: VoiceSampleResponse[]) => {
    setDraftVoice(voice);
    setDatasetSamples(samples);
    setDatasetClipCount(voice.dataset_clip_count ?? samples.length);
  };

  const loadDatasetSamples = async (voice: VoiceResponse) => {
    try {
      const payload = await apiClient.listVoiceSamples(voice.id);
      applyDatasetSamples(payload.voice, payload.samples ?? []);
    } catch (err) {
      setDatasetSamples([]);
      notify(
        'Could not load training samples',
        err instanceof Error ? err.message : String(err),
      );
    }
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
    const clipText = typeof voice.ref_text === 'string' ? voice.ref_text.trim() : '';
    setEditedRefText(clipText);
    setInitialRefText(clipText);
    setStep('review');
  };

  const uploadAndTagAudio = async (
    uri: string,
    filename: string,
    contentType: string,
  ): Promise<VoiceResponse | null> => {
    setBusy(true);
    try {
      const presign = await apiClient.presignVoiceUpload({ filename, content_type: contentType });
      const fileResp = await fetch(uri);
      const blob = await fileResp.blob();
      const putResp = await fetch(presign.upload_url, {
        method: 'PUT',
        headers: { 'Content-Type': contentType },
        body: blob,
      });
      if (!putResp.ok) {
        throw new Error(`Upload failed (HTTP ${putResp.status}).`);
      }
      const created = await apiClient.createVoice({
        id: presign.resource_id,
        name: `My ${lang.toUpperCase()} Voice`,
        raw_r2_key: presign.r2_key,
        lang_hint: lang,
        ref_text: customTranscript.trim(),
        model_type: 'zero_shot',
      });
      populateReview(created);
      setDatasetClipCount(created.dataset_clip_count ?? 1);
      await loadDatasetSamples(created);
      return created;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (msg.includes('API 401')) {
        notify(
          'Sign in required',
          'Tap Sign in at the top of the screen to sign in before saving custom voices.',
        );
        return null;
      }
      notify('Voice import failed', msg);
      return null;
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
        notify('Recording Error', String(err));
      }
      return;
    }

    const permission = await requestRecordingPermissionsAsync();
    if (!permission.granted) {
      notify('Microphone Needed', 'Grant microphone permission to record a voice sample.');
      return;
    }
    try {
      await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true });
      await recorder.prepareToRecordAsync();
      recorder.record();
    } catch (err) {
      notify('Recorder Error', String(err));
    }
  };

  const handleUploadFile = async () => {
    const result = await DocumentPicker.getDocumentAsync(voiceSampleDocumentPickerOptions());
    if (result.canceled || !result.assets?.[0]) return;
    const [first, ...rest] = result.assets.slice(0, 50);
    const created = await uploadAndTagAudio(
      first.uri,
      first.name,
      contentTypeForVoiceSample(first.name, first.mimeType),
    );
    if (!created || rest.length === 0) return;
    setBusy(true);
    try {
      let latestCount = created.dataset_clip_count ?? 1;
      for (const asset of rest) {
        if (latestCount >= 50) break;
        const contentType = contentTypeForVoiceSample(asset.name, asset.mimeType);
        const presign = await apiClient.presignVoiceUpload({
          voice_id: created.id,
          filename: asset.name,
          content_type: contentType,
        });
        const fileResp = await fetch(asset.uri);
        const blob = await fileResp.blob();
        const putResp = await fetch(presign.upload_url, {
          method: 'PUT',
          headers: { 'Content-Type': contentType },
          body: blob,
        });
        if (!putResp.ok) {
          throw new Error(`Dataset clip upload failed (HTTP ${putResp.status}).`);
        }
        const ingested = await apiClient.addVoiceSample(created.id, { raw_r2_key: presign.r2_key });
        latestCount = ingested.voice.dataset_clip_count ?? ingested.samples?.length ?? latestCount;
        applyDatasetSamples(ingested.voice, ingested.samples ?? []);
      }
      setDatasetClipCount(latestCount);
    } catch (err) {
      notify('Extra clips failed', err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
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

  const handleTogglePreview = async (key: string, url: string | null | undefined) => {
    if (!url) return;
    if (playingKey === key) {
      stopPreviewAudio();
      setPlayingKey(null);
      return;
    }
    unlockPreviewAudio();
    setPlayingKey(key);
    try {
      await playPreviewUrl(url, () => setPlayingKey(null));
    } catch (err) {
      setPlayingKey(null);
      notify('Playback failed', err instanceof Error ? err.message : String(err));
    }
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
      const nextRefText = editedRefText.trim();
      let saved = await apiClient.updateVoice(draftVoice.id, {
        name: voiceName.trim() || draftVoice.name,
        profile_json: updatedProfile,
        ...(nextRefText !== initialRefText ? { ref_text: nextRefText } : {}),
      });
      if (shouldTrain) {
        saved = await apiClient.trainVoice(draftVoice.id);
      }
      onVoiceCreated(saved);
      resetAndClose();
    } catch (err) {
      notify('Save failed', err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };

  const meteringDb = typeof recorderState.metering === 'number' ? recorderState.metering : -45;
  const meterRatio = recorderState.isRecording
    ? Math.max(0.08, Math.min(1, (meteringDb + 60) / 60))
    : 0.04;
  const elapsedSec = Math.round((recorderState.durationMillis ?? 0) / 1000);
  const clipSummary = editedRefText.trim()
    ? `${(langsDetected[0] ?? lang).toUpperCase()} · reference ready`
    : 'No reference transcript yet';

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
              <View style={[styles.modeSwitch, { backgroundColor: colors.chipBg }]}>
                {(
                  [
                    { key: 'library', label: 'From Audio Library' },
                    { key: 'record', label: 'Record Mic' },
                  ] as const
                ).map((tab) => {
                  const active = captureMode === tab.key;
                  return (
                    <Pressable
                      key={tab.key}
                      onPress={() => setCaptureMode(tab.key)}
                      style={[
                        styles.modeTab,
                        active && { backgroundColor: colors.surface },
                      ]}
                    >
                      <Text
                        style={[
                          styles.modeTabText,
                          { color: active ? colors.primaryInk : colors.mutedInk },
                        ]}
                      >
                        {tab.label}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>

              <Text style={[styles.label, { color: colors.mutedInk }]}>PRIMARY LANGUAGE HINT</Text>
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

              {captureMode === 'library' ? (
                <View
                  style={[
                    styles.promptBox,
                    { backgroundColor: colors.canvas, borderColor: colors.border },
                  ]}
                >
                  <Text style={[styles.infoText, { color: colors.primaryInk }]}>
                    Upload any voice clip from your library (MP3, M4A, WAV, AAC — voice memos,
                    podcasts, audiobooks, any topic or length). No script required: we keep the
                    cleanest 6s speech segment for zero-shot cloning, split longer recordings into
                    several training samples, and auto-transcribe each sample with Qwen3.8-Omni-Flash.
                  </Text>
                </View>
              ) : (
                <>
                  <Text style={[styles.helperCaption, { color: colors.mutedInk }]}>
                    Speak freely about anything for 6–15s, or read the optional sample prompt below:
                  </Text>
                  <View
                    style={[
                      styles.promptBox,
                      { backgroundColor: colors.canvas, borderColor: colors.border },
                    ]}
                  >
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
                        Aim for quiet room · 6–15s+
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
                </>
              )}

              <Text style={[styles.label, { color: colors.mutedInk }]}>
                TRANSCRIPT (OPTIONAL)
              </Text>
              <TextInput
                value={customTranscript}
                onChangeText={setCustomTranscript}
                multiline
                placeholder="Optional — leave blank to auto-transcribe"
                placeholderTextColor={colors.mutedInk}
                style={[
                  styles.input,
                  {
                    color: colors.primaryInk,
                    backgroundColor: colors.canvas,
                    borderColor: colors.border,
                    minHeight: 54,
                  },
                ]}
              />

              {busy ? (
                <View style={styles.busyBox}>
                  <ActivityIndicator color={colors.brandAccent} />
                  <Text style={[styles.busyText, { color: colors.mutedInk }]}>
                    Uploading, extracting a clean reference, splitting training samples & auto-transcribing…
                  </Text>
                </View>
              ) : (
                <View style={styles.actionStack}>
                  {captureMode === 'library' ? (
                    <Pressable
                      onPress={() => void handleUploadFile()}
                      style={[styles.primaryBtn, { backgroundColor: colors.brandAccent }]}
                    >
                      <Ionicons name="cloud-upload-outline" size={18} color="#FFFFFF" />
                      <Text style={styles.primaryBtnText}>
                        Choose 1–50 Audio Files (MP3 / M4A / WAV / AAC)
                      </Text>
                    </Pressable>
                  ) : (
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
                  )}
                </View>
              )}
            </ScrollView>
          ) : (
            <ScrollView showsVerticalScrollIndicator={false}>
              <Text style={[styles.label, { color: colors.mutedInk }]}>
                EXTRACTED REFERENCE CLIP
              </Text>
              <View
                style={[
                  styles.clipPreviewCard,
                  { backgroundColor: colors.canvas, borderColor: colors.border },
                ]}
              >
                <Pressable
                  onPress={() => void handleTogglePreview('reference', draftVoice?.sample_url)}
                  disabled={!draftVoice?.sample_url}
                  style={[styles.clipPlayBtn, { backgroundColor: colors.brandAccent }]}
                  accessibilityLabel={
                    playingKey === 'reference' ? 'Stop extracted clip' : 'Play extracted clip'
                  }
                >
                  <Ionicons
                    name={playingKey === 'reference' ? 'stop' : 'play'}
                    size={15}
                    color="#FFFFFF"
                  />
                </Pressable>
                <View style={{ flex: 1 }}>
                  <Text style={[styles.clipMetaTitle, { color: colors.primaryInk }]}>
                    {clipSummary}
                  </Text>
                  <Text style={[styles.clipMetaSub, { color: colors.mutedInk }]}>
                    {draftVoice?.sample_url ? 'Tap play to verify extracted speech' : 'Clip ready'}
                  </Text>
                </View>
              </View>

              <Text style={[styles.label, { color: colors.mutedInk }]}>
                AUTO-TRANSCRIBED REFERENCE TEXT
              </Text>
              <TextInput
                value={editedRefText}
                onChangeText={setEditedRefText}
                multiline
                placeholder="Verbatim words spoken in the extracted clip"
                placeholderTextColor={colors.mutedInk}
                style={[
                  styles.input,
                  {
                    color: colors.primaryInk,
                    backgroundColor: colors.canvas,
                    borderColor: colors.border,
                    minHeight: 54,
                  },
                ]}
              />

              <Text style={[styles.label, { color: colors.mutedInk }]}>TRAINING SAMPLES</Text>
              <Text style={[styles.helperCaption, { color: colors.mutedInk }]}>
                Preview every clip kept from this upload or recording. Training uses all of these
                samples.
              </Text>
              {datasetSamples.map((sample) => {
                const sampleKey = `sample-${sample.clip_idx}`;
                const playing = playingKey === sampleKey;
                return (
                  <View
                    key={sample.clip_idx}
                    style={[
                      styles.clipPreviewCard,
                      { backgroundColor: colors.canvas, borderColor: colors.border },
                    ]}
                  >
                    <Pressable
                      onPress={() => void handleTogglePreview(sampleKey, sample.audio_url)}
                      disabled={!sample.audio_url}
                      style={[styles.clipPlayBtn, { backgroundColor: colors.brandAccent }]}
                      accessibilityLabel={
                        playing
                          ? `Stop training sample ${sample.clip_idx + 1}`
                          : `Play training sample ${sample.clip_idx + 1}`
                      }
                    >
                      <Ionicons name={playing ? 'stop' : 'play'} size={15} color="#FFFFFF" />
                    </Pressable>
                    <View style={{ flex: 1 }}>
                      <Text style={[styles.clipMetaTitle, { color: colors.primaryInk }]}>
                        Sample {sample.clip_idx + 1} · {(sample.duration_ms / 1000).toFixed(1)}s
                      </Text>
                      <Text style={[styles.clipMetaSub, { color: colors.mutedInk }]} numberOfLines={2}>
                        {sample.ref_text || 'No transcript yet'}
                      </Text>
                    </View>
                  </View>
                );
              })}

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

              <Text style={[styles.helperCaption, { color: colors.mutedInk }]}>
                {datasetClipCount} dataset clip{datasetClipCount === 1 ? '' : 's'} ready.
                Longer recordings are split into several samples. Training uses every listed
                sample. LoRA training unlocks at 5 clips.
              </Text>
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
                    Save as Zero-Shot (Ready Now)
                  </Text>
                </Pressable>
                <Pressable
                  onPress={() => void handleFinalize(true)}
                  disabled={busy || datasetClipCount < 5}
                  style={[
                    styles.primaryBtn,
                    {
                      backgroundColor: colors.brandAccent,
                      opacity: datasetClipCount < 5 ? 0.45 : 1,
                    },
                  ]}
                >
                  <Ionicons name="sparkles" size={16} color="#FFFFFF" />
                  <Text style={styles.primaryBtnText}>
                    Train VoxCPM 2 LoRA (~10 min)
                  </Text>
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
  modeSwitch: {
    flexDirection: 'row',
    borderRadius: 12,
    padding: 3,
    marginBottom: 16,
  },
  modeTab: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 9,
    borderRadius: 9,
  },
  modeTabText: { fontSize: 13, fontWeight: '600' },
  label: { fontSize: 11, fontWeight: '700', letterSpacing: 0.9, marginBottom: 8 },
  rowWrap: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 16 },
  chip: { paddingHorizontal: 13, paddingVertical: 8, borderRadius: 999 },
  chipText: { fontSize: 12, fontWeight: '600' },
  helperCaption: { fontSize: 12, lineHeight: 18, marginBottom: 8 },
  promptBox: {
    borderWidth: 1,
    borderRadius: 14,
    padding: 16,
    marginBottom: 16,
  },
  infoText: { fontSize: 14, lineHeight: 21 },
  promptText: { fontSize: 16, lineHeight: 26 },
  meterSection: { marginBottom: 18 },
  meterLabels: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 6 },
  meterText: { fontSize: 11, fontWeight: '500' },
  meterTrack: { height: 8, borderRadius: 999, overflow: 'hidden' },
  meterFill: { height: '100%', borderRadius: 999 },
  clipPreviewCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    borderWidth: 1,
    borderRadius: 14,
    padding: 12,
    marginBottom: 14,
  },
  clipPlayBtn: {
    width: 34,
    height: 34,
    borderRadius: 17,
    alignItems: 'center',
    justifyContent: 'center',
  },
  clipMetaTitle: { fontSize: 13, fontWeight: '600' },
  clipMetaSub: { fontSize: 11, marginTop: 2 },
  busyBox: { alignItems: 'center', paddingVertical: 20, gap: 10 },
  busyText: { fontSize: 13, fontWeight: '500', textAlign: 'center' },
  actionStack: { gap: 10, marginTop: 6, marginBottom: 8 },
  primaryBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
    paddingVertical: 14,
    borderRadius: 14,
  },
  primaryBtnText: { color: '#FFFFFF', fontSize: 14, fontWeight: '700' },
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
