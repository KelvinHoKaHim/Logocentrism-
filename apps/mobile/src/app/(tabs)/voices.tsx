import { Ionicons } from '@expo/vector-icons';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { apiClient } from '@/api/client';
import type { VoiceResponse } from '@/api/generated';
import { useAuth } from '@/auth/AuthProvider';
import { playPreviewUrl, stopPreviewAudio, unlockPreviewAudio } from '@/audio/webPreviewPlayer';
import { NewVoiceSheet } from '@/components/NewVoiceSheet';
import { SignInButton } from '@/components/SignInButton';
import { VoiceCard } from '@/components/VoiceCard';
import { VoiceDetailSheet } from '@/components/VoiceDetailSheet';
import { VoiceEditSheet } from '@/components/VoiceEditSheet';
import { useRealtimeUpdates } from '@/hooks/useRealtimeUpdates';
import { useTheme } from '@/theme/ThemeProvider';
import { CHROME_TYPE } from '@/theme/typography';

type VoiceFilterKey =
  | 'all'
  | 'mine'
  | 'trained'
  | 'zero_shot'
  | 'lora'
  | 'yue'
  | 'en'
  | 'zh'
  | 'male'
  | 'female'
  | 'young'
  | 'mature';

const FILTER_CHIPS: { key: VoiceFilterKey; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'mine', label: 'My Voices' },
  { key: 'trained', label: 'LoRA Trained' },
  { key: 'zero_shot', label: 'Zero-Shot' },
  { key: 'yue', label: 'Cantonese' },
  { key: 'en', label: 'English' },
  { key: 'zh', label: 'Mandarin' },
  { key: 'male', label: 'Male' },
  { key: 'female', label: 'Female' },
  { key: 'young', label: 'Young' },
  { key: 'mature', label: 'Mature' },
];

