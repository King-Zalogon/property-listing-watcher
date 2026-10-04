"""Private, versioned snapshots for cycles on short-lived machines.

The local SQLite database remains the crawler's source of truth, but a shared
checkpoint in Supabase lets a laptop and an ephemeral Actions runner continue
from the same complete state. Snapshot rows are service-role-only; they are
never exposed through the web viewer or uploaded as GitHub artifacts.
"""
import base64
import gzip
import hashlib
import math
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from pathlib import Path

from django.conf import settings
from django.db import connections

from .client import CloudError

LEASE_SECONDS = 300
LEASE_RENEW_SECONDS = 30
LEASE_SAFETY_MARGIN_SECONDS = 60
CHUNK_BYTES = 192 * 1024
UPLOAD_BATCH_ROWS = 8
MAX_COMPRESSED_BYTES = 48 * 1024 * 1024
MAX_DATABASE_BYTES = 512 * 1024 * 1024
RESTORE_PAGE_SIZE = 8


class CloudStateError(CloudError):
    """A checkpoint could not be safely restored or published."""


class CloudStateBusy(CloudStateError):
    """Another local or hosted cycle currently owns the shared state lease."""


class CloudStateNotSeeded(CloudStateError):
    """The owner has not initialized the private checkpoint from the laptop."""


class StateLease:
    """Renew a Postgres lease while a shared-state cycle is running."""

    def __init__(self, client, token=None):
        self.client = client
        self.token = token or str(uuid.uuid4())
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread = None
        self._held = False
        self._last_renewed = None

    def __enter__(self):
        claimed = self.client.rpc("claim_crawler_state_lease", {
            "p_token": self.token,
            "p_lease_seconds": LEASE_SECONDS,
        })
        if claimed is not True:
            raise CloudStateBusy("Another shared-state cycle is already running; try again later.")
        self._held = True
        self._last_renewed = time.monotonic()
        self._thread = threading.Thread(target=self._renew, name="crawler-state-lease", daemon=True)
        self._thread.start()
        return self

    def _renew(self):
        while not self._stop.wait(LEASE_RENEW_SECONDS):
            try:
                renewed = self.client.rpc("renew_crawler_state_lease", {
                    "p_token": self.token,
                    "p_lease_seconds": LEASE_SECONDS,
                })
            except Exception:
                self._lost.set()
                return
            if renewed is not True:
                self._lost.set()
                return
            self._last_renewed = time.monotonic()

    def assert_owned(self):
        expired_locally = (
            self._last_renewed is not None
            and time.monotonic() - self._last_renewed >= LEASE_SECONDS - LEASE_SAFETY_MARGIN_SECONDS
        )
        if not self._held or self._lost.is_set() or expired_locally:
            self._lost.set()
            raise CloudStateBusy(
                "The shared-state lease was lost; stopping before another site request or checkpoint."
            )

    def renew_now(self):
        self.assert_owned()
        try:
            renewed = self.client.rpc("renew_crawler_state_lease", {
                "p_token": self.token,
                "p_lease_seconds": LEASE_SECONDS,
            })
        except Exception as exc:
            self._lost.set()
            raise CloudStateBusy("Could not confirm shared-state lease ownership.") from exc
        if renewed is not True:
            self._lost.set()
            raise CloudStateBusy("The shared-state lease expired; stopping this cycle.")
        self._last_renewed = time.monotonic()

    def __exit__(self, exc_type, exc, tb):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=35)
        if self._held:
            self._held = False
            try:
                self.client.rpc("release_crawler_state_lease", {"p_token": self.token})
            except Exception:
                # The short database lease expires automatically if a runner
                # disappears or Supabase is temporarily unavailable.
                pass


def database_path():
    name = settings.DATABASES["default"]["NAME"]
    if name in (None, ":memory:"):
        raise CloudStateError("Shared crawler state needs a file-backed SQLite database.")
    return Path(name).expanduser().resolve()


def _meta(client):
    rows = client.select("crawler_state_meta", {
        "select": "current_snapshot",
        "id": "eq.1",
    })
    if not rows:
        raise CloudStateError("Crawler-state schema is missing; apply the Supabase migrations first.")
    return rows[0]["current_snapshot"]


