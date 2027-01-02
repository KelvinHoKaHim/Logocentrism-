import {
  inflightBooksRequest,
  inflightVoicesRequest,
  rememberBooksRequest,
  rememberVoicesRequest,
  removeCachedBook,
  removeCachedVoice,
  setCachedBooks,
  setCachedVoices,
  upsertCachedBook,
  upsertCachedVoice,
} from './catalogCache';
import { DEMO_CAST, DEMO_STARTER_VOICES, isRetiredHarborLightsBook } from './demoData';
import type {
  BookCastResponse,
  BookPresignRequest,
  BookResponse,
  ChapterScriptResponse,
  CharacterCastItemResponse,
  CreateBookRequest,
  AddVoiceSampleRequest,
  CreateVoiceRequest,
  DeleteVoiceResponse,
  ExportM4bResponse,
  ListeningProgressResponse,
  ListeningProgressUpdateRequest,
  PlaybackResponse,
  PresignUploadResponse,
  PreviewVoiceRequest,
  PreviewVoiceResponse,
  RegenerateLineRequest,
  RegenerateLineResponse,
  UpdateCharacterVoiceRequest,
  UpdateVoiceRequest,
  VoicePresignRequest,
  VoiceResponse,
  VoiceSamplesResponse,
} from './generated';
import { supabase } from './supabase';

const API_BASE_URL = (
  process.env.EXPO_PUBLIC_API_BASE_URL ??
  (typeof window !== 'undefined' && window.location?.origin
    ? window.location.origin
    : 'http://localhost:8000')
).replace(/\/$/, '');

export function normalizeMediaUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  if (typeof window !== 'undefined') {
    return url.replace(/^http:\/\/(127\.0\.0\.1|localhost):8000(?=\/|$)/, API_BASE_URL);
  }
  return url;
}

function normalizeVoice(voice: VoiceResponse): VoiceResponse {
  return {
    ...voice,
    sample_url: normalizeMediaUrl(voice.sample_url),
  };
}

function normalizeBook(book: BookResponse): BookResponse {
  return {
    ...book,
    cover_url: normalizeMediaUrl(book.cover_url),
    m4b_url: normalizeMediaUrl(book.m4b_url),
  };
}

function normalizePresign(res: PresignUploadResponse): PresignUploadResponse {
  return {
    ...res,
    upload_url: normalizeMediaUrl(res.upload_url) ?? res.upload_url,
  };
}

let cachedAccessToken: string | null = null;

export function setApiAccessToken(token: string | null): void {
  cachedAccessToken = token;
}

