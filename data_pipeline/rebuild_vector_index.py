"""
검색용 벡터DB 재구축 스크립트.

사내 서버의 원본 파일을 읽기만 하고, 봇 PC 로컬 벡터DB에 조각과 임베딩을 새로 채운다.
서버의 폴더 구조, 원본 파일, 파일 목록(카탈로그), 동기화 캐시, 구글 시트는 건드리지 않는다.
일일 임베딩 한도에 걸리면 멈추고, 다시 실행하면 채운 곳 다음부터 이어서 진행한다.

사용법:
    python data_pipeline/rebuild_vector_index.py          # 이어서 채우기(기본)
    python data_pipeline/rebuild_vector_index.py --dry-run  # 조각 수만 계산
"""
import os
import sys
import json
import time
import argparse
import datetime

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from langchain_text_splitters import RecursiveCharacterTextSplitter

from data_pipeline import hybrid_server_sync as sync
from data_pipeline import vector_store


def load_manifest():
    path = sync.MANIFEST_CACHE_PATH
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, dict) else {}


def iter_archive_files():
    """동기화와 같은 규칙으로 사내 서버 아카이브의 파일을 나열한다."""
    excluded_dirs = {"00_시스템인덱스", "01_프로젝트_산출물", "chroma_db", "showcase_slides", "doc_markdown", ".git", "__pycache__"}
    root_dir = sync.ARCHIVE_ROOT_DIR if os.path.exists(sync.ARCHIVE_ROOT_DIR) else sync.SERVER_STORAGE_PATH
    for root, dirs, files in os.walk(root_dir):
        dirs[:] = sorted(d for d in dirs if d not in excluded_dirs and not d.startswith("."))
        for fname in sorted(files):
            f_low = fname.lower()
            ext_low = os.path.splitext(f_low)[1]
            if fname.startswith(("~$", ".")):
                continue
            if f_low in sync.EXCLUDED_SYSTEM_FILES or ext_low in sync.EXCLUDED_SYSTEM_EXTS:
                continue
            if any(ak in f_low for ak in sync.ADMIN_LEDGER_KEYWORDS):
                continue
            full_path = os.path.join(root, fname)
            rel_path = os.path.relpath(full_path, sync.SERVER_STORAGE_PATH).replace("\\", "/")
            rel_folder = os.path.dirname(rel_path) or "99_bf_archive"
            try:
                st = os.stat(full_path)
                size_mb = round(st.st_size / (1024 * 1024), 2)
                mtime_str = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
            except Exception:
                size_mb, mtime_str = 0.0, ""
            yield full_path, fname, rel_path, rel_folder, size_mb, mtime_str


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="임베딩 없이 조각 수만 계산")
    ap.add_argument("--no-publish", action="store_true", help="다 채운 뒤 사내 서버에 원본을 저장하지 않음")
    args = ap.parse_args()

    if not sync.IS_SERVER_ACCESSIBLE:
        print("[중단] 사내 서버에 접근할 수 없습니다:", sync.SERVER_STORAGE_PATH)
        return 2

    manifest = load_manifest()
    files = list(iter_archive_files())
    print("[재구축] 사내 서버 아카이브 파일 수:", len(files), "/ 동기화 캐시 항목 수:", len(manifest))

    splitter = RecursiveCharacterTextSplitter(chunk_size=1200, chunk_overlap=150)
    _, col, path = vector_store.open_collection()
    print("[재구축] 로컬 벡터DB:", path, "/ 현재 조각 수:", col.count())
    embeddings = None if args.dry_run else vector_store.make_embeddings(sync.GOOGLE_API_KEY)

    t0 = time.time()
    totals = {"files": 0, "chunks": 0, "embedded": 0, "skipped": 0, "no_text": 0, "new_files": 0}
    seen_paths = set()
    stopped = False
    for idx, (full_path, fname, rel_path, rel_folder, size_mb, mtime_str) in enumerate(files, 1):
        seen_paths.add(full_path)
        entry = manifest.get(full_path) or {}
        if entry.get("mtime_str") == mtime_str and entry.get("size_mb") == size_mb and entry.get("item"):
            item = entry["item"]
            page_blocks, _, _, _, _ = sync.extract_file_evidence(full_path, rel_folder=rel_folder, rel_path=rel_path)
        else:
            # 아직 동기화되지 않은 새 파일: 메모리에서만 분석하고 카탈로그·캐시에는 기록하지 않음
            totals["new_files"] += 1
            item, page_blocks, _, _, _ = sync.analyze_archive_file(full_path, fname, rel_path, rel_folder, size_mb, mtime_str)
        ids, docs, metas, _ = sync.build_chunks_for_item(item, page_blocks, splitter)
        if not ids:
            totals["no_text"] += 1
            continue
        totals["files"] += 1
        totals["chunks"] += len(ids)
        print("[{0}/{1}] {2} - 조각 {3}개".format(idx, len(files), fname, len(ids)), flush=True)
        if args.dry_run:
            continue
        # 조각 나누는 방식이 바뀌어 조각 수가 줄었으면 남는 예전 조각을 지운다
        try:
            old = col.get(where={"drive_link": full_path}, include=[])
            extra = [cid for cid in old.get("ids", []) if cid not in set(ids)]
            if extra:
                col.delete(ids=extra)
        except Exception:
            pass
        stats = vector_store.upsert_chunks(col, embeddings, ids, docs, metas)
        totals["embedded"] += stats["embedded"]
        totals["skipped"] += stats["skipped"]
        if stats["stopped"]:
            stopped = True
            print("[일시 중지] 임베딩 한도 또는 키 문제로 멈췄습니다. 같은 명령을 다시 실행하면 이어서 채웁니다.")
            break

    if not args.dry_run and not stopped:
        # 서버에서 사라진(이동·삭제된) 파일의 조각 정리
        data = col.get(include=["metadatas"])
        gone = [cid for cid, m in zip(data.get("ids", []), data.get("metadatas", []))
                if m and m.get("drive_link") not in seen_paths]
        if gone:
            col.delete(ids=gone)
            print("[정리] 서버에 없는 파일의 조각 {0}개 삭제".format(len(gone)))

    print("[재구축 결과] 문서 {files}개 / 조각 {chunks}개 / 새로 임베딩 {embedded} / 기존 유지 {skipped} / "
          "본문 없음 {no_text} / 아직 동기화 안 된 새 파일 {new_files}".format(**totals))
    print("[재구축] 로컬 벡터DB 조각 수:", col.count(), "/ 소요 {0:.0f}초".format(time.time() - t0))
    if not args.dry_run and not stopped and not args.no_publish:
        from data_pipeline import vector_db_sync
        vector_db_sync.safe_publish()
    return 0


if __name__ == "__main__":
    sys.exit(main())