def seed(client, lease, source=None):
    """Publish the laptop's current database only when no checkpoint exists."""
    lease.assert_owned()
    if _meta(client) is not None:
        raise CloudStateError("A crawler-state checkpoint already exists; refusing to replace it.")
    return publish_snapshot(client, lease, source or database_path(), expected_snapshot=None)


def publish_snapshot(client, lease, source, expected_snapshot):
    """Upload a consistent SQLite backup, then atomically switch the pointer."""
    lease.renew_now()
    source = Path(source)
    if not source.is_file():
        raise CloudStateError("The local SQLite database does not exist; refusing to publish empty state.")

    with tempfile.TemporaryDirectory(prefix="pw-state-") as temp_dir:
        temp = Path(temp_dir)
        backup_path = temp / "crawler.sqlite3"
        archive_path = temp / "crawler.sqlite3.gz"
        _sqlite_backup(source, backup_path)
        if backup_path.stat().st_size > MAX_DATABASE_BYTES:
            raise CloudStateError(
                f"Crawler database exceeds the safe size limit of {MAX_DATABASE_BYTES} bytes; "
                "no checkpoint was published."
            )
        _gzip_file(backup_path, archive_path)

        compressed_bytes = archive_path.stat().st_size
        if compressed_bytes > MAX_COMPRESSED_BYTES:
            raise CloudStateError(
                f"Compressed crawler state is {compressed_bytes} bytes; the safe upload limit is "
                f"{MAX_COMPRESSED_BYTES} bytes. No checkpoint was published."
            )
        digest = _sha256(archive_path)
        chunk_count = math.ceil(compressed_bytes / CHUNK_BYTES)
        snapshot_id = str(uuid.uuid4())
        client.insert("crawler_state_snapshots", [{
            "id": snapshot_id,
            "sha256": digest,
            "compressed_bytes": compressed_bytes,
            "chunk_count": chunk_count,
        }])

        rows = []
        with archive_path.open("rb") as archive:
            chunk_index = 0
            while data := archive.read(CHUNK_BYTES):
                lease.assert_owned()
                rows.append({
                    "snapshot_id": snapshot_id,
                    "chunk_index": chunk_index,
                    "payload": base64.b64encode(data).decode("ascii"),
                })
                chunk_index += 1
                if len(rows) >= UPLOAD_BATCH_ROWS:
                    client.insert("crawler_state_chunks", rows, chunk_size=UPLOAD_BATCH_ROWS)
                    rows.clear()
        if rows:
            client.insert("crawler_state_chunks", rows, chunk_size=UPLOAD_BATCH_ROWS)

        lease.renew_now()
        published = client.rpc("publish_crawler_state_snapshot", {
            "p_token": lease.token,
            "p_expected_snapshot": expected_snapshot,
            "p_snapshot_id": snapshot_id,
            "p_sha256": digest,
            "p_compressed_bytes": compressed_bytes,
            "p_chunk_count": chunk_count,
        })
        if published is not True:
            raise CloudStateError("Supabase did not publish the new crawler-state checkpoint.")
        return {"id": snapshot_id, "sha256": digest, "compressed_bytes": compressed_bytes}