export default function VoicesScreen() {
  const { colors } = useTheme();
  const { session } = useAuth();
  const [voices, setVoices] = useState<VoiceResponse[]>([]);
  const [voicesLoaded, setVoicesLoaded] = useState<boolean>(false);
  const [filter, setFilter] = useState<VoiceFilterKey>('all');
  const [playingVoiceId, setPlayingVoiceId] = useState<string | null>(null);
  const [newVoiceVisible, setNewVoiceVisible] = useState<boolean>(false);
  const [selectedVoice, setSelectedVoice] = useState<VoiceResponse | null>(null);
  const [editingVoice, setEditingVoice] = useState<VoiceResponse | null>(null);

  const loadVoices = useCallback(async () => {
    try {
      const list = await apiClient.listVoices();
      setVoices(list);
    } finally {
      setVoicesLoaded(true);
    }
  }, []);

  useEffect(() => {
    void loadVoices();
    return () => {
      stopPreviewAudio();
    };
  }, [loadVoices, session?.access_token]);

  useRealtimeUpdates(
    useCallback(
      (evt) => {
        if (evt.table === 'voices') {
          void loadVoices();
        }
      },
      [loadVoices],
    ),
  );

  const filteredVoices = useMemo(() => {
    return voices.filter((voice) => {
      const profile = (voice.profile_json ?? {}) as Record<string, unknown>;
      const langs = Array.isArray(profile.languages_detected) ? profile.languages_detected : [];
      const gender = String(profile.gender ?? '').toLowerCase();
      const age = String(profile.age_group ?? '').toLowerCase();
      switch (filter) {
        case 'mine':
          return !voice.is_starter;
        case 'trained':
        case 'lora':
          return voice.model_type === 'lora_voxcpm2';
        case 'zero_shot':
          return voice.model_type === 'zero_shot';
        case 'yue':
          return langs.includes('yue');
        case 'en':
          return langs.includes('en');
        case 'zh':
          return langs.includes('zh');
        case 'male':
          return gender === 'male';
        case 'female':
          return gender === 'female';
        case 'young':
          return age === 'young';
        case 'mature':
          return age === 'mature' || age === 'middle_aged';
        default:
          return true;
      }
    });
  }, [voices, filter]);

  const stopPreview = useCallback(() => {
    stopPreviewAudio();
    setPlayingVoiceId(null);
  }, []);

  const handleTogglePlaySample = useCallback(
    async (voice: VoiceResponse) => {
      if (playingVoiceId === voice.id) {
        stopPreview();
        return;
      }
      stopPreview();
      unlockPreviewAudio();
      setPlayingVoiceId(voice.id);

      let url = voice.sample_url ?? null;
      if (!url) {
        try {
          const preview = await apiClient.previewVoice(voice.id, {
            text: 'Rain drummed against the ferry terminal glass.',
            lang: 'en',
            style_prompt: '(calm, measured, natural)',
          });
          url = preview.audio_url;
        } catch {
          url = null;
        }
      }

      if (url) {
        try {
          await playPreviewUrl(url, () => setPlayingVoiceId(null));
          return;
        } catch {
          // Fall through to reset
        }
      }
      setPlayingVoiceId(null);
    },
    [playingVoiceId, stopPreview],
  );

  const handleDeleteVoice = useCallback((voice: VoiceResponse) => {
    if (voice.is_starter) return;
    const runDelete = async () => {
      try {
        await apiClient.deleteVoice(voice.id);
        setVoices((prev) => prev.filter((item) => item.id !== voice.id));
        setSelectedVoice((current) => (current?.id === voice.id ? null : current));
        setEditingVoice((current) => (current?.id === voice.id ? null : current));
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        if (Platform.OS === 'web') {
          window.alert(`Delete failed: ${msg}`);
        } else {
          Alert.alert('Delete failed', msg);
        }
      }
    };
    const prompt = `Delete "${voice.name}"? This removes the voice and its samples. Books stay unchanged.`;
    if (Platform.OS === 'web') {
      if (window.confirm(prompt)) {
        void runDelete();
      }
      return;
    }
    Alert.alert('Delete voice', prompt, [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Delete', style: 'destructive', onPress: () => void runDelete() },
    ]);
  }, []);

  return (
    <SafeAreaView style={[styles.root, { backgroundColor: colors.canvas }]} edges={['top']}>
      <View style={styles.header}>
        <Text style={[CHROME_TYPE.screenTitle, { color: colors.primaryInk }]}>Voices</Text>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
          <SignInButton />
          <Pressable
            onPress={() => setNewVoiceVisible(true)}
            style={[styles.newBtn, { backgroundColor: colors.brandAccent }]}
            accessibilityRole="button"
            accessibilityLabel="Add new voice"
          >
            <Ionicons name="add" size={16} color="#FFFFFF" />
            <Text style={styles.newBtnText}>New</Text>
          </Pressable>
        </View>
      </View>

      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        style={styles.filterScroll}
        contentContainerStyle={styles.filterRow}
      >
        {FILTER_CHIPS.map((chip) => {
          const active = filter === chip.key;
          return (
            <Pressable
              key={chip.key}
              onPress={() => setFilter(chip.key)}
              style={[
                styles.chip,
                {
                  backgroundColor: active ? colors.primaryInk : colors.surface,
                  borderColor: colors.border,
                },
              ]}
            >
              <Text
                style={[
                  styles.chipText,
                  { color: active ? colors.canvas : colors.primaryInk },
                ]}
              >
                {chip.label}
              </Text>
            </Pressable>
          );
        })}
      </ScrollView>

      <ScrollView contentContainerStyle={styles.listContent} showsVerticalScrollIndicator={false}>
        {!voicesLoaded ? (
          <View style={[styles.emptyCard, { backgroundColor: colors.surface, borderColor: colors.border }]}>
            <ActivityIndicator size="large" color={colors.brandAccent} />
            <Text style={[styles.emptyTitle, { color: colors.primaryInk }]}>Loading voices</Text>
            <Text style={[styles.emptySub, { color: colors.mutedInk }]}>
              Fetching the voice catalog…
            </Text>
          </View>
        ) : filteredVoices.length === 0 ? (
          <View style={[styles.emptyCard, { backgroundColor: colors.surface, borderColor: colors.border }]}>
            <Ionicons name="mic-outline" size={28} color={colors.mutedInk} />
            <Text style={[styles.emptyTitle, { color: colors.primaryInk }]}>No voices match</Text>
            <Text style={[styles.emptySub, { color: colors.mutedInk }]}>
              Try another filter or record a custom voice.
            </Text>
          </View>
        ) : (
          filteredVoices.map((voice, idx) => (
            <VoiceCard
              key={voice.id}
              voice={voice}
              accentColor={colors.characterAccents[idx % colors.characterAccents.length]}
              isPlayingSample={playingVoiceId === voice.id}
              onPressCard={(v) => setSelectedVoice(v)}
              onTogglePlaySample={(v) => void handleTogglePlaySample(v)}
              onEditVoice={(v) => {
                if (!v.is_starter) setEditingVoice(v);
              }}
              onDeleteVoice={handleDeleteVoice}
            />
          ))
        )}
      </ScrollView>

      <NewVoiceSheet
        visible={newVoiceVisible}
        onClose={() => setNewVoiceVisible(false)}
        onVoiceCreated={(created) => {
          setVoices((prev) => [created, ...prev.filter((v) => v.id !== created.id)]);
        }}
      />

      <VoiceDetailSheet
        visible={selectedVoice !== null}
        voice={selectedVoice}
        onClose={() => setSelectedVoice(null)}
        onVoiceUpdated={(updated) => {
          setSelectedVoice(updated);
          setVoices((prev) => prev.map((v) => (v.id === updated.id ? updated : v)));
        }}
      />

      <VoiceEditSheet
        visible={editingVoice !== null}
        voice={editingVoice}
        onClose={() => setEditingVoice(null)}
        onVoiceUpdated={(updated) => {
          setEditingVoice(updated);
          setSelectedVoice((current) => (current?.id === updated.id ? updated : current));
          setVoices((prev) => prev.map((v) => (v.id === updated.id ? updated : v)));
        }}
      />
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 18,
    paddingTop: 12,
    paddingBottom: 10,
  },
  newBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: 999,
  },
  newBtnText: {
    color: '#FFFFFF',
    fontSize: 13,
    fontWeight: '700',
  },
  filterScroll: {
    flexGrow: 0,
  },
  filterRow: {
    paddingHorizontal: 18,
    paddingVertical: 8,
    gap: 8,
  },
  chip: {
    paddingHorizontal: 13,
    paddingVertical: 7,
    borderRadius: 999,
    borderWidth: 1,
  },
  chipText: {
    fontSize: 12,
    fontWeight: '600',
  },
  listContent: {
    paddingHorizontal: 18,
    paddingTop: 6,
    paddingBottom: 170,
  },
  emptyCard: {
    borderRadius: 18,
    borderWidth: 1,
    padding: 32,
    alignItems: 'center',
    gap: 6,
    marginTop: 12,
  },
  emptyTitle: { fontSize: 16, fontWeight: '600' },
  emptySub: { fontSize: 13, textAlign: 'center' },
});
