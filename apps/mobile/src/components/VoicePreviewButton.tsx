import { Ionicons } from '@expo/vector-icons';
import React from 'react';
import { ActivityIndicator, Pressable, StyleSheet } from 'react-native';

import { useTheme } from '@/theme/ThemeProvider';

export interface VoicePreviewButtonProps {
  voiceName: string;
  isPlaying: boolean;
  isLoading?: boolean;
  onPress: () => void;
}

export function VoicePreviewButton({
  voiceName,
  isPlaying,
  isLoading = false,
  onPress,
}: VoicePreviewButtonProps) {
  const { colors } = useTheme();
  const active = isPlaying || isLoading;

  return (
    <Pressable
      onPress={(event) => {
        event.stopPropagation();
        onPress();
      }}
      hitSlop={8}
      accessibilityRole="button"
      accessibilityLabel={
        isPlaying ? `Stop preview of ${voiceName}` : `Play preview of ${voiceName}`
      }
      style={[
        styles.playBtn,
        { backgroundColor: active ? colors.brandAccent : colors.chipBg },
      ]}
    >
      {isLoading ? (
        <ActivityIndicator size="small" color="#FFFFFF" />
      ) : (
        <Ionicons
          name={isPlaying ? 'stop' : 'play'}
          size={16}
          color={active ? '#FFFFFF' : colors.primaryInk}
        />
      )}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  playBtn: {
    width: 36,
    height: 36,
    borderRadius: 18,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
