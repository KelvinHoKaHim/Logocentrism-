import { Ionicons } from '@expo/vector-icons';
import { router } from 'expo-router';
import React from 'react';
import { Pressable, StyleSheet, Text } from 'react-native';

import { isSupabaseConfigured } from '@/api/supabase';
import { useAuth } from '@/auth/AuthProvider';
import { useTheme } from '@/theme/ThemeProvider';

export function SignInButton() {
  const { colors } = useTheme();
  const { isSignedIn, user } = useAuth();

  if (!isSupabaseConfigured) {
    return (
      <Pressable
        onPress={() => router.push('/login')}
        style={[styles.accountBtn, { backgroundColor: colors.surface, borderColor: colors.border }]}
        accessibilityRole="button"
        accessibilityLabel="Local studio account"
      >
        <Ionicons name="laptop-outline" size={16} color={colors.primaryInk} />
        <Text style={[styles.accountText, { color: colors.primaryInk }]}>Local</Text>
      </Pressable>
    );
  }

  if (!isSignedIn) {
    return (
      <Pressable
        onPress={() => router.push('/login')}
        style={[styles.signInBtn, { backgroundColor: colors.brandAccent }]}
        accessibilityRole="button"
        accessibilityLabel="Sign in"
      >
        <Ionicons name="log-in-outline" size={16} color="#FFFFFF" />
        <Text style={styles.signInText}>Sign in</Text>
      </Pressable>
    );
  }

  const label = user?.email?.split('@')[0] || 'Account';
  return (
    <Pressable
      onPress={() => router.push('/login')}
      style={[styles.accountBtn, { backgroundColor: colors.surface, borderColor: colors.border }]}
      accessibilityRole="button"
      accessibilityLabel="Account"
    >
      <Ionicons name="person-circle-outline" size={18} color={colors.primaryInk} />
      <Text style={[styles.accountText, { color: colors.primaryInk }]} numberOfLines={1}>
        {label}
      </Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  signInBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderRadius: 999,
  },
  signInText: {
    color: '#FFFFFF',
    fontSize: 13,
    fontWeight: '700',
  },
  accountBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    maxWidth: 140,
    paddingHorizontal: 10,
    paddingVertical: 7,
    borderRadius: 999,
    borderWidth: 1,
  },
  accountText: {
    fontSize: 12,
    fontWeight: '600',
    flexShrink: 1,
  },
});
