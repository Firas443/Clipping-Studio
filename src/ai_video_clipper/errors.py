"""Domain-specific exceptions with messages suitable for CLI users."""


class VideoClipperError(Exception):
    """Base exception for expected application failures."""


class DependencyNotFoundError(VideoClipperError):
    """A required external executable could not be found."""


class InputValidationError(VideoClipperError):
    """An input path or timestamp is invalid."""


class VideoInspectionError(VideoClipperError):
    """FFprobe could not read a usable video stream."""


class ProcessingError(VideoClipperError):
    """FFmpeg failed while creating an output file."""


class TranscriptionError(VideoClipperError):
    """Local speech transcription could not be completed."""


class AnalysisError(VideoClipperError):
    """Transcript content analysis could not be completed."""


class OllamaError(AnalysisError):
    """The local Ollama service or requested model is unavailable."""


class OllamaTimeoutError(OllamaError):
    """A local model generation exceeded its configured deadline."""


class ClipGenerationError(ProcessingError):
    """An automatically generated clip failed post-encode validation."""


class FormattingError(ProcessingError):
    """Subtitle burning or vertical formatting failed validation."""
