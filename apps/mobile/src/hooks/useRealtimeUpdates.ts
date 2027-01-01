import { useEffect, useId } from 'react';

import { supabase } from '@/api/supabase';

export interface RealtimeTableEvent {
  table: 'books' | 'chapters' | 'voices';
  eventType: string;
  recordId: string | null;
}

/**
 * Subscribe to Supabase Realtime updates on books, chapters, and voices.
 * Gracefully no-ops in local mock mode when EXPO_PUBLIC_SUPABASE_* vars are unset.
 */
export function useRealtimeUpdates(
  onEvent: (event: RealtimeTableEvent) => void,
  enabled: boolean = true,
): void {
  const instanceId = useId();

  useEffect(() => {
    if (!enabled || !supabase) {
      return;
    }

    const channel = supabase
      .channel(`audiobook-studio-live-${instanceId}`)
      .on(
        'postgres_changes',
        { event: '*', schema: 'public', table: 'books' },
        (payload) => {
          const rec = (payload.new ?? payload.old) as Record<string, unknown> | null;
          onEvent({
            table: 'books',
            eventType: payload.eventType,
            recordId: typeof rec?.id === 'string' ? rec.id : null,
          });
        },
      )
      .on(
        'postgres_changes',
        { event: '*', schema: 'public', table: 'chapters' },
        (payload) => {
          const rec = (payload.new ?? payload.old) as Record<string, unknown> | null;
          onEvent({
            table: 'chapters',
            eventType: payload.eventType,
            recordId: typeof rec?.id === 'string' ? rec.id : null,
          });
        },
      )
      .on(
        'postgres_changes',
        { event: '*', schema: 'public', table: 'voices' },
        (payload) => {
          const rec = (payload.new ?? payload.old) as Record<string, unknown> | null;
          onEvent({
            table: 'voices',
            eventType: payload.eventType,
            recordId: typeof rec?.id === 'string' ? rec.id : null,
          });
        },
      )
      .subscribe();

    return () => {
      void supabase?.removeChannel(channel);
    };
  }, [enabled, instanceId, onEvent]);
}
