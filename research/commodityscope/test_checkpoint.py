from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from journal import BACKUP, Failure, GitCheckpoint, Journal, git


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.remote = self.root / "origin.git"
        self.work = self.root / "work"
        git("init", "--bare", "--initial-branch=main", str(self.remote), root=self.root)
        self.clone(self.work)
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "--allow-empty", "-m", "Initialize test repository", root=self.work)
        git("push", "origin", "HEAD:main", root=self.work)

    def clone(self, work):
        git("clone", str(self.remote), str(work), root=self.root)

    def open(self, work):
        git_state = GitCheckpoint(work, "main")
        journal = Journal(work, git_state.publish)
        git_state.check_anchor(journal)
        return journal

    def seed(self):
        journal = self.open(self.work)
        journal.append({"kind": "genesis", "format": 1})
        journal.append({"kind": "probe", "at": datetime.now(timezone.utc).isoformat()},
                       b'{"synthetic":true}')
        return journal

    def test_fresh_runner_restores_and_verifies_every_committed_event(self):
        original = self.seed()
        fresh = self.root / "fresh"
        self.clone(fresh)
        recovered = self.open(fresh)
        self.assertEqual(recovered.events, original.events)
        self.assertEqual(recovered.tip, original.tip)
        recovered.append({"kind": "probe"}, b'{"synthetic":true}')
        self.assertEqual(len(list((recovered.root / "evidence").iterdir())), 1)
        self.assertEqual(git("rev-parse", BACKUP, root=self.remote),
                         git("rev-parse", "main", root=self.remote))

    def test_stale_writer_cannot_publish_its_reservation(self):
        current = self.seed()
        stale = self.root / "stale"
        self.clone(stale)
        loser = self.open(stale)
        current.append({"kind": "reserve", "series": "first"})
        with self.assertRaisesRegex(Failure, "git_checkpoint_operation_failed"):
            loser.append({"kind": "reserve", "series": "second"})
        fresh = self.root / "fresh"
        self.clone(fresh)
        self.assertEqual(self.open(fresh).events[-1]["series"], "first")

    def test_corruption_is_rejected_and_backup_restores_exact_state(self):
        original = self.seed()
        evidence = next((original.root / "evidence").iterdir())
        evidence.write_bytes(b"corrupt")
        with self.assertRaisesRegex(Failure, "evidence_checksum_invalid"):
            Journal(self.work, lambda files: None)
        git("fetch", "origin", BACKUP, root=self.work)
        git("restore", "--source=FETCH_HEAD", "state", root=self.work)
        recovered = self.open(self.work)
        self.assertEqual(recovered.tip, original.tip)
        self.assertEqual(recovered.events, original.events)

    def test_truncated_tail_is_not_accepted(self):
        original = self.seed()
        sorted((original.root / "events").iterdir())[-1].unlink()
        with self.assertRaisesRegex(Failure, "journal_head_invalid"):
            Journal(self.work, lambda files: None)


if __name__ == "__main__":
    unittest.main()
