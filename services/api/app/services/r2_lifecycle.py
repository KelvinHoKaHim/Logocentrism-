"""Cloudflare R2 lifecycle policy builder, verifier, and S3 API applier (T7.3)."""

from __future__ import annotations

from typing import Any

_PERMANENT_PREFIXES = ("books/", "voices/", "clips/")


def build_r2_lifecycle_configuration(
    *,
    temp_upload_expiry_days: int = 7,
    abort_multipart_days: int = 1,
) -> dict[str, Any]:
    """Return S3/R2-compatible LifecycleConfiguration expiring only temp uploads."""
    if not (1 <= temp_upload_expiry_days <= 30):
        raise ValueError("temp_upload_expiry_days must be between 1 and 30.")
    if not (1 <= abort_multipart_days <= 7):
        raise ValueError("abort_multipart_days must be between 1 and 7.")

    return {
        "Rules": [
            {
                "ID": "expire-temp-uploads",
                "Status": "Enabled",
                "Filter": {"Prefix": "uploads/"},
                "Expiration": {"Days": temp_upload_expiry_days},
                "AbortIncompleteMultipartUpload": {
                    "DaysAfterInitiation": abort_multipart_days,
                },
            },
            {
                "ID": "abort-incomplete-multipart-global",
                "Status": "Enabled",
                "Filter": {"Prefix": ""},
                "AbortIncompleteMultipartUpload": {
                    "DaysAfterInitiation": abort_multipart_days,
                },
            },
        ]
    }


def _rule_prefix(rule: dict[str, Any]) -> str:
    flt = rule.get("Filter")
    if isinstance(flt, dict):
        return str(flt.get("Prefix", ""))
    return str(rule.get("Prefix", ""))


def verify_r2_lifecycle_rules(config: dict[str, Any]) -> bool:
    """Verify uploads/ expires in 1..30 days, multipart aborts, and permanent data stays safe."""
    rules = config.get("Rules")
    if not isinstance(rules, list) or not rules:
        return False

    has_upload_expiry = False
    has_multipart_abort = False

    for rule in rules:
        if not isinstance(rule, dict) or rule.get("Status") != "Enabled":
            continue
        prefix = _rule_prefix(rule)
        expiration = rule.get("Expiration")
        multipart = rule.get("AbortIncompleteMultipartUpload")

        if isinstance(expiration, dict) and "Days" in expiration:
            days = int(expiration["Days"])
            # Reject rules that expire permanent object prefixes or the entire bucket
            if prefix == "" or any(
                prefix.startswith(perm) or perm.startswith(prefix) for perm in _PERMANENT_PREFIXES
            ):
                return False
            if prefix.startswith("uploads/") and 1 <= days <= 30:
                has_upload_expiry = True

        if isinstance(multipart, dict) and "DaysAfterInitiation" in multipart:
            abort_days = int(multipart["DaysAfterInitiation"])
            if 1 <= abort_days <= 7 and prefix in ("", "uploads/"):
                has_multipart_abort = True

    return has_upload_expiry and has_multipart_abort


def apply_r2_lifecycle_rules(
    s3_client: Any,
    bucket_name: str,
    *,
    temp_upload_expiry_days: int = 7,
    abort_multipart_days: int = 1,
) -> dict[str, Any]:
    """Apply lifecycle configuration to R2 bucket and read back to verify."""
    desired = build_r2_lifecycle_configuration(
        temp_upload_expiry_days=temp_upload_expiry_days,
        abort_multipart_days=abort_multipart_days,
    )
    s3_client.put_bucket_lifecycle_configuration(
        Bucket=bucket_name,
        LifecycleConfiguration=desired,
    )
    applied: dict[str, Any] = s3_client.get_bucket_lifecycle_configuration(Bucket=bucket_name)
    if not verify_r2_lifecycle_rules(applied):
        raise RuntimeError(
            f"R2 bucket {bucket_name!r} lifecycle verification failed after apply: {applied}"
        )
    return applied


def build_r2_cors_configuration() -> dict[str, Any]:
    """Return S3/R2-compatible CORS rules allowing web audio streaming and direct uploads."""
    return {
        "CORSRules": [
            {
                "AllowedOrigins": ["*"],
                "AllowedMethods": ["GET", "HEAD", "PUT"],
                "AllowedHeaders": ["*"],
                "ExposeHeaders": ["ETag", "Content-Length", "Content-Range", "Accept-Ranges"],
                "MaxAgeSeconds": 3600,
            }
        ]
    }


def apply_r2_cors_rules(s3_client: Any, bucket_name: str) -> dict[str, Any]:
    """Apply CORS configuration to R2 bucket and read back to verify."""
    desired = build_r2_cors_configuration()
    s3_client.put_bucket_cors(Bucket=bucket_name, CORSConfiguration=desired)
    applied: dict[str, Any] = s3_client.get_bucket_cors(Bucket=bucket_name)
    return applied
