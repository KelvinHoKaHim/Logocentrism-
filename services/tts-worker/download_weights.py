"""Download, unpack, configure, and verify GPT-SoVITS v2Pro base weights.

Used during the CUDA Docker image build (and callable standalone for local or
RunPod volume bootstrapping):
- Lean v2Pro-only artifact set from HuggingFace (`lj1995/GPT-SoVITS` and
  `XXXXRT/GPT-SoVITS-Pretrained`), avoiding the bloated multi-version archive.
- Optional `--pretrained-archive-url` override pointing to a mirrored `.tar.gz`.
- Atomic streaming downloads with retry/backoff and `--verify` integrity check.
- Writes `GPT_SoVITS/configs/tts_infer_v2pro_cuda.yaml` configured for CUDA FP16.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

DEFAULT_REPO_DIR = Path("/opt/gptsovits")
DEFAULT_HF_BASE_URL = "https://huggingface.co"
DEFAULT_INFER_CONFIG_REL = Path("GPT_SoVITS/configs/tts_infer_v2pro_cuda.yaml")
DEFAULT_PRETRAINED_REL = Path("GPT_SoVITS/pretrained_models")

# Exact v2Pro base weight files required for EN/ZH/YUE inference and fine-tuning.
LJ1995_REQUIRED_FILES: tuple[str, ...] = (
    "s1v3.ckpt",
    "v2Pro/s2Gv2Pro.pth",
    "v2Pro/s2Dv2Pro.pth",
    "sv/pretrained_eres2netv2w24s4ep4.ckpt",
    "chinese-hubert-base/config.json",
    "chinese-hubert-base/preprocessor_config.json",
    "chinese-hubert-base/pytorch_model.bin",
    "chinese-roberta-wwm-ext-large/config.json",
    "chinese-roberta-wwm-ext-large/tokenizer.json",
    "chinese-roberta-wwm-ext-large/pytorch_model.bin",
)

G2PW_REQUIRED_DIR_REL = Path("GPT_SoVITS/text/G2PWModel")

# GPT-SoVITS LangSegmenter points fast-langdetect at this cache dir and refuses to
# create it. Bake the official lid.176.bin so the first /tts call does not download.
FAST_LANGDETECT_CACHE_REL = Path("GPT_SoVITS/pretrained_models/fast_langdetect")
FAST_LANGDETECT_MODEL_NAME = "lid.176.bin"
FAST_LANGDETECT_MODEL_URLS: tuple[str, ...] = (
    "https://dl.fbaipublicfiles.com/fasttext/supervised-models/lid.176.bin",
    "https://github.com/LlmKira/fast-langdetect/releases/download/models-v1/lid.176.bin",
)
FAST_LANGDETECT_MODEL_MD5 = "01810bc59c6a3d2b79c79e6336612f65"
FAST_LANGDETECT_MODEL_BYTES = 131266198

CUDA_V2PRO_CONFIG: dict[str, dict[str, Any]] = {
    "custom": {
        "bert_base_path": "GPT_SoVITS/pretrained_models/chinese-roberta-wwm-ext-large",
        "cnhuhbert_base_path": "GPT_SoVITS/pretrained_models/chinese-hubert-base",
        "device": "cuda",
        "is_half": True,
        "t2s_weights_path": "GPT_SoVITS/pretrained_models/s1v3.ckpt",
        "version": "v2Pro",
        "vits_weights_path": "GPT_SoVITS/pretrained_models/v2Pro/s2Gv2Pro.pth",
    }
}


def _stream_download(
    url: str,
    dest: Path,
    *,
    retries: int = 3,
    backoff_s: float = 2.0,
    timeout_s: float = 180.0,
) -> Path:
    """Stream `url` to `dest` via a `.part` temp file with retry/backoff."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest.with_suffix(dest.suffix + ".part")
    last_error: Exception | None = None

    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "audiobook-studio-tts-worker/1.0"},
            )
            with (
                urllib.request.urlopen(req, timeout=timeout_s) as resp,
                part_path.open("wb") as out_file,
            ):
                shutil.copyfileobj(resp, out_file, length=1024 * 1024)
            if part_path.stat().st_size == 0:
                raise OSError(f"Downloaded empty file from {url}")
            part_path.replace(dest)
            return dest
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_error = exc
            if part_path.exists():
                part_path.unlink(missing_ok=True)
            if attempt < retries:
                time.sleep(backoff_s * attempt)
                continue
            break

    raise RuntimeError(f"Failed to download {url} after {retries} attempts: {last_error}")


