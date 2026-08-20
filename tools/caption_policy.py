#!/usr/bin/env python3
"""Account-specific caption rules applied before manifests are hashed."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable


REPO_ROOT = Path(__file__).resolve().parents[1]
HASHTAG_RE = re.compile(r"^#[A-Za-z0-9_]+$")
TRAILING_HASHTAGS_RE = re.compile(
    r"^(?P<body>.*?)(?:\s+|^)(?P<tags>#[A-Za-z0-9_]+(?:\s+#[A-Za-z0-9_]+)*)\s*$",
    re.DOTALL,
)


class CaptionPolicyError(ValueError):
    """Raised when an account caption policy is malformed."""


def infer_account(path: Path) -> str | None:
    parts = path.resolve().parts
    for index, part in enumerate(parts[:-1]):
        if part == "accounts" and index + 1 < len(parts):
            return parts[index + 1]
    return None


def canonical_hashtags(values: Iterable[str]) -> list[str]:
    if isinstance(values, (str, bytes)):
        raise CaptionPolicyError("caption_hashtags must be a JSON array of hashtag strings")
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if not isinstance(raw, str):
            raise CaptionPolicyError("caption_hashtags must contain only strings")
        tag = raw.strip()
        if not HASHTAG_RE.fullmatch(tag):
            raise CaptionPolicyError(f"Invalid caption hashtag: {raw!r}")
        key = tag.casefold()
        if key not in seen:
            seen.add(key)
            result.append(tag)
    return result


def load_account_caption_policy(account: str | None, repo_root: Path = REPO_ROOT) -> dict[str, object]:
    if not account:
        return {"hashtags": [], "hashtag_mode": "append", "required": False, "forbidden_phrases": []}
    config_path = repo_root / "workspace" / "accounts" / account / "ops" / "content-loop.json"
    if not config_path.is_file():
        return {"hashtags": [], "hashtag_mode": "append", "required": False, "forbidden_phrases": []}
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CaptionPolicyError(f"Cannot read caption policy from {config_path}: {exc}") from exc
    if not isinstance(config, dict):
        raise CaptionPolicyError(f"Caption policy config must be a JSON object: {config_path}")
    values = config.get("caption_hashtags", [])
    if values is None:
        values = []
    if not isinstance(values, list):
        raise CaptionPolicyError("caption_hashtags must be a JSON array of hashtag strings")
    required = config.get("caption_required", False)
    if not isinstance(required, bool):
        raise CaptionPolicyError("caption_required must be true or false")
    hashtag_mode = config.get("caption_hashtag_mode", "append")
    if hashtag_mode not in {"append", "replace"}:
        raise CaptionPolicyError("caption_hashtag_mode must be 'append' or 'replace'")
    forbidden_phrases = config.get("caption_forbidden_phrases", [])
    if not isinstance(forbidden_phrases, list) or any(
        not isinstance(value, str) or not value.strip() for value in forbidden_phrases
    ):
        raise CaptionPolicyError("caption_forbidden_phrases must be an array of non-empty strings")
    return {
        "hashtags": canonical_hashtags(values),
        "hashtag_mode": hashtag_mode,
        "required": required,
        "forbidden_phrases": [value.strip() for value in forbidden_phrases],
    }


def load_account_hashtags(account: str | None, repo_root: Path = REPO_ROOT) -> list[str]:
    return list(load_account_caption_policy(account, repo_root=repo_root)["hashtags"])


def append_hashtags(caption: str, hashtags: Iterable[str]) -> str:
    if not isinstance(caption, str):
        raise CaptionPolicyError("caption must be a string")
    required = canonical_hashtags(hashtags)
    if not required:
        return caption

    body = caption.strip()
    trailing = TRAILING_HASHTAGS_RE.fullmatch(body)
    if trailing:
        body = trailing.group("body").rstrip()
        required_keys = {tag.casefold() for tag in required}
        unrelated = [
            tag for tag in trailing.group("tags").split()
            if tag.casefold() not in required_keys
        ]
        if unrelated:
            unrelated_block = " ".join(unrelated)
            body = f"{body}\n\n{unrelated_block}" if body else unrelated_block

    suffix = " ".join(required)
    return f"{body}\n\n{suffix}" if body else suffix


def replace_trailing_hashtags(caption: str, hashtags: Iterable[str]) -> str:
    """Replace every trailing hashtag-only block with one locked block."""
    if not isinstance(caption, str):
        raise CaptionPolicyError("caption must be a string")
    body = caption_without_trailing_hashtag_blocks(caption)
    required = canonical_hashtags(hashtags)
    suffix = " ".join(required)
    if not suffix:
        return body
    return f"{body}\n\n{suffix}" if body else suffix


def caption_without_trailing_hashtag_blocks(caption: str) -> str:
    """Return the substantive caption body before trailing hashtag-only lines."""
    if not isinstance(caption, str):
        raise CaptionPolicyError("caption must be a string")
    lines = caption.strip().splitlines()
    while lines:
        while lines and not lines[-1].strip():
            lines.pop()
        if not lines:
            break
        tokens = lines[-1].split()
        if tokens and all(HASHTAG_RE.fullmatch(token) for token in tokens):
            lines.pop()
            continue
        break
    return "\n".join(lines).rstrip()


def apply_account_policy(caption: str, output_path: Path, repo_root: Path = REPO_ROOT) -> str:
    account = infer_account(output_path)
    policy = load_account_caption_policy(account, repo_root=repo_root)
    if policy["required"] and not caption_without_trailing_hashtag_blocks(caption):
        raise CaptionPolicyError(f"{account} requires a substantive caption before hashtags")
    folded_caption = caption.casefold()
    for phrase in policy["forbidden_phrases"]:
        if phrase.casefold() in folded_caption:
            raise CaptionPolicyError(f"{account} captions may not contain: {phrase!r}")
    if policy["hashtag_mode"] == "replace":
        return replace_trailing_hashtags(caption, policy["hashtags"])
    return append_hashtags(caption, policy["hashtags"])


def write_account_caption(caption: str, output_path: Path, repo_root: Path = REPO_ROOT) -> str:
    """Apply the owning account's policy, then write the exact post-ready copy."""
    final_caption = apply_account_policy(caption, output_path, repo_root=repo_root)
    output_path.write_text(final_caption, encoding="utf-8")
    return final_caption
