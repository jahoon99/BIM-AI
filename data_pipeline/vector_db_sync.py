"""
벡터DB 원본(마스터)은 사내 서버(NAS)에 보관하고, 검색은 각 PC의 복사본으로 한다.

- NAS 폴더에서 DB를 직접 열지 않는다. (ChromaDB 색인이 네트워크 폴더에서 손상된 적이 있음)
  NAS와는 폴더를 통째로 복사만 한다.
- publish: PC에서 DB를 채운 뒤 → PC 임시폴더에 복사해 검색이 되는지 확인 → NAS로 복사 → 기존 원본과 교체
- pull: 봇을 켤 때 NAS 원본이 이 PC 복사본보다 새로우면 → PC 임시폴더로 복사해 확인 → PC 복사본과 교체

NAS 위치 기본값: <SERVER_STORAGE_PATH>\\00_시스템인덱스\\vector_db_master  (.env의 VECTOR_DB_MASTER_PATH로 변경 가능)

수동 실행:  python -m data_pipeline.vector_db_sync status | publish | pull
"""
import datetime
import json
import os
import shutil
import socket
import subprocess
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from data_pipeline import vector_store

MASTER_DIR_NAME = "vector_db_master"
MASTER_DB_NAME = "chroma_db"
INFO_NAME = "master_info.json"     # NAS 원본 정보(만든 시각, 조각 수, 모델)
STAMP_NAME = "master_stamp.json"   # 이 PC 복사본이 어느 원본과 같은지


def get_master_dir():
    try:
        from data_pipeline import hybrid_server_sync as sync
    except Exception as e:
        print("[벡터DB 원본] 서버 설정을 읽지 못했습니다:", e)
        return None
    custom = sync.read_raw_server_path_from_env("VECTOR_DB_MASTER_PATH")
    if custom:
        return custom
    if not sync.IS_SERVER_ACCESSIBLE:
        return None
    return os.path.join(sync.SYSTEM_INDEX_DIR, MASTER_DIR_NAME)


def _now_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _stamp_path(local_path):
    return os.path.join(os.path.dirname(local_path), STAMP_NAME)


_VERIFY_CODE = r"""
import sys, chromadb
c = chromadb.PersistentClient(path=sys.argv[1])
col = c.get_collection(sys.argv[2])
n = col.count()
if n:
    one = col.get(limit=1, include=["embeddings"])
    col.query(query_embeddings=[list(one["embeddings"][0])], n_results=1)
print(n)
"""


def verify_db(path, timeout=600):
    """
    복사본을 별도 프로세스로 열어 조각 수를 세고 실제 검색(색인 로드)까지 해 본다.
    같은 프로세스에서 열면 윈도우에서 파일이 잠겨 폴더 교체가 안 되므로 따로 실행한다.
    """
    res = subprocess.run(
        [sys.executable, "-c", _VERIFY_CODE, vector_store.chroma_safe_path(path), vector_store.collection_name()],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, cwd=vector_store.BASE_DIR,
    )
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout).strip()[-400:])
    return int(res.stdout.strip().splitlines()[-1])


def _force_writable(func, path, _exc):
    # ChromaDB 색인 폴더에 읽기 전용 속성이 붙어 있으면 윈도우에서 지우지 못하므로 풀고 다시 시도
    import stat
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _rmtree(path):
    if os.path.exists(path):
        shutil.rmtree(path, onerror=_force_writable)


def _copy_fresh(src, dst):
    _rmtree(dst)
    shutil.copytree(src, dst)


def _replace_dir(new_dir, target):
    """new_dir를 target 이름으로 바꿔 끼운다. 실패하면 원래 폴더를 되돌린다."""
    old = None
    if os.path.exists(target):
        old = "{0}.old_{1}".format(target, int(time.time()))
        for attempt in range(5):
            try:
                os.rename(target, old)
                break
            except OSError:
                if attempt == 4:
                    raise
                time.sleep(2)
    try:
        os.rename(new_dir, target)
    except Exception:
        if old:
            os.rename(old, target)
        raise
    if old:
        try:
            _rmtree(old)
        except Exception:
            pass


def status():
    local = vector_store.get_local_chroma_path()
    master = get_master_dir()
    return {
        "local_path": local,
        "local_stamp": _read_json(_stamp_path(local)),
        "master_dir": master,
        "master_info": _read_json(os.path.join(master, INFO_NAME)) if master else None,
    }


