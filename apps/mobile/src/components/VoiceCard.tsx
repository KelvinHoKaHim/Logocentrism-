import { Ionicons } from '@expo/vector-icons';
import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import type { VoiceResponse } from '@/api/generated';
import { useTheme } from '@/theme/ThemeProvider';

const MODEL_LABELS: Record<string, string> = {
  lora_voxcpm2: 'LoRA',
  zero_shot: 'Zero-shot',
  voice_design: 'Voice Design',
  doubao_preset: 'Doubao',
};

export interface VoiceCardProps {
  voice: VoiceResponse;
  accentColor: string;
  isPlayingSample: boolean;
  onPressCard: (voice: VoiceResponse) => void;
  onTogglePlaySample: (voice: VoiceResponse) => void;
  onEditVoice?: (voice: VoiceResponse) => void;
  onDeleteVoice?: (voice: VoiceResponse) => void;
}

export function VoiceCard({
  voice,
  accentColor,
  isPlayingSample,
  onPressCard,
  onTogglePlaySample,
  onEditVoice,
  onDeleteVoice,
}: VoiceCardProps) {
  const { colors } = useTheme();
  const profile = (voice.profile_json ?? {}) as Record<string, unknown>;
  const gender = typeof profile.gender === 'string' ? profile.gender : 'neutral';
  const ageGroup = typeof profile.age_group === 'string' ? profile.age_group : '';
  const accent = typeof profile.accent_dialect === 'string' ? profile.accent_dialect : '';
  const langs = Array.isArray(profile.languages_detected)
    ? profile.languages_detected.map((l) => String(l).toUpperCase())
    : [];

  const modelLabel = MODEL_LABELS[voice.model_type] ?? voice.model_type;

  const statusColors: Record<string, string> = {
    ready: colors.success,
    queued: '#B38336',
    training: colors.brandAccent,
    failed: colors.danger,
  };
  const statusColor = statusColors[voice.training_status] ?? colors.mutedInk;

  return (
    <Pressable
      onPress={() => onPressCard(voice)}
      style={[
        styles.card,
        { backgroundColor: colors.surface, borderColor: colors.border },
      ]}
    >
      <View style={styles.topRow}>
        <View style={[styles.avatarRing, { borderColor: accentColor }]}>
          <View style={[styles.avatarInner, { backgroundColor: `${accentColor}22` }]}>
            <Ionicons name="pulse" size={20} color={accentColor} />
          </View>
        </View>

        <View style={styles.titleBlock}>
          <View style={styles.nameRow}>
            <Text style={[styles.name, { color: colors.primaryInk }]} numberOfLines={1}>
              {voice.name}
            </Text>
          </View>
          <View style={styles.metaRow}>
            <View style={[styles.statusPill, { backgroundColor: `${statusColor}20` }]}>
              <Text style={[styles.statusText, { color: statusColor }]}>
                {voice.training_status}
              </Text>
            </View>
            <Text style={[styles.modelTag, { color: colors.mutedInk }]}>{modelLabel}</Text>
          </View>
        </View>

        <Pressable
          onPress={(e) => {
            e.stopPropagation();
            onTogglePlaySample(voice);
          }}
          hitSlop={8}
          style={[
            styles.playBtn,
            { backgroundColor: isPlayingSample ? colors.brandAccent : colors.chipBg },
          ]}
          accessibilityLabel={isPlayingSample ? `Stop preview of ${voice.name}` : `Play preview of ${voice.name}`}
        >
          <Ionicons
            name={isPlayingSample ? 'stop' : 'play'}
            size={16}
            color={isPlayingSample ? '#FFFFFF' : colors.primaryInk}
          />
        </Pressable>
      </View>

      <View style={styles.tagsRow}>
        {langs.map((lang) => (
          <View key={lang} style={[styles.tagPill, { backgroundColor: colors.chipBg }]}>
            <Text style={[styles.tagText, { color: colors.primaryInk }]}>{lang}</Text>
          </View>
        ))}
        <View style={[styles.tagPill, { backgroundColor: colors.chipBg }]}>
          <Text style={[styles.tagText, { color: colors.mutedInk }]}>{gender}</Text>
        </View>
        {ageGroup ? (
          <View style={[styles.tagPill, { backgroundColor: colors.chipBg }]}>
            <Text style={[styles.tagText, { color: colors.mutedInk }]}>
              {ageGroup.replace('_', ' ')}
            </Text>
          </View>
        ) : null}
        {accent ? (
          <View style={[styles.tagPill, { backgroundColor: colors.chipBg }]}>
            <Text style={[styles.tagText, { color: colors.mutedInk }]} numberOfLines={1}>
              {accent}
            </Text>
          </View>
        ) : null}
      </View>

      <View style={styles.footerRow}>
        <Text style={[styles.coverageLabel, { color: colors.mutedInk }]}>
          {voice.training_status === 'training'
            ? 'LoRA training in progress'
            : voice.model_type === 'lora_voxcpm2'
              ? `LoRA v${voice.lora_version ?? 1} ready`
              : 'Zero-shot cloning'}
        </Text>
        {!voice.is_starter ? (
          <View style={styles.ownerActions}>
            <Pressable
              onPress={(e) => {
                e.stopPropagation();
                onEditVoice?.(voice);
              }}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel={`Edit ${voice.name}`}
              style={[styles.ownerBtn, { borderColor: colors.border, backgroundColor: colors.chipBg }]}
            >
              <Ionicons name="create-outline" size={14} color={colors.primaryInk} />
              <Text style={[styles.ownerBtnText, { color: colors.primaryInk }]}>Edit</Text>
            </Pressable>
            <Pressable
              onPress={(e) => {
                e.stopPropagation();
                onDeleteVoice?.(voice);
              }}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel={`Delete ${voice.name}`}
              style={[styles.ownerBtn, { borderColor: colors.border, backgroundColor: colors.chipBg }]}
            >
              <Ionicons name="trash-outline" size={14} color={colors.danger} />
              <Text style={[styles.ownerBtnText, { color: colors.danger }]}>Delete</Text>
            </Pressable>
          </View>
        ) : null}
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  card: {
    borderRadius: 18,
    borderWidth: 1,
    padding: 14,
    marginBottom: 12,
  },
  topRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
  },
  avatarRing: {
    width: 48,
    height: 48,
    borderRadius: 24,
    borderWidth: 2,
    padding: 3,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarInner: {
    width: '100%',
    height: '100%',
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
  },
  titleBlock: {
    flex: 1,
  },
  nameRow: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  name: {
    fontSize: 16,
    fontWeight: '700',
  },
  metaRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginTop: 4,
  },
  statusPill: {
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 999,
  },
  statusText: {
    fontSize: 10,
    fontWeight: '700',
    textTransform: 'uppercase',
    letterSpacing: 0.4,
  },
  modelTag: {
    fontSize: 11,
    fontWeight: '600',
  },
  playBtn: {
    width: 36,
    height: 36,
    borderRadius: 18,
    alignItems: 'center',
    justifyContent: 'center',
  },
  tagsRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 6,
    marginTop: 12,
  },
  tagPill: {
    paddingHorizontal: 9,
    paddingVertical: 4,
    borderRadius: 999,
  },
  tagText: {
    fontSize: 11,
    fontWeight: '600',
  },
  footerRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginTop: 12,
    paddingTop: 10,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: 'rgba(128,128,128,0.18)',
  },
  coverageLabel: {
    fontSize: 11,
    fontWeight: '500',
    flex: 1,
  },
  ownerActions: {
    flexDirection: 'row',
    gap: 8,
  },
  ownerBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    borderWidth: 1,
    borderRadius: 999,
    paddingHorizontal: 10,
    paddingVertical: 5,
  },
  ownerBtnText: {
    fontSize: 11,
    fontWeight: '700',
  },
  dotsRow: {
    flexDirection: 'row',
    gap: 6,
  },
  dot: {
    width: 9,
    height: 9,
    borderRadius: 5,
    borderWidth: 1.5,
  },
});
