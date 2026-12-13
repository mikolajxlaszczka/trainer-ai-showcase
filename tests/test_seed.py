import base64
import io
import tarfile
import tempfile
import unittest
from pathlib import Path

from coach.ci_seed import seed


def make_seed(files: dict[str, bytes]) -> str:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return base64.b64encode(buf.getvalue()).decode()


class Seed(unittest.TestCase):
    def test_restores_allowed_files_and_tokens(self):
        d = Path(tempfile.mkdtemp()) / "state"
        done = seed(d, make_seed({"declarations.json": b"{}", "manual_activities.json": b"[]"}),
                    base64.b64encode(b"tok").decode())
        self.assertEqual(set(done), {"garmin_tokens.json", "declarations.json", "manual_activities.json"})
        self.assertEqual((d / "garmin_tokens.json").read_bytes(), b"tok")

    def test_never_overwrites_existing_files(self):
        d = Path(tempfile.mkdtemp()) / "state"
        d.mkdir()
        (d / "declarations.json").write_text("NOWE")
        (d / "garmin_tokens.json").write_text("SWIEZE")
        seed(d, make_seed({"declarations.json": b"STARE"}), base64.b64encode(b"stare").decode())
        self.assertEqual((d / "declarations.json").read_text(), "NOWE")
        self.assertEqual((d / "garmin_tokens.json").read_text(), "SWIEZE")

    def test_rejects_unknown_and_path_traversal_members(self):
        d = Path(tempfile.mkdtemp()) / "state"
        done = seed(d, make_seed({"../evil.json": b"x", "inne.txt": b"x"}), None)
        self.assertEqual(done, [])
        self.assertFalse((d.parent / "evil.json").exists())

    def test_no_secrets_is_noop(self):
        d = Path(tempfile.mkdtemp()) / "state"
        self.assertEqual(seed(d, None, None), [])


if __name__ == "__main__":
    unittest.main()