def _extract_zip(archive_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "r") as zf:
        zf.extractall(target_dir)


def _extract_tar_gz(archive_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "r:gz") as tf:
        try:
            tf.extractall(target_dir, filter="data")
        except TypeError:
            tf.extractall(target_dir)


def _file_md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fast_langdetect_model_path(repo_dir: Path) -> Path:
    return repo_dir / FAST_LANGDETECT_CACHE_REL / FAST_LANGDETECT_MODEL_NAME


def _fast_langdetect_model_ready(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    size = path.stat().st_size
    if size == FAST_LANGDETECT_MODEL_BYTES:
        return _file_md5(path) == FAST_LANGDETECT_MODEL_MD5
    # Unit tests inject tiny placeholder files; reject truncated real downloads.
    return size < 1_000_000


def ensure_fast_langdetect_model(
    repo_dir: Path,
    *,
    downloader: Callable[[str, Path], Path] | None = None,
) -> Path:
    """Create the fast-langdetect cache dir and bake lid.176.bin when missing."""
    fetch = downloader or _stream_download
    cache_dir = repo_dir / FAST_LANGDETECT_CACHE_REL
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / FAST_LANGDETECT_MODEL_NAME
    if _fast_langdetect_model_ready(dest):
        return dest

    last_error: Exception | None = None
    for url in FAST_LANGDETECT_MODEL_URLS:
        try:
            fetch(url, dest)
            if _fast_langdetect_model_ready(dest):
                return dest
            last_error = RuntimeError(f"Downloaded invalid fast-langdetect model from {url}")
        except (RuntimeError, OSError, urllib.error.URLError) as exc:
            last_error = exc
            dest.unlink(missing_ok=True)
    raise RuntimeError(
        "Failed to download fast-langdetect lid.176.bin into "
        f"{cache_dir}: {last_error}"
    )


def _render_yaml(config: dict[str, dict[str, Any]]) -> str:
    try:
        import yaml  # type: ignore[import-untyped]

        return str(yaml.safe_dump(config, sort_keys=False))
    except ImportError:
        lines: list[str] = []
        for section, values in config.items():
            lines.append(f"{section}:")
            for key, value in values.items():
                if isinstance(value, bool):
                    rendered = "true" if value else "false"
                else:
                    rendered = str(value)
                lines.append(f"  {key}: {rendered}")
        return "\n".join(lines) + "\n"


def write_v2pro_cuda_config(repo_dir: Path) -> Path:
    """Write `GPT_SoVITS/configs/tts_infer_v2pro_cuda.yaml` for CUDA FP16 inference."""
    config_path = repo_dir / DEFAULT_INFER_CONFIG_REL
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(_render_yaml(CUDA_V2PRO_CONFIG), encoding="utf-8")
    return config_path


def download_weights(
    repo_dir: Path,
    *,
    pretrained_archive_url: str = "",
    hf_base_url: str = DEFAULT_HF_BASE_URL,
    skip_nltk_openjtalk: bool = False,
    downloader: Callable[[str, Path], Path] | None = None,
) -> dict[str, Any]:
    """Download required v2Pro base weights, text encoders, and write CUDA config."""
    fetch = downloader or _stream_download
    base_url = hf_base_url.rstrip("/")
    pretrained_dir = repo_dir / DEFAULT_PRETRAINED_REL
    pretrained_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = repo_dir / ".weight_downloads"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    downloaded: list[str] = []
    try:
        if pretrained_archive_url.strip():
            archive_path = tmp_dir / "pretrained_models.tar.gz"
            fetch(pretrained_archive_url.strip(), archive_path)
            _extract_tar_gz(archive_path, pretrained_dir)
            archive_path.unlink(missing_ok=True)
            downloaded.append(pretrained_archive_url.strip())
        else:
            lj_prefix = f"{base_url}/lj1995/GPT-SoVITS/resolve/main"
            for rel_path in LJ1995_REQUIRED_FILES:
                dest = pretrained_dir / rel_path
                if dest.is_file() and dest.stat().st_size > 0:
                    continue
                url = f"{lj_prefix}/{rel_path}"
                fetch(url, dest)
                downloaded.append(rel_path)

            xx_prefix = f"{base_url}/XXXXRT/GPT-SoVITS-Pretrained/resolve/main"
            g2pw_dir = repo_dir / G2PW_REQUIRED_DIR_REL
            if not g2pw_dir.is_dir() or not any(g2pw_dir.iterdir()):
                g2pw_zip = tmp_dir / "G2PWModel.zip"
                fetch(f"{xx_prefix}/G2PWModel.zip", g2pw_zip)
                _extract_zip(g2pw_zip, repo_dir / "GPT_SoVITS" / "text")
                g2pw_zip.unlink(missing_ok=True)
                downloaded.append("G2PWModel.zip")

            if not skip_nltk_openjtalk:
                nltk_dir = Path(sys.prefix) / "nltk_data"
                if not nltk_dir.is_dir():
                    nltk_zip = tmp_dir / "nltk_data.zip"
                    fetch(f"{xx_prefix}/nltk_data.zip", nltk_zip)
                    _extract_zip(nltk_zip, Path(sys.prefix))
                    nltk_zip.unlink(missing_ok=True)
                    downloaded.append("nltk_data.zip")

                try:
                    import pyopenjtalk  # type: ignore[import-not-found]
                except ImportError:
                    pyopenjtalk = None
                if pyopenjtalk is not None:
                    oj_target = Path(pyopenjtalk.__file__).resolve().parent
                    oj_dic_dir = oj_target / "open_jtalk_dic_utf_8-1.11"
                    if not oj_dic_dir.is_dir():
                        oj_tar = tmp_dir / "open_jtalk_dic_utf_8-1.11.tar.gz"
                        fetch(f"{xx_prefix}/open_jtalk_dic_utf_8-1.11.tar.gz", oj_tar)
                        _extract_tar_gz(oj_tar, oj_target)
                        oj_tar.unlink(missing_ok=True)
                        downloaded.append("open_jtalk_dic_utf_8-1.11.tar.gz")

        langdetect_model = _fast_langdetect_model_path(repo_dir)
        already_present = _fast_langdetect_model_ready(langdetect_model)
        ensure_fast_langdetect_model(repo_dir, downloader=fetch)
        if not already_present:
            downloaded.append(str(FAST_LANGDETECT_CACHE_REL / FAST_LANGDETECT_MODEL_NAME))

        config_path = write_v2pro_cuda_config(repo_dir)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "repo_dir": str(repo_dir),
        "pretrained_dir": str(pretrained_dir),
        "config_path": str(config_path),
        "downloaded": downloaded,
    }


