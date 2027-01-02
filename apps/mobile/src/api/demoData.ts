import type {
  BookCastResponse,
  BookResponse,
  ChapterSyncManifest,
  VoiceResponse,
} from './generated';

const NOW_ISO = '2026-12-27T04:00:00Z';

export const DEMO_BOOK_ID = '00000000-0000-4000-8000-00000000d001';
export const DEMO_CHAPTER_ID = '00000000-0000-4000-8000-00000000c001';
export const RETIRED_DEMO_BOOK_ID = DEMO_BOOK_ID;
export const RETIRED_DEMO_BOOK_TITLE = 'Harbor Lights / 維港燈影';

export function isRetiredHarborLightsBook(book: { id: string; title: string }): boolean {
  return book.id === RETIRED_DEMO_BOOK_ID || book.title === RETIRED_DEMO_BOOK_TITLE;
}

export const DEMO_STARTER_VOICES: VoiceResponse[] = [
  {
    id: '00000000-0000-4000-8000-000000000101',
    user_id: null,
    name: 'Arthur Pendelton',
    is_starter: true,
    model_type: 'zero_shot',
    training_status: 'ready',
    ref_wav_r2_key: null,
    lora_r2_key: null,
    lora_version: 0,
    profile_json: {
      gender: 'male',
      age_group: 'mature',
      languages_detected: ['en'],
      accent_dialect: 'British RP',
      timbre_tags: ['resonant', 'warm', 'measured'],
      delivery_style: 'classic_documentary',
      summary: 'Mature British baritone suited for non-fiction narration and classic prose.',
    },
    sample_url: null,
    created_at: NOW_ISO,
  },
  {
    id: '00000000-0000-4000-8000-000000000102',
    user_id: null,
    name: 'Clara Vance',
    is_starter: true,
    model_type: 'zero_shot',
    training_status: 'ready',
    ref_wav_r2_key: null,
    lora_r2_key: null,
    lora_version: 0,
    profile_json: {
      gender: 'female',
      age_group: 'young',
      languages_detected: ['en'],
      accent_dialect: 'General American',
      timbre_tags: ['crisp', 'expressive', 'bright'],
      delivery_style: 'intimate_storyteller',
      summary: 'Clear young American voice adaptable across dialogue and emotional scenes.',
    },
    sample_url: null,
    created_at: NOW_ISO,
  },
  {
    id: '00000000-0000-4000-8000-000000000103',
    user_id: null,
    name: 'Chi-Yuen Chan (陳志遠)',
    is_starter: true,
    model_type: 'zero_shot',
    training_status: 'ready',
    ref_wav_r2_key: null,
    lora_r2_key: null,
    lora_version: 0,
    profile_json: {
      gender: 'male',
      age_group: 'middle_aged',
      languages_detected: ['yue', 'en'],
      accent_dialect: 'Hong Kong Cantonese',
      timbre_tags: ['deep', 'warm', 'slightly_raspy'],
      delivery_style: 'restrained_authoritative',
      summary: 'Mid-40s calm Hong Kong male voice suited for reflective narration or leads.',
    },
    sample_url: null,
    created_at: NOW_ISO,
  },
  {
    id: '00000000-0000-4000-8000-000000000104',
    user_id: null,
    name: 'Hiu-Tung Lam (林曉彤)',
    is_starter: true,
    model_type: 'zero_shot',
    training_status: 'ready',
    ref_wav_r2_key: null,
    lora_r2_key: null,
    lora_version: 0,
    profile_json: {
      gender: 'female',
      age_group: 'young',
      languages_detected: ['yue', 'en'],
      accent_dialect: 'Hong Kong Cantonese',
      timbre_tags: ['clear', 'agile', 'warm'],
      delivery_style: 'conversational_expressive',
      summary: 'Young Hong Kong voice handling literary Cantonese and code-switching cleanly.',
    },
    sample_url: null,
    created_at: NOW_ISO,
  },
  {
    id: '00000000-0000-4000-8000-000000000105',
    user_id: null,
    name: 'Mingxuan Zhou (周明軒)',
    is_starter: true,
    model_type: 'zero_shot',
    training_status: 'ready',
    ref_wav_r2_key: null,
    lora_r2_key: null,
    lora_version: 0,
    profile_json: {
      gender: 'male',
      age_group: 'mature',
      languages_detected: ['zh'],
      accent_dialect: 'Standard Mandarin',
      timbre_tags: ['rich', 'steady', 'grounded'],
      delivery_style: 'editorial_narrator',
      summary: 'Composed Mandarin baritone crafted for history, essays, and fiction.',
    },
    sample_url: null,
    created_at: NOW_ISO,
  },
  {
    id: '00000000-0000-4000-8000-000000000106',
    user_id: null,
    name: 'Wanqing Su (蘇婉清)',
    is_starter: true,
    model_type: 'zero_shot',
    training_status: 'ready',
    ref_wav_r2_key: null,
    lora_r2_key: null,
    lora_version: 1,
    profile_json: {
      gender: 'female',
      age_group: 'young',
      languages_detected: ['zh', 'en'],
      accent_dialect: 'Standard Mandarin',
      timbre_tags: ['soft', 'lyrical', 'intimate'],
      delivery_style: 'gentle_storyteller',
      summary: 'Gentle bilingual Mandarin-English voice ideal for literary fiction.',
    },
    sample_url: null,
    created_at: NOW_ISO,
  },
];

export const EMPTY_SYNC_MANIFEST: ChapterSyncManifest = {
  chapter_id: '',
  chapter_index: 0,
  duration_ms: 0,
  lines: [],
};

export const DEMO_SYNC_MANIFEST: ChapterSyncManifest = EMPTY_SYNC_MANIFEST;

export const DEMO_BOOKS: BookResponse[] = [];

export const DEMO_CAST: BookCastResponse = {
  book_id: '',
  status: 'ready',
  narrator: null,
  characters: [],
};