async function buildHeaders(extra?: Record<string, string>): Promise<Record<string, string>> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...extra,
  };
  if (cachedAccessToken) {
    headers.Authorization = `Bearer ${cachedAccessToken}`;
    return headers;
  }
  if (supabase) {
    const { data } = await supabase.auth.getSession();
    const token = data.session?.access_token;
    if (token) {
      cachedAccessToken = token;
      headers.Authorization = `Bearer ${token}`;
    }
  }
  return headers;
}

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
  timeoutMs = 45000,
): Promise<T> {
  const headers = await buildHeaders(init.headers as Record<string, string> | undefined);
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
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
    if (filters.trained_only && v.model_type !== 'lora_voxcpm2') return false;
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
    if (!qs) {
      const pending = inflightVoicesRequest();
      if (pending) return pending;
    }
    const request = (async () => {
      try {
        const list = await requestJson<VoiceResponse[]>(`/v1/voices${qs ? `?${qs}` : ''}`);
        const normalized = list.map(normalizeVoice);
        if (!qs) setCachedVoices(normalized);
        return normalized;
      } catch {
        return filterDemoVoices(DEMO_STARTER_VOICES, filters);
      }
    })();
    return qs ? request : rememberVoicesRequest(request);
  },

  async presignVoiceUpload(body: VoicePresignRequest): Promise<PresignUploadResponse> {
    const res = await requestJson<PresignUploadResponse>('/v1/voices/presign-upload', {
      method: 'POST',
      body: JSON.stringify(body),
    });
    return normalizePresign(res);
  },

  async createVoice(body: CreateVoiceRequest): Promise<VoiceResponse> {
    const res = await requestJson<VoiceResponse>('/v1/voices', {
      method: 'POST',
      body: JSON.stringify(body),
    });
    const voice = normalizeVoice(res);
    upsertCachedVoice(voice);
    return voice;
  },

  async updateVoice(voiceId: string, body: UpdateVoiceRequest): Promise<VoiceResponse> {
    const res = await requestJson<VoiceResponse>(`/v1/voices/${voiceId}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
    const voice = normalizeVoice(res);
    upsertCachedVoice(voice);
    return voice;
  },

  async trainVoice(voiceId: string): Promise<VoiceResponse> {
    const res = await requestJson<VoiceResponse>(`/v1/voices/${voiceId}/train-lora`, {
      method: 'POST',
    });
    const voice = normalizeVoice(res);
    upsertCachedVoice(voice);
    return voice;
  },

  async deleteVoice(voiceId: string): Promise<DeleteVoiceResponse> {
    const res = await requestJson<DeleteVoiceResponse>(`/v1/voices/${voiceId}`, {
      method: 'DELETE',
    });
    removeCachedVoice(voiceId);
    return res;
  },

  async listVoiceSamples(voiceId: string): Promise<VoiceSamplesResponse> {
    const res = await requestJson<VoiceSamplesResponse>(`/v1/voices/${voiceId}/samples`);
    return {
      voice: normalizeVoice(res.voice),
      samples: (res.samples ?? []).map((sample) => ({
        ...sample,
        audio_url: normalizeMediaUrl(sample.audio_url) ?? sample.audio_url,
      })),
    };
  },

  async addVoiceSample(voiceId: string, body: AddVoiceSampleRequest): Promise<VoiceSamplesResponse> {
    const res = await requestJson<VoiceSamplesResponse>(`/v1/voices/${voiceId}/samples`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
    return {
      voice: normalizeVoice(res.voice),
      samples: (res.samples ?? []).map((sample) => ({
        ...sample,
        audio_url: normalizeMediaUrl(sample.audio_url) ?? sample.audio_url,
      })),
    };
  },

  async deleteVoiceSample(voiceId: string, clipIdx: number): Promise<VoiceSamplesResponse> {
    const res = await requestJson<VoiceSamplesResponse>(
      `/v1/voices/${voiceId}/samples/${clipIdx}`,
      { method: 'DELETE' },
    );
    return {
      voice: normalizeVoice(res.voice),
      samples: (res.samples ?? []).map((sample) => ({
        ...sample,
        audio_url: normalizeMediaUrl(sample.audio_url) ?? sample.audio_url,
      })),
    };
  },

  async previewVoice(voiceId: string, body: PreviewVoiceRequest): Promise<PreviewVoiceResponse> {
    const res = await requestJson<PreviewVoiceResponse>(`/v1/voices/${voiceId}/preview`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
    return { ...res, audio_url: normalizeMediaUrl(res.audio_url) ?? res.audio_url };
  },

  // --- Books & Studio ---
  async listBooks(): Promise<BookResponse[]> {
    const pending = inflightBooksRequest();
    if (pending) return pending;
    const request = (async () => {
      try {
        const list = await requestJson<BookResponse[]>('/v1/books');
        const normalized = list.map(normalizeBook).filter((book) => !isRetiredHarborLightsBook(book));
        setCachedBooks(normalized);
        return normalized;
      } catch {
        return [];
      }
    })();
    return rememberBooksRequest(request);
  },

  async deleteBook(bookId: string): Promise<{ id: string; deleted: boolean }> {
    const res = await requestJson<{ id: string; deleted: boolean }>(`/v1/books/${bookId}`, {
      method: 'DELETE',
    });
    removeCachedBook(bookId);
    return res;
  },

  async getBook(bookId: string): Promise<BookResponse> {
    const res = await requestJson<BookResponse>(`/v1/books/${bookId}`);
    const book = normalizeBook(res);
    if (isRetiredHarborLightsBook(book)) {
      throw new Error('Book not found.');
    }
    upsertCachedBook(book);
    return book;
  },

  async presignBookUpload(body: BookPresignRequest): Promise<PresignUploadResponse> {
    const res = await requestJson<PresignUploadResponse>('/v1/books/presign-upload', {
      method: 'POST',
      body: JSON.stringify(body),
    });
    return normalizePresign(res);
  },

  async createBook(body: CreateBookRequest): Promise<BookResponse> {
    const res = await requestJson<BookResponse>(
      '/v1/books',
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
      120000,
    );
    const book = normalizeBook(res);
    upsertCachedBook(book);
    return book;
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
    return requestJson<CharacterCastItemResponse>(
      `/v1/books/${bookId}/characters/${charId}`,
      {
        method: 'PATCH',
        body: JSON.stringify(body),
      },
      120000,
    );
  },

  getChapterScript(bookId: string, chapterId: string): Promise<ChapterScriptResponse> {
    return requestJson<ChapterScriptResponse>(`/v1/books/${bookId}/chapters/${chapterId}/script`);
  },

  async renderBook(bookId: string): Promise<BookResponse> {
    const res = await requestJson<BookResponse>(
      `/v1/books/${bookId}/render`,
      {
        method: 'POST',
      },
      120000,
    );
    const book = normalizeBook(res);
    upsertCachedBook(book);
    return book;
  },

  // --- Playback & Line Fixing ---
  async getChapterPlayback(bookId: string, chapterId: string): Promise<PlaybackResponse> {
    const res = await requestJson<PlaybackResponse>(
      `/v1/books/${bookId}/chapters/${chapterId}/playback`,
    );
    return {
      ...res,
      audio_url: normalizeMediaUrl(res.audio_url) ?? res.audio_url,
      bgm_audio_url: normalizeMediaUrl(res.bgm_audio_url) ?? res.bgm_audio_url,
      sync_json_url: normalizeMediaUrl(res.sync_json_url) ?? res.sync_json_url,
    };
  },

  async regenerateLine(
    lineId: string,
    body: RegenerateLineRequest,
  ): Promise<RegenerateLineResponse> {
    const res = await requestJson<RegenerateLineResponse>(`/v1/lines/${lineId}/regenerate`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
    return {
      ...res,
      audio_url: normalizeMediaUrl(res.audio_url) ?? res.audio_url,
      sync_json_url: normalizeMediaUrl(res.sync_json_url) ?? res.sync_json_url,
    };
  },

  async getListeningProgress(): Promise<ListeningProgressResponse> {
    try {
      return await requestJson<ListeningProgressResponse>('/v1/listening/progress');
    } catch {
      return { last: null, chapters: [] };
    }
  },

  async getBookListeningProgress(bookId: string): Promise<ListeningProgressResponse> {
    try {
      return await requestJson<ListeningProgressResponse>(`/v1/books/${bookId}/listening`);
    } catch {
      return { last: null, chapters: [] };
    }
  },

  async putListeningProgress(
    body: ListeningProgressUpdateRequest,
  ): Promise<ListeningProgressResponse> {
    return requestJson<ListeningProgressResponse>('/v1/listening/progress', {
      method: 'PUT',
      body: JSON.stringify(body),
    });
  },

  async exportM4b(bookId: string): Promise<ExportM4bResponse> {
    const res = await requestJson<ExportM4bResponse>(`/v1/books/${bookId}/export-m4b`, {
      method: 'POST',
    });
    return {
      ...res,
      m4b_url: normalizeMediaUrl(res.m4b_url) ?? res.m4b_url,
    };
  },
};
