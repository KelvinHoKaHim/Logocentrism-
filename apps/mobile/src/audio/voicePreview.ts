import type { PreviewVoiceRequest, VoiceResponse } from '@/api/generated';

/** Same test sentence the Voices tab uses when a stored sample is missing. */
export const DEFAULT_VOICE_PREVIEW_REQUEST: PreviewVoiceRequest = {
  text: 'Rain drummed against the ferry terminal glass.',
  lang: 'en',
  style_prompt: '(calm, measured, natural)',
};

export type VoicePreviewTarget = Pick<VoiceResponse, 'id' | 'sample_url'> & {
  name?: string;
};

export type PreviewVoiceFn = (
  voiceId: string,
  body: PreviewVoiceRequest,
) => Promise<{ audio_url: string }>;

export function voiceHasStoredSample(
  voice: Pick<VoiceResponse, 'sample_url'>,
): boolean {
  return Boolean(voice.sample_url);
}

export async function resolveVoicePreviewUrl(
  voice: VoicePreviewTarget,
  previewVoice: PreviewVoiceFn,
): Promise<string | null> {
  if (voice.sample_url) {
    return voice.sample_url;
  }
  try {
    const preview = await previewVoice(voice.id, DEFAULT_VOICE_PREVIEW_REQUEST);
    return preview.audio_url || null;
  } catch {
    return null;
  }
}
