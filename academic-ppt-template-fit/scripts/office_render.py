"""Render the editable PPTX to a real PDF/PNG preview.

Preferred order: LibreOffice (headless) -> Microsoft PowerPoint COM on Windows
-> honest ``unavailable``.  A PDF is useful on its own; PNGs are generated with
poppler's ``pdftoppm`` or PyMuPDF when either is present.  No renderer is
emulated: a missing one is reported, never faked.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional


def _run(cmd: List[str], timeout: int = 240) -> Dict[str, Any]:
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return {
            "ok": proc.returncode == 0,
            "code": proc.returncode,
            "stdout": proc.stdout.decode("utf-8", "replace")[-4000:],
            "stderr": proc.stderr.decode("utf-8", "replace")[-4000:],
        }
    except Exception as exc:
        return {"ok": False, "code": None, "stdout": "", "stderr": repr(exc)[:500]}


def _soffice() -> Optional[str]:
    for name in ("soffice", "libreoffice"):
        path = shutil.which(name)
        if path:
            return path
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice",
        "/usr/local/bin/soffice",
        "/opt/libreoffice/program/soffice",
    ):
        if os.path.exists(candidate):
            return candidate
    return None


def _powerpoint_export(src: str, pdf: str) -> Dict[str, Any]:
    """Export through PowerPoint COM.

    The path is passed inside a BOM-encoded ``.ps1`` file, not through
    ``-Command``: command-line text is encoded in the console code page, which
    corrupts non-ASCII directories and makes PowerPoint report a bad file.
    """
    if os.name != "nt":
        return {"ok": False, "code": None, "stdout": "", "stderr": "PowerPoint COM is Windows-only"}
    script_path = os.path.join(tempfile.gettempdir(), f"pptx_export_{os.getpid()}.ps1")
    src_q = src.replace("'", "''")
    pdf_q = pdf.replace("'", "''")
    body = (
        "$ErrorActionPreference='Stop'\n"
        "$ppt=New-Object -ComObject PowerPoint.Application\n"
        "$ppt.DisplayAlerts=1\n"
        "try {\n"
        f"  $pres=$ppt.Presentations.Open('{src_q}',$true,$false,$false)\n"
        f"  $pres.SaveAs('{pdf_q}',32)\n"
        "  $pres.Close()\n"
        "} finally {\n"
        "  $ppt.Quit()\n"
        "}\n"
    )
    try:
        with open(script_path, "w", encoding="utf-8-sig") as fh:
            fh.write(body)
    except Exception as exc:
        return {"ok": False, "code": None, "stdout": "", "stderr": f"cannot write script: {exc}"}
    res = _run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-File", script_path], timeout=240)
    try:
        os.remove(script_path)
    except OSError:
        pass
    return res


def _pdf_to_png(pdf: str, out_dir: str, dpi: int = 110) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.lower().startswith("slide") and name.lower().endswith(".png"):
            try:
                os.remove(os.path.join(out_dir, name))
            except OSError:
                pass
    prefix = os.path.join(out_dir, "slide")
    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm:
        res = _run([pdftoppm, "-png", "-r", str(dpi), pdf, prefix], timeout=180)
        if res["ok"]:
            return sorted(
                os.path.join(out_dir, n) for n in os.listdir(out_dir)
                if n.lower().startswith("slide") and n.lower().endswith(".png")
            )
    try:
        import fitz  # type: ignore
        doc = fitz.open(pdf)
        paths: List[str] = []
        for i, page in enumerate(doc, 1):
            pix = page.get_pixmap(dpi=dpi)
            p = os.path.join(out_dir, f"slide-{i:02d}.png")
            pix.save(p)
            paths.append(p)
        doc.close()
        return sorted(paths)
    except Exception:
        return []


def render(pptx_path: str, out_dir: str, dpi: int = 110) -> Dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    if not os.path.exists(pptx_path):
        return {"preview_status": "unavailable", "preview_reason": "PPTX not found", "pdf": None, "png": []}

    tmp = os.path.join(out_dir, "_render_tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    pdf_tmp = os.path.join(tmp, "slides.pdf")
    renderer = ""
    result: Dict[str, Any] = {"ok": False, "stderr": ""}

    soffice = _soffice()
    if soffice:
        renderer = "libreoffice"
        env_arg = []
        if os.name != "nt":
            # isolated profile directory: avoids "another instance is running" locks in sandboxes
            env_arg = ["-env:UserInstallation=file://" + os.path.join(tmp, "lo_profile").replace("\\", "/")]
        result = _run([soffice, "--headless", "--norestore", *env_arg, "--convert-to", "pdf",
                       "--outdir", tmp, pptx_path], timeout=240)
        produced = os.path.join(tmp, "slides.pdf")
        if not os.path.exists(produced):
            produced = os.path.join(tmp, os.path.splitext(os.path.basename(pptx_path))[0] + ".pdf")
        if os.path.exists(produced):
            pdf_tmp = produced
            result["ok"] = True
    if not result.get("ok") or not os.path.exists(pdf_tmp):
        if os.name == "nt":
            renderer = "powerpoint-com"
            result = _powerpoint_export(os.path.abspath(pptx_path), os.path.abspath(pdf_tmp))
    if not result.get("ok") or not os.path.exists(pdf_tmp) or os.path.getsize(pdf_tmp) < 1000:
        shutil.rmtree(tmp, ignore_errors=True)
        return {
            "preview_status": "unavailable",
            "preview_reason": (result.get("stderr") or "no PDF renderer (LibreOffice/PowerPoint) available")[-600:],
            "renderer": renderer or None,
            "pdf": None,
            "png": [],
        }

    pdf_path = os.path.join(out_dir, "slides.pdf")
    try:
        shutil.copy2(pdf_tmp, pdf_path)
    except Exception as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        return {"preview_status": "unavailable", "preview_reason": f"PDF copy failed: {exc}",
                "renderer": renderer, "pdf": None, "png": []}
    shutil.rmtree(tmp, ignore_errors=True)

    png_dir = os.path.join(out_dir, "preview")
    pngs = _pdf_to_png(pdf_path, png_dir, dpi=dpi)
    if not pngs:
        return {"preview_status": "partial",
                "preview_reason": "PDF rendered, PNG preview unavailable (no pdftoppm/PyMuPDF)",
                "renderer": renderer, "pdf": pdf_path, "png": []}
    return {"preview_status": "ok", "preview_reason": "", "renderer": renderer,
            "pdf": pdf_path, "png": pngs, "png_count": len(pngs)}
