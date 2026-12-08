"""
하이브리드 검색: 키워드 검색(BM25) + 의미 검색(벡터) 결과를 합친 뒤, 재정렬 모델로 한 번 더 순위를 매긴다.

- 키워드 검색: 프로젝트명·파일명·도면번호처럼 '그 단어가 들어간' 자료를 정확히 잡는다.
  한국어는 형태소 분석기 없이 글자 2개 묶음(바이그램)으로 나눠 조사·띄어쓰기 차이에 강하게 했다.
  파일명은 본문 앞에 붙여 함께 색인한다(프로젝트명을 말하면 그 프로젝트 자료가 올라오도록).
- 의미 검색: 표현이 달라도 뜻이 비슷한 자료를 잡는다 (기존 벡터DB).
- 두 결과는 순위 기반(RRF)으로 합친다.
- 재정렬(선택, .env RERANK_ENABLED=1): 질문과 자료를 함께 읽고 관련도를 매기는 무료 로컬 모델(bge-reranker-v2-m3, 다국어)로 상위 후보만 다시 정렬한다.
"""
import math
import os
import re
import threading
import time
from collections import Counter, defaultdict

RRF_K = 60
DENSE_CANDIDATES = 60
SPARSE_CANDIDATES = 60
RERANK_CANDIDATES = int(os.getenv("RERANK_CANDIDATES") or 30)
RERANK_MAX_CHARS = int(os.getenv("RERANK_MAX_CHARS") or 1500)
PER_DOC_LIMIT = 3
INDEX_TTL_SECONDS = 600
FAMILY_PENALTY = 0.5
FAMILY_QUERY_RE = re.compile(r"패밀리|family|rfa|라이브러리|레빗\s*객체", re.IGNORECASE)
# "수량산출서 양식 있어?"처럼 엑셀 양식·서식을 찾는 질문은 엑셀 파일을 지침 문장보다 앞에 둔다
FORM_QUERY_RE = re.compile(r"양식|서식|엑셀|excel|xlsx|스프레드\s*시트", re.IGNORECASE)
FORM_BOOST = 2.0  # 1.5로는 PC 평가에서 엑셀이 4위에 머물렀다(2026-12-06)
SHEET_EXTS = ("xlsx", "xlsm", "xls", "csv")
# 지난 프로젝트 검토리스트 사례(검토사례). 오류·누락·간섭처럼 '사례'를 묻는 질문이면 앞으로, 아니면 지침·보고서 뒤로
REVIEW_QUERY_RE = re.compile(r"사례|지적|오류|누락|상이|불일치|간섭|검토\s*리스트|이슈|문제|실수|자주|주의|체크|확인해야|봐야", re.IGNORECASE)
REVIEW_BOOST = 1.5
REVIEW_PENALTY = 0.6
REVIEW_MAX_SHARE = 0.6  # 검토사례가 결과를 다 채우지 않게: 상위 결과 중 최대 60%(8개 중 4개)
USE_TYPE_BOOST = 1.5  # 질문에 용도(데이터센터, 공동주택...)가 나오면 그 용도 자료를 앞으로


def is_review_chunk(meta):
    return str((meta or {}).get("chunk_type", "")).startswith("검토사례")

_TOKEN_RE = re.compile(r"[가-힣]+|[a-z0-9]+(?:[.\-][a-z0-9]+)*")


def tokenize(text):
    toks = []
    for m in _TOKEN_RE.finditer((text or "").lower()):
        w = m.group(0)
        if w[0] >= "가":
            if len(w) == 1:
                continue
            toks.extend(w[i:i + 2] for i in range(len(w) - 1))
            if len(w) >= 3:
                toks.append(w)
        elif len(w) >= 2 or w.isdigit():
            toks.append(w)
    return toks


def _ext(meta):
    meta = meta or {}
    ext = str(meta.get("file_ext") or "").lower().lstrip(".")
    if not ext:
        name = str(meta.get("file_name", ""))
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return ext


def _file_label(meta):
    name = str(meta.get("file_name", ""))
    return re.sub(r"[_\[\]()]+", " ", name.rsplit(".", 1)[0])


