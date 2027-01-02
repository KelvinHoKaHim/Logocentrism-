import { useCallback, useState } from 'react';

import { apiClient } from '@/api/client';
import type { VoiceResponse } from '@/api/generated';
import { resolveVoicePreviewUrl } from '@/audio/voicePreview';
import { playPreviewUrl, stopPreviewAudio, unlockPreviewAudio } from '@/audio/webPreviewPlayer';

export function useVoicePreview() {
  const [playingVoiceId, setPlayingVoiceId] = useState<string | null>(null);
  const [loadingVoiceId, setLoadingVoiceId] = useState<string | null>(null);

  const stopPreview = useCallback(() => {
    stopPreviewAudio();
    setPlayingVoiceId(null);
    setLoadingVoiceId(null);
  }, []);

  const togglePreview = useCallback(
    async (voice: Pick<VoiceResponse, 'id' | 'name' | 'sample_url'>) => {
      if (playingVoiceId === voice.id || loadingVoiceId === voice.id) {
        stopPreview();
        return;
      }
      stopPreview();
      unlockPreviewAudio();
      setLoadingVoiceId(voice.id);

      const url = await resolveVoicePreviewUrl(voice, (voiceId, body) =>
        apiClient.previewVoice(voiceId, body),
      );
      if (!url) {
        setLoadingVoiceId(null);
        return;
      }

      try {
        setLoadingVoiceId(null);
        setPlayingVoiceId(voice.id);
        await playPreviewUrl(url, () => setPlayingVoiceId(null));
      } catch {
        setPlayingVoiceId(null);
        setLoadingVoiceId(null);
      }
    },
    [loadingVoiceId, playingVoiceId, stopPreview],
  );

  return { playingVoiceId, loadingVoiceId, togglePreview, stopPreview };
}
