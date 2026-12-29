import { Ionicons } from '@expo/vector-icons';
import type { Session } from '@supabase/supabase-js';
import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { isSupabaseConfigured, supabase } from '@/api/supabase';
import { useTheme } from '@/theme/ThemeProvider';

export interface AuthSheetProps {
  visible: boolean;
  onClose: () => void;
  onAuthChanged: () => void;
}

type AuthMode = 'signin' | 'signup';

export function AuthSheet({ visible, onClose, onAuthChanged }: AuthSheetProps) {
  const { colors } = useTheme();
  const [session, setSession] = useState<Session | null>(null);
  const [mode, setMode] = useState<AuthMode>('signin');
  const [email, setEmail] = useState<string>('');
  const [password, setPassword] = useState<string>('');
  const [loading, setLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!visible || !supabase) return;
    let active = true;
    void supabase.auth.getSession().then(({ data }) => {
      if (active) setSession(data.session ?? null);
    });
    return () => {
      active = false;
    };
  }, [visible]);

  const handleSubmit = async () => {
    if (!supabase) return;
    const trimmedEmail = email.trim();
    if (!trimmedEmail || !password) {
      setErrorMsg('Please enter both your email and password.');
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      if (mode === 'signin') {
        const { data, error } = await supabase.auth.signInWithPassword({
          email: trimmedEmail,
          password,
        });
        if (error) {
          setErrorMsg(error.message);
          return;
        }
        setSession(data.session ?? null);
        setPassword('');
        onAuthChanged();
        onClose();
      } else {
        const { data, error } = await supabase.auth.signUp({
          email: trimmedEmail,
          password,
        });
        if (error) {
          setErrorMsg(error.message);
          return;
        }
        if (data.session) {
          setSession(data.session);
          setPassword('');
          onAuthChanged();
          onClose();
        } else {
          setInfoMsg('Account created. Check your email to verify before signing in.');
        }
      }
    } finally {
      setLoading(false);
    }
  };

  const handleSignOut = async () => {
    if (!supabase) return;
    setLoading(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      await supabase.auth.signOut();
      setSession(null);
      onAuthChanged();
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={onClose}>
      <Pressable
        style={[styles.backdrop, { backgroundColor: colors.overlayBg }]}
        onPress={onClose}
      >
        <Pressable
          style={[styles.sheet, { backgroundColor: colors.surface, borderColor: colors.border }]}
          onPress={(e) => e.stopPropagation()}
        >
          <View style={styles.handle} />
          <View style={styles.header}>
            <Text style={[styles.title, { color: colors.primaryInk }]}>Account</Text>
            <Pressable
              onPress={onClose}
              hitSlop={10}
              accessibilityRole="button"
              accessibilityLabel="Close account sheet"
            >
              <Ionicons name="close" size={22} color={colors.mutedInk} />
            </Pressable>
          </View>

          {!isSupabaseConfigured ? (
            <View
              style={[
                styles.infoCard,
                { backgroundColor: colors.canvas, borderColor: colors.border },
              ]}
            >
              <View style={styles.infoTitleRow}>
                <Ionicons name="laptop-outline" size={18} color={colors.brandAccent} />
                <Text style={[styles.infoTitle, { color: colors.primaryInk }]}>
                  Local Studio Mode
                </Text>
              </View>
              <Text style={[styles.infoBody, { color: colors.mutedInk }]}>
                Using the built-in local studio account. Email and password sign-in enables
                automatically once EXPO_PUBLIC_SUPABASE_URL and EXPO_PUBLIC_SUPABASE_ANON_KEY
                are configured.
              </Text>
            </View>
          ) : session ? (
            <View
              style={[
                styles.infoCard,
                { backgroundColor: colors.canvas, borderColor: colors.border },
              ]}
            >
              <View style={styles.infoTitleRow}>
                <Ionicons name="checkmark-circle" size={18} color={colors.success} />
                <Text style={[styles.infoTitle, { color: colors.primaryInk }]}>Signed In</Text>
              </View>
              <Text style={[styles.infoBody, { color: colors.primaryInk }]}>
                {session.user.email ?? 'Authenticated user'}
              </Text>
              <Text style={[styles.userIdText, { color: colors.mutedInk }]} numberOfLines={1}>
                ID: {session.user.id}
              </Text>
              <Pressable
                onPress={() => void handleSignOut()}
                disabled={loading}
                style={[styles.secondaryBtn, { borderColor: colors.border }]}
              >
                {loading ? (
                  <ActivityIndicator color={colors.primaryInk} />
                ) : (
                  <Text style={[styles.secondaryBtnText, { color: colors.danger }]}>Sign Out</Text>
                )}
              </Pressable>
            </View>
          ) : (
            <View>
              <View style={[styles.segmentRow, { backgroundColor: colors.canvas }]}>
                {(['signin', 'signup'] as const).map((tab) => {
                  const active = mode === tab;
                  return (
                    <Pressable
                      key={tab}
                      onPress={() => {
                        setMode(tab);
                        setErrorMsg(null);
                        setInfoMsg(null);
                      }}
                      style={[
                        styles.segmentBtn,
                        active && { backgroundColor: colors.surface },
                      ]}
                    >
                      <Text
                        style={[
                          styles.segmentText,
                          { color: active ? colors.primaryInk : colors.mutedInk },
                        ]}
                      >
                        {tab === 'signin' ? 'Sign In' : 'Create Account'}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>

              <Text style={[styles.label, { color: colors.mutedInk }]}>EMAIL</Text>
              <TextInput
                value={email}
                onChangeText={setEmail}
                placeholder="you@example.com"
                placeholderTextColor={colors.mutedInk}
                keyboardType="email-address"
                autoCapitalize="none"
                autoCorrect={false}
                style={[
                  styles.input,
                  {
                    backgroundColor: colors.canvas,
                    borderColor: colors.border,
                    color: colors.primaryInk,
                  },
                ]}
              />

              <Text style={[styles.label, { color: colors.mutedInk }]}>PASSWORD</Text>
              <TextInput
                value={password}
                onChangeText={setPassword}
                placeholder="Minimum 6 characters"
                placeholderTextColor={colors.mutedInk}
                secureTextEntry
                autoCapitalize="none"
                style={[
                  styles.input,
                  {
                    backgroundColor: colors.canvas,
                    borderColor: colors.border,
                    color: colors.primaryInk,
                  },
                ]}
              />

              {errorMsg && (
                <Text style={[styles.feedbackText, { color: colors.danger }]}>{errorMsg}</Text>
              )}
              {infoMsg && (
                <Text style={[styles.feedbackText, { color: colors.success }]}>{infoMsg}</Text>
              )}

              <Pressable
                onPress={() => void handleSubmit()}
                disabled={loading}
                style={[styles.primaryBtn, { backgroundColor: colors.brandAccent }]}
              >
                {loading ? (
                  <ActivityIndicator color="#FFFFFF" />
                ) : (
                  <Text style={styles.primaryBtnText}>
                    {mode === 'signin' ? 'Sign In' : 'Create Account'}
                  </Text>
                )}
              </Pressable>
            </View>
          )}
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
  title: { fontSize: 20, fontWeight: '700' },
  infoCard: {
    borderWidth: 1,
    borderRadius: 14,
    padding: 14,
    gap: 8,
  },
  infoTitleRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  infoTitle: { fontSize: 15, fontWeight: '700' },
  infoBody: { fontSize: 13, lineHeight: 19 },
  userIdText: { fontSize: 11, fontFamily: 'monospace' },
  segmentRow: {
    flexDirection: 'row',
    borderRadius: 12,
    padding: 3,
    marginBottom: 14,
  },
  segmentBtn: { flex: 1, alignItems: 'center', paddingVertical: 8, borderRadius: 10 },
  segmentText: { fontSize: 13, fontWeight: '600' },
  label: { fontSize: 11, fontWeight: '700', letterSpacing: 0.9, marginBottom: 6 },
  input: {
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
    marginBottom: 12,
  },
  feedbackText: { fontSize: 12, lineHeight: 17, marginBottom: 10 },
  primaryBtn: { borderRadius: 14, paddingVertical: 14, alignItems: 'center', marginTop: 4 },
  primaryBtnText: { color: '#FFFFFF', fontSize: 15, fontWeight: '700' },
  secondaryBtn: {
    borderWidth: 1,
    borderRadius: 12,
    paddingVertical: 10,
    alignItems: 'center',
    marginTop: 6,
  },
  secondaryBtnText: { fontSize: 14, fontWeight: '600' },
});
