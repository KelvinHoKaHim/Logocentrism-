"""Unit tests for public VoxCPM 2 weight bake / tokenizer verification."""

from __future__ import annotations

from pathlib import Path

from download_voxcpm_weights import (
    bake_weights,
    flatten_into,
    verify_voxcpm_weights,
)


def _write_complete_weights(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "config.json").write_text("{}", encoding="utf-8")
    (dest / "audiovae.pth").write_bytes(b"vae")
    (dest / "model.safetensors").write_bytes(b"weights")
    (dest / "tokenizer.json").write_text("{}", encoding="utf-8")
    (dest / "tokenizer_config.json").write_text("{}", encoding="utf-8")
    (dest / "special_tokens_map.json").write_text("{}", encoding="utf-8")
    (dest / "tokenization_voxcpm2.py").write_text("# tokenizer\n", encoding="utf-8")


def test_verify_requires_tokenizer_files(tmp_path: Path) -> None:
    dest = tmp_path / "weights"
    dest.mkdir()
    (dest / "config.json").write_text("{}", encoding="utf-8")
    (dest / "audiovae.pth").write_bytes(b"vae")
    (dest / "model.safetensors").write_bytes(b"weights")
    missing = verify_voxcpm_weights(dest)
    assert "tokenizer.json" in missing
    assert "tokenization_voxcpm2.py" in missing
    _write_complete_weights(dest)
    assert verify_voxcpm_weights(dest) == []


def test_flatten_nested_tarball_layout(tmp_path: Path) -> None:
    nested = tmp_path / "extract" / "VoxCPM2"
    _write_complete_weights(nested)
    dest = tmp_path / "opt" / "weights"
    flatten_into(tmp_path / "extract", dest)
    assert verify_voxcpm_weights(dest) == []
    assert (dest / "config.json").is_file()


def test_bake_weights_skipped_when_download_false(tmp_path: Path) -> None:
    dest = tmp_path / "empty"
    dest.mkdir()
    bake_weights(dest=dest, download=False)
    assert not (dest / "config.json").is_file()
