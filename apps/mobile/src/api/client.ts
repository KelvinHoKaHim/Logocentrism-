import { DEMO_BOOKS, DEMO_CAST, DEMO_STARTER_VOICES, DEMO_SYNC_MANIFEST } from './demoData';
import type {
  BookCastResponse,
  BookPresignRequest,
  BookResponse,
  ChapterScriptResponse,
  CharacterCastItemResponse,
  CreateBookRequest,
  CreateVoiceRequest,
  EmotionClipResponse,
  ExportM4bResponse,
  PlaybackResponse,
  PresignUploadResponse,
  PreviewVoiceRequest,
  PreviewVoiceResponse,
  RegenerateLineRequest,
  RegenerateLineResponse,
  UpdateCharacterVoiceRequest,
  UpdateVoiceRequest,
  UpsertEmotionClipRequest,
  VoicePresignRequest,
  VoiceResponse,
} from './generated';
import { supabase } from './supabase';

const API_BASE_URL = (process.env.EXPO_PUBLIC_API_BASE_URL ?? 'http://localhost:8000').replace(
  /\/$/,
  '',
);

async function buildHeaders(extra?: Record<string, string>): Promise<Record<string, string>> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...extra,
  };
  if (supabase) {
    const { data } = await supabase.auth.getSession();
    const token = data.session?.access_token;
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
  }
  return headers;
}

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = await buildHeaders(init.headers as Record<string, string> | undefined);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers,
      signal: controller.signal,
    });
    if (!response.ok) {
      const bodyText = await response.text().catch(() => '');
      throw new Error(`API ${response.status} on ${path}: ${bodyText}`);
    }
    return (await response.json()) as T;
  } finally {
    clearTimeout(timeout);
  }
}

export interface VoiceFilterParams {
  lang?: string;
  gender?: string;
  age_group?: string;
  model_type?: string;
  mine_only?: boolean;
  trained_only?: boolean;
}

function filterDemoVoices(voices: VoiceResponse[], filters?: VoiceFilterParams): VoiceResponse[] {
  if (!filters) return voices;
  return voices.filter((v) => {
    const profile = v.profile_json as Record<string, unknown>;
    if (filters.mine_only && v.is_starter) return false;
    if (filters.trained_only && v.model_type !== 'finetuned_v2pro') return false;
    if (filters.model_type && v.model_type !== filters.model_type) return false;
    if (filters.lang) {
      const langs = Array.isArray(profile.languages_detected) ? profile.languages_detected : [];
      if (!langs.includes(filters.lang)) return false;
    }
    if (filters.gender && String(profile.gender ?? '').toLowerCase() !== filters.gender.toLowerCase()) {
      return false;
    }
    if (
      filters.age_group &&
      String(profile.age_group ?? '').toLowerCase() !== filters.age_group.toLowerCase()
    ) {
      return false;
    }
    return true;
  });
}

