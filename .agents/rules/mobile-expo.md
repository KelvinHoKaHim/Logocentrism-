---
paths:
  - apps/mobile/**
---

# Mobile Expo Rules

- **Framework & Strictness:** React Native with Expo + Expo Router and TypeScript (`"strict": true`). Pass `npx tsc --noEmit` inside `apps/mobile` with 0 errors.
- **Editorial Studio Design Tokens (Section 9.1 of `docs/APP_SPEC.md`):**
  - **Warm Paper (Light):** Canvas `#F8F6F1`, Surface `#FFFFFF`, Primary Ink `#18181B`, Muted Ink `#6B6D76`, Brand Accent `#C85A32`, Active Line Fill `#F2E8DF`.
  - **Night Ink (Dark):** Canvas `#111214`, Surface `#1B1D21`, Primary Ink `#F4F4F5`, Muted Ink `#8E919B`, Brand Accent `#E07148`, Active Line Fill `#27221E`.
  - **Character Accents:** Slate Blue `#4A6FA5`, Sage `#4F7D63`, Ochre `#B38336`, Plum `#7D5A82`, Teal `#3D7A80`, Clay `#A65D4F` (+15% lightness in Dark Mode).
- **Typography:**
  - UI Chrome: `SF Pro` / `PingFang HK` (iOS), `Roboto` / `Noto Sans CJK HK` (Android).
  - Synced Reading Canvas: `New York` / `Literata` + `Songti TC` / `Noto Serif HK` (toggleable to Sans), `18–19 pt`, `1.75×` line-height.
- **Navigation Shell:** 3 floating bottom tabs (`Voices`, `Studio`, `Library`) with persistent docked Mini-Player directly above the tab bar whenever a book is active.
- **Synced Player Performance:** Use `@shopify/flash-list` and `useProgress(0.2)` binary search against `ch_{n}_sync.json`, scrolling smoothly to `viewPosition: 0.35`. Pause auto-scroll on manual drag and show floating `↓ Sync to audio` pill. Tap seeks (`start_ms / 1000`); long-press (500 ms + haptic) opens `Fix This Line`.
- **Realtime & Typed API:** Consume generated TypeScript types from `shared/schemas/openapi.json` and subscribe to Supabase Realtime on `books`, `chapters`, and `voices`.
