"""Cloud integration against the real draft seed and a disposable bare remote."""
from contextlib import chdir, closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json
import sqlite3

from . import state


class ContinuityTest(TestCase):
    @classmethod
    def setUpClass(cls):
        # Fetch the pinned public checkpoint only. No Actions artifact or live data.
        state.git("fetch", "--no-tags", "origin", state.tag_ref(0))
        if state.git("rev-parse", "FETCH_HEAD").decode().strip() != state.SEED_COMMIT:
            raise ValueError("Unexpected acquisition checkpoint")
        cls.repository = Path.cwd()

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.remote = self.root / "remote.git"
        state.git("init", "--bare", str(self.remote))
        with chdir(self.repository):
            state.git("push", "--atomic", str(self.remote), f"{state.SEED_COMMIT}:{state.STATE_REF}",
                      f"{state.SEED_COMMIT}:{state.tag_ref(0)}")

    def runner(self, name):
        checkout = self.root / name.replace("/", "-")
        state.git("init", "--initial-branch", name, str(checkout))
        with chdir(checkout):
            state.git("remote", "add", "origin", str(self.remote))
            state.git("config", "user.name", "FuelB continuity test")
            state.git("config", "user.email", "fuelb-test@example.invalid")
        return checkout

    def modify(self, database, timestamp, suffix):
        with closing(sqlite3.connect(database)) as db, db:
            prev = db.execute("""SELECT r.natural_key,r.payload,r.rights,r.publication_at,c.source_id,
                  c.url,c.sha256,c.raw_path,c.content_type,c.http_status,c.metadata_json
                  FROM med_records r JOIN captures c ON r.capture_id=c.id
                  WHERE r.kind='comext_monthly' ORDER BY c.id,r.natural_key LIMIT 1""").fetchone()
            key, raw, rights, pub, source, url, digest, path, media, status, metadata = prev
            capture = db.execute("""INSERT INTO captures(source_id,run_id,url,retrieved_at,sha256,raw_path,
                   content_type,http_status,metadata_json) VALUES (?,NULL,?,?,?,?,?,?,?)""",
                   (source, url, timestamp, digest, path, media, status, metadata)).lastrowid
            payload = json.loads(raw)
            payload["test_revision"] = suffix
            changed = json.dumps(payload, sort_keys=True)
            db.execute("INSERT INTO med_records VALUES (?,?,?,?,?,?,?)", (
                capture, "comext_monthly", key, sha256(changed.encode()).hexdigest(), changed, rights, pub))
            return key

    def first_seen_and_count(self, path):
        with closing(state.connect(path)) as db:
            return db.execute("""SELECT min(c.retrieved_at),count(*) FROM med_records r
                JOIN captures c ON c.id=r.capture_id WHERE r.kind='comext_monthly'""").fetchone()

    def test_draft_to_main_and_second_main_run(self):
        draft = self.runner("codex/mediterranean-gasoline-acquisition")
        main = self.runner("main")
        second_main = self.runner("main-again")
        first, working, final = (self.root / name for name in ("first.sqlite", "working.sqlite", "final.sqlite"))
        with chdir(draft):
            checkpoint, _ = state.restore("origin", first)
        with chdir(main):
            on_main, digest = state.restore("origin", working)
            self.assertEqual(checkpoint, on_main)
            self.assertEqual(digest, state.SEED_DB_SHA)
            self.assertEqual(first.read_bytes(), working.read_bytes())
            key = self.modify(working, "2026-12-03T07:42:00+00:00", "first revision after handoff")
            published = state.publish("origin", on_main.commit, working, "test-main-first")
            self.assertEqual(published.generation, 1)
        with chdir(second_main):
            second, digest = state.restore("origin", final)
            self.assertEqual(second, published)
            self.assertEqual(digest, state.file_hash(working))
            with self.assertRaisesRegex(ValueError, "advanced"):
                state.publish("origin", on_main.commit, working, "stale publisher")
            self.modify(final, "2026-12-10T07:42:00+00:00", "second revision after handoff")
            self.assertEqual(state.publish("origin", second.commit, final, "test-main-second").generation, 2)
        state.preserve_history(first, final)
        original, count = self.first_seen_and_count(first)
        self.assertEqual((original, count), ("2026-12-01T12:26:32.096594+00:00", 1440))
        self.assertEqual(self.first_seen_and_count(final), (original, count + 2))
        with closing(state.connect(final)) as db:
            revisions = db.execute("""SELECT count(DISTINCT semantic_hash) FROM med_records
                                       WHERE kind='comext_monthly' AND natural_key=?""", (key,)).fetchone()[0]
            self.assertGreaterEqual(revisions, 3)
        print("HANDOFF_PROOF seed_sha=", state.SEED_DB_SHA, "original_first_seen=", original,
              "terminal_generation=2 preserved_med_records=", 1488)

    def test_missing_primary_ref_recovers_from_backup(self):
        with chdir(self.runner("main")):
            seed = self.root / "seed.sqlite"
            base, _ = state.restore("origin", seed)
            self.modify(seed, "2026-12-03T07:42:00+00:00", "candidate")
            checkpoint = state.publish("origin", base.commit, seed, "test")
            state.git("--git-dir", str(self.remote), "update-ref", "-d", state.STATE_REF)
            recovered = self.root / "restored.sqlite"
            restored, digest = state.restore("origin", recovered)
            self.assertTrue(restored.from_backup)
            self.assertEqual(restored.commit, checkpoint.commit)
            self.assertEqual(digest, state.file_hash(seed))
            # The next successful append recreates the missing state branch.
            self.modify(recovered, "2026-12-10T07:42:00+00:00", "after recovery")
            restored_branch = state.publish("origin", restored.commit, recovered, "test-recovery")
            self.assertFalse(restored_branch.from_backup)
            self.assertEqual(restored_branch.generation, 2)

    def test_missing_or_divergent_backup_fails_closed(self):
        with chdir(self.runner("main")):
            seed = self.root / "seed.sqlite"
            base, _ = state.restore("origin", seed)
            self.modify(seed, "2026-12-03T07:42:00+00:00", "candidate")
            state.publish("origin", base.commit, seed, "test")
            state.git("--git-dir", str(self.remote), "update-ref", "-d", state.tag_ref(1))
            destination = self.root / "missing.sqlite"
            with self.assertRaisesRegex(ValueError, "disagree"):
                state.restore("origin", destination)
            self.assertFalse(destination.exists())
            state.git("--git-dir", str(self.remote), "update-ref", "-d", state.tag_ref(0))
            state.git("--git-dir", str(self.remote), "update-ref", "-d", state.STATE_REF)
            with self.assertRaisesRegex(ValueError, "seed tag missing"):
                state.restore("origin", destination)
            self.assertFalse(destination.exists())

    def test_rewritten_history_cannot_be_checkpointed(self):
        with chdir(self.runner("main")):
            working = self.root / "mutated.sqlite"
            base, _ = state.restore("origin", working)
            with closing(sqlite3.connect(working)) as db, db:
                db.execute("UPDATE collection_runs SET started_at='2099-01-01' WHERE id=1")
            with self.assertRaisesRegex(ValueError, "changed or disappeared in collection_runs"):
                state.publish("origin", base.commit, working, "test-corruption")
            self.assertEqual(state.newest("origin"), base)

    def test_checksum_mismatch_fails_before_install(self):
        with chdir(self.runner("main")):
            path = self.root / "valid.sqlite"
            base, _ = state.restore("origin", path)
            db = state.git("rev-parse", f"{state.SEED_COMMIT}:acquisition.sqlite").decode().strip()
            manifest = json.dumps({"format": state.FORMAT, "generation": 1, "database_sha256": "0" * 64}).encode()
            meta = state.git("hash-object", "-w", "--stdin", input_bytes=manifest).decode().strip()
            tree = state.git("mktree", input_bytes=(
                f"100644 blob {db}\tacquisition.sqlite\n100644 blob {meta}\tmanifest.json\n").encode()).decode().strip()
            bad = state.git("commit-tree", tree, "-p", base.commit, "-m", "Invalid test checkpoint").decode().strip()
            state.git("push", "--atomic", "origin", f"{bad}:{state.STATE_REF}", f"{bad}:{state.tag_ref(1)}")
            destination = self.root / "bad.sqlite"
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                state.restore("origin", destination)
            self.assertFalse(destination.exists())
