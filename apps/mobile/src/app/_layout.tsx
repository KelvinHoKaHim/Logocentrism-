import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import React from 'react';
import { GestureHandlerRootView } from 'react-native-gesture-handler';

import { AudioPlayerProvider } from '@/audio/AudioPlayerContext';
import { registerPlaybackService } from '@/audio/trackPlayerService';
import { ThemeProvider, useTheme } from '@/theme/ThemeProvider';

registerPlaybackService();

function RootNavigator() {
  const { isDark } = useTheme();
  return (
    <>
      <StatusBar style={isDark ? 'light' : 'dark'} />
      <Stack screenOptions={{ headerShown: false }}>
        <Stack.Screen name="index" />
        <Stack.Screen name="(tabs)" />
        <Stack.Screen
          name="player"
          options={{ presentation: 'modal', animation: 'slide_from_bottom' }}
        />
      </Stack>
    </>
  );
}

export default function RootLayout() {
  return (
    <GestureHandlerRootView style={{ flex: 1 }}>
      <ThemeProvider>
        <AudioPlayerProvider>
          <RootNavigator />
        </AudioPlayerProvider>
      </ThemeProvider>
    </GestureHandlerRootView>
  );
}