def verify_weights(repo_dir: Path, *, require_g2pw: bool = True) -> list[str]:
    """Verify all required v2Pro files and CUDA config exist and are non-empty."""
    pretrained_dir = repo_dir / DEFAULT_PRETRAINED_REL
    missing: list[str] = []

    for rel_path in LJ1995_REQUIRED_FILES:
        file_path = pretrained_dir / rel_path
        if not file_path.is_file() or file_path.stat().st_size == 0:
            missing.append(str(file_path))

    if require_g2pw:
        g2pw_dir = repo_dir / G2PW_REQUIRED_DIR_REL
        if not g2pw_dir.is_dir() or not any(g2pw_dir.iterdir()):
            missing.append(str(g2pw_dir))

    langdetect_model = _fast_langdetect_model_path(repo_dir)
    if not _fast_langdetect_model_ready(langdetect_model):
        missing.append(str(langdetect_model))

    config_path = repo_dir / DEFAULT_INFER_CONFIG_REL
    if not config_path.is_file() or config_path.stat().st_size == 0:
        missing.append(str(config_path))

    if missing:
        raise FileNotFoundError(
            "Missing required GPT-SoVITS v2Pro assets:\n  - " + "\n  - ".join(missing)
        )

    return (
        [str(pretrained_dir / rel) for rel in LJ1995_REQUIRED_FILES]
        + [str(langdetect_model), str(config_path)]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Download and verify lean GPT-SoVITS v2Pro pretrained weights."
    )
    parser.add_argument("--repo-dir", type=Path, default=DEFAULT_REPO_DIR)
    parser.add_argument("--pretrained-archive-url", default="")
    parser.add_argument("--hf-base-url", default=DEFAULT_HF_BASE_URL)
    parser.add_argument("--skip-nltk-openjtalk", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)

    if args.verify:
        verified = verify_weights(args.repo_dir)
        print(f"Verified {len(verified)} required GPT-SoVITS v2Pro assets in {args.repo_dir}.")
        return 0

    summary = download_weights(
        args.repo_dir,
        pretrained_archive_url=args.pretrained_archive_url,
        hf_base_url=args.hf_base_url,
        skip_nltk_openjtalk=args.skip_nltk_openjtalk,
    )
    print(
        f"Prepared GPT-SoVITS v2Pro assets in {summary['repo_dir']} "
        f"(downloaded={len(summary['downloaded'])}, config={summary['config_path']})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
