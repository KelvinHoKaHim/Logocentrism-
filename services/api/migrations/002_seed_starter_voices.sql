-- Audiobook Studio — Seed 6 Starter Voices (EN / ZH / YUE)
-- Matches services/api/app/db/seed.py and docs/APP_SPEC.md Sections 6.2 & 7.1

INSERT INTO voices (
    id,
    user_id,
    name,
    is_starter,
    model_type,
    training_status,
    gpt_ckpt_r2_key,
    sovits_pth_r2_key,
    profile_json
)
VALUES
    (
        '00000000-0000-4000-8000-000000000101',
        NULL,
        'Arthur Pendelton',
        TRUE,
        'finetuned_v2pro',
        'ready',
        'voices/00000000-0000-4000-8000-000000000101/weights/gpt.ckpt',
        'voices/00000000-0000-4000-8000-000000000101/weights/sovits.pth',
        '{
            "gender": "male",
            "age_group": "mature",
            "languages_detected": ["en"],
            "accent_dialect": "British RP",
            "timbre_tags": ["resonant", "warm", "measured"],
            "delivery_style": "classic_documentary",
            "summary": "Mature British baritone suited for non-fiction narration and classic literary prose."
        }'::jsonb
    ),
    (
        '00000000-0000-4000-8000-000000000102',
        NULL,
        'Clara Vance',
        TRUE,
        'finetuned_v2pro',
        'ready',
        'voices/00000000-0000-4000-8000-000000000102/weights/gpt.ckpt',
        'voices/00000000-0000-4000-8000-000000000102/weights/sovits.pth',
        '{
            "gender": "female",
            "age_group": "young",
            "languages_detected": ["en"],
            "accent_dialect": "General American",
            "timbre_tags": ["crisp", "expressive", "bright"],
            "delivery_style": "intimate_storyteller",
            "summary": "Clear young American voice adaptable across brisk dialogue and emotional fiction scenes."
        }'::jsonb
    ),
    (
        '00000000-0000-4000-8000-000000000103',
        NULL,
        'Chi-Yuen Chan (陳志遠)',
        TRUE,
        'finetuned_v2pro',
        'ready',
        'voices/00000000-0000-4000-8000-000000000103/weights/gpt.ckpt',
        'voices/00000000-0000-4000-8000-000000000103/weights/sovits.pth',
        '{
            "gender": "male",
            "age_group": "middle_aged",
            "languages_detected": ["yue", "en"],
            "accent_dialect": "Hong Kong Cantonese",
            "timbre_tags": ["deep", "warm", "slightly_raspy"],
            "delivery_style": "restrained_authoritative",
            "summary": "Mid-40s calm Hong Kong male voice suited for reflective narration or seasoned leads."
        }'::jsonb
    ),
    (
        '00000000-0000-4000-8000-000000000104',
        NULL,
        'Hiu-Tung Lam (林曉彤)',
        TRUE,
        'finetuned_v2pro',
        'ready',
        'voices/00000000-0000-4000-8000-000000000104/weights/gpt.ckpt',
        'voices/00000000-0000-4000-8000-000000000104/weights/sovits.pth',
        '{
            "gender": "female",
            "age_group": "young",
            "languages_detected": ["yue", "en"],
            "accent_dialect": "Hong Kong Cantonese",
            "timbre_tags": ["clear", "agile", "warm"],
            "delivery_style": "conversational_expressive",
            "summary": "Natural young Hong Kong voice handling literary Cantonese and code-switched dialogue cleanly."
        }'::jsonb
    ),
    (
        '00000000-0000-4000-8000-000000000105',
        NULL,
        'Mingxuan Zhou (周明軒)',
        TRUE,
        'finetuned_v2pro',
        'ready',
        'voices/00000000-0000-4000-8000-000000000105/weights/gpt.ckpt',
        'voices/00000000-0000-4000-8000-000000000105/weights/sovits.pth',
        '{
            "gender": "male",
            "age_group": "mature",
            "languages_detected": ["zh"],
            "accent_dialect": "Standard Mandarin",
            "timbre_tags": ["rich", "steady", "grounded"],
            "delivery_style": "editorial_narrator",
            "summary": "Composed Mandarin baritone crafted for history, essays, and dramatic fiction narration."
        }'::jsonb
    ),
    (
        '00000000-0000-4000-8000-000000000106',
        NULL,
        'Wanqing Su (蘇婉清)',
        TRUE,
        'zero_shot',
        'ready',
        NULL,
        NULL,
        '{
            "gender": "female",
            "age_group": "young",
            "languages_detected": ["zh", "en"],
            "accent_dialect": "Standard Mandarin",
            "timbre_tags": ["soft", "lyrical", "intimate"],
            "delivery_style": "gentle_storyteller",
            "summary": "Gentle bilingual Mandarin-English voice ideal for literary fiction and reflective passages."
        }'::jsonb
    )
