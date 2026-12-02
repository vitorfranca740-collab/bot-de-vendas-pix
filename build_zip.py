"""Gera o bot.zip pronto para a Discloud (arquivos na RAIZ do zip, sem pasta intermediária).

Uso:  python build_zip.py
Se existir um arquivo .env ao lado deste script, ele entra no zip (a Discloud precisa dele).
"""
from __future__ import annotations

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "bot.zip"

INCLUDE_FILES = ["main.py", "config.py", "requirements.txt", "discloud.config", ".env"]
INCLUDE_DIRS = ["cogs", "database", "services", "utils", "views", "assets"]
SKIP_PARTS = {"__pycache__"}


def main() -> None:
    files: list[Path] = [ROOT / name for name in INCLUDE_FILES if (ROOT / name).exists()]
    for folder in INCLUDE_DIRS:
        for path in sorted((ROOT / folder).rglob("*")):
            if path.is_file() and not (SKIP_PARTS & set(path.parts)) and path.suffix != ".pyc":
                files.append(path)

    with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            zf.write(path, path.relative_to(ROOT).as_posix())

    print(f"✅ {OUTPUT.name} criado com {len(files)} arquivos.")
    if not (ROOT / ".env").exists():
        print("⚠️  Não há .env na pasta: adicione o seu .env na RAIZ do zip antes de enviar à Discloud.")


if __name__ == "__main__":
    main()
