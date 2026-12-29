# Audiobook Studio — Starter Voice Recording Script

Record each line in a quiet room (48 kHz or 24 kHz mono WAV, 4–8 seconds per clip).
Place recordings under `<source_dir>/<voice_id>/<slot>.wav` and run:

```bash
python -m scripts.prepare_starter_voices --from-dir <source_dir>
```

## Arthur Pendelton (`00000000-0000-4000-8000-000000000101`)
- Dialect: British RP | Gender: male | Model: `finetuned_v2pro`

- **`neutral.wav`** (`en`, ~5.4s): The ledger rested undisturbed beside the brass reading lamp as dusk settled over the library.
- **`warm.wav`** (`en`, ~4.8s): You are always welcome here, no matter how late the evening train arrives.
- **`tense.wav`** (`en`, ~5.6s): If that letter reaches the harbor before midnight, every safeguard we built will vanish.

## Clara Vance (`00000000-0000-4000-8000-000000000102`)
- Dialect: General American | Gender: female | Model: `finetuned_v2pro`

- **`neutral.wav`** (`en`, ~5.1s): Morning light crossed the wooden counter and caught the folded map lying near the window.
- **`warm.wav`** (`en`, ~5.0s): I saved the quiet table by the courtyard because I knew you would need a breath of air.
- **`tense.wav`** (`en`, ~5.2s): Keep your voice down and check the corridor—someone unlocked that door two minutes ago.
- **`sad.wav`** (`en`, ~5.7s): We kept promising to return in the spring, until the house was no longer ours to visit.
- **`excited.wav`** (`en`, ~4.7s): It actually worked—the whole archive came back online right as the bell struck twelve!

## Chi-Yuen Chan (陳志遠) (`00000000-0000-4000-8000-000000000103`)
- Dialect: Hong Kong Cantonese | Gender: male | Model: `finetuned_v2pro`

- **`neutral.wav`** (`yue`, ~5.3s): 雨點打喺渡輪碼頭嘅玻璃上，遠處維港嘅燈光慢慢散開。
- **`warm.wav`** (`yue`, ~4.9s): 返到嚟就好喇，唔使急，慢慢坐低飲啖熱茶先。
- **`tense.wav`** (`yue`, ~5.2s): 你唔使再講，件事比我想像中更加複雜，我自己處理。
- **`sad.wav`** (`yue`, ~5.5s): 有啲嘢錯過咗就係錯過咗，再點回頭都返唔到從前。
- **`excited.wav`** (`yue`, ~5.1s): 真係搞掂咗！我哋終於趕得切喺 Deadline 之前交齊全部嘢。

## Hiu-Tung Lam (林曉彤) (`00000000-0000-4000-8000-000000000104`)
- Dialect: Hong Kong Cantonese | Gender: female | Model: `finetuned_v2pro`

- **`neutral.wav`** (`yue`, ~5.0s): 朝早九點嘅中環已經人來人往，咖啡店門口排起一條長龍。
- **`warm.wav`** (`yue`, ~4.9s): 唔緊要呀，我同你一齊睇一次份 draft，實會諗到辦法。
- **`excited.wav`** (`yue`, ~4.8s): 你快啲過嚟睇！個展覽嘅光影效果靚到好似電影一樣。
- **`sad.wav`** (`yue`, ~5.2s): 我喺站台等咗好耐，最後都係冇見到你出現。

## Mingxuan Zhou (周明軒) (`00000000-0000-4000-8000-000000000105`)
- Dialect: Standard Mandarin | Gender: male | Model: `finetuned_v2pro`

- **`neutral.wav`** (`zh`, ~5.6s): 窗外的雨势渐渐平稳下来，书桌上的旧地图在台灯下泛出淡淡的光泽。
- **`warm.wav`** (`zh`, ~5.3s): 能在这座老城再次遇见故人，本身就是一段值得珍藏的缘分。
- **`tense.wav`** (`zh`, ~5.4s): 我们没有时间犹豫了，一旦钟声敲响，所有通道都会彻底封锁。

## Wanqing Su (蘇婉清) (`00000000-0000-4000-8000-000000000106`)
- Dialect: Standard Mandarin | Gender: female | Model: `zero_shot`

- **`neutral.wav`** (`zh`, ~5.1s): 清晨的微风穿过竹林，把石阶上的薄雾一点点吹散。
- **`warm.wav`** (`zh`, ~5.0s): 别担心，无论路上遇到什么，我都会陪你慢慢走完这一程。
- **`sad.wav`** (`zh`, ~5.4s): 信纸折好了又打开，终究还是没能写下最后那句告别。
