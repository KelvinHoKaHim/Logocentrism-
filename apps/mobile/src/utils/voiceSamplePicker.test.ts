import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  contentTypeForVoiceSample,
  VOICE_SAMPLE_PICKER_TYPES,
  voiceSampleDocumentPickerOptions,
  voiceSampleWebAcceptAttribute,
} from './voiceSamplePicker.ts';

const srcRoot = join(dirname(fileURLToPath(import.meta.url)), '..');

function readSrc(relativePath: string): string {
  return readFileSync(join(srcRoot, relativePath), 'utf8');
}

describe('voice sample picker', () => {
  it('lets the add-samples web accept list choose mp3, wav, m4a, and aac', () => {
    const options = voiceSampleDocumentPickerOptions();
    const accept = voiceSampleWebAcceptAttribute();

    assert.equal(options.multiple, true);
    assert.deepEqual(options.type, [...VOICE_SAMPLE_PICKER_TYPES]);
    assert.match(accept, /(^|,)\.mp3(,|$)/);
    assert.match(accept, /(^|,)\.wav(,|$)/);
    assert.match(accept, /(^|,)\.m4a(,|$)/);
    assert.match(accept, /(^|,)\.aac(,|$)/);
    assert.match(accept, /(^|,)audio\/mpeg(,|$)/);
    assert.equal(accept.includes('audio/*'), false);
    assert.equal(options.type.includes('audio/*'), false);
  });

  it('wires Edit Voice Add samples to that picker', () => {
    const sheet = readSrc('components/VoiceEditSheet.tsx');
    assert.match(sheet, /Add samples/);
    assert.match(sheet, /voiceSampleDocumentPickerOptions\(\)/);
    assert.match(sheet, /contentTypeForVoiceSample\(/);
    assert.equal(sheet.includes("type: ['audio/*']"), false);
    assert.equal(sheet.includes('type: ["audio/*"]'), false);

    const createSheet = readSrc('components/NewVoiceSheet.tsx');
    assert.match(createSheet, /voiceSampleDocumentPickerOptions\(\)/);
    assert.equal(createSheet.includes("type: ['audio/*']"), false);
  });

  it('infers mp3 content type when iOS leaves the MIME type empty', () => {
    assert.equal(contentTypeForVoiceSample('memo.mp3', ''), 'audio/mpeg');
    assert.equal(contentTypeForVoiceSample('clip.MP3', null), 'audio/mpeg');
    assert.equal(contentTypeForVoiceSample('take.m4a', undefined), 'audio/mp4');
    assert.equal(contentTypeForVoiceSample('voice.wav', 'audio/wav'), 'audio/wav');
    assert.equal(contentTypeForVoiceSample('track.aac', 'audio/aac'), 'audio/aac');
  });
});
