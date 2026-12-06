"""
레빗 패밀리 목록(색인) 만들기.

사내 서버 00_레빗_패밀리 폴더의 .rfa를 레빗 없이 읽어(파일 안 PartAtom 정보) 챗봇이 쓰는
패밀리 목록 JSON(00_시스템인덱스/revit_family_index.json)을 만든다.
원본 .rfa는 읽기만 하고 고치지 않는다. 지난번 목록에서 수정일·크기가 같은 파일은 다시 읽지 않는다.

사용법 (BIM-AI 폴더에서):
    python data_pipeline/family_index.py            # 기본 폴더(99_bf_archive/BIM_File_Folder/00_레빗_패밀리)
    python data_pipeline/family_index.py --root "\\\\서버\\...\\00_레빗_패밀리"
'BF 파일 분석 & 동기화'를 돌리면 끝에 이 목록도 함께 갱신된다.
"""
import argparse
import datetime
import json
import os
import re
import sys

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

FAMILY_INDEX_FILENAME = "revit_family_index.json"
FAMILY_FOLDER_NAME = "00_레빗_패밀리"
INDEX_SCHEMA_VERSION = 1
MAX_TYPES = 30
MAX_PARAMS_PER_TYPE = 15


def default_family_root(archive_root):
    return os.path.join(archive_root, "BIM_File_Folder", FAMILY_FOLDER_NAME)


def _param_names(param_strings):
    """'그룹: 이름=값단위' 또는 '이름=값' 문자열에서 매개변수 이름만 뽑는다."""
    names = []
    for s in param_strings:
        left = str(s).split("=", 1)[0]
        name = left.split(": ", 1)[-1].strip()
        if name and name not in names:
            names.append(name)
    return names


def family_record(info, full_path, rel_path, size_mb, mtime_str):
    types = info.get("types") or []
    type_param_names = []
    for _, vals in types:
        for n in _param_names(vals):
            if n not in type_param_names:
                type_param_names.append(n)
    return {
        "name": info.get("name") or os.path.splitext(os.path.basename(full_path))[0],
        "file_name": os.path.basename(full_path),
        "version_folder": info.get("version_folder", ""),
        "revit_version": info.get("revit_version", ""),
        "discipline": info.get("discipline", ""),
        "category": info.get("category", ""),
        "manufacturers": info.get("manufacturers") or [],
        "type_count": len(types),
        "types": [{"name": t, "params": list(vals[:MAX_PARAMS_PER_TYPE])} for t, vals in types[:MAX_TYPES]],
        "type_param_names": type_param_names[:40],
        "family_params": list((info.get("family_params") or [])[:40]),
        "size_mb": size_mb,
        "modified_at": mtime_str,
        "rel_path": rel_path,
        "server_path": full_path,
    }


def _read_previous(out_path):
    try:
        with open(out_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("schema_version") == INDEX_SCHEMA_VERSION:
            return {r["server_path"]: r for r in data.get("families", []) if r.get("server_path")}
    except Exception:
        pass
    return {}


def build_family_index(family_root, out_path, parse_fn=None, server_root=None, verbose=True):
    """
    family_root 아래 .rfa를 모두 읽어 out_path에 JSON으로 저장한다.
    반환: (패밀리 수, 새로 읽은 수, 실패 목록)
    """
    if parse_fn is None:
        from data_pipeline.hybrid_server_sync import parse_rfa_family as parse_fn
    if not os.path.isdir(family_root):
        raise FileNotFoundError("패밀리 폴더를 찾을 수 없습니다: {0}".format(family_root))
    rel_base = server_root or os.path.dirname(family_root)

    prev = _read_previous(out_path)
    families, failed, parsed = [], [], 0
    for root, dirs, files in os.walk(family_root):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for fname in sorted(files):
            if not fname.lower().endswith(".rfa") or fname.startswith(("~$", ".")):
                continue
            # 레빗이 저장할 때 남기는 백업(이름.0001.rfa)은 빼고 본 파일만 올린다
            if re.search(r"\.\d{4}\.rfa$", fname, re.IGNORECASE):
                continue
            full_path = os.path.join(root, fname)
            rel_path = os.path.relpath(full_path, rel_base).replace("\\", "/")
            try:
                st = os.stat(full_path)
                size_mb = round(st.st_size / (1024 * 1024), 2)
                mtime_str = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
            except OSError as e:
                failed.append((full_path, str(e)))
                continue

            old = prev.get(full_path)
            if old and old.get("size_mb") == size_mb and old.get("modified_at") == mtime_str:
                families.append(old)
                continue
            try:
                info = parse_fn(full_path, rel_path=rel_path)
            except Exception as e:
                info = None
                failed.append((full_path, str(e)[:200]))
            parsed += 1
            if not info:
                # 정보를 못 읽어도 파일명·폴더로는 찾을 수 있게 남긴다
                parts = rel_path.split("/")
                info = {
                    "name": os.path.splitext(fname)[0],
                    "version_folder": next((p for p in parts if p.lower().startswith("ver_")), ""),
                    "discipline": next((p for p in parts if p in ("건축", "구조", "MEP", "가설", "부대토목", "주석", "공통")), ""),
                }
            families.append(family_record(info, full_path, rel_path, size_mb, mtime_str))
            if verbose and parsed % 100 == 0:
                print("  ... {0}개 읽음".format(parsed))

    families.sort(key=lambda r: (r.get("version_folder", ""), r.get("discipline", ""), r.get("name", "")))
    payload = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "family_root": family_root,
        "families": families,
    }
    tmp_path = out_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp_path, out_path)
    return len(families), parsed, failed


def main():
    ap = argparse.ArgumentParser(description="레빗 패밀리 목록(챗봇 검색용) 만들기")
    ap.add_argument("--root", help="패밀리 폴더 (기본: 99_bf_archive/BIM_File_Folder/00_레빗_패밀리)")
    ap.add_argument("--out", help="저장할 JSON (기본: 00_시스템인덱스/revit_family_index.json)")
    args = ap.parse_args()

    from data_pipeline import hybrid_server_sync as sync
    root = args.root or default_family_root(sync.ARCHIVE_ROOT_DIR)
    out = args.out or os.path.join(sync.SYSTEM_INDEX_DIR, FAMILY_INDEX_FILENAME)
    print("[패밀리 목록] 폴더:", root)
    total, parsed, failed = build_family_index(root, out, server_root=sync.SERVER_STORAGE_PATH)
    print("[패밀리 목록] {0}개 저장 (새로 읽음 {1}개, 실패 {2}개) -> {3}".format(total, parsed, len(failed), out))
    for p, err in failed[:20]:
        print("  실패:", p, err)


if __name__ == "__main__":
    main()
