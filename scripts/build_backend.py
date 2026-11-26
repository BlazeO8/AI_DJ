"""Builds build/backend (PyInstaller one-folder) and copies ffmpeg into build/ffmpeg.
Run on the OS you are packaging for.  Needs: pip install pyinstaller flask numpy scipy ; ffmpeg (full build with rubberband + libmp3lame) on PATH
or pass --ffmpeg /path/to/ffmpeg(.exe)."""
import argparse, os, shutil, subprocess, sys
from pathlib import Path
root = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser(); ap.add_argument("--ffmpeg"); ap.add_argument("--ffprobe"); a = ap.parse_args()
out = root / "build"; shutil.rmtree(out, ignore_errors=True); out.mkdir()
sep = ";" if os.name == "nt" else ":"
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--name", "mashup-backend", "--distpath", str(out / "_dist"), "--workpath", str(out / "_work"),
                "--specpath", str(out), "--paths", str(root / "backend"), "--add-data", f"{root / 'frontend'}{sep}frontend",
                "--hidden-import", "requirements_parser", "--hidden-import", "stems", "--hidden-import", "folder",
                str(root / "backend" / "app.py")], check=True)
shutil.move(str(out / "_dist" / "mashup-backend"), str(out / "backend"))
ff = a.ffmpeg or shutil.which("ffmpeg"); fp = a.ffprobe or shutil.which("ffprobe")
if not ff or not fp:
    sys.exit("ffmpeg/ffprobe not found: install a full build or pass --ffmpeg and --ffprobe")
(out / "ffmpeg").mkdir()
shutil.copy(ff, out / "ffmpeg"); shutil.copy(fp, out / "ffmpeg")
print("backend + ffmpeg ready in", out, "-> now run: npm install && npm run dist:win (or dist:mac)")
