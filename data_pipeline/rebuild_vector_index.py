"""
검색용 벡터DB 재구축 스크립트.

사내 서버의 원본 파일을 읽기만 하고, 봇 PC 로컬 벡터DB에 조각과 임베딩을 새로 채운다.
서버의 폴더 구조, 원본 파일, 파일 목록(카탈로그), 동기화 캐시, 구글 시트는 건드리지 않는다.
일일 임베딩 한도에 걸리면 멈추고, 다시 실행하면 채운 곳 다음부터 이어서 진행한다.

사용법:
    python data_pipeline/rebuild_vector_index.py          # 이어서 채우기(기본)
    python data_pipeline/rebuild_vector_index.py --dry-run  # 조각 수만 계산
    python data_pipeline/rebuild_vector_index.py --reviews-only  # 검토리스트 사례만 채우기

검토리스트 사례는 먼저 python data_pipeline/review_list_ingest.py, 체크리스트는 data_pipeline/checklist_ingest.py 로 모아 둔다.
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
from data_pipeline import review_list_ingest
from data_pipeline import checklist_ingest
from data_pipeline import project_registry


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
    ap.add_argument("--reviews-only", action="store_true", help="아카이브 문서는 건너뛰고 검토리스트 사례만 채움")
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
    totals = {"files": 0, "chunks": 0, "embedded": 0, "skipped": 0, "no_text": 0, "new_files": 0, "relabeled": 0}
    seen_paths = set()
    stopped = False
    # 현장 별칭 목록을 새로 읽어 문서마다 현장·용도 꼬리표를 붙인다
    project_registry.load_registry(sync.SYSTEM_INDEX_DIR, ttl=0)
    if args.reviews_only:
        files = []
        seen_paths = None  # 아카이브 조각 정리는 하지 않음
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
        totals["relabeled"] += stats.get("relabeled", 0)
        if stats["stopped"]:
            stopped = True
            print("[일시 중지] 임베딩 한도 또는 키 문제로 멈췄습니다. 같은 명령을 다시 실행하면 이어서 채웁니다.")
            break

    # 검토리스트 사례 (review_list_ingest.py가 모아 둔 00_시스템인덱스/review_items.json)
    review_ids = set()
    if not stopped:
        items = review_list_ingest.load_items(sync.SYSTEM_INDEX_DIR)
        proj_root = project_registry.project_root_from_storage(sync.SERVER_STORAGE_PATH)
        r_ids, r_docs, r_metas = review_list_ingest.review_chunks(items, rel_root=proj_root)
        print("[재구축] 검토리스트 사례 {0}건 → 조각 {1}개".format(len(items), len(r_ids)), flush=True)
        # 체크리스트(디지털목업·설계검토 품질·BuilderHub-Q)는 checklist_ingest.py가 모아 둔 checklist_items.json
        c_items, c_finds = checklist_ingest.load(sync.SYSTEM_INDEX_DIR)
        c_ids, c_docs, c_metas = checklist_ingest.checklist_chunks(c_items, c_finds, rel_root=proj_root)
        print("[재구축] 체크리스트 항목 {0}개·지적 {1}건 → 조각 {2}개".format(len(c_items), len(c_finds), len(c_ids)), flush=True)
        r_ids, r_docs, r_metas = r_ids + c_ids, r_docs + c_docs, r_metas + c_metas
        review_ids = set(r_ids)
        totals["chunks"] += len(r_ids)
        if r_ids and not args.dry_run:
            for i in range(0, len(r_ids), 200):
                stats = vector_store.upsert_chunks(col, embeddings, r_ids[i:i + 200], r_docs[i:i + 200], r_metas[i:i + 200])
                totals["embedded"] += stats["embedded"]
                totals["skipped"] += stats["skipped"]
                totals["relabeled"] += stats.get("relabeled", 0)
                print("[검토사례 {0}/{1}]".format(min(i + 200, len(r_ids)), len(r_ids)), flush=True)
                if stats["stopped"]:
                    stopped = True
                    break

    if not args.dry_run and not stopped:
        data = col.get(include=["metadatas"])
        gone = []
        for cid, m in zip(data.get("ids", []), data.get("metadatas", [])):
            if not m:
                continue
            if str(m.get("chunk_type", "")).startswith("검토사례"):
                if cid not in review_ids:
                    gone.append(cid)  # 목록에서 빠진(중복 정리·원본 삭제) 사례
            elif seen_paths is not None and m.get("drive_link") not in seen_paths:
                gone.append(cid)  # 서버에서 사라진(이동·삭제된) 파일의 조각
        if gone:
            col.delete(ids=gone)
            print("[정리] 더 이상 없는 자료의 조각 {0}개 삭제".format(len(gone)))

    print("[재구축 결과] 문서 {files}개 / 조각 {chunks}개 / 새로 임베딩 {embedded} / 기존 유지 {skipped} / "
          "본문 없음 {no_text} / 아직 동기화 안 된 새 파일 {new_files} / 꼬리표만 갱신 {relabeled}".format(**totals))
    print("[재구축] 로컬 벡터DB 조각 수:", col.count(), "/ 소요 {0:.0f}초".format(time.time() - t0))
    if not args.dry_run and not stopped and not args.no_publish:
        from data_pipeline import vector_db_sync
        vector_db_sync.safe_publish()
    return 0


if __name__ == "__main__":
    sys.exit(main())
