"""Create a source package with an explicit allowlist: no .env, database, logs or virtualenv."""
import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from radar import ROOT, VN, console_utf8


def source_files(root=ROOT):
    root = Path(root)
    files = list(root.glob("*.py"))
    for name in ["README.md", "DEPLOY.md", "PRODUCT.md", "DESIGN.md", "requirements.txt", "requirements-dev.txt",
                 "pyproject.toml", ".python-version", ".env.example", ".gitignore", ".gitattributes", ".vercelignore", "market-context.json", "vercel.json"]:
        path = root/name
        if path.is_file(): files.append(path)
    extensions = {".py", ".html", ".js", ".cjs", ".css", ".ps1", ".md", ".yml", ".yaml", ".sql", ".gz"}
    for directory in ["web", "cloud", "api", "scripts", "qa", "docs", ".github", "supabase"]:
        files.extend(p for p in (root/directory).rglob("*") if p.is_file() and p.suffix in extensions and "__pycache__" not in p.parts)
    return sorted({p for p in files if not p.is_symlink()}, key=lambda p:str(p.relative_to(root)))


def package(target, root=ROOT):
    target, root = Path(target), Path(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = {}
    with ZipFile(target, "x", ZIP_DEFLATED) as archive:
        for path in source_files(root):
            name = path.relative_to(root).as_posix()
            if any(part in {".env", ".venv", ".git", "data"} for part in Path(name).parts):
                raise ValueError("Private path in package allowlist")
            archive.write(path,name)
            manifest[name] = sha256(path.read_bytes()).hexdigest()
        archive.writestr("PACKAGE-MANIFEST.json", json.dumps({"created_at":datetime.now(VN).isoformat(),
            "files":manifest,"excluded":".env, .venv, data, databases, logs, personal browser profiles",
            "start":"python app.py; open http://127.0.0.1:8765/?source=demo"},ensure_ascii=False,indent=2))
    with ZipFile(target) as archive:
        if archive.testzip() is not None: raise ValueError("Archive integrity failed")
    return {"path":str(target.resolve()),"files":len(manifest),"bytes":target.stat().st_size,
            "sha256":sha256(target.read_bytes()).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path)
    args = parser.parse_args();console_utf8()
    target = args.output or ROOT/"data"/"deliverables"/("ForeignFlowRadar-source-"+datetime.now(VN).strftime("%Y%m%d-%H%M%S")+".zip")
    print(json.dumps(package(target),ensure_ascii=False,indent=2))
