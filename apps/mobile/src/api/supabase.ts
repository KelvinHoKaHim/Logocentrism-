import { createClient, type SupabaseClient } from '@supabase/supabase-js';

// Build-time env first; on web the API injects window.__RUNTIME_CONFIG__ into index.html.
const runtime =
  (typeof window !== 'undefined'
    ? (window as unknown as { __RUNTIME_CONFIG__?: Record<string, string> }).__RUNTIME_CONFIG__
    : undefined) ?? {};
const supabaseUrl = process.env.EXPO_PUBLIC_SUPABASE_URL || runtime.supabaseUrl || '';
const supabaseAnonKey = process.env.EXPO_PUBLIC_SUPABASE_ANON_KEY || runtime.supabaseAnonKey || '';

export const isSupabaseConfigured = Boolean(supabaseUrl && supabaseAnonKey);

export const supabase: SupabaseClient | null = isSupabaseConfigured
  ? createClient(supabaseUrl, supabaseAnonKey, {
      auth: {
        persistSession: true,
        autoRefreshToken: true,
        detectSessionInUrl: false,
      },
    })
  : null;
