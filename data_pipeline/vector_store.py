"""
검색용 벡터DB(ChromaDB) 공통 모듈.

- 벡터DB는 네트워크 공유 폴더가 아니라 봇이 도는 PC의 로컬 디스크에 둔다.
  (ChromaDB는 네트워크 드라이브·다중 프로세스 동시 쓰기를 지원하지 않아 색인 파일이 손상될 수 있음)
- 임베딩은 기본적으로 이 PC에서 무료 공개 모델(multilingual-e5-large)로 계산한다. (EMBEDDING_PROVIDER=gemini 로 구글 API 사용 가능)
- 구글 API 임베딩 한도(무료 등급)에 걸리면 의미 없는 임시 벡터를 채우지 않는다.
  분당 한도는 잠시 기다렸다가 재시도하고, 일일 한도는 작업을 멈춘 뒤 다음 실행 때 이어서 채운다.
"""
import os
import re
import time

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
load_dotenv(dotenv_path=os.path.join(BASE_DIR, ".env"), override=True)

GEMINI_EMBEDDING_MODEL = "models/gemini-embedding-001"
EMBED_BATCH_SIZE = 50
PER_MINUTE_WAIT_SECONDS = 65
MAX_PER_MINUTE_RETRIES = 30


class EmbeddingDailyQuotaExceeded(Exception):
    """일일 임베딩 한도 초과: 오늘은 더 채울 수 없으므로 다음 실행 때 이어서 진행."""


def _clean(val):
    return val.strip().strip('"').strip("'").strip() if val else ""


LOCAL_VECTOR_DB_DIR = os.path.join(BASE_DIR, "vector_db")  # git에 올라가지 않는 폴더(.gitignore)