class BM25Index:
    def __init__(self, ids, docs, metas, k1=1.4, b=0.6):
        self.ids, self.docs, self.metas = ids, docs, metas
        self.k1, self.b = k1, b
        self.postings = defaultdict(list)
        self.lengths = []
        for i, (d, m) in enumerate(zip(docs, metas)):
            m = m or {}
            label = _file_label(m)
            text = "{0} {0} {1} {2}".format(label, m.get("setup_topic", ""), d or "")
            tf = Counter(tokenize(text))
            self.lengths.append(sum(tf.values()))
            for t, c in tf.items():
                self.postings[t].append((i, c))
        self.n = len(docs)
        self.avg_len = (sum(self.lengths) / self.n) if self.n else 1.0

    def search(self, query, limit=SPARSE_CANDIDATES, allowed=None):
        scores = defaultdict(float)
        for t in set(tokenize(query)):
            plist = self.postings.get(t)
            if not plist:
                continue
            idf = math.log(1 + (self.n - len(plist) + 0.5) / (len(plist) + 0.5))
            for i, c in plist:
                if allowed is not None and i not in allowed:
                    continue
                norm = c * (self.k1 + 1) / (c + self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg_len))
                scores[i] += idf * norm
        return sorted(scores.items(), key=lambda x: x[1], reverse=True)[:limit]


class _Reranker:
    def __init__(self):
        self.model = None
        self.failed = False
        self.lock = threading.Lock()

    def name(self):
        return (os.getenv("RERANK_MODEL") or "BAAI/bge-reranker-v2-m3-int8").strip()

    def enabled(self):
        # 평가(eval/) 결과 하이브리드만으로도 정답 문서 상위 3위 적중 100%였고, 재정렬은 질문당 2~3초가 더 걸려 기본은 끔
        return (os.getenv("RERANK_ENABLED") or "0").strip().lower() in ("1", "true", "yes", "on")

    def get(self):
        if self.failed or not self.enabled():
            return None
        with self.lock:
            if self.model is None:
                try:
                    from fastembed.rerank.cross_encoder import TextCrossEncoder
                    cache_dir = os.path.join(os.getenv("LOCALAPPDATA") or os.path.expanduser("~"), "BIM_AI", "models")
                    self.model = TextCrossEncoder(self.name(), cache_dir=cache_dir)
                except Exception as e:
                    print("[재정렬 모델 준비 실패, 재정렬 없이 검색합니다]:", e)
                    self.failed = True
                    return None
        return self.model

    def score(self, query, texts):
        model = self.get()
        if model is None:
            return None
        return list(model.rerank(query, texts, batch_size=8))


RERANKER = _Reranker()


