# Physical Device Audio QA Checklist (`T7.2`)

Build and install the Expo Dev Client on a physical iOS or Android device before checking off `T7.2` in `docs/TASKS.md`:

```bash
# Run from apps/mobile
npx eas-cli build --profile development --platform ios
npx eas-cli build --profile development --platform android
```

## Required Hardware Checks

- [ ] **30-minute locked-screen playback:** Play the demo chapter (`Harbor Lights / 維港燈影`) and a multi-chapter book with the screen locked for 30+ minutes. Verify zero audio dropouts across chapter transitions.
- [ ] **AirPods / Bluetooth controls:** Confirm play/pause, `-15s` / `+30s` skip, and next/previous chapter triggers work from AirPods and OS lock-screen media controls.
- [ ] **Phone call interruption recovery:** Place/receive a phone call during playback. Verify audio pauses cleanly on call start and resumes properly after hang-up without losing sync position.
- [ ] **Offline `.m4b` airplane-mode playback:** Export a book to `.m4b`, download it locally via `offlineManager`, enable Airplane Mode, force-quit and relaunch the app, and verify smooth playback and chapter seeking.
- [ ] **Cantonese & English typography rendering:** Open the Synced Reading Player (`Text` tab) on both iOS (`New York` / `Songti TC` / `PingFang HK`) and Android (`Literata` / `Noto Serif HK` / `Noto Sans CJK HK`). Verify `18–19 pt`, `1.75×` line-height, clean CJK punctuation, and crisp HK code-switching (中英夾雜) alignment in both Warm Paper (Light) and Night Ink (Dark) modes.
- [ ] **Long-press line regeneration & haptics:** Long-press (500 ms) a line during playback, verify haptic feedback fires, trigger `Re-render Line (~3s)`, and confirm downstream sync timestamps stay locked with zero drift.
