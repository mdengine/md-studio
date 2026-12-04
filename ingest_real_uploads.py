from __future__ import annotations

import json
import shutil
from pathlib import Path

STORAGE_DIR = Path(r"c:\Task\Project\md-studio\data\storage")
ARTIFACTS_DIR = Path(r"c:\Task\Project\md-studio\data\artifacts")
TENANT = "tenant-enterprise"

docs_manifests = [
    ("JAVA jan-2014 slide", "90cacfe08a6cbee45738198f041c5506d23cc346ce41165c80eabf58a24e29f4"),
    ("javabooks_book - Copy", "c44cb54b1c801a1c8294acb66f3e43b8b2089852262fe915a01b02b032d0558c"),
    ("SCJP_Sun_Certified_Programmer_for_Java_6_Exam_310-065", "c16140be37be42db4fe635c07149e3662ee3baaf3e0ba15e1d7831e71c99d1d4"),
    ("_Pearson_ - Algorithms_ 4th ed. - _Sedgewick_ Wayne_", "1b144fcd44975ecb1c9136757f8abea6e5e3ed5a53dceb758ea68e1d247fb4c3"),
]

docs_list = []

for folder_name, doc_id in docs_manifests:
    src_dir = ARTIFACTS_DIR / TENANT / folder_name
    if not src_dir.exists():
        src_dir = ARTIFACTS_DIR / folder_name
    
    mf_file = src_dir / "manifest.json"
    conv_file = src_dir / "converted.md"
    enr_file = src_dir / "enriched.md"
    
    mf = json.loads(mf_file.read_text(encoding="utf-8"))
    raw_content = conv_file.read_text(encoding="utf-8") if conv_file.exists() else ""
    enr_content = enr_file.read_text(encoding="utf-8") if enr_file.exists() else raw_content
    
    # Destination in storage
    dest_dir = STORAGE_DIR / TENANT / "documents" / doc_id / "artifacts"
    dest_dir.mkdir(parents=True, exist_ok=True)
    
    # Copy essential artifact files
    for item in src_dir.iterdir():
        target = dest_dir / item.name
        if item.is_file():
            shutil.copy2(item, target)
        elif item.is_dir() and item.name in ("chunks", "images"):
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(item, target)
    
    fn = mf.get("filename")
    doc_entry = {
        "document_id": doc_id,
        "tenant_id": TENANT,
        "filename": fn,
        "file_type": mf.get("file_type"),
        "file_size_bytes": mf.get("file_size_bytes"),
        "raw_content": raw_content,
        "enriched_content": enr_content,
        "created_at": mf.get("created_at", 1795730000.0),
        "chunks_count": mf.get("chunks_count", 0),
        "tables_count": mf.get("tables_count", 0),
        "images_count": mf.get("images_count", 0),
        "ocr_operations_count": mf.get("ocr_operations_count", 0),
        "status": "processed",
        "metadata": {
            "storage_path": f"/uploads/{fn}",
            "source_uri": f"file:///uploads/{fn}",
            "original_source": "data/uploads",
        },
        "processing_logs": mf.get("processing_logs", []),
    }
    docs_list.append(doc_entry)
    print(f"Staged storage document: {fn} ({doc_id[:16]}...)")

doc_json_file = STORAGE_DIR / TENANT / "documents.json"
doc_json_file.write_text(json.dumps(docs_list, indent=2), encoding="utf-8")
print(f"Successfully wrote {doc_json_file} with {len(docs_list)} real documents.")

# Remove any document directories in storage that are not one of the 4 real IDs
docs_dir = STORAGE_DIR / TENANT / "documents"
real_ids = {d[1] for d in docs_manifests}
if docs_dir.exists():
    for child in docs_dir.iterdir():
        if child.is_dir() and child.name not in real_ids:
            shutil.rmtree(child, ignore_errors=True)
            print(f"Removed non-real document dir: {child.name}")

# Clean up tenants.json to only contain tenant-enterprise
tenants_file = STORAGE_DIR / "tenants.json"
tenants_data = [
    {
        "tenant_id": "tenant-enterprise",
        "name": "Enterprise Production",
        "description": "Enterprise production knowledge corpus with verified uploaded datasets.",
        "role": "admin"
    }
]
tenants_file.write_text(json.dumps(tenants_data, indent=2), encoding="utf-8")
print(f"Cleaned {tenants_file} to single tenant-enterprise.")