export const apiClient = {
  baseUrl: API_BASE_URL,

  // --- Voices ---
  async listVoices(filters?: VoiceFilterParams): Promise<VoiceResponse[]> {
    const params = new URLSearchParams();
    if (filters?.lang) params.set('lang', filters.lang);
    if (filters?.gender) params.set('gender', filters.gender);
    if (filters?.age_group) params.set('age_group', filters.age_group);
    if (filters?.model_type) params.set('model_type', filters.model_type);
    if (filters?.mine_only) params.set('mine_only', 'true');
    if (filters?.trained_only) params.set('trained_only', 'true');
    const qs = params.toString();
    try {
      return await requestJson<VoiceResponse[]>(`/v1/voices${qs ? `?${qs}` : ''}`);
    } catch {
      return filterDemoVoices(DEMO_STARTER_VOICES, filters);
    }
  },

  presignVoiceUpload(body: VoicePresignRequest): Promise<PresignUploadResponse> {
    return requestJson<PresignUploadResponse>('/v1/voices/presign-upload', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  createVoice(body: CreateVoiceRequest): Promise<VoiceResponse> {
    return requestJson<VoiceResponse>('/v1/voices', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  updateVoice(voiceId: string, body: UpdateVoiceRequest): Promise<VoiceResponse> {
    return requestJson<VoiceResponse>(`/v1/voices/${voiceId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  },

  upsertEmotionClip(
    voiceId: string,
    slot: string,
    body: UpsertEmotionClipRequest,
  ): Promise<EmotionClipResponse> {
    return requestJson<EmotionClipResponse>(`/v1/voices/${voiceId}/emotions/${slot}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    });
  },

  trainVoice(voiceId: string): Promise<VoiceResponse> {
    return requestJson<VoiceResponse>(`/v1/voices/${voiceId}/train`, {
      method: 'POST',
    });
  },

  previewVoice(voiceId: string, body: PreviewVoiceRequest): Promise<PreviewVoiceResponse> {
    return requestJson<PreviewVoiceResponse>(`/v1/voices/${voiceId}/preview`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  // --- Books & Studio ---
  async listBooks(): Promise<BookResponse[]> {
    try {
      return await requestJson<BookResponse[]>('/v1/books');
    } catch {
      return DEMO_BOOKS;
    }
  },

  async getBook(bookId: string): Promise<BookResponse> {
    try {
      return await requestJson<BookResponse>(`/v1/books/${bookId}`);
    } catch {
      return DEMO_BOOKS.find((b) => b.id === bookId) ?? DEMO_BOOKS[0];
    }
  },

  presignBookUpload(body: BookPresignRequest): Promise<PresignUploadResponse> {
    return requestJson<PresignUploadResponse>('/v1/books/presign-upload', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  createBook(body: CreateBookRequest): Promise<BookResponse> {
    return requestJson<BookResponse>('/v1/books', {
      method: 'POST',
      body: JSON.stringify(body),
    });
  },

  async getBookCast(bookId: string): Promise<BookCastResponse> {
    try {
      return await requestJson<BookCastResponse>(`/v1/books/${bookId}/cast`);
    } catch {
      return DEMO_CAST;
    }
  },

  updateCharacterVoice(
    bookId: string,
    charId: string,
    body: UpdateCharacterVoiceRequest,
  ): Promise<CharacterCastItemResponse> {
    return requestJson<CharacterCastItemResponse>(`/v1/books/${bookId}/characters/${charId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  },

  getChapterScript(bookId: string, chapterId: string): Promise<ChapterScriptResponse> {
    return requestJson<ChapterScriptResponse>(`/v1/books/${bookId}/chapters/${chapterId}/script`);
  },

  renderBook(bookId: string): Promise<BookResponse> {
    return requestJson<BookResponse>(`/v1/books/${bookId}/render`, {
      method: 'POST',
    });
  },

  // --- Playback & Line Fixing ---
  async getChapterPlayback(bookId: string, chapterId: string): Promise<PlaybackResponse> {
    try {
      return await requestJson<PlaybackResponse>(
        `/v1/books/${bookId}/chapters/${chapterId}/playback`,
      );
    } catch {
      return {
        book_id: bookId,
        chapter_id: chapterId,
        chapter_index: 0,
        audio_url: '',
        sync_json_url: '',
        duration_ms: DEMO_SYNC_MANIFEST.duration_ms,
        sync_manifest: DEMO_SYNC_MANIFEST,
      };
    }
  },

  regenerateLine(lineId: string, body: RegenerateLineRequest): Promise<RegenerateLineResponse> {
    return requestJson<RegenerateLineResponse>(`/v1/lines/${lineId}/regenerate`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  },

  exportM4b(bookId: string): Promise<ExportM4bResponse> {
    return requestJson<ExportM4bResponse>(`/v1/books/${bookId}/export-m4b`, {
      method: 'POST',
    });
  },
};
