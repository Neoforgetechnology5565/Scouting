import base64
import io
import pathlib
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
import build_launcher  # noqa: E402


def test_one_click_launcher_carries_a_working_app(tmp_path, monkeypatch):
    monkeypatch.setattr(build_launcher, "ROOT", tmp_path)
    (tmp_path / "dist").mkdir()
    real = pathlib.Path(__file__).resolve().parent.parent
    monkeypatch.setattr(build_launcher, "payload", lambda: _zip_of(real))
    out = build_launcher.build()
    raw = out.read_bytes()
    assert raw.count(b"\r\n") == raw.count(b"\n")  # CRLF only: cmd.exe needs it
    lines = raw.decode("ascii").split("\r\n")
    assert lines.count(build_launcher.MARKER) == 1
    i = lines.index(build_launcher.MARKER)
    assert lines[i - 2] == "exit /b 1"  # script can never fall through into the payload
    assert not any(l.rstrip().endswith("(") for l in lines[:i])  # no paren blocks (cmd quirks)
    z = zipfile.ZipFile(io.BytesIO(base64.b64decode("".join(lines[i + 1:]))))
    names = set(z.namelist())
    assert {"app/main.py", "requirements.txt", ".env.example"} <= names
    assert not any(n.startswith(("tests/", "docs/")) for n in names)


def _zip_of(root):
    import subprocess
    files = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True,
                           check=True).stdout.split()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            if f.startswith(build_launcher.INCLUDE):
                z.write(root / f, f)
    return buf.getvalue()
