import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  DEFAULT_VOICE_PREVIEW_REQUEST,
  resolveVoicePreviewUrl,
  voiceHasStoredSample,
} from './voicePreview.ts';

describe('voice preview source', () => {
  it('plays the stored sample when the voice already has a sample URL', async () => {
    let previewCalls = 0;
    const url = await resolveVoicePreviewUrl(
      { id: 'voice-1', sample_url: 'https://cdn.example/voices/voice-1/ref.wav' },
      async () => {
        previewCalls += 1;
        return { audio_url: 'https://cdn.example/synthesized.wav' };
      },
    );
    assert.equal(url, 'https://cdn.example/voices/voice-1/ref.wav');
    assert.equal(previewCalls, 0);
    assert.equal(voiceHasStoredSample({ sample_url: 'https://cdn.example/ref.wav' }), true);
  });

  it('synthesizes a preview clip when no stored sample exists', async () => {
    const calls: Array<{ voiceId: string; text: string }> = [];
    const url = await resolveVoicePreviewUrl(
      { id: 'voice-2', sample_url: null },
      async (voiceId, body) => {
        calls.push({ voiceId, text: body.text });
        return { audio_url: 'https://cdn.example/preview.wav' };
      },
    );
    assert.equal(url, 'https://cdn.example/preview.wav');
    assert.deepEqual(calls, [
      { voiceId: 'voice-2', text: DEFAULT_VOICE_PREVIEW_REQUEST.text },
    ]);
    assert.equal(voiceHasStoredSample({ sample_url: null }), false);
  });

  it('returns null when preview synthesis fails', async () => {
    const url = await resolveVoicePreviewUrl(
      { id: 'voice-3', sample_url: null },
      async () => {
        throw new Error('preview unavailable');
      },
    );
    assert.equal(url, null);
  });
});
