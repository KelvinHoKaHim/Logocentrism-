import { Ionicons } from '@expo/vector-icons';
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

export interface VoiceEditSheetProps {
  visible: boolean;
  voice: VoiceResponse | null;
  onClose: () => void;
  onVoiceUpdated: (voice: VoiceResponse) => void;
}

export function VoiceEditSheet({
  visible,
  voice,
  onClose,
  onVoiceUpdated,
}: VoiceEditSheetProps) {
  const { colors } = useTheme();
  const [name, setName] = useState('');
  const [samples, setSamples] = useState<VoiceSampleResponse[]>([]);
  const [busy, setBusy] = useState(false);
  const [clipCount, setClipCount] = useState(0);
  const [playingClipIdx, setPlayingClipIdx] = useState<number | null>(null);

  const notify = (title: string, message: string) => {
    if (Platform.OS === 'web') {
      window.alert(`${title}: ${message}`);
    } else {
      Alert.alert(title, message);
    }
  };

  const applySamples = (nextVoice: VoiceResponse, nextSamples: VoiceSampleResponse[]) => {
    setSamples(nextSamples);
    setClipCount(nextVoice.dataset_clip_count ?? nextSamples.length);
    setName(nextVoice.name);
    onVoiceUpdated(nextVoice);
  };

  useEffect(() => {
    if (!visible) {
      stopPreviewAudio();
      setPlayingClipIdx(null);
      return;
    }
    if (!voice || voice.is_starter) {
      return;
    }
    setName(voice.name);
    setClipCount(voice.dataset_clip_count ?? 0);
    let cancelled = false;
    void (async () => {
      try {
        const payload = await apiClient.listVoiceSamples(voice.id);
        if (!cancelled) {
          applySamples(payload.voice, payload.samples ?? []);
        }
      } catch (err) {
        if (!cancelled) {
          notify('Could not load samples', err instanceof Error ? err.message : String(err));
        }
      }
    })();
    return () => {
      cancelled = true;
    };
    // Reload whenever the sheet opens for a voice.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible, voice?.id]);

  if (!voice || voice.is_starter) {
    return null;
  }

  const handleSaveName = async () => {
    if (!name.trim()) return;
    setBusy(true);
    try {
      const updated = await apiClient.updateVoice(voice.id, { name: name.trim() });
      onVoiceUpdated(updated);
    } catch (err) {
      notify('Save failed', err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleAddSamples = async () => {
    const result = await DocumentPicker.getDocumentAsync(voiceSampleDocumentPickerOptions());
    if (result.canceled || !result.assets?.length) return;
    setBusy(true);
    try {
      let latestVoice = voice;
      let latestSamples = samples;
      for (const asset of result.assets.slice(0, 50)) {
        const contentType = contentTypeForVoiceSample(asset.name, asset.mimeType);
        const presign = await apiClient.presignVoiceUpload({
          voice_id: voice.id,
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
          throw new Error(`Upload failed (HTTP ${putResp.status}).`);
        }
        const ingested = await apiClient.addVoiceSample(voice.id, { raw_r2_key: presign.r2_key });
        latestVoice = ingested.voice;
        latestSamples = ingested.samples ?? [];
      }
      applySamples(latestVoice, latestSamples);
    } catch (err) {
      notify('Could not add samples', err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleToggleSamplePlay = async (sample: VoiceSampleResponse) => {
    if (!sample.audio_url) return;
    if (playingClipIdx === sample.clip_idx) {
      stopPreviewAudio();
      setPlayingClipIdx(null);
      return;
    }
    unlockPreviewAudio();
    setPlayingClipIdx(sample.clip_idx);
    try {
      await playPreviewUrl(sample.audio_url, () => setPlayingClipIdx(null));
    } catch (err) {
      setPlayingClipIdx(null);
      notify('Playback failed', err instanceof Error ? err.message : String(err));
    }
  };

  const handleRemoveSample = async (clipIdx: number) => {
    if (playingClipIdx === clipIdx) {
      stopPreviewAudio();
      setPlayingClipIdx(null);
    }
    setBusy(true);
    try {
      const payload = await apiClient.deleteVoiceSample(voice.id, clipIdx);
      applySamples(payload.voice, payload.samples ?? []);
    } catch (err) {
      notify('Could not remove sample', err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleRetrain = async () => {
    setBusy(true);
    try {
      const updated = await apiClient.trainVoice(voice.id);
      onVoiceUpdated(updated);
      setClipCount(updated.dataset_clip_count ?? clipCount);
    } catch (err) {
      notify('Retrain failed', err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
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
            <Text style={[styles.title, { color: colors.primaryInk }]}>Edit Voice</Text>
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
                disabled={busy}
                style={[styles.saveSmallBtn, { backgroundColor: colors.primaryInk }]}
              >
                <Text style={[styles.saveSmallText, { color: colors.canvas }]}>Save</Text>
              </Pressable>
            </View>

            <Text style={[styles.label, { color: colors.mutedInk }]}>TRAINING SAMPLES</Text>
            <Text style={[styles.helper, { color: colors.mutedInk }]}>
              {clipCount} sample{clipCount === 1 ? '' : 's'} ready. Tap play to preview every
              training clip. Long uploads are split into several samples. LoRA retraining unlocks
              at 5 samples.
            </Text>

            {samples.map((sample) => {
              const playing = playingClipIdx === sample.clip_idx;
              return (
                <View
                  key={sample.clip_idx}
                  style={[styles.sampleCard, { backgroundColor: colors.canvas, borderColor: colors.border }]}
                >
                  <Pressable
                    onPress={() => void handleToggleSamplePlay(sample)}
                    disabled={!sample.audio_url}
                    accessibilityRole="button"
                    accessibilityLabel={
                      playing
                        ? `Stop sample ${sample.clip_idx + 1}`
                        : `Play sample ${sample.clip_idx + 1}`
                    }
                    style={[styles.playBtn, { backgroundColor: colors.brandAccent }]}
                  >
                    <Ionicons name={playing ? 'stop' : 'play'} size={14} color="#FFFFFF" />
                  </Pressable>
                  <View style={{ flex: 1 }}>
                    <Text style={[styles.sampleTitle, { color: colors.primaryInk }]}>
                      Sample {sample.clip_idx + 1} · {(sample.duration_ms / 1000).toFixed(1)}s
                    </Text>
                    <Text style={[styles.sampleText, { color: colors.mutedInk }]} numberOfLines={2}>
                      {sample.ref_text || 'No transcript yet'}
                    </Text>
                  </View>
                  <Pressable
                    onPress={() => void handleRemoveSample(sample.clip_idx)}
                    disabled={busy}
                    accessibilityRole="button"
                    accessibilityLabel={`Remove sample ${sample.clip_idx + 1}`}
                    style={[styles.removeBtn, { borderColor: colors.border }]}
                  >
                    <Ionicons name="trash-outline" size={14} color={colors.danger} />
                    <Text style={[styles.removeText, { color: colors.danger }]}>Remove</Text>
                  </Pressable>
                </View>
              );
            })}

            {busy ? (
              <View style={styles.busyBox}>
                <ActivityIndicator color={colors.brandAccent} />
              </View>
            ) : (
              <View style={styles.actionStack}>
                <Pressable
                  onPress={() => void handleAddSamples()}
                  style={[styles.secondaryBtn, { borderColor: colors.border, backgroundColor: colors.canvas }]}
                >
                  <Ionicons name="add" size={16} color={colors.primaryInk} />
                  <Text style={[styles.secondaryBtnText, { color: colors.primaryInk }]}>Add samples</Text>
                </Pressable>
                <Pressable
                  onPress={() => void handleRetrain()}
                  disabled={clipCount < 5}
                  style={[
                    styles.primaryBtn,
                    { backgroundColor: colors.brandAccent, opacity: clipCount < 5 ? 0.45 : 1 },
                  ]}
                >
                  <Ionicons name="sparkles" size={16} color="#FFFFFF" />
                  <Text style={styles.primaryBtnText}>Retrain VoxCPM 2 LoRA</Text>
                </Pressable>
              </View>
            )}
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
  helper: { fontSize: 12, lineHeight: 18, marginBottom: 10 },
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
  sampleCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    borderWidth: 1,
    borderRadius: 14,
    padding: 12,
    marginBottom: 8,
  },
  playBtn: {
    width: 32,
    height: 32,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sampleTitle: { fontSize: 13, fontWeight: '700' },
  sampleText: { fontSize: 12, marginTop: 4, lineHeight: 16 },
  removeBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    borderWidth: 1,
    borderRadius: 999,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  removeText: { fontSize: 11, fontWeight: '700' },
  busyBox: { alignItems: 'center', paddingVertical: 18 },
  actionStack: { gap: 10, marginTop: 8, marginBottom: 8 },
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
});