ON CONFLICT (id) DO UPDATE SET
    name = EXCLUDED.name,
    is_starter = EXCLUDED.is_starter,
    model_type = EXCLUDED.model_type,
    training_status = EXCLUDED.training_status,
    gpt_ckpt_r2_key = EXCLUDED.gpt_ckpt_r2_key,
    sovits_pth_r2_key = EXCLUDED.sovits_pth_r2_key,
    profile_json = EXCLUDED.profile_json;

INSERT INTO voice_emotion_clips (
    id,
    voice_id,
    slot,
    r2_wav_key,
    ref_text,
    ref_lang,
    duration_ms
)
VALUES
    -- Arthur Pendelton (EN)
    ('00000000-0000-4000-8000-000000001101', '00000000-0000-4000-8000-000000000101', 'neutral', 'voices/00000000-0000-4000-8000-000000000101/emotions/neutral.wav', 'The ledger rested undisturbed beside the brass reading lamp as dusk settled over the library.', 'en', 5400),
    ('00000000-0000-4000-8000-000000001102', '00000000-0000-4000-8000-000000000101', 'warm',    'voices/00000000-0000-4000-8000-000000000101/emotions/warm.wav',    'You are always welcome here, no matter how late the evening train arrives.', 'en', 4800),
    ('00000000-0000-4000-8000-000000001103', '00000000-0000-4000-8000-000000000101', 'tense',   'voices/00000000-0000-4000-8000-000000000101/emotions/tense.wav',   'If that letter reaches the harbor before midnight, every safeguard we built will vanish.', 'en', 5600),
    -- Clara Vance (EN)
    ('00000000-0000-4000-8000-000000001201', '00000000-0000-4000-8000-000000000102', 'neutral', 'voices/00000000-0000-4000-8000-000000000102/emotions/neutral.wav', 'Morning light crossed the wooden counter and caught the folded map lying near the window.', 'en', 5100),
    ('00000000-0000-4000-8000-000000001202', '00000000-0000-4000-8000-000000000102', 'warm',    'voices/00000000-0000-4000-8000-000000000102/emotions/warm.wav',    'I saved the quiet table by the courtyard because I knew you would need a breath of air.', 'en', 5000),
    ('00000000-0000-4000-8000-000000001203', '00000000-0000-4000-8000-000000000102', 'tense',   'voices/00000000-0000-4000-8000-000000000102/emotions/tense.wav',   'Keep your voice down and check the corridor—someone unlocked that door two minutes ago.', 'en', 5200),
    ('00000000-0000-4000-8000-000000001204', '00000000-0000-4000-8000-000000000102', 'sad',     'voices/00000000-0000-4000-8000-000000000102/emotions/sad.wav',     'We kept promising to return in the spring, until the house was no longer ours to visit.', 'en', 5700),
    ('00000000-0000-4000-8000-000000001205', '00000000-0000-4000-8000-000000000102', 'excited', 'voices/00000000-0000-4000-8000-000000000102/emotions/excited.wav', 'It actually worked—the whole archive came back online right as the bell struck twelve!', 'en', 4700),
    -- Chi-Yuen Chan (YUE / EN)
    ('00000000-0000-4000-8000-000000001301', '00000000-0000-4000-8000-000000000103', 'neutral', 'voices/00000000-0000-4000-8000-000000000103/emotions/neutral.wav', '雨點打喺渡輪碼頭嘅玻璃上，遠處維港嘅燈光慢慢散開。', 'yue', 5300),
    ('00000000-0000-4000-8000-000000001302', '00000000-0000-4000-8000-000000000103', 'warm',    'voices/00000000-0000-4000-8000-000000000103/emotions/warm.wav',    '返到嚟就好喇，唔使急，慢慢坐低飲啖熱茶先。', 'yue', 4900),
    ('00000000-0000-4000-8000-000000001303', '00000000-0000-4000-8000-000000000103', 'tense',   'voices/00000000-0000-4000-8000-000000000103/emotions/tense.wav',   '你唔使再講，件事比我想像中更加複雜，我自己處理。', 'yue', 5200),
    ('00000000-0000-4000-8000-000000001304', '00000000-0000-4000-8000-000000000103', 'sad',     'voices/00000000-0000-4000-8000-000000000103/emotions/sad.wav',     '有啲嘢錯過咗就係錯過咗，再點回頭都返唔到從前。', 'yue', 5500),
    ('00000000-0000-4000-8000-000000001305', '00000000-0000-4000-8000-000000000103', 'excited', 'voices/00000000-0000-4000-8000-000000000103/emotions/excited.wav', '真係搞掂咗！我哋終於趕得切喺 Deadline 之前交齊全部嘢。', 'yue', 5100),
    -- Hiu-Tung Lam (YUE / EN)
    ('00000000-0000-4000-8000-000000001401', '00000000-0000-4000-8000-000000000104', 'neutral', 'voices/00000000-0000-4000-8000-000000000104/emotions/neutral.wav', '朝早九點嘅中環已經人來人往，咖啡店門口排起一條長龍。', 'yue', 5000),
    ('00000000-0000-4000-8000-000000001402', '00000000-0000-4000-8000-000000000104', 'warm',    'voices/00000000-0000-4000-8000-000000000104/emotions/warm.wav',    '唔緊要呀，我同你一齊睇一次份 draft，實會諗到辦法。', 'yue', 4900),
    ('00000000-0000-4000-8000-000000001403', '00000000-0000-4000-8000-000000000104', 'excited', 'voices/00000000-0000-4000-8000-000000000104/emotions/excited.wav', '你快啲過嚟睇！個展覽嘅光影效果靚到好似電影一樣。', 'yue', 4800),
    ('00000000-0000-4000-8000-000000001404', '00000000-0000-4000-8000-000000000104', 'sad',     'voices/00000000-0000-4000-8000-000000000104/emotions/sad.wav',     '我喺站台等咗好耐，最後都係冇見到你出現。', 'yue', 5200),
    -- Mingxuan Zhou (ZH)
    ('00000000-0000-4000-8000-000000001501', '00000000-0000-4000-8000-000000000105', 'neutral', 'voices/00000000-0000-4000-8000-000000000105/emotions/neutral.wav', '窗外的雨势渐渐平稳下来，书桌上的旧地图在台灯下泛出淡淡的光泽。', 'zh', 5600),
    ('00000000-0000-4000-8000-000000001502', '00000000-0000-4000-8000-000000000105', 'warm',    'voices/00000000-0000-4000-8000-000000000105/emotions/warm.wav',    '能在这座老城再次遇见故人，本身就是一段值得珍藏的缘分。', 'zh', 5300),
    ('00000000-0000-4000-8000-000000001503', '00000000-0000-4000-8000-000000000105', 'tense',   'voices/00000000-0000-4000-8000-000000000105/emotions/tense.wav',   '我们没有时间犹豫了，一旦钟声敲响，所有通道都会彻底封锁。', 'zh', 5400),
    -- Wanqing Su (ZH / EN)
    ('00000000-0000-4000-8000-000000001601', '00000000-0000-4000-8000-000000000106', 'neutral', 'voices/00000000-0000-4000-8000-000000000106/emotions/neutral.wav', '清晨的微风穿过竹林，把石阶上的薄雾一点点吹散。', 'zh', 5100),
    ('00000000-0000-4000-8000-000000001602', '00000000-0000-4000-8000-000000000106', 'warm',    'voices/00000000-0000-4000-8000-000000000106/emotions/warm.wav',    '别担心，无论路上遇到什么，我都会陪你慢慢走完这一程。', 'zh', 5000),
    ('00000000-0000-4000-8000-000000001603', '00000000-0000-4000-8000-000000000106', 'sad',     'voices/00000000-0000-4000-8000-000000000106/emotions/sad.wav',     '信纸折好了又打开，终究还是没能写下最后那句告别。', 'zh', 5400)
ON CONFLICT (voice_id, slot) DO UPDATE SET
    r2_wav_key = EXCLUDED.r2_wav_key,
    ref_text = EXCLUDED.ref_text,
    ref_lang = EXCLUDED.ref_lang,
    duration_ms = EXCLUDED.duration_ms;
