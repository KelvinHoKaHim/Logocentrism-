import { Ionicons } from '@expo/vector-icons';
import { router } from 'expo-router';
import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { isSupabaseConfigured } from '@/api/supabase';
import { useAuth } from '@/auth/AuthProvider';
import { useTheme } from '@/theme/ThemeProvider';
import { CHROME_TYPE } from '@/theme/typography';

type AuthMode = 'signin' | 'signup';

export default function LoginScreen() {
  const { colors } = useTheme();
  const {
    session,
    loading,
    signInWithPassword,
    signUpWithPassword,
    signInWithGoogle,
    signOut,
  } = useAuth();
  const [mode, setMode] = useState<AuthMode>('signin');
  const [email, setEmail] = useState<string>('');
  const [password, setPassword] = useState<string>('');
  const [busy, setBusy] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);

  useEffect(() => {
    if (Platform.OS !== 'web' || typeof window === 'undefined') return;
    const params = new URLSearchParams(window.location.search);
    const hash = window.location.hash.startsWith('#')
      ? window.location.hash.slice(1)
      : window.location.hash;
    const hashParams = new URLSearchParams(hash);
    const oauthError =
      params.get('error_description') ||
      params.get('error') ||
      hashParams.get('error_description') ||
      hashParams.get('error');
    if (oauthError) {
      setErrorMsg(oauthError);
    }
  }, []);

  useEffect(() => {
    if (session) {
      setInfoMsg(null);
    }
  }, [session]);

  useEffect(() => {
    if (!session || Platform.OS !== 'web' || typeof window === 'undefined') return;
    const params = new URLSearchParams(window.location.search);
    if (params.get('code')) {
      router.replace('/(tabs)/library');
    }
  }, [session]);

  const goBack = () => {
    if (router.canGoBack()) {
      router.back();
      return;
    }
    router.replace('/(tabs)/library');
  };

  const handleSubmit = async () => {
    const trimmedEmail = email.trim();
    if (!trimmedEmail || !password) {
      setErrorMsg('Please enter both your email and password.');
      return;
    }
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      if (mode === 'signin') {
        await signInWithPassword(trimmedEmail, password);
        setPassword('');
        router.replace('/(tabs)/library');
      } else {
        const result = await signUpWithPassword(trimmedEmail, password);
        setPassword('');
        if (result === 'signed_in') {
          router.replace('/(tabs)/library');
        } else {
          setInfoMsg('Account created. Check your email to verify before signing in.');
        }
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleGoogle = async () => {
    setBusy(true);
    setErrorMsg(null);
    setInfoMsg(null);
    try {
      await signInWithGoogle();
      if (Platform.OS !== 'web') {
        router.replace('/(tabs)/library');
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleSignOut = async () => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await signOut();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <SafeAreaView style={[styles.root, { backgroundColor: colors.canvas }]}>
      <KeyboardAvoidingView
        style={styles.root}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
          <View style={styles.topRow}>
            <Pressable
              onPress={goBack}
              style={[styles.backBtn, { backgroundColor: colors.surface, borderColor: colors.border }]}
              accessibilityRole="button"
              accessibilityLabel="Back"
            >
              <Ionicons name="chevron-back" size={20} color={colors.primaryInk} />
            </Pressable>
            <Text style={[CHROME_TYPE.screenTitle, { color: colors.primaryInk }]}>Sign in</Text>
          </View>
          <Text style={[CHROME_TYPE.body, { color: colors.mutedInk, marginBottom: 18 }]}>
            Sign in to save uploaded books, custom voices, and studio progress to your account.
          </Text>

          {!isSupabaseConfigured ? (
            <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <Text style={[styles.cardTitle, { color: colors.primaryInk }]}>Local Studio Mode</Text>
              <Text style={[styles.cardBody, { color: colors.mutedInk }]}>
                This build is using the built-in local studio account. Email, password, and Google
                sign-in turn on automatically when Supabase URL and anon key are configured.
              </Text>
            </View>
          ) : loading ? (
            <ActivityIndicator color={colors.brandAccent} />
          ) : session ? (
            <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <Text style={[styles.cardTitle, { color: colors.primaryInk }]}>Signed in</Text>
              <Text style={[styles.cardBody, { color: colors.primaryInk }]}>
                {session.user.email ?? 'Authenticated user'}
              </Text>
              <Pressable
                onPress={() => void handleSignOut()}
                disabled={busy}
                style={[styles.secondaryBtn, { borderColor: colors.border }]}
              >
                {busy ? (
                  <ActivityIndicator color={colors.primaryInk} />
                ) : (
                  <Text style={[styles.secondaryBtnText, { color: colors.danger }]}>Sign out</Text>
                )}
              </Pressable>
              <Pressable
                onPress={() => router.replace('/(tabs)/library')}
                style={[styles.primaryBtn, { backgroundColor: colors.brandAccent }]}
              >
                <Text style={styles.primaryBtnText}>Continue to Library</Text>
              </Pressable>
            </View>
          ) : (
            <View style={[styles.card, { backgroundColor: colors.surface, borderColor: colors.border }]}>
              <Pressable
                onPress={() => void handleGoogle()}
                disabled={busy}
                style={[styles.googleBtn, { borderColor: colors.border, backgroundColor: colors.canvas }]}
                accessibilityRole="button"
                accessibilityLabel="Continue with Google"
              >
                <Ionicons name="logo-google" size={18} color={colors.primaryInk} />
                <Text style={[styles.googleBtnText, { color: colors.primaryInk }]}>
                  Continue with Google
                </Text>
              </Pressable>

              <View style={styles.dividerRow}>
                <View style={[styles.divider, { backgroundColor: colors.border }]} />
                <Text style={[styles.dividerText, { color: colors.mutedInk }]}>or use email</Text>
                <View style={[styles.divider, { backgroundColor: colors.border }]} />
              </View>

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
                      style={[styles.segmentBtn, active && { backgroundColor: colors.surface }]}
                    >
                      <Text
                        style={[
                          styles.segmentText,
                          { color: active ? colors.primaryInk : colors.mutedInk },
                        ]}
                      >
                        {tab === 'signin' ? 'Sign in' : 'Create account'}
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

              {errorMsg ? (
                <Text style={[styles.feedbackText, { color: colors.danger }]}>{errorMsg}</Text>
              ) : null}
              {infoMsg ? (
                <Text style={[styles.feedbackText, { color: colors.success }]}>{infoMsg}</Text>
              ) : null}

              <Pressable
                onPress={() => void handleSubmit()}
                disabled={busy}
                style={[styles.primaryBtn, { backgroundColor: colors.brandAccent }]}
              >
                {busy ? (
                  <ActivityIndicator color="#FFFFFF" />
                ) : (
                  <Text style={styles.primaryBtnText}>
                    {mode === 'signin' ? 'Sign in' : 'Create account'}
                  </Text>
                )}
              </Pressable>
            </View>
          )}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  content: { paddingHorizontal: 18, paddingTop: 12, paddingBottom: 40 },
  topRow: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 10 },
  backBtn: {
    width: 38,
    height: 38,
    borderRadius: 19,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  card: { borderWidth: 1, borderRadius: 18, padding: 16, gap: 10 },
  cardTitle: { fontSize: 16, fontWeight: '700' },
  cardBody: { fontSize: 13, lineHeight: 19 },
  googleBtn: {
    borderWidth: 1,
    borderRadius: 14,
    paddingVertical: 13,
    alignItems: 'center',
    justifyContent: 'center',
    flexDirection: 'row',
    gap: 8,
  },
  googleBtnText: { fontSize: 15, fontWeight: '700' },
  dividerRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginVertical: 4 },
  divider: { flex: 1, height: 1 },
  dividerText: { fontSize: 12, fontWeight: '600' },
  segmentRow: { flexDirection: 'row', borderRadius: 12, padding: 3 },
  segmentBtn: { flex: 1, alignItems: 'center', paddingVertical: 8, borderRadius: 10 },
  segmentText: { fontSize: 13, fontWeight: '600' },
  label: { fontSize: 11, fontWeight: '700', letterSpacing: 0.9, marginTop: 4 },
  input: {
    borderWidth: 1,
    borderRadius: 12,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 14,
  },
  feedbackText: { fontSize: 12, lineHeight: 17 },
  primaryBtn: { borderRadius: 14, paddingVertical: 14, alignItems: 'center', marginTop: 4 },
  primaryBtnText: { color: '#FFFFFF', fontSize: 15, fontWeight: '700' },
  secondaryBtn: {
    borderWidth: 1,
    borderRadius: 12,
    paddingVertical: 10,
    alignItems: 'center',
  },
  secondaryBtnText: { fontSize: 14, fontWeight: '600' },
});