class HybridSearcher:
    def __init__(self, get_collection, embed_query):
        self.get_collection = get_collection
        self.embed_query = embed_query
        self._index = None
        self._index_count = -1
        self._index_time = 0.0
        self._id_pos = {}
        self._lock = threading.Lock()

    def _ensure_index(self, col):
        now = time.time()
        if self._index is not None and now - self._index_time < INDEX_TTL_SECONDS:
            return self._index
        with self._lock:
            count = col.count()
            if self._index is None or count != self._index_count:
                data = col.get(include=["documents", "metadatas"])
                self._index = BM25Index(data.get("ids", []), data.get("documents", []), data.get("metadatas", []))
                self._id_pos = {cid: i for i, cid in enumerate(self._index.ids)}
                self._index_count = count
            self._index_time = now
        return self._index

    def warm_up(self):
        col = self.get_collection()
        if col is not None:
            self._ensure_index(col)
        RERANKER.score("warm up", ["warm up"])

    def search(self, query, top_k=8, target_files=None, query_vector=None, use_dense=True, projects=None, use_types=None):
        """
        반환: [(문서조각, 메타데이터, 점수)]  (파일당 최대 3조각)
        query_vector가 없거나 의미 검색이 실패하면 키워드 검색 결과만 쓴다.
        projects: 질문에 나온 현장 이름들. 그 현장 꼬리표가 붙은 조각만 찾는다 (하나도 없으면 전체에서).
        use_types: 질문에 나온 용도들. 그 용도 조각의 점수를 올린다.
        """
        col = self.get_collection()
        if col is None:
            return []
        idx = self._ensure_index(col)
        if not idx.n:
            return []

        allowed = None
        where = None
        if target_files:
            tf = set(target_files)
            allowed = {i for i, m in enumerate(idx.metas) if m and m.get("file_name") in tf}
            where = {"file_name": {"$in": list(target_files)}}
        if projects:
            ps = set(projects)
            in_proj = {i for i, m in enumerate(idx.metas) if m and m.get("project") in ps}
            if allowed is not None:
                in_proj &= allowed
            if in_proj:
                allowed = in_proj
                where = {"project": {"$in": list(ps)}} if where is None else {"$and": [where, {"project": {"$in": list(ps)}}]}

        fused = defaultdict(float)
        for rank, (i, _) in enumerate(idx.search(query, allowed=allowed)):
            fused[i] += 1.0 / (RRF_K + rank + 1)

        if query_vector is None and use_dense:
            try:
                query_vector = self.embed_query(query)
            except Exception as e:
                print("[의미 검색 생략] 질문 임베딩 실패:", str(e)[:200])
        if query_vector is not None:
            try:
                kwargs = {}
                if where is not None:
                    kwargs["where"] = where
                res = col.query(query_embeddings=[query_vector], n_results=DENSE_CANDIDATES, include=[], **kwargs)
                for rank, cid in enumerate(res.get("ids", [[]])[0]):
                    i = self._id_pos.get(cid)
                    if i is not None:
                        fused[i] += 1.0 / (RRF_K + rank + 1)
            except Exception as e:
                print("[의미 검색 생략]:", str(e)[:200])

        # 레빗 패밀리 설명(1,500여 개)은 패밀리를 찾는 질문이 아니면 보고서·지침보다 뒤로 미룬다
        if not FAMILY_QUERY_RE.search(query):
            for i in list(fused):
                if (idx.metas[i] or {}).get("file_ext") == "rfa":
                    fused[i] *= FAMILY_PENALTY
        review_query = bool(REVIEW_QUERY_RE.search(query))
        uses = set(use_types or [])
        for i in list(fused):
            meta = idx.metas[i] or {}
            if is_review_chunk(meta):
                fused[i] *= REVIEW_BOOST if review_query else REVIEW_PENALTY
            if uses and meta.get("use_type") in uses:
                fused[i] *= USE_TYPE_BOOST
        form_query = bool(FORM_QUERY_RE.search(query))
        if form_query:
            for i in list(fused):
                if _ext(idx.metas[i]) in SHEET_EXTS:
                    fused[i] *= FORM_BOOST
        ranked = sorted(fused.items(), key=lambda x: x[1], reverse=True)
        head = ranked[:RERANK_CANDIDATES]
        texts = ["{0}\n{1}".format(idx.metas[i].get("file_name", ""), (idx.docs[i] or "")[:RERANK_MAX_CHARS]) for i, _ in head]
        scores = RERANKER.score(query, texts) if head else None
        if scores is not None:
            head = sorted(zip([i for i, _ in head], scores), key=lambda x: x[1], reverse=True)
        ordered = head + ranked[RERANK_CANDIDATES:]

        out, per_doc = [], Counter()
        review_cap = max(1, int(top_k * REVIEW_MAX_SHARE))
        n_review = 0
        for i, sc in ordered:
            meta = idx.metas[i] or {}
            fname = meta.get("file_name", "")
            if is_review_chunk(meta):
                if n_review >= review_cap:
                    continue
                n_review += 1
                fname = "{0}#{1}".format(fname, meta.get("location", ""))  # 검토사례는 조각 하나가 사례 하나
            # 양식을 찾는 질문은 여러 파일을 보여주는 게 낫다: 파일당 1조각
            if per_doc[fname] >= (1 if form_query else PER_DOC_LIMIT):
                continue
            per_doc[fname] += 1
            out.append((idx.docs[i], meta, float(sc)))
            if len(out) >= top_k:
                break
        return out
