#!/usr/bin/env python3
"""content_manifest - create and verify a post-ready creative manifest.

The manifest is the durable join between a research idea, rendered assets,
human approval, Postiz, and later performance metrics.  Approval is bound to
the exact media bytes: changing any slide invalidates the approval hash.

Examples:
  python3 tools/content_manifest.py --in-dir path/to/rendered/deck
  python3 tools/content_manifest.py --in-dir path/to/rendered/deck --verify
  python3 tools/content_manifest.py --in-dir path/to/rendered/deck \
      --approve --approved-by brian
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import _common as c


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_NAME = "content-manifest.json"
REQUIRED_CAROUSEL_FONT_FAMILY = "TikTok Sans"
MEDIA_RE = re.compile(r"^slide_(\d+)\.(png|jpe?g|webp|gif|avif|mp4)$", re.IGNORECASE)
URL_RE = re.compile(r"https?://[^\s<>\])}\"']+")


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        c.fail(message, code="bad_usage", exit_code=2)


def repo_relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path.resolve())


def resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else REPO_ROOT / path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def caption_sha256(path: Path) -> str | None:
    """Hash the copy users actually see, ignoring editor-only edge whitespace."""
    if not path.is_file():
        return None
    normalized = path.read_text(encoding="utf-8").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def slugify(value: str, limit: int = 56) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return (slug or "content")[:limit].rstrip("-")


def infer_account(path: Path) -> str:
    parts = path.resolve().parts
    for index, part in enumerate(parts[:-1]):
        if part == "accounts" and index + 1 < len(parts):
            return parts[index + 1]
    return "unknown"


def load_json(path: Path, *, required: bool = True) -> dict:
    if not path.exists():
        if required:
            c.fail(f"JSON file not found: {path}", code="not_found")
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        c.fail(f"Cannot read JSON `{path}`: {exc}", code="bad_input")
    if not isinstance(payload, dict):
        c.fail(f"JSON must contain an object: {path}", code="bad_input")
    return payload


def source_spec_for(deck_dir: Path, render_manifest: dict) -> tuple[Path | None, dict]:
    raw = render_manifest.get("source_spec")
    if not raw:
        return None, {}
    path = resolve_path(str(raw))
    if not path.exists():
        candidate = deck_dir / str(raw)
        path = candidate if candidate.exists() else path
    return path, load_json(path, required=False)


def discover_media(deck_dir: Path, render_manifest: dict) -> list[Path]:
    paths: list[Path] = []
    for value in render_manifest.get("slides") or []:
        path = resolve_path(str(value))
        if not path.exists():
            path = deck_dir / Path(str(value)).name
        if path.is_file():
            paths.append(path.resolve())
    if not paths:
        numbered: list[tuple[int, Path]] = []
        for path in deck_dir.iterdir():
            match = MEDIA_RE.match(path.name)
            if match and path.is_file():
                numbered.append((int(match.group(1)), path.resolve()))
        paths = [path for _, path in sorted(numbered)]
    if not paths:
        c.fail(f"No rendered media found in `{deck_dir}`.", code="not_found")
    if len(set(paths)) != len(paths):
        c.fail("Render manifest contains duplicate media paths.", code="bad_input")
    empty = [path.name for path in paths if path.stat().st_size == 0]
    if empty:
        c.fail(f"Empty media files: {', '.join(empty)}", code="bad_input")
    return paths


def canonical_url(value: str) -> str:
    cleaned = value.rstrip(".,;:!?")
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return cleaned
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, ""))


def extract_source_urls(spec: dict) -> list[str]:
    values = spec.get("source_urls") or []
    if isinstance(values, str):
        values = [values]
    found = [str(value) for value in values if value]
    for field in ("reference_trend_or_source", "source_pattern"):
        found.extend(URL_RE.findall(str(spec.get(field) or "")))
    return list(dict.fromkeys(canonical_url(value) for value in found))


def content_identity(spec: dict, account: str, fallback_title: str) -> tuple[str, str]:
    title = str(spec.get("title") or fallback_title)
    experiment_basis = {
        "account": account,
        "source_idea_file": spec.get("source_idea_file"),
        "idea_number": spec.get("idea_number"),
        "title": title,
        "parent_content_id": spec.get("parent_content_id"),
    }
    creative_basis = {
        **experiment_basis,
        "hook": spec.get("cover_text") or spec.get("hook"),
        "format": spec.get("format"),
        "slides": spec.get("slides") or [],
        "caption": spec.get("caption"),
        "variant_axis": spec.get("variant_axis"),
    }
    exp_hash = hashlib.sha256(canonical_json(experiment_basis).encode("utf-8")).hexdigest()[:16]
    content_hash = hashlib.sha256(canonical_json(creative_basis).encode("utf-8")).hexdigest()[:12]
    experiment_id = str(spec.get("experiment_id") or f"exp-{exp_hash}")
    content_id = str(spec.get("content_id") or f"{slugify(account)}-{slugify(title)}-{content_hash}")
    return content_id, experiment_id


def asset_records(paths: list[Path]) -> tuple[list[dict], str]:
    records = [
        {
            "path": repo_relative(path),
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        }
        for path in paths
    ]
    bundle_basis = "\n".join(f"{item['path']}\0{item['sha256']}" for item in records)
    bundle_hash = hashlib.sha256(bundle_basis.encode("utf-8")).hexdigest()
    return records, bundle_hash


def typography_record(render_manifest: dict) -> tuple[dict | None, str | None]:
    """Return the renderer typography contract and its stable hash."""
    if not render_manifest or not render_manifest.get("slides"):
        return None, None
    typography = {
        "font_family": render_manifest.get("font_family"),
        "native_text_mode": render_manifest.get("native_text_mode"),
        "text_preset": render_manifest.get("text_preset"),
    }
    digest = hashlib.sha256(canonical_json(typography).encode("utf-8")).hexdigest()
    return typography, digest


def require_production_typography(manifest: dict) -> None:
    """Fail approval when a rendered carousel does not use TikTok Sans."""
    typography = manifest.get("typography")
    if typography is None:
        return
    actual = typography.get("font_family") if isinstance(typography, dict) else None
    if actual != REQUIRED_CAROUSEL_FONT_FAMILY:
        c.fail(
            f"Carousel approval requires bundled {REQUIRED_CAROUSEL_FONT_FAMILY}; "
            f"render manifest declared {actual or 'no font family'}.",
            code="typography_required",
            required_font_family=REQUIRED_CAROUSEL_FONT_FAMILY,
            actual_font_family=actual,
        )


def build_manifest(deck_dir: Path, account: str | None = None) -> dict:
    deck_dir = deck_dir.resolve()
    render_path = deck_dir / "render-manifest.json"
    render_manifest = load_json(render_path, required=False)
    spec_path, spec = source_spec_for(deck_dir, render_manifest)
    media = discover_media(deck_dir, render_manifest)
    caption_path = deck_dir / "caption.txt"
    caption_hash = caption_sha256(caption_path)
    account_name = account or infer_account(deck_dir)
    title = str(spec.get("title") or render_manifest.get("title") or deck_dir.name)
    content_id, experiment_id = content_identity(spec, account_name, title)
    assets, bundle_hash = asset_records(media)
    typography, typography_hash = typography_record(render_manifest)
    angle_tags = spec.get("angle_tags") or [spec.get("target_theme")]
    if isinstance(angle_tags, str):
        angle_tags = [angle_tags]
    angle_tags = [str(value) for value in angle_tags if value]

    return {
        "schema_version": "1.1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": "rendered",
        "content_id": content_id,
        "experiment_id": experiment_id,
        "account": account_name,
        "title": title,
        "hook": spec.get("cover_text") or spec.get("hook"),
        "format": spec.get("format") or render_manifest.get("style") or "carousel",
        "angle_tags": angle_tags,
        "source_urls": extract_source_urls(spec),
        "source_idea_file": spec.get("source_idea_file"),
        "source_spec": repo_relative(spec_path) if spec_path else None,
        "parent_content_id": spec.get("parent_content_id"),
        "variant_axis": spec.get("variant_axis"),
        "caption": repo_relative(caption_path) if caption_path.exists() else None,
        "caption_sha256": caption_hash,
        "typography": typography,
        "typography_sha256": typography_hash,
        "assets": assets,
        "asset_bundle_sha256": bundle_hash,
        "approval": None,
    }


def preserve_valid_approval(fresh: dict, previous: dict) -> dict:
    if (
        previous.get("status") == "approved"
        and previous.get("content_id") == fresh.get("content_id")
        and previous.get("asset_bundle_sha256") == fresh.get("asset_bundle_sha256")
        and previous.get("caption_sha256") == fresh.get("caption_sha256")
        and previous.get("typography_sha256") == fresh.get("typography_sha256")
        and isinstance(previous.get("approval"), dict)
        and previous["approval"].get("asset_bundle_sha256") == fresh.get("asset_bundle_sha256")
        and previous["approval"].get("caption_sha256") == fresh.get("caption_sha256")
        and previous["approval"].get("typography_sha256") == fresh.get("typography_sha256")
    ):
        fresh["status"] = "approved"
        fresh["approval"] = previous["approval"]
    return fresh


def approve_manifest(manifest: dict, approved_by: str) -> dict:
    reviewer = approved_by.strip()
    if not reviewer:
        c.fail("--approved-by cannot be empty.", code="bad_input", exit_code=2)
    require_production_typography(manifest)
    manifest["status"] = "approved"
    manifest["approval"] = {
        "approved_at": datetime.now(timezone.utc).isoformat(),
        "approved_by": reviewer,
        "content_id": manifest["content_id"],
        "asset_bundle_sha256": manifest["asset_bundle_sha256"],
        "caption_sha256": manifest.get("caption_sha256"),
        "typography_sha256": manifest.get("typography_sha256"),
    }
    return manifest


def verify_manifest(deck_dir: Path, stored: dict, account: str | None = None) -> dict:
    fresh = build_manifest(deck_dir, account=account)
    problems: list[str] = []
    if stored.get("content_id") != fresh.get("content_id"):
        problems.append("content_id_changed")
    if stored.get("asset_bundle_sha256") != fresh.get("asset_bundle_sha256"):
        problems.append("asset_bundle_changed")
    if stored.get("caption_sha256") != fresh.get("caption_sha256"):
        problems.append("caption_changed")
    if stored.get("typography_sha256") != fresh.get("typography_sha256"):
        problems.append("typography_changed")
    if stored.get("status") == "approved":
        approval = stored.get("approval") or {}
        if approval.get("content_id") != fresh.get("content_id"):
            problems.append("approval_invalid_for_current_content")
        if approval.get("asset_bundle_sha256") != fresh.get("asset_bundle_sha256"):
            problems.append("approval_invalid_for_current_assets")
        if approval.get("caption_sha256") != fresh.get("caption_sha256"):
            problems.append("approval_invalid_for_current_caption")
        if approval.get("typography_sha256") != fresh.get("typography_sha256"):
            problems.append("approval_invalid_for_current_typography")
    return {
        "valid": not problems,
        "problems": problems,
        "content_id": fresh["content_id"],
        "asset_bundle_sha256": fresh["asset_bundle_sha256"],
        "status": stored.get("status"),
    }


def write_manifest(path: Path, manifest: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(description="Create, approve, or verify a rendered content manifest.")
    parser.add_argument("--in-dir", required=True, help="Rendered deck directory.")
    parser.add_argument("--account", help="Account slug; inferred from workspace/accounts/<account> when omitted.")
    parser.add_argument("--out", help=f"Manifest path; defaults to <in-dir>/{DEFAULT_NAME}.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--approve", action="store_true", help="Bind approval to the current asset hashes.")
    action.add_argument("--verify", action="store_true", help="Verify the stored manifest against current files.")
    parser.add_argument("--approved-by", help="Reviewer name/identifier; required with --approve.")
    return parser


def main() -> None:
    c.set_tool("content_manifest")
    args = build_parser().parse_args()
    deck_dir = resolve_path(args.in_dir).resolve()
    if not deck_dir.is_dir():
        c.fail(f"Rendered deck directory not found: {deck_dir}", code="not_found")
    out_path = resolve_path(args.out).resolve() if args.out else deck_dir / DEFAULT_NAME
    previous = load_json(out_path, required=False)

    if args.verify:
        if not previous:
            c.fail(f"Manifest not found: {out_path}", code="not_found")
        result = verify_manifest(deck_dir, previous, account=args.account)
        if not result["valid"]:
            c.fail("Content manifest no longer matches the rendered assets.", code="manifest_mismatch", **result)
        c.emit({**result, "manifest": repo_relative(out_path)})

    if args.approve and not args.approved_by:
        c.fail("--approve requires --approved-by after visual review.", code="approval_required", exit_code=2)

    manifest = build_manifest(deck_dir, account=args.account)
    manifest = preserve_valid_approval(manifest, previous)
    if args.approve:
        manifest = approve_manifest(manifest, args.approved_by)
    write_manifest(out_path, manifest)
    c.emit({
        "manifest": repo_relative(out_path),
        "content_id": manifest["content_id"],
        "experiment_id": manifest["experiment_id"],
        "status": manifest["status"],
        "asset_bundle_sha256": manifest["asset_bundle_sha256"],
        "asset_count": len(manifest["assets"]),
    })


if __name__ == "__main__":
    main()
