import { Ionicons } from '@expo/vector-icons';
import * as DocumentPicker from 'expo-document-picker';
import React, { useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { apiClient } from '@/api/client';
import type { EmotionClipResponse } from '@/api/generated';
import { useTheme } from '@/theme/ThemeProvider';

type EmotionSlot = 'neutral' | 'warm' | 'tense' | 'sad' | 'excited';
type LangCode = 'yue' | 'en' | 'zh';

const WAVE_BARS = [
  0.3, 0.55, 0.4, 0.72, 0.85, 0.62, 0.35, 0.68, 0.9, 0.74, 0.48, 0.82,
  0.66, 0.42, 0.76, 0.95, 0.6, 0.5, 0.7, 0.44, 0.63, 0.8, 0.38, 0.52,
];

export interface WaveformTrimmerProps {
  voiceId: string;
  slot: EmotionSlot;
  initialClip?: EmotionClipResponse;
  defaultLang?: LangCode;
  onSaved: (clip: EmotionClipResponse) => void;
  onCancel: () => void;
}

export function WaveformTrimmer({
  voiceId,
  slot,
  initialClip,
  defaultLang = 'yue',
  onSaved,
  onCancel,
}: WaveformTrimmerProps) {
  const { colors } = useTheme();
  const [sourceUri, setSourceUri] = useState<string | null>(null);
  const [sourceName, setSourceName] = useState<string>('Select audio clip');
  const [startSec, setStartSec] = useState<number>(0);
  const [endSec, setEndSec] = useState<number>(
    initialClip ? Math.min(8, Math.max(4, initialClip.duration_ms / 1000)) : 5.5,
  );
  const [refText, setRefText] = useState<string>(initialClip?.ref_text ?? '');
  const [refLang, setRefLang] = useState<LangCode>(
    (initialClip?.ref_lang as LangCode) ?? defaultLang,
  );
  const [saving, setSaving] = useState<boolean>(false);

  const windowSec = useMemo(() => Math.round((endSec - startSec) * 10) / 10, [startSec, endSec]);

  const adjustStart = (delta: number) => {
    setStartSec((prev) => {
      const next = Math.max(0, Math.round((prev + delta) * 2) / 2);
      if (endSec - next < 4.0) return prev;
      if (endSec - next > 8.0) return prev;
      return next;
    });
  };

  const adjustEnd = (delta: number) => {
    setEndSec((prev) => {
      const next = Math.min(12, Math.round((prev + delta) * 2) / 2);
      if (next - startSec < 4.0) return prev;
      if (next - startSec > 8.0) return prev;
      return next;
    });
  };

  const handlePickAudio = async () => {
    const result = await DocumentPicker.getDocumentAsync({
      type: ['audio/*'],
      copyToCacheDirectory: true,
    });
    if (result.canceled || !result.assets?.[0]) return;
    setSourceUri(result.assets[0].uri);
    setSourceName(result.assets[0].name);
  };

  const handleSave = async () => {
    setSaving(true);
    const durationMs = Math.round(windowSec * 1000);
    const finalRefText = refText.trim() || `${slot} reference line.`;
    try {
      let r2Key = initialClip?.r2_wav_key ?? `voices/${voiceId}/emotions/${slot}.wav`;
      if (sourceUri) {
        const presign = await apiClient.presignVoiceUpload({
          voice_id: voiceId,
          filename: `${slot}.wav`,
          content_type: 'audio/wav',
        });
        const resp = await fetch(sourceUri);
        const blob = await resp.blob();
        await fetch(presign.upload_url, {
          method: 'PUT',
          headers: { 'Content-Type': 'audio/wav' },
          body: blob,
        });
        r2Key = presign.r2_key;
      }
      const saved = await apiClient.upsertEmotionClip(voiceId, slot, {
        r2_wav_key: r2Key,
        ref_text: finalRefText,
        ref_lang: refLang,
        duration_ms: durationMs,
      });
      onSaved(saved);
    } catch {
      onSaved({
        id: initialClip?.id ?? `local-clip-${Date.now()}`,
        voice_id: voiceId,
        slot,
        r2_wav_key: `voices/${voiceId}/emotions/${slot}.wav`,
        audio_url: sourceUri ?? initialClip?.audio_url ?? null,
        ref_text: finalRefText,
        ref_lang: refLang,
        duration_ms: durationMs,
      });
    } finally {
      setSaving(false);
    }
  };

  return (
    <View style={[styles.wrap, { backgroundColor: colors.canvas, borderColor: colors.border }]}>
      <Pressable
        onPress={() => void handlePickAudio()}
        style={[styles.pickBtn, { borderColor: colors.border, backgroundColor: colors.surface }]}
      >
        <Ionicons name="musical-notes-outline" size={16} color={colors.brandAccent} />
        <Text style={[styles.pickText, { color: colors.primaryInk }]} numberOfLines={1}>
          {sourceName}
        </Text>
      </Pressable>

      {/* Waveform bar strip highlighting 4–8s active selection */}
      <View style={styles.waveRow}>
        {WAVE_BARS.map((height, idx) => {
          const secPos = (idx / WAVE_BARS.length) * 12;
          const inWindow = secPos >= startSec && secPos <= endSec;
          return (
            <View
              key={idx}
              style={[
                styles.bar,
                {
                  height: Math.round(height * 34),
                  backgroundColor: inWindow ? colors.brandAccent : colors.mutedInk,
                  opacity: inWindow ? 1 : 0.3,
                },
              ]}
            />
          );
        })}
      </View>

      <View style={styles.trimControls}>
        <View style={styles.trimGroup}>
          <Text style={[styles.trimLabel, { color: colors.mutedInk }]}>
            Start {startSec.toFixed(1)}s
          </Text>
          <View style={styles.btnPair}>
            <Pressable
              onPress={() => adjustStart(-0.5)}
              style={[styles.stepBtn, { backgroundColor: colors.chipBg }]}
            >
              <Text style={[styles.stepText, { color: colors.primaryInk }]}>−</Text>
            </Pressable>
            <Pressable
              onPress={() => adjustStart(0.5)}
              style={[styles.stepBtn, { backgroundColor: colors.chipBg }]}
            >
              <Text style={[styles.stepText, { color: colors.primaryInk }]}>+</Text>
            </Pressable>
          </View>
        </View>

        <Text style={[styles.windowBadge, { color: colors.brandAccent }]}>
          {windowSec.toFixed(1)}s (4–8s)
        </Text>

        <View style={styles.trimGroup}>
          <Text style={[styles.trimLabel, { color: colors.mutedInk }]}>
            End {endSec.toFixed(1)}s
          </Text>
          <View style={styles.btnPair}>
            <Pressable
              onPress={() => adjustEnd(-0.5)}
              style={[styles.stepBtn, { backgroundColor: colors.chipBg }]}
            >
              <Text style={[styles.stepText, { color: colors.primaryInk }]}>−</Text>
            </Pressable>
            <Pressable
              onPress={() => adjustEnd(0.5)}
              style={[styles.stepBtn, { backgroundColor: colors.chipBg }]}
            >
              <Text style={[styles.stepText, { color: colors.primaryInk }]}>+</Text>
            </Pressable>
          </View>
        </View>
      </View>

      <View style={styles.langRow}>
        {(['yue', 'en', 'zh'] as const).map((code) => (
          <Pressable
            key={code}
            onPress={() => setRefLang(code)}
            style={[
              styles.langPill,
              { backgroundColor: refLang === code ? colors.primaryInk : colors.chipBg },
            ]}
          >
            <Text
              style={[
                styles.langText,
                { color: refLang === code ? colors.canvas : colors.primaryInk },
              ]}
            >
              {code.toUpperCase()}
            </Text>
          </Pressable>
        ))}
      </View>

      <TextInput
        value={refText}
        onChangeText={setRefText}
        placeholder="Exact transcript of the trimmed 4–8s clip"
        placeholderTextColor={colors.mutedInk}
        style={[
          styles.input,
          { color: colors.primaryInk, backgroundColor: colors.surface, borderColor: colors.border },
        ]}
      />

      <View style={styles.footerBtns}>
        <Pressable
          onPress={onCancel}
          style={[styles.cancelBtn, { borderColor: colors.border }]}
        >
          <Text style={[styles.cancelText, { color: colors.mutedInk }]}>Cancel</Text>
        </Pressable>
        <Pressable
          onPress={() => void handleSave()}
          disabled={saving}
          style={[styles.saveBtn, { backgroundColor: colors.brandAccent }]}
        >
          {saving ? (
            <ActivityIndicator size="small" color="#FFFFFF" />
          ) : (
            <Text style={styles.saveText}>Save Emotion Clip</Text>
          )}
        </Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: {
    borderWidth: 1,
    borderRadius: 14,
    padding: 12,
    marginTop: 10,
    gap: 10,
  },
  pickBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    borderWidth: 1,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 9,
  },
  pickText: { fontSize: 13, fontWeight: '600', flex: 1 },
  waveRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    height: 40,
    paddingHorizontal: 4,
  },
  bar: { width: 5, borderRadius: 3 },
  trimControls: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  trimGroup: { alignItems: 'center', gap: 4 },
  trimLabel: { fontSize: 11, fontWeight: '600' },
  btnPair: { flexDirection: 'row', gap: 6 },
  stepBtn: {
    width: 28,
    height: 26,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
  },
  stepText: { fontSize: 15, fontWeight: '700' },
  windowBadge: { fontSize: 11, fontWeight: '700' },
  langRow: { flexDirection: 'row', gap: 8 },
  langPill: { paddingHorizontal: 12, paddingVertical: 5, borderRadius: 999 },
  langText: { fontSize: 11, fontWeight: '700' },
  input: {
    borderWidth: 1,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 9,
    fontSize: 13,
  },
  footerBtns: { flexDirection: 'row', gap: 10 },
  cancelBtn: {
    flex: 1,
    borderWidth: 1,
    borderRadius: 10,
    paddingVertical: 10,
    alignItems: 'center',
  },
  cancelText: { fontSize: 13, fontWeight: '600' },
  saveBtn: {
    flex: 2,
    borderRadius: 10,
    paddingVertical: 10,
    alignItems: 'center',
  },
  saveText: { color: '#FFFFFF', fontSize: 13, fontWeight: '700' },
});
