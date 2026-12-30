import { Ionicons } from '@expo/vector-icons';
import * as DocumentPicker from 'expo-document-picker';
import React, { useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Platform,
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

function probeAudioDurationSec(uri: string): Promise<number | null> {
  if (Platform.OS !== 'web' || typeof window === 'undefined' || typeof window.Audio === 'undefined') {
    return Promise.resolve(null);
  }
  return new Promise((resolve) => {
    const audio = new window.Audio();
    let settled = false;
    const finish = (val: number | null) => {
      if (settled) return;
      settled = true;
      audio.src = '';
      resolve(val);
    };
    const timer = setTimeout(() => finish(null), 4000);
    audio.onloadedmetadata = () => {
      clearTimeout(timer);
      finish(Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : null);
    };
    audio.onerror = () => {
      clearTimeout(timer);
      finish(null);
    };
    audio.src = uri;
    audio.load();
  });
}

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
  const [sourceName, setSourceName] = useState<string>('Select audio clip (any length)');
  const [sourceMime, setSourceMime] = useState<string>('audio/wav');
  const [totalDurationSec, setTotalDurationSec] = useState<number>(
    initialClip ? Math.max(12, Math.ceil(initialClip.duration_ms / 1000)) : 600,
  );
  const [startSec, setStartSec] = useState<number>(0);
  const [endSec, setEndSec] = useState<number>(
    initialClip ? Math.min(10, Math.max(3, initialClip.duration_ms / 1000)) : 6.0,
  );
  const [refText, setRefText] = useState<string>(initialClip?.ref_text ?? '');
  const [refLang, setRefLang] = useState<LangCode>(
    (initialClip?.ref_lang as LangCode) ?? defaultLang,
  );
  const [saving, setSaving] = useState<boolean>(false);

  const windowSec = useMemo(() => Math.round((endSec - startSec) * 10) / 10, [startSec, endSec]);

  const notify = (title: string, msg: string) => {
    if (Platform.OS === 'web') {
      window.alert(`${title}: ${msg}`);
    } else {
      Alert.alert(title, msg);
    }
  };

  const shiftWindow = (delta: number) => {
    const len = endSec - startSec;
    const maxStart = Math.max(0, totalDurationSec - len);
    const nextStart = Math.max(0, Math.min(maxStart, Math.round((startSec + delta) * 2) / 2));
    setStartSec(nextStart);
    setEndSec(Math.round((nextStart + len) * 2) / 2);
  };

  const adjustStart = (delta: number) => {
    setStartSec((prev) => {
      const next = Math.max(0, Math.round((prev + delta) * 2) / 2);
      if (endSec - next < 3.0 || endSec - next > 10.0) return prev;
      return next;
    });
  };

  const adjustEnd = (delta: number) => {
    setEndSec((prev) => {
      const next = Math.min(totalDurationSec, Math.round((prev + delta) * 2) / 2);
      if (next - startSec < 3.0 || next - startSec > 10.0) return prev;
      return next;
    });
  };

  const handlePickAudio = async () => {
    const result = await DocumentPicker.getDocumentAsync({
      type: ['audio/*'],
      copyToCacheDirectory: true,
    });
    if (result.canceled || !result.assets?.[0]) return;
    const asset = result.assets[0];
    setSourceUri(asset.uri);
    setSourceName(asset.name);
    setSourceMime(asset.mimeType ?? 'audio/wav');
    const probed = await probeAudioDurationSec(asset.uri);
    const maxDur = probed ? Math.max(3, Math.round(probed * 10) / 10) : 600;
    setTotalDurationSec(maxDur);
    setStartSec(0);
    setEndSec(Math.min(maxDur, 6.0));
  };

  const handleSave = async () => {
    setSaving(true);
    const durationMs = Math.round(windowSec * 1000);
    try {
      let r2Key = initialClip?.r2_wav_key ?? `voices/${voiceId}/emotions/${slot}.wav`;
      let sendTrim = false;
      if (sourceUri) {
        const presign = await apiClient.presignVoiceUpload({
          voice_id: voiceId,
          filename: sourceName || `${slot}.wav`,
          content_type: sourceMime,
        });
        const resp = await fetch(sourceUri);
        const blob = await resp.blob();
        const putResp = await fetch(presign.upload_url, {
          method: 'PUT',
          headers: { 'Content-Type': sourceMime },
          body: blob,
        });
        if (!putResp.ok) {
          throw new Error(`Upload failed (HTTP ${putResp.status}).`);
        }
        r2Key = presign.r2_key;
        sendTrim = true;
      }
      const saved = await apiClient.upsertEmotionClip(voiceId, slot, {
        r2_wav_key: r2Key,
        ref_text: refText.trim(),
        ref_lang: refLang,
        duration_ms: durationMs,
        ...(sendTrim
          ? {
              trim_start_ms: Math.round(startSec * 1000),
              trim_end_ms: Math.round(endSec * 1000),
            }
          : {}),
      });
      onSaved(saved);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (msg.includes('API 401')) {
        notify(
          'Sign in required',
          'Tap the account icon at the top right of Library to sign in before editing emotion clips.',
        );
      } else {
        notify('Save clip failed', msg);
      }
    } finally {
      setSaving(false);
    }
  };

  const barSpan = Math.max(12, Math.min(totalDurationSec, 600));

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

      {/* Waveform bar strip highlighting selected 3-10s window within the source recording */}
      <View style={styles.waveRow}>
        {WAVE_BARS.map((height, idx) => {
          const secPos = (idx / WAVE_BARS.length) * barSpan;
          const inWindow = secPos >= startSec - barSpan / WAVE_BARS.length && secPos <= endSec;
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
        <Pressable
          onPress={() => shiftWindow(-5)}
          style={[styles.shiftBtn, { backgroundColor: colors.chipBg }]}
        >
          <Text style={[styles.shiftText, { color: colors.primaryInk }]}>−5s</Text>
        </Pressable>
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
          {windowSec.toFixed(1)}s (3–10s)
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
        <Pressable
          onPress={() => shiftWindow(5)}
          style={[styles.shiftBtn, { backgroundColor: colors.chipBg }]}
        >
          <Text style={[styles.shiftText, { color: colors.primaryInk }]}>+5s</Text>
        </Pressable>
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
        placeholder="Optional — leave blank to auto-transcribe trimmed clip"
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
  shiftBtn: {
    paddingHorizontal: 8,
    height: 28,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
  },
  shiftText: { fontSize: 11, fontWeight: '700' },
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