def publish(log=print, local_path=None):
    """PC의 벡터DB를 NAS 원본으로 올린다. 성공하면 True."""
    master = get_master_dir()
    if not master:
        log("[벡터DB 원본] 사내 서버에 연결되지 않아 원본 저장을 건너뜁니다.")
        return False
    local = local_path or vector_store.get_local_chroma_path()
    if not vector_store._has_db(local):
        log("[벡터DB 원본] PC에 벡터DB가 없어 원본 저장을 건너뜁니다.")
        return False

    t0 = time.time()
    staging = os.path.join(os.path.dirname(local), "_publish_staging")
    _copy_fresh(local, staging)
    try:
        n = verify_db(staging)
        if n <= 0:
            log("[벡터DB 원본] 조각이 0개라 원본으로 올리지 않습니다.")
            return False
        os.makedirs(master, exist_ok=True)
        uploading = os.path.join(master, "{0}.uploading_{1}".format(MASTER_DB_NAME, int(time.time())))
        shutil.copytree(staging, uploading)
        _replace_dir(uploading, os.path.join(master, MASTER_DB_NAME))
        info = {
            "published_at": _now_utc(),
            "chunks": n,
            "collection": vector_store.collection_name(),
            "embedding_provider": vector_store.get_embedding_provider(),
            "embedding_model": vector_store.get_local_embed_model_name(),
            "source_pc": socket.gethostname(),
        }
        _write_json(os.path.join(master, INFO_NAME), info)  # 정보 파일은 복사가 끝난 뒤 마지막에 기록
        _write_json(_stamp_path(local), info)
    finally:
        try:
            _rmtree(staging)
        except Exception:
            pass
    log("[벡터DB 원본] 사내 서버에 저장 완료: 조각 {0}개, {1:.0f}초 ({2})".format(n, time.time() - t0, master))
    return True


def pull(log=print, local_path=None):
    """NAS 원본이 PC 복사본보다 새로우면 PC로 가져온다. 가져왔으면 True."""
    master = get_master_dir()
    if not master:
        return False
    info = _read_json(os.path.join(master, INFO_NAME))
    if not info:
        return False
    if info.get("collection") != vector_store.collection_name():
        log("[벡터DB 원본] 서버 원본의 임베딩 모델이 이 PC 설정과 달라 가져오지 않습니다.")
        return False

    local = local_path or vector_store.get_local_chroma_path()
    stamp = _read_json(_stamp_path(local)) or {}
    if vector_store._has_db(local) and stamp.get("published_at", "") >= info.get("published_at", ""):
        return False

    t0 = time.time()
    staging = os.path.join(os.path.dirname(local), "_pull_staging")
    try:
        _copy_fresh(os.path.join(master, MASTER_DB_NAME), staging)
        n = verify_db(staging)
        if n != info.get("chunks"):
            log("[벡터DB 원본] 서버 원본이 저장 중인 것 같아 이번에는 가져오지 않습니다. (조각 {0} / 기록 {1})".format(
                n, info.get("chunks")))
            return False
        _replace_dir(staging, local)
        _write_json(_stamp_path(local), info)
    finally:
        try:
            _rmtree(staging)
        except Exception:
            pass
    log("[벡터DB 원본] 서버의 최신 원본을 PC로 가져왔습니다: 조각 {0}개, {1:.0f}초".format(n, time.time() - t0))
    return True


def safe_publish(log=print):
    try:
        return publish(log=log)
    except Exception as e:
        log("[벡터DB 원본] 사내 서버 저장 실패(검색에는 영향 없음): {0}".format(str(e)[:300]))
        return False


def safe_pull(log=print):
    try:
        return pull(log=log)
    except Exception as e:
        log("[벡터DB 원본] 서버 원본 가져오기 실패, PC 복사본으로 계속합니다: {0}".format(str(e)[:300]))
        return False


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "publish":
        sys.exit(0 if publish() else 1)
    elif cmd == "pull":
        print("가져옴" if pull() else "가져올 것 없음 (PC 복사본이 최신이거나 서버 원본 없음)")
    else:
        print(json.dumps(status(), ensure_ascii=False, indent=2))
