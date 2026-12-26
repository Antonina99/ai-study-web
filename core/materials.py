"""第 19 期补充资料。仅导入时访问外部目录，运行时只读本地副本。"""
import json
import re
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
FILES = ASSETS / "material_files"
LINKS = json.loads((ASSETS / "course_links.json").read_text(encoding="utf8"))
LESSONS = {}
for row in (ASSETS / "lessons.txt").read_text(encoding="utf8").splitlines():
    number, focus, case, interview, scripts = row.split("|")
    LESSONS[number] = ([focus, case, interview], scripts.split(",") if scripts else [])


def redact(text):
    text = re.sub(r"(?i)\b(?:sk-|sk_|pk-lf-|ghp_|AKIA)[a-z0-9_-]{10,}", "[已隐藏]", text)
    text = re.sub(r"(?i)(?<!\d)1[3-9]\d{9}(?!\d)", "[号码已隐藏]", text)
    return re.sub(
        r"""(?im)^.*(?:api[_ -]?key|secret|access[_ -]?key|password|passwd|authorization|access_token|bearer |密钥|密码|口令|提取码|邀请码|微信号|://[^/\s]+:[^/\s]+@).*$""",
        "# [敏感配置已省略]", text)


def import_files(source):
    from core.kb import parse_docx

    FILES.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for number, (_, scripts) in LESSONS.items():
        folder, = source.glob(number + "-*")
        dest = FILES / number
        dest.mkdir(exist_ok=True)
        entries = {}
        manifest[number] = {"title": folder.name, "files": entries}
        for path in sorted(folder.glob("*")):
            if path.suffix == ".pdf":
                shutil.copyfile(path, dest / path.name)
            elif path.match("笔记*.txt"):
                (dest / path.name).write_text(redact(path.read_text(encoding="utf-8-sig")), encoding="utf8")
            else:
                continue
            entries[path.name] = path.name
        for stem in scripts:
            name = stem + ".py"
            if number == "27":
                archive = folder / "CASE-AI质检.zip"
                with zipfile.ZipFile(archive) as z:
                    member = "CASE-AI质检/" + name
                    content = z.read(member).decode("utf-8-sig")
                    entries[name] = archive.name + "/" + member
            else:
                paths = sorted(folder.rglob(name), key=lambda p: (
                    not p.is_relative_to(folder / "RAG-cy"), len(p.parts), str(p)))
                path = paths[0]
                content = path.read_text(encoding="utf-8-sig")
                entries[name] = path.relative_to(folder).as_posix()
            (dest / name).write_text(redact(content), encoding="utf8")
    notes = FILES / "notes"
    notes.mkdir(exist_ok=True)
    for title in LINKS:
        path = ROOT / "课程原文及导读" / (title + "_笔记.docx")
        if path.exists() and parse_docx(path):
            shutil.copyfile(path, notes / path.name)
    (FILES / "index.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")


def catalog():
    try:
        return json.loads((FILES / "index.json").read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {}


def local_note(title):
    if title in LINKS:
        path = FILES / "notes" / (title + "_笔记.docx")
        if path.is_file():
            return path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    import_files(parser.parse_args().folder)
