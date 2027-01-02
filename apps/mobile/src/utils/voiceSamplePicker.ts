/**
 * File-picker types for voice training samples.
 *
 * Native Expo maps MIME types to UTTypes. iOS Safari's file input treats
 * `audio/*` as video, so the web `accept` list must also name `.mp3`, `.wav`,
 * `.m4a`, and `.aac` explicitly. Do not include `audio/*`.
 */
export const VOICE_SAMPLE_PICKER_TYPES = [
  'audio/mpeg',
  'audio/mp3',
  'audio/wav',
  'audio/x-wav',
  'audio/wave',
  'audio/vnd.wave',
  'audio/mp4',
  'audio/m4a',
  'audio/x-m4a',
  'audio/aac',
  'audio/x-aac',
  '.mp3',
  '.wav',
  '.m4a',
  '.aac',
] as const;

const CONTENT_TYPE_BY_EXTENSION: Record<string, string> = {
  mp3: 'audio/mpeg',
  wav: 'audio/wav',
  m4a: 'audio/mp4',
  aac: 'audio/aac',
};

export function voiceSampleDocumentPickerOptions(): {
  type: string[];
  copyToCacheDirectory: true;
  multiple: true;
} {
  return {
    type: [...VOICE_SAMPLE_PICKER_TYPES],
    copyToCacheDirectory: true,
    multiple: true,
  };
}

/** Mirrors expo-document-picker web: `accept` is the type list joined by commas. */
export function voiceSampleWebAcceptAttribute(): string {
  return voiceSampleDocumentPickerOptions().type.join(',');
}

export function contentTypeForVoiceSample(
  filename: string,
  mimeType?: string | null,
): string {
  const trimmed = (mimeType ?? '').trim();
  if (trimmed && trimmed !== 'application/octet-stream') {
    return trimmed;
  }
  const extension = filename.split('.').pop()?.toLowerCase() ?? '';
  return CONTENT_TYPE_BY_EXTENSION[extension] ?? 'audio/wav';
}