def _legacy_chroma_path():
    # 이전 버전 기본 위치. 새 위치가 비어 있으면 한 번 옮겨 와서 다시 채우지 않아도 되게 한다.
    root = os.getenv("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(root, "BIM_AI", "chroma_db")


def _has_db(path):
    return os.path.isfile(os.path.join(path, "chroma.sqlite3"))


def get_local_chroma_path():
    """
    벡터DB 로컬 경로. .env의 LOCAL_CHROMA_DB_PATH가 있으면 그 값을,
    없으면 BIM-AI 폴더 안의 vector_db\\chroma_db 를 사용한다.
    """
    custom = _clean(os.getenv("LOCAL_CHROMA_DB_PATH", ""))
    if custom:
        path = os.path.abspath(os.path.expandvars(os.path.expanduser(custom)))
    else:
        path = os.path.join(LOCAL_VECTOR_DB_DIR, "chroma_db")
    if path.startswith("\\\\"):
        raise ValueError("벡터DB는 네트워크 경로에 둘 수 없습니다: {0}".format(path))
    if not custom and not _has_db(path) and _has_db(_legacy_chroma_path()):
        import shutil
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.isdir(path) and not os.listdir(path):
            os.rmdir(path)
        if not os.path.exists(path):
            shutil.copytree(_legacy_chroma_path(), path)
            print("[벡터DB] 이전 위치의 DB를 BIM-AI 폴더로 옮겨 왔습니다:", path)
    os.makedirs(path, exist_ok=True)
    return path


def get_embedding_provider():
    """'local'(기본, 이 PC에서 무료 공개 모델 실행) 또는 'gemini'(구글 API, 무료 등급은 하루 약 1,000조각 한도)"""
    val = _clean(os.getenv("EMBEDDING_PROVIDER", "")).lower()
    return "gemini" if val == "gemini" else "local"


def get_local_embed_model_name():
    return _clean(os.getenv("LOCAL_EMBED_MODEL", "")) or "intfloat/multilingual-e5-large"


def collection_name():
    # 임베딩 모델마다 벡터 차원이 달라 같은 컬렉션에 섞을 수 없으므로 이름을 나눈다.
    if get_embedding_provider() == "gemini":
        return "bim_manuals"
    return "bim_manuals_local_" + re.sub(r"[^a-z0-9]+", "_", get_local_embed_model_name().lower()).strip("_")[:40]


def _ascii_link_root():
    for base in (os.getenv("LOCALAPPDATA"), os.getenv("PROGRAMDATA"), os.getenv("PUBLIC")):
        if base and base.isascii():
            return os.path.join(base, "BIM_AI", "path_links")
    raise RuntimeError("영문 경로의 작업 폴더를 찾지 못했습니다.")


def chroma_safe_path(path):
    """
    ChromaDB의 색인 파일(HNSW)은 윈도우에서 한글이 들어간 경로를 읽고 쓰지 못한다.
    (예전 사내 서버 DB가 '00_시스템인덱스' 경로에서 색인 파일 없이 깨져 있던 원인)
    한글 경로면 영문 경로의 연결 폴더(정션)를 만들어 그 경로로 연다. 실제 파일은 원래 폴더에 그대로 있다.
    """
    path = os.path.abspath(path)
    if path.isascii() or os.name != "nt":
        return path
    import hashlib
    import subprocess

    parent = os.path.dirname(path)
    link = os.path.join(_ascii_link_root(), hashlib.md5(parent.lower().encode("utf-8")).hexdigest()[:10])
    if os.path.lexists(link):
        try:
            same = os.path.normcase(os.path.realpath(link)) == os.path.normcase(os.path.realpath(parent))
        except OSError:
            same = False
        if not same:
            os.rmdir(link)  # 정션만 지워지고 대상 폴더는 그대로
    if not os.path.lexists(link):
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.makedirs(parent, exist_ok=True)
        res = subprocess.run(["cmd", "/c", "mklink", "/J", link, parent], capture_output=True, text=True, errors="replace")
        if res.returncode != 0:
            raise RuntimeError("벡터DB 연결 폴더를 만들지 못했습니다: " + (res.stderr or res.stdout).strip())
    return os.path.join(link, os.path.basename(path))


def open_collection(path=None):
    import chromadb

    path = path or get_local_chroma_path()
    client = chromadb.PersistentClient(path=chroma_safe_path(path))
    col = client.get_or_create_collection(name=collection_name(), metadata={"hnsw:space": "cosine"})
    return client, col, path


class LocalE5Embeddings:
    """
    이 PC에서 돌리는 무료 다국어 임베딩 모델(fastembed, ONNX). API 한도·비용이 없고 자료가 외부로 나가지 않는다.
    multilingual-e5 계열은 문서에 'passage: ', 질문에 'query: ' 접두어를 붙여야 성능이 나온다.
    """
    _models = {}

    def __init__(self, model_name=None):
        self.model_name = model_name or get_local_embed_model_name()

    def _model(self):
        if self.model_name not in LocalE5Embeddings._models:
            from fastembed import TextEmbedding
            # LOCAL_EMBED_CACHE_DIR: 모델 폴더를 따로 둘 때 (앱 안에서 실행하면 AppData가 가상화되어 모델을 못 여는 경우가 있음)
            cache_dir = _clean(os.getenv("LOCAL_EMBED_CACHE_DIR", "")) or os.path.join(
                os.getenv("LOCALAPPDATA") or os.path.expanduser("~"), "BIM_AI", "models")
            os.makedirs(cache_dir, exist_ok=True)
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
            LocalE5Embeddings._models[self.model_name] = TextEmbedding(self.model_name, cache_dir=cache_dir)
        return LocalE5Embeddings._models[self.model_name]

    def _prefix(self, kind):
        return (kind + ": ") if "e5" in self.model_name.lower() else ""

    def embed_documents(self, texts):
        pre = self._prefix("passage")
        return [v.tolist() for v in self._model().embed([pre + t for t in texts], batch_size=16)]

    def embed_query(self, text):
        return next(iter(self._model().embed([self._prefix("query") + text]))).tolist()


def make_embeddings(api_key=None):
    if get_embedding_provider() == "local":
        return LocalE5Embeddings()

    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    api_key = api_key or _clean(os.getenv("GOOGLE_API_KEY", ""))
    if not api_key:
        return None
    return GoogleGenerativeAIEmbeddings(model=GEMINI_EMBEDDING_MODEL, google_api_key=api_key)


def classify_quota_error(err):
    """'daily' | 'minute' | None"""
    msg = str(err)
    if not re.search(r"429|RESOURCE_EXHAUSTED|quota", msg, re.IGNORECASE):
        return None
    if re.search(r"PerDay|per day|daily", msg, re.IGNORECASE):
        return "daily"
    return "minute"


def embed_with_quota_wait(embeddings, docs, log=print, sleep=time.sleep):
    """
    분당 한도(429)는 기다렸다가 재시도, 일일 한도는 EmbeddingDailyQuotaExceeded로 알린다.
    그 밖의 오류는 그대로 올린다. 임시(해시) 벡터는 절대 만들지 않는다.
    """
    attempts = 0
    while True:
        try:
            return embeddings.embed_documents(docs)
        except Exception as e:
            kind = classify_quota_error(e)
            if kind == "daily":
                raise EmbeddingDailyQuotaExceeded(str(e)[:300])
            if kind == "minute" and attempts < MAX_PER_MINUTE_RETRIES:
                attempts += 1
                log("[임베딩 분당 한도] {0}초 대기 후 재시도 ({1}/{2})".format(
                    PER_MINUTE_WAIT_SECONDS, attempts, MAX_PER_MINUTE_RETRIES))
                sleep(PER_MINUTE_WAIT_SECONDS)
                continue
            raise


def _existing_documents(col, ids, with_metas=False):
    found, metas = {}, {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        try:
            res = col.get(ids=part, include=["documents", "metadatas"] if with_metas else ["documents"])
        except Exception:
            continue
        for j, (cid, doc) in enumerate(zip(res.get("ids", []), res.get("documents", []))):
            found[cid] = doc
            if with_metas:
                metas[cid] = (res.get("metadatas") or [None] * (j + 1))[j]
    return (found, metas) if with_metas else found


def upsert_chunks(col, embeddings, ids, docs, metas, log=print, sleep=time.sleep):
    """
    이미 같은 내용으로 저장된 조각은 건너뛰고(재개 지원), 새 조각·내용이 바뀐 조각만 임베딩해 저장한다.
    반환: dict(embedded=새로 임베딩한 수, skipped=그대로 둔 수, pending=한도로 못 채운 수, stopped=bool)
    """
    stats = {"embedded": 0, "skipped": 0, "pending": 0, "stopped": False}
    if col is None or not ids:
        return stats

    existing, existing_metas = _existing_documents(col, ids, with_metas=True)
    todo = [(cid, d, m) for cid, d, m in zip(ids, docs, metas) if existing.get(cid) != d]
    stats["skipped"] = len(ids) - len(todo)
    # 내용은 같고 꼬리표(프로젝트·용도 등)만 바뀐 조각은 임베딩 없이 꼬리표만 고친다
    relabel = [(cid, m) for cid, d, m in zip(ids, docs, metas)
               if existing.get(cid) == d and m is not None and existing_metas.get(cid) != m]
    for i in range(0, len(relabel), 500):
        part = relabel[i:i + 500]
        try:
            col.update(ids=[c for c, _ in part], metadatas=[m for _, m in part])
            stats["relabeled"] = stats.get("relabeled", 0) + len(part)
        except Exception as e:
            log("[꼬리표 갱신 실패]: {0}".format(str(e)[:200]))

    if todo and embeddings is None:
        stats["pending"] = len(todo)
        stats["stopped"] = True
        log("[임베딩 생략] 임베딩 모델을 준비하지 못해 새 조각 {0}개를 채우지 못했습니다.".format(len(todo)))
        return stats

    for i in range(0, len(todo), EMBED_BATCH_SIZE):
        batch = todo[i:i + EMBED_BATCH_SIZE]
        b_ids = [b[0] for b in batch]
        b_docs = [b[1] for b in batch]
        b_metas = [b[2] for b in batch]
        try:
            vecs = embed_with_quota_wait(embeddings, b_docs, log=log, sleep=sleep)
        except EmbeddingDailyQuotaExceeded:
            stats["pending"] = len(todo) - i
            stats["stopped"] = True
            log("[임베딩 일일 한도 도달] 남은 {0}개 조각은 다음 실행 때 이어서 채웁니다.".format(stats["pending"]))
            return stats
        col.upsert(ids=b_ids, embeddings=vecs, documents=b_docs, metadatas=b_metas)
        stats["embedded"] += len(batch)
        log("[임베딩 진행] {0}/{1}".format(stats["embedded"], len(todo)))
    return stats
