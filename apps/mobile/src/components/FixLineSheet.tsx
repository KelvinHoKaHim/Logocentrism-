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
import type {
  CharacterCastItemResponse,
  ChapterSyncManifest,
  SyncManifestLine,
} from '@/api/generated';
import { useTheme } from '@/theme/ThemeProvider';

const STYLE_PRESETS = [
  '(calm, measured, natural)',
  '(warm, intimate, gentle)',
  '(tense, restrained, slightly faster)',
  '(sad, low, measured)',
  '(excited, bright, quicker cadence)',
];

export interface FixLineSheetProps {
  visible: boolean;
  line: SyncManifestLine | null;
  characters: CharacterCastItemResponse[];
  currentManifest: ChapterSyncManifest;
  onClose: () => void;
  onRegenerated: (nextManifest: ChapterSyncManifest, audioUrl?: string) => void;
}

export function FixLineSheet({
  visible,
  line,
  characters,
  currentManifest,
  onClose,
  onRegenerated,
}: FixLineSheetProps) {
  const { colors } = useTheme();
  const [selectedCharId, setSelectedCharId] = useState<string | null>(null);
  const [stylePrompt, setStylePrompt] = useState<string>('(calm, measured, natural)');
  const [pronunciationOverride, setPronunciationOverride] = useState<string>('');
  const [removeSfx, setRemoveSfx] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);

  useEffect(() => {
    if (!line) return;
    setSelectedCharId(line.character_id);
    setStylePrompt(line.style_prompt || '(calm, measured, natural)');
    setPronunciationOverride('');
    setRemoveSfx(false);
  }, [line]);

  if (!line) {
    return null;
  }

  const handleRerender = async () => {
    setSubmitting(true);
    try {
      const resp = await apiClient.regenerateLine(line.line_id, {
        character_id: selectedCharId,
        style_prompt: stylePrompt,
        pronunciation_override: pronunciationOverride.trim() || null,
        clear_sfx: removeSfx,
      });
      onRegenerated(resp.sync_manifest, resp.audio_url);
      onClose();
    } catch {
      // Offline demo fallback: update manifest metadata locally so UX can be previewed
      const chosenChar = characters.find((c) => c.id === selectedCharId);
      const nextLines = currentManifest.lines.map((item) =>
        item.line_id === line.line_id
          ? {
              ...item,
              character_id: selectedCharId ?? item.character_id,
              speaker_name: chosenChar?.canonical_name ?? item.speaker_name,
              is_narrator: chosenChar?.is_narrator ?? item.is_narrator,
              accent_color_idx: chosenChar?.accent_color_idx ?? item.accent_color_idx,
              style_prompt: stylePrompt,
            }
          : item,
      );
      onRegenerated({ ...currentManifest, lines: nextLines });
      onClose();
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
            <Text style={[styles.title, { color: colors.primaryInk }]}>Fix This Line</Text>
            <Pressable onPress={onClose} hitSlop={8}>
              <Ionicons name="close" size={22} color={colors.mutedInk} />
            </Pressable>
          </View>

          <View style={[styles.quoteBox, { backgroundColor: colors.activeLineFill }]}>
            <Text style={[styles.quoteText, { color: colors.primaryInk }]} numberOfLines={3}>
              {line.display_text}
            </Text>
          </View>

          <Text style={[styles.label, { color: colors.mutedInk }]}>REASSIGN SPEAKER</Text>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chipRow}>
            {characters.map((ch) => {
              const active = selectedCharId === ch.id;
              return (
                <Pressable
                  key={ch.id}
                  onPress={() => setSelectedCharId(ch.id)}
                  style={[
                    styles.chip,
                    {
                      backgroundColor: active ? colors.primaryInk : colors.chipBg,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.chipText,
                      { color: active ? colors.canvas : colors.primaryInk },
                    ]}
                  >
                    {ch.canonical_name}
                  </Text>
                </Pressable>
              );
            })}
          </ScrollView>

          <Text style={[styles.label, { color: colors.mutedInk }]}>EDIT STYLE PROMPT</Text>
          <TextInput
            value={stylePrompt}
            onChangeText={setStylePrompt}
            placeholder="(calm, measured, natural)"
            placeholderTextColor={colors.mutedInk}
            style={[
              styles.input,
              { color: colors.primaryInk, borderColor: colors.border, backgroundColor: colors.chipBg },
            ]}
          />
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chipRow}>
            {STYLE_PRESETS.map((preset) => {
              const active = stylePrompt === preset;
              return (
                <Pressable
                  key={preset}
                  onPress={() => setStylePrompt(preset)}
                  style={[
                    styles.chip,
                    {
                      backgroundColor: active ? colors.brandAccent : colors.chipBg,
                    },
                  ]}
                >
                  <Text
                    style={[
                      styles.chipText,
                      { color: active ? '#FFFFFF' : colors.primaryInk },
                    ]}
                  >
                    {preset}
                  </Text>
                </Pressable>
              );
            })}
          </ScrollView>

          <Pressable
            onPress={() => setRemoveSfx((prev) => !prev)}
            style={[styles.chip, { backgroundColor: removeSfx ? colors.brandAccent : colors.chipBg, marginBottom: 16 }]}
          >
            <Text style={[styles.chipText, { color: removeSfx ? '#FFFFFF' : colors.primaryInk }]}>
              {line.sfx_cue && !removeSfx ? 'Toggle/Remove SFX (on)' : 'Toggle/Remove SFX (off)'}
            </Text>
          </Pressable>

          <Text style={[styles.label, { color: colors.mutedInk }]}>OVERRIDE PRONUNCIATION</Text>
          <TextInput
            value={pronunciationOverride}
            onChangeText={setPronunciationOverride}
            placeholder="e.g. ngan4 hong4 or phonetic respelling"
            placeholderTextColor={colors.mutedInk}
            style={[
              styles.input,
              {
                color: colors.primaryInk,
                backgroundColor: colors.canvas,
                borderColor: colors.border,
              },
            ]}
          />

          <Pressable
            onPress={() => void handleRerender()}
            disabled={submitting}
            style={[styles.cta, { backgroundColor: colors.brandAccent }]}
          >
            {submitting ? (
              <ActivityIndicator color="#FFFFFF" />
            ) : (
              <Text style={styles.ctaText}>Re-render Line (~3s)</Text>
            )}
          </Pressable>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    justifyContent: 'flex-end',
  },
  sheet: {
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
    marginBottom: 14,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 12,
  },
  title: {
    fontSize: 19,
    fontWeight: '700',
  },
  quoteBox: {
    borderRadius: 12,
    padding: 12,
    marginBottom: 16,
  },
  quoteText: {
    fontSize: 14,
    lineHeight: 20,
  },
  label: {
    fontSize: 11,
    fontWeight: '700',
    letterSpacing: 0.9,
    marginBottom: 8,
  },
  chipRow: {
    gap: 8,
    paddingBottom: 16,
  },
  chip: {
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 999,
  },
  chipText: {
    fontSize: 13,
    fontWeight: '600',
  },
  input: {
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 14,
    paddingVertical: 11,
    fontSize: 14,
    marginBottom: 20,
  },
  cta: {
    borderRadius: 14,
    paddingVertical: 14,
    alignItems: 'center',
  },
  ctaText: {
    color: '#FFFFFF',
    fontSize: 15,
    fontWeight: '700',
  },
});
