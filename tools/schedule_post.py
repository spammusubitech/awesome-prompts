#!/usr/bin/env python3
"""Upload media and create guarded Postiz drafts, schedules, or posts.

Dry-run is the default and is fully offline.  Network writes other than a
Postiz-only draft require both ``--live`` and an approved content manifest
whose asset paths, byte sizes, and SHA-256 digests match ``--media`` exactly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import _common as c
from postiz_client import DEFAULT_BASE_URL, PostizAPIError, PostizClient


REPO_ROOT = Path(__file__).resolve().parents[1]
PLATFORM_DRAFT_MODES = {"platform-draft", "platform-draft-schedule"}
SCHEDULED_MODES = {"schedule", "platform-draft-schedule"}
GATED_MODES = PLATFORM_DRAFT_MODES | {"schedule", "now"}
INSTAGRAM_PLATFORMS = {"instagram", "instagram-standalone"}


class InputError(ValueError):
    def __init__(self, message: str, code: str = "bad_input", **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        c.fail(message, code="bad_usage", exit_code=2)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_asset_path(path: Path) -> str:
    resolved = path.expanduser().resolve()
    try:
        return resolved.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(resolved)


def media_records(media: list[str]) -> list[dict[str, Any]]:
    records = []
    for raw in media:
        path = Path(raw).expanduser()
        if not path.is_file():
            raise InputError(f"Media not found: {raw}", code="not_found", path=raw)
        records.append(
            {
                "path": canonical_asset_path(path),
                "sha256": sha256_file(path),
                "bytes": path.stat().st_size,
                "local_path": str(path.resolve()),
            }
        )
    return records


def parse_utc(value: str, *, label: str = "datetime") -> str:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise InputError(f"{label} must be a valid ISO-8601 datetime.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InputError(f"{label} must include a timezone offset (or Z).")
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def payload_date(mode: str, when: str | None) -> str:
    if mode in SCHEDULED_MODES and not when:
        raise InputError(f"--mode {mode} requires timezone-aware --when.")
    if when:
        return parse_utc(when, label="--when")
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def validate_approval_manifest(
    manifest_path: str,
    records: list[dict[str, Any]],
    content_id: str | None = None,
    caption: str = "",
) -> dict[str, Any]:
    path = Path(manifest_path).expanduser()
    if not path.is_file():
        raise InputError(f"Approval manifest not found: {manifest_path}", code="not_found")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"Approval manifest is not valid JSON: {exc}", code="approval_invalid") from exc
    if not isinstance(manifest, dict) or manifest.get("status") != "approved":
        raise InputError("Approval manifest status must be 'approved'.", code="approval_required")
    approval = manifest.get("approval")
    bundle_hash = manifest.get("asset_bundle_sha256")
    if not isinstance(approval, dict) or not bundle_hash:
        raise InputError("Approval manifest is missing approval metadata or asset bundle hash.", code="approval_invalid")
    if approval.get("asset_bundle_sha256") != bundle_hash:
        raise InputError("Approval does not bind to the manifest asset bundle.", code="approval_invalid")
    if manifest.get("content_id") and approval.get("content_id") not in (None, manifest["content_id"]):
        raise InputError("Approval does not bind to the manifest content ID.", code="approval_invalid")
    if manifest.get("caption_sha256") and approval.get("caption_sha256") != manifest["caption_sha256"]:
        raise InputError("Approval does not bind to the manifest caption.", code="approval_invalid")
    if manifest.get("typography_sha256") and approval.get("typography_sha256") != manifest["typography_sha256"]:
        raise InputError("Approval does not bind to the manifest typography.", code="approval_invalid")
    typography = manifest.get("typography")
    if isinstance(typography, dict) and typography.get("font_family") != "TikTok Sans":
        raise InputError("Approved carousel typography must use TikTok Sans.", code="approval_invalid")

    assets = manifest.get("assets")
    if not isinstance(assets, list):
        raise InputError("Approval manifest assets must be a list.", code="approval_invalid")
    expected = []
    for item in assets:
        if not isinstance(item, dict) or not all(k in item for k in ("path", "sha256", "bytes")):
            raise InputError("Every approved asset needs path, sha256, and bytes.", code="approval_invalid")
        expected.append({"path": str(item["path"]), "sha256": str(item["sha256"]), "bytes": item["bytes"]})

    actual = [{k: item[k] for k in ("path", "sha256", "bytes")} for item in records]
    if expected != actual:
        raise InputError(
            "Supplied media does not exactly match the approved asset list.",
            code="asset_mismatch",
            expected=expected,
            actual=actual,
        )
    basis = "\n".join(f"{item['path']}\0{item['sha256']}" for item in expected)
    computed_bundle = hashlib.sha256(basis.encode("utf-8")).hexdigest()
    if computed_bundle != bundle_hash:
        raise InputError("Manifest asset bundle SHA-256 is invalid.", code="approval_invalid")
    if content_id and manifest.get("content_id") and content_id != manifest["content_id"]:
        raise InputError("--content-id does not match the approval manifest.", code="approval_invalid")
    if manifest.get("caption_sha256"):
        actual_caption_hash = hashlib.sha256(caption.strip().encode("utf-8")).hexdigest()
        if manifest["caption_sha256"] != actual_caption_hash:
            raise InputError("Caption does not match the approved caption SHA-256.", code="caption_mismatch")
    return manifest


def normalize_integrations(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, dict):
        data = data.get("integrations", data.get("data", []))
    if not isinstance(data, list):
        return []
    return [
        {
            "id": item.get("id"),
            "name": item.get("name"),
            "platform": item.get("identifier") or item.get("providerIdentifier") or item.get("platform"),
            "profile": item.get("profile"),
            "disabled": bool(item.get("disabled", False)),
        }
        for item in data
        if isinstance(item, dict)
    ]


def platform_overrides(channel_ids: list[str], specs: list[str]) -> dict[str, str]:
    mapped: dict[str, str] = {}
    positional: list[str] = []
    for spec in specs:
        if "=" in spec:
            channel, platform = spec.split("=", 1)
            mapped[channel] = platform
        else:
            positional.append(spec)
    if len(positional) == 1:
        for channel in channel_ids:
            mapped.setdefault(channel, positional[0])
    elif positional:
        if len(positional) != len(channel_ids):
            raise InputError("Repeat --platform once per --channel-id, or provide one platform for all channels.")
        for channel, platform in zip(channel_ids, positional):
            mapped.setdefault(channel, platform)
    return {key: value.lower().replace("_", "-") for key, value in mapped.items()}


def provider_settings(platform: str, mode: str, args: argparse.Namespace) -> dict[str, Any]:
    if platform == "tiktok":
        return {
            "__type": "tiktok",
            "title": args.tiktok_title,
            "privacy_level": args.privacy_level,
            "duet": args.duet,
            "stitch": args.stitch,
            "comment": not args.no_comments,
            "autoAddMusic": args.auto_add_music,
            "brand_content_toggle": args.brand_content,
            "brand_organic_toggle": args.brand_organic,
            "video_made_with_ai": True,
            "content_posting_method": "UPLOAD" if mode in PLATFORM_DRAFT_MODES else "DIRECT_POST",
        }
    if platform in INSTAGRAM_PLATFORMS:
        return {
            "__type": platform,
            "post_type": args.instagram_post_type,
            "is_trial_reel": args.trial_reel,
            "collaborators": [{"label": value} for value in args.collaborator],
        }
    return {"__type": platform}


def build_payload(
    mode: str,
    date: str,
    caption: str,
    images: list[dict[str, str]],
    channels: list[dict[str, Any]],
    args: argparse.Namespace,
) -> dict[str, Any]:
    if mode in PLATFORM_DRAFT_MODES and any(ch["platform"] != "tiktok" for ch in channels):
        raise InputError(f"--mode {mode} is supported only for TikTok integrations.")
    post_type = "schedule" if mode == "platform-draft-schedule" else "now" if mode == "platform-draft" else mode
    return {
        "type": post_type,
        "date": date,
        "shortLink": False,
        "tags": [],
        "posts": [
            {
                "integration": {"id": channel["id"]},
                "value": [{"content": caption, "image": images}],
                "settings": provider_settings(channel["platform"], mode, args),
            }
            for channel in channels
        ],
    }


def read_ledger(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def append_ledger(path: Path, event: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def idempotency_key(
    content_id: str,
    mode: str,
    date: str,
    channels: list[str],
    caption: str,
    records: list[dict[str, Any]],
    delivery_settings: list[dict[str, Any]] | None = None,
) -> str:
    basis = {
        "content_id": content_id,
        "mode": mode,
        "date": date if mode in SCHEDULED_MODES else None,
        "channels": channels,
        "caption_sha256": hashlib.sha256(caption.encode("utf-8")).hexdigest(),
        "assets": [{"path": item["path"], "sha256": item["sha256"]} for item in records],
        "delivery_settings": delivery_settings or [],
    }
    return hashlib.sha256(json.dumps(basis, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def client_from_env() -> PostizClient:
    requests = c.require("requests")
    key = c.env("POSTIZ_API_KEY")
    base = os.environ.get("POSTIZ_BASE_URL", DEFAULT_BASE_URL)
    return PostizClient(requests, key, base)


def parser() -> argparse.ArgumentParser:
    p = JsonArgumentParser(description="Upload media and create a guarded Postiz post.")
    p.add_argument("--list-integrations", "--list-channels", action="store_true")
    p.add_argument("--list-posts", action="store_true")
    p.add_argument("--delete-post", help="Delete one Postiz post/group by ID; dry-run unless --live is supplied.")
    p.add_argument("--start", help="Timezone-aware list window start.")
    p.add_argument("--end", help="Timezone-aware list window end.")
    p.add_argument("--customer")
    p.add_argument("--channel-id", action="append", default=[])
    p.add_argument("--platform", action="append", default=[], help="Platform, or CHANNEL_ID=platform; defaults to TikTok in dry-run.")
    p.add_argument(
        "--mode",
        choices=("draft", "platform-draft", "platform-draft-schedule", "schedule", "now"),
        default="draft",
    )
    p.add_argument("--when", help="Timezone-aware ISO datetime; required for schedule mode.")
    caption = p.add_mutually_exclusive_group()
    caption.add_argument("--caption", default="")
    caption.add_argument("--caption-file", help="Read the caption from a UTF-8 text file.")
    p.add_argument("--media", action="append", default=[])
    p.add_argument("--approval-manifest", "--content-manifest", dest="approval_manifest")
    p.add_argument("--content-id")
    p.add_argument("--ledger", help="Optional append-only JSONL delivery ledger.")
    p.add_argument("--allow-content-id-reuse", action="store_true")
    p.add_argument("--allow-uncertain-retry", action="store_true", help="Explicitly retry after an ambiguous prior create request.")
    p.add_argument("--tiktok-title", default="")
    p.add_argument("--privacy-level", default="PUBLIC_TO_EVERYONE", choices=("PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY"))
    p.add_argument("--duet", action="store_true")
    p.add_argument("--stitch", action="store_true")
    p.add_argument("--no-comments", action="store_true")
    p.add_argument("--auto-add-music", choices=("yes", "no"), default="yes")
    p.add_argument("--brand-content", action="store_true")
    p.add_argument("--brand-organic", action="store_true")
    p.add_argument("--instagram-post-type", choices=("post", "story"), default="post")
    p.add_argument("--trial-reel", action="store_true")
    p.add_argument("--collaborator", action="append", default=[])
    p.add_argument("--as-draft", action="store_true", help=argparse.SUPPRESS)
    live = p.add_mutually_exclusive_group()
    live.add_argument("--live", action="store_true")
    live.add_argument("--dry-run", dest="live", action="store_false")
    p.set_defaults(live=False)
    return p


def run(args: argparse.Namespace) -> dict[str, Any]:
    if args.as_draft:
        args.mode = "draft"
    if args.list_integrations:
        integrations = normalize_integrations(client_from_env().list_integrations())
        return {"integrations": integrations, "channels": integrations}
    if args.list_posts:
        if not args.start or not args.end:
            raise InputError("--list-posts requires timezone-aware --start and --end.")
        posts = client_from_env().list_posts(start_date=parse_utc(args.start, label="--start"), end_date=parse_utc(args.end, label="--end"), customer=args.customer)
        return {"posts": posts.get("posts", []) if isinstance(posts, dict) else posts}
    if args.delete_post:
        post_id = str(args.delete_post).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", post_id):
            raise InputError("--delete-post must be a safe Postiz post ID.")
        if not args.live:
            return {
                "dry_run": True,
                "would_delete": post_id,
                "content_id": args.content_id or None,
            }
        client = client_from_env()
        ledger_path = Path(args.ledger).expanduser() if args.ledger else None
        event_base = {
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "content_id": args.content_id or None,
            "post_id": post_id,
        }
        if ledger_path:
            append_ledger(ledger_path, {**event_base, "event": "delete_attempt"})
        try:
            response = client.delete_post(post_id)
        except PostizAPIError as exc:
            if ledger_path:
                append_ledger(
                    ledger_path,
                    {
                        **event_base,
                        "event": "delete_failed",
                        "uncertain": exc.status is None or exc.status >= 500,
                        "api": exc.as_dict(),
                    },
                )
            raise
        if ledger_path:
            append_ledger(ledger_path, {**event_base, "event": "delete_succeeded", "response": response})
        return {
            "dry_run": False,
            "deleted": True,
            "post_id": post_id,
            "content_id": args.content_id or None,
            "response": response,
            "ledger": str(ledger_path) if ledger_path else None,
        }
    if not args.channel_id:
        raise InputError("Need at least one --channel-id.")
    if args.caption_file:
        if args.caption:
            raise InputError("Use either --caption or --caption-file, not both.")
        try:
            args.caption = Path(args.caption_file).expanduser().read_text(encoding="utf-8")
        except OSError as exc:
            raise InputError(f"Could not read caption file: {exc}", code="not_found") from exc

    date = payload_date(args.mode, args.when)
    records = media_records(args.media)
    manifest = None
    if args.mode in GATED_MODES:
        if not args.approval_manifest and args.live:
            raise InputError(
                f"Live {args.mode} requires --approval-manifest after visual review.",
                code="approval_required",
            )
        if args.approval_manifest:
            # Validate during dry-run too, so the final --live invocation cannot
            # be the first time an approval/caption mismatch is discovered.
            manifest = validate_approval_manifest(
                args.approval_manifest, records, args.content_id, args.caption
            )

    overrides = platform_overrides(args.channel_id, args.platform)
    if not args.live:
        channels = [{"id": channel, "platform": overrides.get(channel, "tiktok")} for channel in args.channel_id]
        images = [{"id": f"DRY_RUN:{item['sha256']}", "path": f"LOCAL_UPLOAD:{item['path']}"} for item in records]
        payload = build_payload(args.mode, date, args.caption, images, channels, args)
        content_id = args.content_id or (manifest or {}).get("content_id") or f"content-{hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]}"
        return {
            "dry_run": True,
            "mode": args.mode,
            "content_id": content_id,
            "ai_disclosure": {"required": True, "native_tiktok_flag": True},
            "would_upload": [{k: item[k] for k in ("path", "sha256", "bytes")} for item in records],
            "would_post": payload,
            "approval_required_for_live": args.mode in GATED_MODES,
        }

    client = client_from_env()
    available = {item["id"]: item for item in normalize_integrations(client.list_integrations())}
    channels = []
    for channel_id in args.channel_id:
        item = available.get(channel_id)
        if not item:
            raise InputError(f"Postiz integration not found: {channel_id}", code="integration_not_found")
        if item["disabled"]:
            raise InputError(f"Postiz integration is disabled: {channel_id}", code="integration_disabled")
        platform = item["platform"]
        if overrides.get(channel_id) and overrides[channel_id] != platform:
            raise InputError(f"--platform for {channel_id} does not match Postiz ({platform}).")
        channels.append({**item, "platform": platform})
    if args.mode in PLATFORM_DRAFT_MODES and any(item["platform"] != "tiktok" for item in channels):
        raise InputError(f"--mode {args.mode} is supported only for TikTok integrations.")

    content_id = args.content_id or (manifest or {}).get("content_id")
    if not content_id:
        identity = json.dumps([args.mode, args.channel_id, args.caption, [(r["path"], r["sha256"]) for r in records]], sort_keys=True)
        content_id = f"content-{hashlib.sha256(identity.encode()).hexdigest()[:16]}"
    delivery_settings = [
        provider_settings(channel["platform"], args.mode, args) for channel in channels
    ]
    idem = idempotency_key(
        content_id,
        args.mode,
        date,
        args.channel_id,
        args.caption,
        records,
        delivery_settings,
    )
    ledger_path = Path(args.ledger).expanduser() if args.ledger else None
    if ledger_path:
        events = read_ledger(ledger_path)
        matching = [event for event in events if event.get("idempotency_key") == idem]
        prior = next((event for event in reversed(matching) if event.get("event") == "create_succeeded"), None)
        if prior:
            return {"dry_run": False, "created": False, "reconciled": True, "duplicate_prevented": True, "content_id": content_id, "idempotency_key": idem, "response": prior.get("response"), "ledger": str(ledger_path)}
        if matching and not args.allow_uncertain_retry:
            last = matching[-1]
            if last.get("event") == "create_attempt" or (last.get("event") == "create_failed" and last.get("uncertain")):
                raise InputError(
                    "A prior create request has an uncertain outcome; reconcile it in Postiz before retrying, or explicitly pass --allow-uncertain-retry.",
                    code="idempotency_uncertain",
                )
        last_delivery_event = next(
            (
                event
                for event in reversed(events)
                if event.get("content_id") == content_id
                and event.get("event") in {"create_succeeded", "delete_succeeded"}
            ),
            None,
        )
        if (
            last_delivery_event
            and last_delivery_event.get("event") == "create_succeeded"
            and not args.allow_content_id_reuse
        ):
            raise InputError("This content ID already has a different successful delivery.", code="content_id_conflict")

    uploads = [client.upload_file(item["local_path"]) for item in records]
    payload = build_payload(args.mode, date, args.caption, uploads, channels, args)
    event_base = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "content_id": content_id,
        "idempotency_key": idem,
        "mode": args.mode,
        "date": date,
        "channel_ids": args.channel_id,
        "ai_disclosure": True,
    }
    if ledger_path:
        append_ledger(ledger_path, {**event_base, "event": "create_attempt"})
    try:
        response = client.create_post(payload)
    except PostizAPIError as exc:
        if ledger_path:
            append_ledger(ledger_path, {**event_base, "event": "create_failed", "uncertain": exc.status is None or exc.status >= 500, "api": exc.as_dict()})
        raise
    if ledger_path:
        append_ledger(ledger_path, {**event_base, "event": "create_succeeded", "response": response})
    return {
        "dry_run": False,
        "created": True,
        "mode": args.mode,
        "content_id": content_id,
        "idempotency_key": idem,
        "uploads": uploads,
        "ai_disclosure": {"required": True, "native_tiktok_flag": True},
        "response": response,
        "ledger": str(ledger_path) if ledger_path else None,
    }


def main() -> None:
    c.set_tool("schedule_post")
    args = parser().parse_args()
    try:
        c.emit(run(args))
    except InputError as exc:
        c.fail(str(exc), code=exc.code, exit_code=2 if exc.code in {"bad_input", "approval_required", "approval_invalid", "asset_mismatch", "caption_mismatch"} else 1, **exc.details)
    except PostizAPIError as exc:
        c.fail(str(exc), code="api_error", api=exc.as_dict())


if __name__ == "__main__":
    main()
