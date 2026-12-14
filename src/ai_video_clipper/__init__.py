"""Local video processing, transcription, and clip-candidate analysis."""

from .analysis import analyze_transcript, load_transcript, save_analysis
from .analysis_models import AnalysisResult, ClipCandidate
from .clip_generation import generate_clips, load_analysis_manifest, parse_resolution
from .generation_models import GeneratedClip, GenerationResult
from .formatting import build_clip_cues, format_clips, load_generation_manifest, render_clip_srt
from .formatting_models import FormattedClip, FormattingResult, SubtitleCue, SubtitleStyle
from .models import VideoMetadata
from .multimodal import analyze_multimodal, save_multimodal_analysis
from .multimodal_models import AudioEvent, MultimodalAnalysisResult, MultimodalCandidate, VisualObservation
from .profiles import ContentProfile
from .processing import extract_audio, extract_clip
from .transcription import TranscriptionOptions, transcribe_video
from .transcript_models import Transcript, TranscriptSegment, TranscriptWord
from .video import inspect_video

__all__ = [
    "AnalysisResult",
    "ClipCandidate",
    "ContentProfile",
    "GeneratedClip",
    "GenerationResult",
    "FormattedClip",
    "FormattingResult",
    "SubtitleCue",
    "SubtitleStyle",
    "Transcript",
    "TranscriptSegment",
    "TranscriptWord",
    "TranscriptionOptions",
    "VideoMetadata",
    "AudioEvent",
    "MultimodalAnalysisResult",
    "MultimodalCandidate",
    "VisualObservation",
    "analyze_transcript",
    "analyze_multimodal",
    "extract_audio",
    "extract_clip",
    "generate_clips",
    "format_clips",
    "build_clip_cues",
    "inspect_video",
    "load_transcript",
    "load_analysis_manifest",
    "load_generation_manifest",
    "parse_resolution",
    "render_clip_srt",
    "save_analysis",
    "save_multimodal_analysis",
    "transcribe_video",
]
__version__ = "0.23.0"
