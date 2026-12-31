"""Bake public VoxCPM 2 weights (including tokenizer files) into the VoxCPM image.

Default source is the ungated Hugging Face repo `openbmb/VoxCPM2`. An optional
tarball URL can override that. No secrets are required or accepted.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

DEFAULT_HF_MODEL = "openbmb/VoxCPM2"
DEFAULT_DEST = Path("/opt/voxcpm2/weights")

REQUIRED_FILES: tuple[str, ...] = (
    "config.json",
    "audiovae.pth",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "tokenization_voxcpm2.py",
)


def find_weight_root(dest: Path) -> Path:
    """Return the directory that contains config.json (tarball may nest one folder)."""
    if (dest / "config.json").is_file():
        return dest
    matches = [path.parent for path in dest.rglob("config.json") if path.is_file()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise FileNotFoundError(f"Multiple config.json files under {dest}: {matches}")
    raise FileNotFoundError(f"No config.json under {dest}")


def flatten_into(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    root = find_weight_root(src)
    if root.resolve() == dest.resolve():
        return
    for item in root.iterdir():
        target = dest / item.name
        if item.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)


def verify_voxcpm_weights(dest: Path) -> list[str]:
    """Return missing required paths. Tokenizer files are required (not optional)."""
    missing: list[str] = []
    root = find_weight_root(dest)
    for name in REQUIRED_FILES:
        if not (root / name).is_file():
            missing.append(name)
    safetensors = list(root.glob("*.safetensors"))
    if not safetensors:
        missing.append("*.safetensors")
    return missing


def download_tarball(url: str, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "voxcpm2-weights.tgz"
        urllib.request.urlretrieve(url, archive)
        extract_dir = Path(tmp) / "extracted"
        extract_dir.mkdir()
        with tarfile.open(archive, "r:*") as tar:
            try:
                tar.extractall(extract_dir, filter="data")
            except TypeError:
                tar.extractall(extract_dir)
        flatten_into(extract_dir, dest)


def download_huggingface(repo_id: str, dest: Path) -> None:
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise RuntimeError(
            "huggingface_hub is required to bake openbmb/VoxCPM2. "
            "It is installed with nano-vllm-voxcpm in Dockerfile.voxcpm."
        ) from exc
    dest.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=repo_id, local_dir=str(dest))


def bake_weights(
    *,
    dest: Path,
    download: bool,
    url: str = "",
    hf_model: str = DEFAULT_HF_MODEL,
) -> None:
    if not download:
        print(f"Skipping VoxCPM weight bake (dest={dest}).", file=sys.stderr)
        return
    dest.mkdir(parents=True, exist_ok=True)
    if url.strip():
        print(f"Downloading VoxCPM 2 tarball from {url}", file=sys.stderr)
        download_tarball(url.strip(), dest)
    else:
        repo = hf_model.strip() or DEFAULT_HF_MODEL
        print(f"Downloading public Hugging Face weights {repo} into {dest}", file=sys.stderr)
        download_huggingface(repo, dest)
    missing = verify_voxcpm_weights(dest)
    if missing:
        raise FileNotFoundError(
            "VoxCPM 2 weight bake is incomplete (tokenizer files are required): "
            + ", ".join(missing)
        )
    print(f"Verified VoxCPM 2 weights at {find_weight_root(dest)}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument(
        "--download",
        default="false",
        help="true/false. When true, bake public HF weights or a tarball.",
    )
    parser.add_argument("--url", default="", help="Optional tarball URL. Empty uses Hugging Face.")
    parser.add_argument("--hf-model", default=DEFAULT_HF_MODEL)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args(argv)
    download = str(args.download).lower() in {"1", "true", "yes"}
    if args.verify_only:
        missing = verify_voxcpm_weights(args.dest)
        if missing:
            print("missing: " + ", ".join(missing), file=sys.stderr)
            return 1
        print(f"ok: {find_weight_root(args.dest)}")
        return 0
    bake_weights(dest=args.dest, download=download, url=args.url, hf_model=args.hf_model)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
