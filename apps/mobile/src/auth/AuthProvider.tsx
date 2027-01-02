import type { Session, User } from '@supabase/supabase-js';
import * as Linking from 'expo-linking';
import * as WebBrowser from 'expo-web-browser';
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import { Platform } from 'react-native';

import { apiClient, setApiAccessToken } from '@/api/client';
import { clearCatalogCache } from '@/api/catalogCache';
import { isSupabaseConfigured, supabase, supabaseAnonKey, supabaseUrl } from '@/api/supabase';

WebBrowser.maybeCompleteAuthSession();

export interface AuthContextValue {
  session: Session | null;
  user: User | null;
  loading: boolean;
  isSignedIn: boolean;
  /** True when books/voices can be written to a durable account (or local studio). */
  canSaveUserData: boolean;
  signInWithPassword: (email: string, password: string) => Promise<void>;
  signUpWithPassword: (email: string, password: string) => Promise<'signed_in' | 'confirm_email'>;
  signInWithGoogle: () => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function redirectUrl(): string {
  if (Platform.OS === 'web' && typeof window !== 'undefined') {
    return `${window.location.origin}/login`;
  }
  return Linking.createURL('login');
}

function readOAuthParams(url: string): { code?: string; error?: string } {
  try {
    const parsed = new URL(url);
    const hash = parsed.hash.startsWith('#') ? parsed.hash.slice(1) : parsed.hash;
    const hashParams = new URLSearchParams(hash);
    const code = parsed.searchParams.get('code') ?? hashParams.get('code') ?? undefined;
    const error =
      parsed.searchParams.get('error_description') ??
      parsed.searchParams.get('error') ??
      hashParams.get('error_description') ??
      hashParams.get('error') ??
      undefined;
    return { code: code ?? undefined, error: error ?? undefined };
  } catch {
    return {};
  }
}

async function completeOAuthFromUrl(url: string): Promise<void> {
  if (!supabase) return;
  const { code, error } = readOAuthParams(url);
  if (error) {
    throw new Error(error);
  }
  if (code) {
    const { error: exchangeError } = await supabase.auth.exchangeCodeForSession(code);
    if (exchangeError) {
      throw new Error(exchangeError.message);
    }
  }
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState<boolean>(isSupabaseConfigured);

  useEffect(() => {
    if (!supabase) {
      setLoading(false);
      return;
    }
    let active = true;
    let lastCatalogUserId: string | null | undefined;
    const prefetchCatalogs = (userId: string | null) => {
      if (lastCatalogUserId === userId) return;
      lastCatalogUserId = userId;
      void Promise.all([apiClient.listBooks(), apiClient.listVoices()]).catch(() => undefined);
    };
    void supabase.auth.getSession().then(({ data }) => {
      if (!active) return;
      setApiAccessToken(data.session?.access_token ?? null);
      setSession(data.session ?? null);
      setLoading(false);
      prefetchCatalogs(data.session?.user.id ?? null);
    });
    const { data } = supabase.auth.onAuthStateChange((_event, next) => {
      setApiAccessToken(next?.access_token ?? null);
      const nextUserId = next?.user.id ?? null;
      if (lastCatalogUserId !== undefined && lastCatalogUserId !== nextUserId) {
        clearCatalogCache();
      }
      setSession(next);
      setLoading(false);
      prefetchCatalogs(nextUserId);
    });
    return () => {
      active = false;
      data.subscription.unsubscribe();
    };
  }, []);

  useEffect(() => {
    if (!supabase || Platform.OS === 'web') return;
    const handleUrl = ({ url }: { url: string }) => {
      void completeOAuthFromUrl(url).catch(() => undefined);
    };
    const sub = Linking.addEventListener('url', handleUrl);
    void Linking.getInitialURL().then((url) => {
      if (url) void completeOAuthFromUrl(url).catch(() => undefined);
    });
    return () => {
      sub.remove();
    };
  }, []);

  const signInWithPassword = useCallback(async (email: string, password: string) => {
    if (!supabase) {
      throw new Error('Sign-in is unavailable until Supabase is configured.');
    }
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    if (error) throw new Error(error.message);
  }, []);

  const signUpWithPassword = useCallback(async (email: string, password: string) => {
    if (!supabase) {
      throw new Error('Sign-in is unavailable until Supabase is configured.');
    }
    const { data, error } = await supabase.auth.signUp({ email, password });
    if (error) throw new Error(error.message);
    return data.session ? 'signed_in' : 'confirm_email';
  }, []);

  const signInWithGoogle = useCallback(async () => {
    if (!supabase) {
      throw new Error('Sign-in is unavailable until Supabase is configured.');
    }
    try {
      const settingsResp = await fetch(`${supabaseUrl.replace(/\/$/, '')}/auth/v1/settings`, {
        headers: { apikey: supabaseAnonKey },
      });
      if (settingsResp.ok) {
        const settingsJson = (await settingsResp.json()) as {
          external?: { google?: boolean };
        };
        if (settingsJson.external && settingsJson.external.google === false) {
          throw new Error(
            'Google sign-in is not enabled for this project yet. Use email and password, or ask the project owner to enable the Google provider in Supabase.',
          );
        }
      }
    } catch (err) {
      if (err instanceof Error && err.message.startsWith('Google sign-in is not enabled')) {
        throw err;
      }
    }
    const redirectTo = redirectUrl();
    if (Platform.OS === 'web') {
      const { error } = await supabase.auth.signInWithOAuth({
        provider: 'google',
        options: {
          redirectTo,
          queryParams: { prompt: 'select_account' },
        },
      });
      if (error) throw new Error(error.message);
      return;
    }

    const { data, error } = await supabase.auth.signInWithOAuth({
      provider: 'google',
      options: {
        redirectTo,
        skipBrowserRedirect: true,
        queryParams: { prompt: 'select_account' },
      },
    });
    if (error) throw new Error(error.message);
    if (!data.url) {
      throw new Error('Google sign-in did not return an authorization URL.');
    }
    const result = await WebBrowser.openAuthSessionAsync(data.url, redirectTo);
    if (result.type !== 'success' || !result.url) {
      throw new Error('Google sign-in was cancelled.');
    }
    await completeOAuthFromUrl(result.url);
  }, []);

  const signOut = useCallback(async () => {
    if (!supabase) return;
    const { error } = await supabase.auth.signOut();
    if (error) throw new Error(error.message);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      user: session?.user ?? null,
      loading,
      isSignedIn: Boolean(session),
      canSaveUserData: !isSupabaseConfigured || Boolean(session),
      signInWithPassword,
      signUpWithPassword,
      signInWithGoogle,
      signOut,
    }),
    [session, loading, signInWithPassword, signUpWithPassword, signInWithGoogle, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return ctx;
}
