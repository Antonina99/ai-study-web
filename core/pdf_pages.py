"""一次性离线提取，使用已安装 pypdf 的工具环境，不由 Streamlit 导入。"""
import hashlib
import json
from pathlib import Path


def extract(root):
    from pypdf import PdfReader

    for path in sorted(root.glob("*/*.pdf")):
        output = path.with_suffix(".pages.json")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if output.exists() and json.loads(output.read_text("utf8"))["sha256"] == digest:
            continue
        pages = [page.extract_text() or "" for page in PdfReader(path).pages]
        tmp = output.with_suffix(".tmp")
        tmp.write_text(json.dumps({"sha256": digest, "pages": pages}, ensure_ascii=False), "utf8")
        tmp.replace(output)
        print(path.name, len(pages), sum(not page.strip() for page in pages), flush=True)


if __name__ == "__main__":
    extract(Path(__file__).resolve().parents[1] / "assets" / "material_files")
