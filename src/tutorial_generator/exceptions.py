"""Exception hierarchy for TutorialGenerator.

Every error raised deliberately by the application derives from
:class:`TutorialGeneratorError` and carries an ``exit_code`` used by the CLI.
"""

from __future__ import annotations


class TutorialGeneratorError(Exception):
    """Base class for all application errors."""

    exit_code: int = 1

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:
        return self.message if not self.hint else f"{self.message}\n  Hint: {self.hint}"


class ConfigurationError(TutorialGeneratorError):
    """Invalid profile, tutorial or command-line configuration."""

    exit_code = 2

    def __init__(
        self,
        message: str,
        *,
        source: str | None = None,
        step_id: str | None = None,
        prop: str | None = None,
        hint: str | None = None,
    ) -> None:
        location = []
        if source:
            location.append(source)
        if step_id:
            location.append(f"step '{step_id}'")
        if prop:
            location.append(f"property '{prop}'")
        prefix = ": ".join([" / ".join(location)]) + ": " if location else ""
        super().__init__(prefix + message, hint=hint)
        self.source = source
        self.step_id = step_id
        self.prop = prop


class ValidationFailed(TutorialGeneratorError):
    """Aggregates several validation problems."""

    exit_code = 2

    def __init__(self, source: str, problems: list[str]) -> None:
        self.source = source
        self.problems = problems
        body = "\n".join(f"  - {p}" for p in problems)
        super().__init__(f"{source}: {len(problems)} validation problem(s):\n{body}")


class MissingVariableError(ConfigurationError):
    """A ``${NAME}`` reference could not be resolved."""


class SSMLError(ConfigurationError):
    """Narration could not be converted to valid SSML."""


class SpeechError(TutorialGeneratorError):
    """Speech synthesis failed."""


class SpeechAuthenticationError(SpeechError):
    """Credentials were rejected by the speech service (never retried)."""


class TransientSpeechError(SpeechError):
    """A retryable speech failure (rate limit, network, service timeout)."""


class AutomationError(TutorialGeneratorError):
    """A UI automation action failed."""


class TargetNotFoundError(AutomationError):
    """The UI element, window or image could not be located in time."""


class AssertionFailed(AutomationError):
    """An assertion about the UI state did not hold."""


class SecurityViolation(TutorialGeneratorError):
    """An action attempted something the security policy forbids."""


class RecordingError(TutorialGeneratorError):
    """Screen recording failed or OBS is not in a usable state."""


class VideoError(TutorialGeneratorError):
    """FFmpeg/FFprobe processing failed."""


class EnvironmentProblem(TutorialGeneratorError):
    """The local environment cannot run the requested operation."""


class ConcurrentRunError(TutorialGeneratorError):
    """Another TutorialGenerator run is active on this desktop session."""


class CancelledByUser(TutorialGeneratorError):
    """The run was cancelled (Ctrl+C or emergency-stop hotkey)."""

    exit_code = 130
