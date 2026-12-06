# -*- coding: utf-8 -*-
"""
pyRevit 버튼: BF 프로젝트 템플릿(.rte)의 뷰 템플릿·뷰 필터·프로젝트 매개변수·뷰 목록을 JSON으로 뽑는다.
챗봇 검색DB가 이 JSON을 읽어 .rte를 검색할 수 있게 한다 (data_pipeline/rte_template_info.py).

- .rte 원본은 읽기만 하고 저장하지 않고 닫는다 (Close(False)).
- 결과: OUT_DIR\\<파일명>.rte.json  (이 PC 로컬, 서버에 쓰지 않음)
- IronPython 2.7 / CPython 엔진 모두에서 돈다.
"""
__title__ = "템플릿\n정보 추출"

import io
import json
import os
import datetime

from Autodesk.Revit.DB import (BasicFileInfo, BuiltInParameter, Category, CategoryType, FilteredElementCollector, ParameterFilterElement, View, ViewType,
                               InstanceBinding)

# 비워 두면 실행할 때 폴더를 고르게 한다
RTE_DIR = r""   # 예: \\172.17.100.2\...\99_bf_archive\BIM_File_Folder
OUT_DIR = r""   # 예: C:\...\BIM-AI\data_cache\rte_info

app = __revit__.Application


def pick_folder(current, title):
    if current and os.path.isdir(current):
        return current
    from pyrevit import forms
    return forms.pick_folder(title=title)


def s(v):
    try:
        return u"{0}".format(v)
    except Exception:
        return ""


def safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def param_text(view, bip):
    p = safe(lambda: view.get_Parameter(bip))
    if p is None or not p.HasValue:
        return None
    return safe(lambda: p.AsValueString()) or safe(lambda: p.AsString())


def top_categories(doc):
    cats = []
    for c in doc.Settings.Categories:
        if c.CategoryType in (CategoryType.Model, CategoryType.Annotation):
            cats.append(c)
    return cats


def template_info(doc, v, cats):
    d = {
        "name": v.Name,
        "view_type": s(v.ViewType),
        "scale": safe(lambda: v.Scale),
        "detail_level": safe(lambda: s(v.DetailLevel)),
        "discipline": param_text(v, BuiltInParameter.VIEW_DISCIPLINE),
        "display_style": safe(lambda: s(v.DisplayStyle)),
        "phase_filter": param_text(v, BuiltInParameter.VIEW_PHASE_FILTER),
        "filters": [],
        "hidden_categories": [],
    }
    for fid in safe(lambda: list(v.GetFilters()), []) or []:
        f = doc.GetElement(fid)
        d["filters"].append({"name": f.Name if f else s(fid),
                             "visible": safe(lambda: v.GetFilterVisibility(fid), True)})
    for c in cats:
        if safe(lambda: v.GetCategoryHidden(c.Id), False):
            d["hidden_categories"].append(c.Name)
    return d


def extract(path):
    info = {"file_name": os.path.basename(path), "source_path": path,
            "source_mtime": datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M"),
            "revit_version": safe(lambda: s(BasicFileInfo.Extract(path).Format)) or safe(lambda: s(BasicFileInfo.Extract(path).SavedInVersion)),
            "extracted_with": s(app.VersionNumber),
            "extracted_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}
    doc = app.OpenDocumentFile(path)
    try:
        cats = top_categories(doc)
        views = [v for v in FilteredElementCollector(doc).OfClass(View).ToElements()]
        info["view_templates"] = sorted([template_info(doc, v, cats) for v in views if v.IsTemplate],
                                        key=lambda t: (t["view_type"], t["name"]))
        listing = {}
        for v in views:
            if v.IsTemplate or v.ViewType in (ViewType.Internal, ViewType.Undefined, ViewType.ProjectBrowser,
                                              ViewType.SystemBrowser):
                continue
            listing.setdefault(s(v.ViewType), []).append(v.Name)
        info["views"] = dict((k, sorted(n)) for k, n in listing.items())
        info["filters"] = []
        for f in FilteredElementCollector(doc).OfClass(ParameterFilterElement).ToElements():
            names = []
            for cid in safe(lambda: list(f.GetCategories()), []) or []:
                c = safe(lambda: Category.GetCategory(doc, cid))
                names.append(c.Name if c else s(cid))
            info["filters"].append({"name": f.Name, "categories": sorted(names)})
        info["filters"].sort(key=lambda x: x["name"])
        params = []
        it = doc.ParameterBindings.ForwardIterator()
        while it.MoveNext():
            b = it.Current
            params.append({"name": it.Key.Name,
                           "binding": "인스턴스" if isinstance(b, InstanceBinding) else "유형",
                           "categories_count": safe(lambda: b.Categories.Size, 0)})
        info["project_parameters"] = sorted(params, key=lambda x: x["name"])
    finally:
        doc.Close(False)
    return info


def main():
    rte_dir = pick_folder(RTE_DIR, ".rte 템플릿이 있는 폴더")
    out_dir = pick_folder(OUT_DIR, "결과(JSON)를 저장할 폴더")
    if not rte_dir or not out_dir:
        return
    files = []
    for root, _dirs, names in os.walk(rte_dir):
        for n in names:
            if n.lower().endswith(".rte") and not n.startswith("~$"):
                files.append(os.path.join(root, n))
    ok, failed = 0, []
    for path in sorted(files):
        try:
            data = extract(path)
            with io.open(os.path.join(out_dir, os.path.basename(path) + ".json"), "w", encoding="utf-8") as f:
                f.write(s(json.dumps(data, ensure_ascii=True, indent=1)))
            ok += 1
            print(u"[완료] {0}: 뷰 템플릿 {1}개, 필터 {2}개, 매개변수 {3}개".format(
                os.path.basename(path), len(data["view_templates"]), len(data["filters"]), len(data["project_parameters"])))
        except Exception as e:
            failed.append(path)
            print(u"[실패] {0}: {1}".format(path, e))
    print(u"끝: 성공 {0}개, 실패 {1}개 / 결과 폴더 {2}".format(ok, len(failed), out_dir))


main()
