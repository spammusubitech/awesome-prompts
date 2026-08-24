from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import postiz_client  # noqa: E402
import schedule_post as schedule  # noqa: E402


class FakeResponse:
    def __init__(self, status: int, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body) if not isinstance(body, str) else body
        self.headers = {}

    def json(self):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body


class FakeRequests:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        snapshot = {"method": method, "url": url, **kwargs}
        files = kwargs.get("files")
        if files:
            name, handle, mime = files["file"]
            snapshot["uploaded"] = (name, handle.read(), mime)
        self.calls.append(snapshot)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeClient:
    def __init__(self, platform="tiktok"):
        self.platform = platform
        self.created = None
        self.uploaded = []
        self.deleted = []

    def list_integrations(self):
        return [{"id": "chan", "name": "Creator", "identifier": self.platform, "profile": "creator", "disabled": False}]

    def upload_file(self, path):
        self.uploaded.append(path)
        return {"id": f"asset-{len(self.uploaded)}", "path": f"https://uploads.test/{len(self.uploaded)}.png"}

    def create_post(self, payload):
        self.created = payload
        return [{"postId": "post-1", "integration": "chan"}]

    def delete_post(self, post_id):
        self.deleted.append(post_id)
        return {"id": post_id}


def approved_manifest(path: Path, media: list[Path], content_id="content-1", caption="") -> Path:
    assets = []
    for item in media:
        digest = hashlib.sha256(item.read_bytes()).hexdigest()
        assets.append({"path": schedule.canonical_asset_path(item), "sha256": digest, "bytes": item.stat().st_size})
    basis = "\n".join(f"{item['path']}\0{item['sha256']}" for item in assets)
    bundle = hashlib.sha256(basis.encode()).hexdigest()
    payload = {
        "status": "approved",
        "content_id": content_id,
        "experiment_id": "experiment-1",
        "account": "blob",
        "title": "Test",
        "caption_sha256": hashlib.sha256(caption.strip().encode()).hexdigest(),
        "assets": assets,
        "asset_bundle_sha256": bundle,
        "approval": {
            "approved_at": "2026-07-31T12:00:00Z",
            "approved_by": "human",
            "content_id": content_id,
            "asset_bundle_sha256": bundle,
            "caption_sha256": hashlib.sha256(caption.strip().encode()).hexdigest(),
        },
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class SchedulePostTests(unittest.TestCase):
    def parse(self, *args):
        return schedule.parser().parse_args(list(args))

    def run_cli(self, *args):
        env = os.environ.copy()
        env.pop("POSTIZ_API_KEY", None)
        return subprocess.run(
            [sys.executable, str(TOOLS_DIR / "schedule_post.py"), *args],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_default_dry_run_is_offline_and_builds_tiktok_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "slide.png"
            media.write_bytes(b"png")
            result = self.run_cli("--channel-id", "chan", "--media", str(media), "--caption", "hello")
        self.assertEqual(result.returncode, 0, result.stdout)
        data = json.loads(result.stdout)["data"]
        self.assertTrue(data["dry_run"])
        post = data["would_post"]["posts"][0]
        self.assertEqual(data["mode"], "draft")
        self.assertEqual(post["value"][0]["image"][0]["id"][:8], "DRY_RUN:")
        self.assertTrue(post["settings"]["video_made_with_ai"])
        self.assertEqual(post["settings"]["content_posting_method"], "DIRECT_POST")
        self.assertEqual(post["settings"]["autoAddMusic"], "yes")

    def test_audio_setting_is_part_of_delivery_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "slide.png"
            media.write_bytes(b"png")
            records = schedule.media_records([str(media)])
        common = ("content-1", "schedule", "2026-08-25T01:00:00.000Z", ["chan"], "caption", records)
        without_music = schedule.idempotency_key(*common, [{"autoAddMusic": "no"}])
        with_music = schedule.idempotency_key(*common, [{"autoAddMusic": "yes"}])
        self.assertNotEqual(without_music, with_music)

    def test_delete_post_is_dry_run_by_default_and_live_is_ledger_aware(self):
        dry_args = self.parse("--delete-post", "post-1")
        with mock.patch.object(schedule, "client_from_env") as make_client:
            dry = schedule.run(dry_args)
        self.assertTrue(dry["dry_run"])
        make_client.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / "delivery.jsonl"
            client = FakeClient()
            live_args = self.parse(
                "--delete-post", "post-1",
                "--content-id", "content-1",
                "--ledger", str(ledger_path),
                "--live",
            )
            with mock.patch.object(schedule, "client_from_env", return_value=client):
                deleted = schedule.run(live_args)
            events = schedule.read_ledger(ledger_path)
        self.assertTrue(deleted["deleted"])
        self.assertEqual(client.deleted, ["post-1"])
        self.assertEqual([event["event"] for event in events], ["delete_attempt", "delete_succeeded"])

    def test_successful_delete_clears_content_delivery_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "slide.png"
            media.write_bytes(b"png")
            ledger_path = Path(tmp) / "delivery.jsonl"
            schedule.append_ledger(ledger_path, {
                "event": "create_succeeded",
                "content_id": "content-1",
                "response": [{"postId": "old-post", "integration": "chan"}],
            })
            schedule.append_ledger(ledger_path, {
                "event": "delete_succeeded",
                "content_id": "content-1",
                "post_id": "old-post",
            })
            args = self.parse(
                "--channel-id", "chan", "--mode", "draft", "--media", str(media),
                "--content-id", "content-1", "--ledger", str(ledger_path), "--live",
            )
            client = FakeClient()
            with mock.patch.object(schedule, "client_from_env", return_value=client):
                result = schedule.run(args)
        self.assertTrue(result["created"])


    def test_schedule_requires_aware_when_and_normalizes_utc(self):
        with self.assertRaises(schedule.InputError):
            schedule.payload_date("schedule", "2026-07-31T09:00:00")
        self.assertEqual(
            schedule.payload_date("schedule", "2026-07-31T09:00:00-07:00"),
            "2026-07-31T16:00:00.000Z",
        )
        with self.assertRaises(schedule.InputError):
            schedule.payload_date("platform-draft-schedule", None)

    def test_live_schedule_requires_approved_matching_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "slide.png"
            media.write_bytes(b"approved bytes")
            manifest = approved_manifest(Path(tmp) / "content-manifest.json", [media])
            records = schedule.media_records([str(media)])
            loaded = schedule.validate_approval_manifest(str(manifest), records, "content-1", "")
            self.assertEqual(loaded["status"], "approved")
            media.write_bytes(b"tampered")
            with self.assertRaises(schedule.InputError) as caught:
                schedule.validate_approval_manifest(str(manifest), schedule.media_records([str(media)]), "content-1")
            self.assertEqual(caught.exception.code, "asset_mismatch")

    def test_approval_binds_normalized_caption(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "slide.png"
            media.write_bytes(b"approved bytes")
            manifest = approved_manifest(Path(tmp) / "content-manifest.json", [media], caption="approved caption")
            records = schedule.media_records([str(media)])
            schedule.validate_approval_manifest(str(manifest), records, "content-1", "  approved caption\n")
            with self.assertRaises(schedule.InputError) as caught:
                schedule.validate_approval_manifest(str(manifest), records, "content-1", "changed caption")
            self.assertEqual(caught.exception.code, "caption_mismatch")

    def test_dry_run_validates_a_supplied_schedule_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "slide.png"
            media.write_bytes(b"approved bytes")
            manifest = approved_manifest(
                Path(tmp) / "content-manifest.json", [media], caption="approved caption"
            )
            args = self.parse(
                "--channel-id", "chan", "--mode", "schedule",
                "--when", "2026-07-31T09:00:00-07:00",
                "--media", str(media), "--caption", "changed caption",
                "--content-manifest", str(manifest),
            )
            with self.assertRaises(schedule.InputError) as caught:
                schedule.run(args)
            self.assertEqual(caught.exception.code, "caption_mismatch")

    def test_missing_live_approval_fails_before_network(self):
        args = self.parse("--channel-id", "chan", "--mode", "now", "--live")
        with mock.patch.object(schedule, "client_from_env") as make_client:
            with self.assertRaises(schedule.InputError) as caught:
                schedule.run(args)
        self.assertEqual(caught.exception.code, "approval_required")
        make_client.assert_not_called()

    def test_live_draft_uploads_then_uses_postiz_image_objects(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "slide.png"
            media.write_bytes(b"png")
            client = FakeClient()
            args = self.parse("--channel-id", "chan", "--mode", "draft", "--media", str(media), "--live")
            with mock.patch.object(schedule, "client_from_env", return_value=client):
                result = schedule.run(args)
        self.assertTrue(result["created"])
        self.assertEqual(client.created["posts"][0]["value"][0]["image"], [{"id": "asset-1", "path": "https://uploads.test/1.png"}])

    def test_uncertain_previous_create_requires_explicit_reconciliation(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "slide.png"
            media.write_bytes(b"png")
            ledger_path = Path(tmp) / "delivery.jsonl"
            records = schedule.media_records([str(media)])
            args = self.parse(
                "--channel-id", "chan", "--mode", "draft", "--media", str(media),
                "--content-id", "content-1", "--ledger", str(ledger_path), "--live",
            )
            idem = schedule.idempotency_key(
                "content-1",
                "draft",
                "2026-07-31T12:00:00.000Z",
                ["chan"],
                "",
                records,
                [schedule.provider_settings("tiktok", "draft", args)],
            )
            schedule.append_ledger(ledger_path, {
                "event": "create_attempt",
                "content_id": "content-1",
                "idempotency_key": idem,
            })
            client = FakeClient()
            with mock.patch.object(schedule, "client_from_env", return_value=client):
                with self.assertRaises(schedule.InputError) as caught:
                    schedule.run(args)
            self.assertEqual(caught.exception.code, "idempotency_uncertain")
            self.assertEqual(client.uploaded, [])

    def test_platform_draft_maps_to_now_and_tiktok_upload(self):
        args = self.parse("--channel-id", "chan", "--mode", "platform-draft")
        channels = [{"id": "chan", "platform": "tiktok"}]
        payload = schedule.build_payload("platform-draft", "2026-07-31T16:00:00.000Z", "", [], channels, args)
        self.assertEqual(payload["type"], "now")
        self.assertEqual(payload["posts"][0]["settings"]["content_posting_method"], "UPLOAD")

    def test_scheduled_platform_draft_maps_to_schedule_and_tiktok_upload(self):
        args = self.parse(
            "--channel-id", "chan", "--mode", "platform-draft-schedule",
            "--when", "2026-08-16T12:30:00-07:00",
        )
        channels = [{"id": "chan", "platform": "tiktok"}]
        date = schedule.payload_date(args.mode, args.when)
        payload = schedule.build_payload(args.mode, date, "caption", [], channels, args)
        self.assertEqual(payload["type"], "schedule")
        self.assertEqual(payload["date"], "2026-08-16T19:30:00.000Z")
        self.assertEqual(payload["posts"][0]["settings"]["content_posting_method"], "UPLOAD")

    def test_instagram_settings_are_provider_specific_and_schema_valid(self):
        args = self.parse("--channel-id", "chan", "--platform", "instagram", "--collaborator", "friend")
        settings = schedule.provider_settings("instagram", "schedule", args)
        self.assertEqual(settings, {"__type": "instagram", "post_type": "post", "is_trial_reel": False, "collaborators": [{"label": "friend"}]})

    def test_integration_projection_includes_operational_fields(self):
        value = schedule.normalize_integrations([{"id": "1", "name": "Name", "identifier": "tiktok", "profile": "handle", "disabled": True}])[0]
        self.assertEqual(value, {"id": "1", "name": "Name", "platform": "tiktok", "profile": "handle", "disabled": True})


class PostizClientTests(unittest.TestCase):
    def test_delete_post_uses_public_post_endpoint(self):
        fake = FakeRequests([FakeResponse(200, {"id": "post-1"})])
        client = postiz_client.PostizClient(fake, "secret", sleep=lambda _: None)
        self.assertEqual(client.delete_post("post-1"), {"id": "post-1"})
        self.assertEqual(fake.calls[0]["method"], "DELETE")
        self.assertTrue(fake.calls[0]["url"].endswith("/public/v1/posts/post-1"))

    def test_upload_is_multipart_and_keeps_content_type_for_requests(self):
        fake = FakeRequests([FakeResponse(200, {"id": "asset", "path": "https://uploads.test/a.png"})])
        client = postiz_client.PostizClient(fake, "secret", sleep=lambda _: None)
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "a.png"
            media.write_bytes(b"image")
            self.assertEqual(client.upload_file(media)["id"], "asset")
        call = fake.calls[0]
        self.assertTrue(call["url"].endswith("/public/v1/upload"))
        self.assertEqual(call["uploaded"][:2], ("a.png", b"image"))
        self.assertNotIn("Content-Type", call["headers"])

    def test_create_is_never_retried_and_error_body_is_preserved(self):
        fake = FakeRequests([FakeResponse(500, {"message": "server exploded"}), FakeResponse(200, {})])
        client = postiz_client.PostizClient(fake, "secret", max_retries=2, sleep=lambda _: None)
        with self.assertRaises(postiz_client.PostizAPIError) as caught:
            client.create_post({"type": "draft"})
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(caught.exception.body, {"message": "server exploded"})

    def test_get_and_analytics_are_safe_retry_requests(self):
        fake = FakeRequests([FakeResponse(503, "later"), FakeResponse(200, {"views": 10})])
        client = postiz_client.PostizClient(fake, "secret", max_retries=1, sleep=lambda _: None)
        self.assertEqual(client.post_analytics("post-1", 7), {"views": 10})
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(fake.calls[-1]["params"], {"date": 7})


if __name__ == "__main__":
    unittest.main()