def restore_snapshot(client, lease, destination=None):
    """Download and validate the current snapshot before replacing the DB file."""
    lease.renew_now()
    snapshot_id = _meta(client)
    if not snapshot_id:
        raise CloudStateNotSeeded(
            "No private crawler-state checkpoint exists. On the laptop, run `python manage.py cloud_state seed` first."
        )
    manifests = client.select("crawler_state_snapshots", {
        "select": "id,sha256,compressed_bytes,chunk_count,published_at",
        "id": f"eq.{snapshot_id}",
    })
    if len(manifests) != 1 or not manifests[0]["published_at"]:
        raise CloudStateError("The current crawler-state manifest is missing or unpublished.")
    manifest = manifests[0]
    compressed_bytes = int(manifest["compressed_bytes"])
    chunk_count = int(manifest["chunk_count"])
    if not 0 < compressed_bytes <= MAX_COMPRESSED_BYTES:
        raise CloudStateError("The crawler-state checkpoint size is invalid or exceeds the safe limit.")
    expected_chunks = math.ceil(compressed_bytes / CHUNK_BYTES)
    if chunk_count != expected_chunks:
        raise CloudStateError("The crawler-state checkpoint has an invalid chunk count.")

    destination = Path(destination or database_path())
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pw-restore-", dir=destination.parent) as temp_dir:
        temp = Path(temp_dir)
        archive_path = temp / "crawler.sqlite3.gz"
        restored_path = temp / "crawler.sqlite3"
        digest = hashlib.sha256()
        bytes_written = 0
        expected_index = 0
        with archive_path.open("wb") as archive:
            for offset in range(0, chunk_count, RESTORE_PAGE_SIZE):
                lease.assert_owned()
                rows = client.select("crawler_state_chunks", {
                    "select": "chunk_index,payload",
                    "snapshot_id": f"eq.{snapshot_id}",
                    "order": "chunk_index.asc",
                    "limit": str(min(RESTORE_PAGE_SIZE, chunk_count - offset)),
                    "offset": str(offset),
                })
                if not rows:
                    raise CloudStateError("Crawler-state checkpoint is missing one or more chunks.")
                for row in rows:
                    if int(row["chunk_index"]) != expected_index:
                        raise CloudStateError("Crawler-state checkpoint chunks are out of order.")
                    try:
                        data = base64.b64decode(row["payload"], validate=True)
                    except (ValueError, TypeError) as exc:
                        raise CloudStateError("Crawler-state checkpoint contains invalid base64 data.") from exc
                    if not data or len(data) > CHUNK_BYTES:
                        raise CloudStateError("Crawler-state checkpoint contains an invalid chunk size.")
                    archive.write(data)
                    digest.update(data)
                    bytes_written += len(data)
                    expected_index += 1

        if expected_index != chunk_count or bytes_written != compressed_bytes:
            raise CloudStateError("Crawler-state checkpoint is incomplete.")
        if digest.hexdigest() != manifest["sha256"]:
            raise CloudStateError("Crawler-state checkpoint checksum did not match.")

        expanded_bytes = 0
        try:
            with gzip.open(archive_path, "rb") as archive, restored_path.open("wb") as output:
                while data := archive.read(1024 * 1024):
                    expanded_bytes += len(data)
                    if expanded_bytes > MAX_DATABASE_BYTES:
                        raise CloudStateError("Restored crawler database exceeds the safe size limit.")
                    output.write(data)
        except (OSError, EOFError) as exc:
            raise CloudStateError("Crawler-state checkpoint could not be decompressed.") from exc
        _integrity_check(restored_path)
        lease.renew_now()

        # Close this process's SQLite handles before replacing database pages.
        # Use SQLite's online backup API instead of renaming an open DB file;
        # Windows can refuse a rename while the local UI has a handle open.
        connections.close_all()
        _sqlite_restore(restored_path, destination)

    return manifest


def _sqlite_backup(source, destination):
    try:
        source_db = sqlite3.connect(str(source), timeout=30)
        backup_db = sqlite3.connect(str(destination), timeout=30)
        try:
            source_db.backup(backup_db, pages=256, sleep=0.01)
            _integrity_check(destination)
        finally:
            backup_db.close()
            source_db.close()
    except sqlite3.Error as exc:
        raise CloudStateError("Could not create a consistent SQLite backup.") from exc


def _sqlite_restore(source, destination):
    try:
        source_db = sqlite3.connect(str(source), timeout=30)
        destination_db = sqlite3.connect(str(destination), timeout=30)
        try:
            source_db.backup(destination_db, pages=256, sleep=0.05)
        finally:
            destination_db.close()
            source_db.close()
        _integrity_check(destination)
    except sqlite3.Error as exc:
        raise CloudStateError(
            "Could not safely restore the private checkpoint into the local SQLite database. "
            "Close database-writing commands and retry."
        ) from exc


def _integrity_check(path):
    db = None
    try:
        db = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
        result = db.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise CloudStateError("SQLite integrity_check failed for crawler-state database.")
    except sqlite3.Error as exc:
        raise CloudStateError("Crawler-state file is not a valid SQLite database.") from exc
    finally:
        if db is not None:
            db.close()


def _gzip_file(source, destination):
    with Path(source).open("rb") as input_file, Path(destination).open("wb") as raw_output:
        with gzip.GzipFile(fileobj=raw_output, mode="wb", compresslevel=6, mtime=0) as output:
            shutil.copyfileobj(input_file, output, length=1024 * 1024)


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while data := stream.read(1024 * 1024):
            digest.update(data)
    return digest.hexdigest()
