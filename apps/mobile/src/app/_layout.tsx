import { Stack, type ErrorBoundaryProps } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import React from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';
import { GestureHandlerRootView } from 'react-native-gesture-handler';

import { AudioPlayerProvider } from '@/audio/AudioPlayerContext';
import { ListeningProgressProvider } from '@/audio/ListeningProgressProvider';
import { registerPlaybackService } from '@/audio/trackPlayerService';
import { AuthProvider } from '@/auth/AuthProvider';
import { ThemeProvider, useTheme } from '@/theme/ThemeProvider';

registerPlaybackService();

export function ErrorBoundary({ error, retry }: ErrorBoundaryProps) {
  return (
    <View style={styles.fallback}>
      <Text style={styles.fallbackTitle}>Something went wrong</Text>
      <Text style={styles.fallbackBody}>{error.message}</Text>
      <Pressable onPress={() => void retry()} style={styles.retryBtn} accessibilityRole="button">
        <Text style={styles.retryText}>Try again</Text>
      </Pressable>
    </View>
  );
}

export function SuspenseFallback() {
  return (
    <View style={styles.fallback}>
      <ActivityIndicator size="large" color="#C85A32" />
      <Text style={styles.fallbackBody}>Loading…</Text>
    </View>
  );
}

function RootNavigator() {
  const { isDark } = useTheme();
  return (
    <>
      <StatusBar style={isDark ? 'light' : 'dark'} />
      <Stack screenOptions={{ headerShown: false }}>
        <Stack.Screen name="index" />
        <Stack.Screen name="(tabs)" />
        <Stack.Screen name="login" />
        <Stack.Screen name="book/[id]" />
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
        <AuthProvider>
          <ListeningProgressProvider>
            <AudioPlayerProvider>
              <RootNavigator />
            </AudioPlayerProvider>
          </ListeningProgressProvider>
        </AuthProvider>
      </ThemeProvider>
    </GestureHandlerRootView>
  );
}

const styles = StyleSheet.create({
  fallback: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: '#F8F6F1',
    paddingHorizontal: 24,
    gap: 12,
  },
  fallbackTitle: {
    fontSize: 18,
    fontWeight: '700',
    color: '#18181B',
  },
  fallbackBody: {
    fontSize: 14,
    color: '#6B6D76',
    textAlign: 'center',
  },
  retryBtn: {
    marginTop: 8,
    backgroundColor: '#C85A32',
    borderRadius: 999,
    paddingHorizontal: 16,
    paddingVertical: 10,
  },
  retryText: {
    color: '#FFFFFF',
    fontWeight: '700',
  },
});
