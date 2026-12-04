import os
import sys
import tempfile
import time
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline import vector_store as vs
from data_pipeline import vector_db_sync as sync


def _fill(path, n):
    _, col, _ = vs.open_collection(path)
    ids = ["c_{0}".format(i) for i in range(n)]
    col.upsert(ids=ids, embeddings=[[float(i), 1.0, 0.5] for i in range(n)],
               documents=["문서 {0}".format(i) for i in range(n)], metadatas=[{"i": i} for i in range(n)])


class TestMasterSync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.master = os.path.join(self.tmp, "nas", "vector_db_master")
        self.pc1 = os.path.join(self.tmp, "pc1", "chroma_db")
        self.pc2 = os.path.join(self.tmp, "pc2", "chroma_db")
        self._orig = sync.get_master_dir
        sync.get_master_dir = lambda: self.master
        self.logs = []

    def tearDown(self):
        sync.get_master_dir = self._orig

    def test_publish_then_pull_and_update(self):
        _fill(self.pc1, 3)
        self.assertTrue(sync.publish(log=self.logs.append, local_path=self.pc1))
        info = sync._read_json(os.path.join(self.master, sync.INFO_NAME))
        self.assertEqual(info["chunks"], 3)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "pc1", "_publish_staging")))

        # 다른 PC(또는 재설치한 PC)는 서버 원본을 가져온다
        self.assertTrue(sync.pull(log=self.logs.append, local_path=self.pc2))
        self.assertEqual(sync.verify_db(self.pc2), 3)
        # 이미 최신이면 다시 복사하지 않는다
        self.assertFalse(sync.pull(log=self.logs.append, local_path=self.pc2))

        # 원본이 갱신되면 다음 시작 때 새 원본으로 바뀐다
        time.sleep(1.1)
        _fill(self.pc1, 5)
        self.assertTrue(sync.publish(log=self.logs.append, local_path=self.pc1))
        self.assertTrue(sync.pull(log=self.logs.append, local_path=self.pc2))
        self.assertEqual(sync.verify_db(self.pc2), 5)
        leftovers = [d for d in os.listdir(self.master) if d != "chroma_db" and d != sync.INFO_NAME]
        self.assertEqual(leftovers, [])

    def test_no_master_means_no_pull(self):
        self.assertFalse(sync.pull(log=self.logs.append, local_path=self.pc2))

    def test_empty_local_is_not_published(self):
        self.assertFalse(sync.publish(log=self.logs.append, local_path=self.pc1))
        self.assertFalse(os.path.exists(os.path.join(self.master, sync.INFO_NAME)))


class TestKoreanPath(unittest.TestCase):
    def test_db_in_korean_folder_opens_and_searches(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "스터디_시스템인덱스", "chroma_db")
        _fill(path, 4)
        self.assertEqual(sync.verify_db(path), 4)
        link = os.path.dirname(vs.chroma_safe_path(path))
        self.assertTrue(link.isascii())
        os.rmdir(link)  # 정션만 지움
        self.assertTrue(os.path.isfile(os.path.join(path, "chroma.sqlite3")))


if __name__ == "__main__":
    unittest.main()
