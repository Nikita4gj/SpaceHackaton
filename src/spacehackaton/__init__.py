"""Точка входа пакета: запуск Streamlit-интерфейса."""

import subprocess
import sys
from pathlib import Path


def main() -> None:
    app_path = Path(__file__).resolve().parent / "ui" / "app.py"
    proc = subprocess.run([sys.executable, "-m", "streamlit", "run", str(app_path)], check=False)
    raise SystemExit(proc.returncode)
