import { Ionicons } from '@expo/vector-icons';
import { createAudioPlayer, setAudioModeAsync, type AudioPlayer } from 'expo-audio';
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
import { WaveformTrimmer } from '@/components/WaveformTrimmer';
import { useTheme } from '@/theme/ThemeProvider';

type EmotionSlot = 'neutral' | 'warm' | 'tense' | 'sad' | 'excited';

const SLOTS: { key: EmotionSlot; label: string; required?: boolean }[] = [
  { key: 'neutral', label: 'Neutral', required: true },
  { key: 'warm', label: 'Warm' },
  { key: 'tense', label: 'Tense' },
  { key: 'sad', label: 'Sad' },
  { key: 'excited', label: 'Excited' },
];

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
  const [testSentence, setTestSentence] = useState<string>(
    '雨點打喺渡輪碼頭嘅玻璃上，remember to check the draft.',
  );
  const [testSlot, setTestSlot] = useState<EmotionSlot>('neutral');
  const [previewing, setPreviewing] = useState<boolean>(false);
  const [editingSlot, setEditingSlot] = useState<EmotionSlot | null>(null);
  const [savingName, setSavingName] = useState<boolean>(false);
  const playerRef = useRef<AudioPlayer | null>(null);

  useEffect(() => {
    if (voice) {
      setName(voice.name);
      setEditingSlot(null);
    }
    return () => {
      playerRef.current?.remove();
      playerRef.current = null;
    };
  }, [voice]);

  if (!voice) {
    return null;
  }

  const clipBySlot = new Map<string, EmotionClipResponse>();
  for (const clip of voice.emotion_clips ?? []) {
    clipBySlot.set(clip.slot, clip);
  }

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
    setPreviewing(true);
    try {
      const resp = await apiClient.previewVoice(voice.id, {
        text: testSentence.trim() || 'Hello from Audiobook Studio.',
        lang: 'yue',
        emotion_slot: testSlot,
        speed_factor: 1.0,
      });
      playerRef.current?.remove();
      await setAudioModeAsync({ playsInSilentMode: true }).catch(() => undefined);
      const player = createAudioPlayer(resp.audio_url);
      playerRef.current = player;
      player.volume = 1;
      player.play();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (Platform.OS === 'web') {
        window.alert(`Preview failed: ${msg}`);
      } else {
        Alert.alert('Preview failed', msg);
      }
    } finally {
      setTimeout(() => setPreviewing(false), 1200);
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
                onChangeText={setTestSentence}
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
                    <Pressable
                      onPress={() => setEditingSlot(isEditing ? null : slot.key)}
                      style={[styles.trimToggle, { backgroundColor: colors.chipBg }]}
                    >
                      <Text style={[styles.trimToggleText, { color: colors.primaryInk }]}>
                        {isEditing ? 'Close' : clip ? 'Trim / Edit' : 'Add Clip'}
                      </Text>
                    </Pressable>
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
