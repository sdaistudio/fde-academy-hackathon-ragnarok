"""Turns an uploaded photo, scan, PDF or voice note into text, with free tools that run on the machine.
Images: Tesseract if it is installed (the Dockerfile installs it), else Apple's on-device Vision reader on a Mac.
Audio:  mlx-whisper on a Mac, faster-whisper elsewhere, else Groq's free Whisper endpoint if GROQ_API_KEY is set.
Nothing is kept: the upload is written to a temporary file, read, and deleted."""
import importlib.util, os, re, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
VISION_SRC, VISION_BIN = os.path.join(HERE, "ocr_vision.swift"), os.path.join(HERE, ".cache", "ocr_vision")
IMAGE, AUDIO = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic"), (".wav", ".mp3", ".m4a", ".webm", ".ogg", ".oga", ".mp4", ".aac", ".flac", ".opus")
HINT = "LaneSure motor insurance claims desk. Claim number CL-26-0001847. Garage G-114. Policy LS-PC-26-015836. Nil Depreciation, cashless, deductible, surveyor, payable amount."
MAX_BYTES = 15 * 1024 * 1024


def ocr_engine():
    if shutil.which("tesseract"):
        return "tesseract"
    if sys.platform == "darwin" and (os.path.exists(VISION_BIN) or shutil.which("swiftc")):
        return "apple-vision"
    return None


def stt_engine():
    if sys.platform == "darwin" and importlib.util.find_spec("mlx_whisper") and shutil.which("ffmpeg"):
        return "mlx-whisper"
    if importlib.util.find_spec("faster_whisper"):
        return "faster-whisper"
    if os.environ.get("GROQ_API_KEY"):
        return "groq-whisper"
    return None


def _ocr(path):
    eng = ocr_engine()
    if eng == "tesseract":
        return subprocess.run(["tesseract", path, "stdout"], capture_output=True, text=True, timeout=50).stdout, eng
    if eng == "apple-vision":
        if not os.path.exists(VISION_BIN):  # compiled once, about half a minute
            os.makedirs(os.path.dirname(VISION_BIN), exist_ok=True)
            subprocess.run(["swiftc", "-O", VISION_SRC, "-o", VISION_BIN], capture_output=True, timeout=180)
        return subprocess.run([VISION_BIN, path], capture_output=True, text=True, timeout=50).stdout, eng
    return "", None


_FW = None


def _stt(path):
    eng = stt_engine()
    if eng == "mlx-whisper":
        import mlx_whisper
        r = mlx_whisper.transcribe(path, path_or_hf_repo=os.environ.get("WHISPER_MODEL", "mlx-community/whisper-small-mlx"), initial_prompt=HINT)
        return r.get("text", ""), eng
    if eng == "faster-whisper":
        global _FW
        from faster_whisper import WhisperModel
        _FW = _FW or WhisperModel(os.environ.get("WHISPER_MODEL", "base"), device="cpu", compute_type="int8")
        segs, _ = _FW.transcribe(path, initial_prompt=HINT)
        return " ".join(s.text for s in segs), eng
    if eng == "groq-whisper":
        from openai import OpenAI
        with open(path, "rb") as f:
            r = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=os.environ["GROQ_API_KEY"], timeout=50).audio.transcriptions.create(model="whisper-large-v3", file=f, prompt=HINT)
        return r.text, eng
    return "", None


def read(name, mime, data):
    """Returns {kind, text, engine, note}. kind is image, audio, pdf or text; text is empty if nothing could be read."""
    ext = os.path.splitext(name or "")[1].lower()
    mime = (mime or "").lower()
    kind = "audio" if mime.startswith("audio/") or (ext in AUDIO and not mime.startswith("video/mp4x")) else "image" if mime.startswith("image/") or ext in IMAGE else "pdf" if ext == ".pdf" or "pdf" in mime else "text" if ext in (".txt", ".md", ".csv") or mime.startswith("text/") else None
    if kind is None:
        return dict(kind="file", text="", engine=None, note="This kind of file is not supported. Send a photo, a PDF, a text file or a voice note.")
    if len(data) > MAX_BYTES:
        return dict(kind=kind, text="", engine=None, note="The file is larger than 15 MB.")
    if kind == "text":
        return dict(kind=kind, text=data.decode("utf-8", "ignore")[:20000], engine="plain text", note="")
    tmp = tempfile.mkdtemp(prefix="desk-upload-")
    path = os.path.join(tmp, "upload" + (ext if re.fullmatch(r"\.[a-z0-9]{2,5}", ext or "") else {"audio": ".webm", "image": ".png", "pdf": ".pdf"}[kind]))
    try:
        with open(path, "wb") as f:
            f.write(data)
        if kind == "audio":
            text, eng = _stt(path)
            note = "" if eng else "No speech-to-text engine is available on this server."
        elif kind == "image":
            text, eng = _ocr(path)
            note = "" if eng else "No image reader is available on this server."
        else:
            from pypdf import PdfReader
            rd = PdfReader(path)
            text, eng, note = "\n".join((p.extract_text() or "") for p in rd.pages[:10]), "pypdf text layer", ""
            if len(text.strip()) < 40 and ocr_engine():  # a scanned PDF: read the page images instead
                parts = []
                for i, p in enumerate(rd.pages[:5]):
                    for im in list(p.images)[:2]:
                        ip = os.path.join(tmp, f"p{i}_{os.path.basename(im.name)}")
                        open(ip, "wb").write(im.data)
                        parts.append(_ocr(ip)[0])
                text, eng = "\n".join(parts), ocr_engine() + " on the page images"
        return dict(kind=kind, text=(text or "").strip()[:20000], engine=eng, note=note)
    except Exception as e:
        return dict(kind=kind, text="", engine=None, note=f"The file could not be read ({type(e).__name__}).")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
