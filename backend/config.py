from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

APP_ROOT = Path(os.environ.get("ECHONOTE_INSTALL_DIR") or Path(__file__).resolve().parent.parent).resolve()

if os.environ.get("ECHONOTE_DATA_DIR"):
    DATA_DIR = Path(os.environ["ECHONOTE_DATA_DIR"]).expanduser().resolve()
elif (APP_ROOT / ".installed").is_file():
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "EchoNote"
else:
    DATA_DIR = APP_ROOT / "data"

DB_PATH = DATA_DIR / "echonote.db"
AUDIO_DIR = DATA_DIR / "audio"
WORK_DIR = DATA_DIR / "work"

_BUNDLED_DIARIZATION_DIR = APP_ROOT / "diarization_models"
DIARIZATION_DIR = (
    _BUNDLED_DIARIZATION_DIR
    if (_BUNDLED_DIARIZATION_DIR / "sherpa-onnx-pyannote-segmentation-3-0" / "model.onnx").is_file()
    else DATA_DIR / "diarization_models"
)
FRONTEND_DIST = APP_ROOT / "frontend" / "dist"
if not FRONTEND_DIST.is_dir() and (APP_ROOT / "ui").is_dir():
    FRONTEND_DIST = APP_ROOT / "ui"

DIARIZATION_SEG_MODEL = DIARIZATION_DIR / "sherpa-onnx-pyannote-segmentation-3-0" / "model.onnx"
DIARIZATION_EMB_MODEL = DIARIZATION_DIR / "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"

DIARIZATION_SEG_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
)
DIARIZATION_EMB_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
)

SAMPLE_RATE = 16_000

SUPPORTED_MEDIA_EXTENSIONS = {
    ".wav", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma", ".amr",
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ts", ".flv",
}


