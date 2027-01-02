import { Ionicons } from '@expo/vector-icons';
import React from 'react';
import { Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import type { VoiceResponse } from '@/api/generated';
import { VoicePreviewButton } from '@/components/VoicePreviewButton';
import { useTheme } from '@/theme/ThemeProvider';

export interface VoicePickerSheetProps {
  visible: boolean;
  characterName: string;
  currentVoiceId: string | null;
  voices: VoiceResponse[];
  playingVoiceId?: string | null;
  loadingVoiceId?: string | null;
  onPreviewVoice?: (voice: VoiceResponse) => void;
  onSelectVoice: (voice: VoiceResponse) => void;
  onClose: () => void;
}

export function VoicePickerSheet({
  visible,
  characterName,
  currentVoiceId,
  voices,
  playingVoiceId = null,
  loadingVoiceId = null,
  onPreviewVoice,
  onSelectVoice,
  onClose,
}: VoicePickerSheetProps) {
  const { colors } = useTheme();
  const myVoices = voices.filter((v) => !v.is_starter);
  const libraryVoices = voices.filter((v) => v.is_starter);

  const renderRow = (voice: VoiceResponse, badge?: string) => {
    const selected = voice.id === currentVoiceId;
    const profile = (voice.profile_json ?? {}) as Record<string, unknown>;
    const langs = Array.isArray(profile.languages_detected)
      ? profile.languages_detected.map((l) => String(l).toUpperCase()).join(' / ')
      : '';
    const meta = [langs, profile.gender, profile.accent_dialect].filter(Boolean).join(' · ');

    return (
      <View
        key={voice.id}
        style={[
          styles.row,
          {
            backgroundColor: selected ? colors.activeLineFill : colors.canvas,
            borderColor: selected ? colors.brandAccent : colors.border,
          },
        ]}
      >
        <Pressable
          onPress={() => onSelectVoice(voice)}
          style={styles.rowMain}
          accessibilityRole="button"
          accessibilityLabel={`Assign ${voice.name} to ${characterName}`}
        >
          <View style={{ flex: 1 }}>
            <View style={styles.nameRow}>
              <Text style={[styles.voiceName, { color: colors.primaryInk }]}>{voice.name}</Text>
              {badge && (
                <View style={[styles.badge, { backgroundColor: colors.brandAccent }]}>
                  <Text style={styles.badgeText}>{badge}</Text>
                </View>
              )}
            </View>
            <Text style={[styles.meta, { color: colors.mutedInk }]} numberOfLines={1}>
              {meta}
            </Text>
          </View>
          {selected ? (
            <Ionicons name="checkmark-circle" size={20} color={colors.brandAccent} />
          ) : (
            <Ionicons name="chevron-forward" size={18} color={colors.mutedInk} />
          )}
        </Pressable>
        {onPreviewVoice ? (
          <VoicePreviewButton
            voiceName={voice.name}
            isPlaying={playingVoiceId === voice.id}
            isLoading={loadingVoiceId === voice.id}
            onPress={() => onPreviewVoice(voice)}
          />
        ) : null}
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
            <View>
              <Text style={[styles.eyebrow, { color: colors.brandAccent }]}>CASTING</Text>
              <Text style={[styles.title, { color: colors.primaryInk }]}>{characterName}</Text>
            </View>
            <Pressable onPress={onClose} hitSlop={8}>
              <Ionicons name="close" size={22} color={colors.mutedInk} />
            </Pressable>
          </View>

          <ScrollView style={{ maxHeight: 420 }} showsVerticalScrollIndicator={false}>
            {myVoices.length > 0 && (
              <>
                <Text style={[styles.sectionLabel, { color: colors.mutedInk }]}>
                  USE MY VOICE
                </Text>
                {myVoices.map((v) => renderRow(v, 'MY VOICE'))}
              </>
            )}

            <Text style={[styles.sectionLabel, { color: colors.mutedInk }]}>
              STUDIO VOICE LIBRARY
            </Text>
            {libraryVoices.map((v) => renderRow(v))}
          </ScrollView>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'flex-end' },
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
    marginBottom: 12,
  },
  header: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 14,
  },
  eyebrow: { fontSize: 10, fontWeight: '700', letterSpacing: 1 },
  title: { fontSize: 20, fontWeight: '700' },
  sectionLabel: {
    fontSize: 11,
    fontWeight: '700',
    letterSpacing: 0.9,
    marginBottom: 8,
    marginTop: 6,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    borderWidth: 1,
    borderRadius: 14,
    paddingHorizontal: 10,
    paddingVertical: 8,
    marginBottom: 8,
    gap: 8,
  },
  rowMain: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 4,
    paddingVertical: 4,
  },
  nameRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  voiceName: { fontSize: 15, fontWeight: '600' },
  badge: { paddingHorizontal: 7, paddingVertical: 2, borderRadius: 999 },
  badgeText: { color: '#FFFFFF', fontSize: 9, fontWeight: '700', letterSpacing: 0.5 },
  meta: { fontSize: 12, marginTop: 2 },
});
