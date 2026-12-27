# TTS Worker (RunPod Serverless — GPT-SoVITS v2Pro)

Stateless GPU worker for per-line speech synthesis using GPT-SoVITS v2Pro.

- Base weights are baked into the container image (FlashBoot-safe).
- Custom `.ckpt` / `.pth` weights and emotion reference WAVs are pulled dynamically from Cloudflare R2 and cached ephemerally on local worker disk.
- No permanent user files or state are stored in the container.

Full Dockerfile and RunPod handler implementation are scheduled in task `T6.1`.
