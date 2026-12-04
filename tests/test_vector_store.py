import os
import sys
import tempfile
import unittest

REPO_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from data_pipeline import vector_store as vs


class FakeEmbeddings:
    def __init__(self, errors=None):
        self.errors = list(errors or [])
        self.calls = 0

    def embed_documents(self, docs):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return [[float(len(d)), 1.0, 0.5] for d in docs]


class TestQuotaHandling(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        _, self.col, _ = vs.open_collection(self.tmp)
        self.ids = ["a_{0}".format(i) for i in range(5)]
        self.docs = ["문서 {0}".format(i) for i in range(5)]
        self.metas = [{"file_name": "x.pdf"} for _ in range(5)]
        self.sleeps = []

    def run_upsert(self, emb):
        return vs.upsert_chunks(self.col, emb, self.ids, self.docs, self.metas,
                                log=lambda *_: None, sleep=self.sleeps.append)

    def test_classify(self):
        self.assertEqual(vs.classify_quota_error(Exception("429 RESOURCE_EXHAUSTED EmbedContentRequestsPerDayPerProjectPerModel-FreeTier")), "daily")
        self.assertEqual(vs.classify_quota_error(Exception("429 RESOURCE_EXHAUSTED ...PerMinute...")), "minute")
        self.assertIsNone(vs.classify_quota_error(Exception("500 internal")))

    def test_minute_limit_waits_then_succeeds(self):
        emb = FakeEmbeddings([Exception("429 RESOURCE_EXHAUSTED PerMinute")])
        stats = self.run_upsert(emb)
        self.assertEqual(stats["embedded"], 5)
        self.assertEqual(self.sleeps, [vs.PER_MINUTE_WAIT_SECONDS])
        self.assertEqual(self.col.count(), 5)

    def test_daily_limit_stops_without_fake_vectors_and_resumes(self):
        stats = self.run_upsert(FakeEmbeddings([Exception("429 RESOURCE_EXHAUSTED PerDay")]))
        self.assertTrue(stats["stopped"])
        self.assertEqual(stats["pending"], 5)
        self.assertEqual(self.col.count(), 0)  # 임시 벡터를 넣지 않음

        emb = FakeEmbeddings()
        stats = self.run_upsert(emb)
        self.assertEqual(stats["embedded"], 5)
        self.assertEqual(self.col.count(), 5)

        # 같은 내용으로 다시 실행하면 임베딩 호출 없이 건너뜀
        emb2 = FakeEmbeddings()
        stats = self.run_upsert(emb2)
        self.assertEqual(stats["skipped"], 5)
        self.assertEqual(emb2.calls, 0)

    def test_changed_text_is_reembedded(self):
        self.run_upsert(FakeEmbeddings())
        self.docs[2] = "바뀐 문서"
        emb = FakeEmbeddings()
        stats = self.run_upsert(emb)
        self.assertEqual(stats["embedded"], 1)
        self.assertEqual(stats["skipped"], 4)

    def test_other_errors_propagate(self):
        with self.assertRaises(ValueError):
            self.run_upsert(FakeEmbeddings([ValueError("boom")]))

    def test_network_path_rejected(self):
        old = os.environ.get("LOCAL_CHROMA_DB_PATH")
        os.environ["LOCAL_CHROMA_DB_PATH"] = r"\\server\share\chroma_db"
        try:
            with self.assertRaises(ValueError):
                vs.get_local_chroma_path()
        finally:
            if old is None:
                os.environ.pop("LOCAL_CHROMA_DB_PATH", None)
            else:
                os.environ["LOCAL_CHROMA_DB_PATH"] = old


if __name__ == "__main__":
    unittest.main()