def ensure_directories() -> None:
    for d in (DATA_DIR, AUDIO_DIR, WORK_DIR, DIARIZATION_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _find_binary(name: str, env_var: str) -> Path | None:
    if os.environ.get(env_var):
        cand = Path(os.environ[env_var]).expanduser()
        if cand.is_file():
            return cand.resolve()

    discovered = shutil.which(name)
    if discovered:
        return Path(discovered).resolve()

    # Scan standard generic Windows install locations for FFmpeg
    exe = f"{name}.exe" if os.name == "nt" else name
    generic_globs = [
        (Path("C:/ffmpeg"), f"bin/{exe}"),
        (Path("C:/ffmpeg"), f"*/bin/{exe}"),
        (Path("C:/Program Files/ffmpeg"), f"bin/{exe}"),
        (Path("C:/Program Files/ffmpeg"), f"*/bin/{exe}"),
        (APP_ROOT / "bin", exe),
    ]
    for root, pattern in generic_globs:
        if not root.is_dir():
            continue
        for match in sorted(root.glob(pattern)):
            if match.is_file():
                return match.resolve()
    return None


def resolve_ffmpeg() -> Path:
    found = _find_binary("ffmpeg", "FFMPEG_PATH")
    if found:
        return found
    raise RuntimeError(
        "FFmpeg not found. Install FFmpeg and add it to PATH, or set the FFMPEG_PATH environment variable."
    )


def resolve_ffprobe() -> Path | None:
    return _find_binary("ffprobe", "FFPROBE_PATH")


def _candidate_model_roots() -> list[tuple[Path, str]]:
    """Build a list of generic local model directories (zero hardcoded personal paths)."""
    roots: list[tuple[Path, str]] = []
    if os.environ.get("ECHONOTE_MODELS_DIR"):
        roots.append((Path(os.environ["ECHONOTE_MODELS_DIR"]).expanduser(), "Custom (ECHONOTE_MODELS_DIR)"))

    roots.append((APP_ROOT / "models", "App Models"))
    roots.append((DATA_DIR / "models", "User Data Models"))

    # Generic local AI-Models directories across common Windows drives
    if os.name == "nt":
        for drive in ("C:", "D:", "E:", "F:"):
            ai_root = Path(f"{drive}/AI-Models")
            if not ai_root.is_dir():
                continue
            roots.append((ai_root, f"Local ({drive}\\AI-Models)"))
            try:
                for sub in sorted(ai_root.iterdir()):
                    if sub.is_dir():
                        models_sub = sub / "models"
                        if models_sub.is_dir():
                            roots.append((models_sub, f"Local ({sub.name})"))
            except OSError:
                pass

    return roots


def discover_local_asr_models() -> dict[str, list[dict[str, Any]]]:
    """Scan local folders, HuggingFace cache, and ModelScope cache for Qwen3 ASR & ForcedAligner models."""
    asr_models: list[dict[str, Any]] = []
    aligner_models: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _register(path: Path, display_name: str, source_label: str) -> None:
        if not path.is_dir():
            return
        resolved = str(path.resolve())
        if resolved in seen:
            return
        if not (path / "config.json").is_file() or not any(path.glob("*.safetensors")):
            return
        seen.add(resolved)
        size_gb = round(
            sum(f.stat().st_size for f in path.glob("*.safetensors")) / (1024**3), 2
        )
        entry = {
            "name": display_name,
            "path": resolved,
            "source": source_label,
            "size_gb": size_gb,
        }
        low = display_name.lower()
        if "aligner" in low:
            aligner_models.append(entry)
        elif "asr" in low:
            asr_models.append(entry)

    # 1. Local model roots
    for root, label in _candidate_model_roots():
        if not root.is_dir():
            continue
        _register(root, root.name, label)
        try:
            for child in sorted(root.iterdir()):
                if child.is_dir() and "qwen3" in child.name.lower():
                    _register(child, child.name, label)
        except OSError:
            pass

    # 2. HuggingFace Hub cache
    hf_cache = Path(os.environ.get("HF_HOME") or (Path.home() / ".cache" / "huggingface")) / "hub"
    if hf_cache.is_dir():
        for child in sorted(hf_cache.glob("models--Qwen--Qwen3-*")):
            snapshots = child / "snapshots"
            if snapshots.is_dir():
                for snap in sorted(snapshots.iterdir()):
                    if snap.is_dir():
                        name = child.name.replace("models--Qwen--", "")
                        _register(snap, name, "HuggingFace Cache")

    # 3. ModelScope cache
    ms_hub = Path(os.environ.get("MODELSCOPE_CACHE") or (Path.home() / ".cache" / "modelscope" / "hub"))
    for ms_qwen in (ms_hub / "models" / "Qwen", ms_hub / "Qwen"):
        if ms_qwen.is_dir():
            for child in sorted(ms_qwen.glob("Qwen3-*")):
                if child.is_dir():
                    _register(child, child.name, "ModelScope Cache")

    return {"asr": asr_models, "aligner": aligner_models}


def resolve_default_model_paths() -> tuple[str, str]:
    discovered = discover_local_asr_models()
    asr_list = discovered["asr"]
    align_list = discovered["aligner"]
    # Prefer Qwen3-ASR-1.7B if multiple models are installed
    asr_list_sorted = sorted(asr_list, key=lambda m: (0 if "1.7b" in m["name"].lower() else 1, m["name"]))
    default_asr = asr_list_sorted[0]["path"] if asr_list_sorted else ""
    default_aligner = align_list[0]["path"] if align_list else ""
    return default_asr, default_aligner


def resolve_gpu_lock_path(asr_model_path: Path | None = None) -> Path:
    """Use a sibling .transcribe.lock if the model lives in an existing ASR tool folder, else DATA_DIR."""
    if asr_model_path:
        try:
            grandparent = asr_model_path.resolve().parent.parent
            sibling_lock = grandparent / ".transcribe.lock"
            if sibling_lock.exists():
                return sibling_lock
        except Exception:
            pass
    return DATA_DIR / ".gpu_transcribe.lock"


def build_default_settings() -> dict[str, Any]:
    default_asr, default_aligner = resolve_default_model_paths()
    return {
        "asr_model_path": default_asr,
        "aligner_model_path": default_aligner,
        "chunk_seconds": 90,
        "default_language": "Auto",
        "enable_alignment": True,
        "enable_diarization": True,
        "diarization_num_speakers": 0,  # 0 = Auto detect
        "diarization_threshold": 0.65,
        "summary_template": "comprehensive",
        "summary_language": "Auto",
        "map_reduce_threshold_chars": 22000,
        "auto_check_updates": True,
        "close_to_tray": True,
        "launch_on_startup": False,
        "theme": "light",
    }


DEFAULT_SETTINGS: dict[str, Any] = build_default_settings()
DEFAULT_ASR_MODEL = Path(DEFAULT_SETTINGS["asr_model_path"]) if DEFAULT_SETTINGS["asr_model_path"] else APP_ROOT / "models" / "Qwen3-ASR-1.7B"
DEFAULT_ALIGNER_MODEL = Path(DEFAULT_SETTINGS["aligner_model_path"]) if DEFAULT_SETTINGS["aligner_model_path"] else APP_ROOT / "models" / "Qwen3-ForcedAligner-0.6B"


def get_gpu_status() -> dict[str, Any]:
    """Query live GPU name and free/total VRAM."""
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()
        if out:
            line = out.splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 6:
                total = int(float(parts[1]))
                used = int(float(parts[2]))
                free = int(float(parts[3]))
                return {
                    "available": True,
                    "name": parts[0],
                    "total_mib": total,
                    "used_mib": used,
                    "free_mib": free,
                    "utilization_pct": int(float(parts[4])) if parts[4].isdigit() else 0,
                    "temperature_c": int(float(parts[5])) if parts[5].isdigit() else 0,
                }
    except Exception:
        pass

    try:
        import torch

        if torch.cuda.is_available():
            free_b, total_b = torch.cuda.mem_get_info(0)
            total = round(total_b / 1024**2)
            free = round(free_b / 1024**2)
            return {
                "available": True,
                "name": torch.cuda.get_device_name(0),
                "total_mib": total,
                "used_mib": max(0, total - free),
                "free_mib": free,
                "utilization_pct": 0,
                "temperature_c": 0,
            }
    except Exception:
        pass

    return {
        "available": False,
        "name": "No CUDA GPU detected",
        "total_mib": 0,
        "used_mib": 0,
        "free_mib": 0,
        "utilization_pct": 0,
        "temperature_c": 0,
    }
