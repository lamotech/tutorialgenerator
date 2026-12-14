"""OBS Studio recorder via OBS WebSocket 5.x (``obsws-python``).

Safety rules:
* never stops, pauses or alters a recording this instance did not start;
* never changes OBS settings - only the program scene is switched (and restored)
  when ``recording.scene`` is configured;
* canvas/output resolution and FPS are inspected and mismatches reported before
  recording starts.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from tutorial_generator.exceptions import RecordingError
from tutorial_generator.models import RecordingSettings
from tutorial_generator.recording.base import RecorderCheck
from tutorial_generator.utils.logging import get_logger

__all__ = ["ObsRecorder"]

log = get_logger("recording.obs")


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    return default


class ObsRecorder:
    name = "obs"

    def __init__(
        self,
        settings: RecordingSettings,
        *,
        host: str = "localhost",
        port: int = 4455,
        password: str | None = None,
        timeout: float = 5.0,
        client_factory: Any = None,
    ) -> None:
        self.settings = settings
        self.host = host
        self.port = port
        self._password = password or None
        self.timeout = timeout
        self._client_factory = client_factory
        self._client: Any = None
        self._active = False
        self._previous_scene: str | None = None

    # ------------------------------------------------------------------ connection
    def _connect(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            if self._client_factory is not None:
                self._client = self._client_factory()
            else:
                import obsws_python as obs

                self._client = obs.ReqClient(host=self.host, port=self.port, password=self._password,
                                             timeout=self.timeout)
        except Exception as exc:  # noqa: BLE001 - library raises various socket/auth errors
            raise RecordingError(
                f"cannot connect to OBS WebSocket at {self.host}:{self.port}: {type(exc).__name__}: {exc}",
                hint="Start OBS Studio, enable Tools -> WebSocket Server Settings, and check OBS_HOST/OBS_PORT/"
                "OBS_PASSWORD.",
            ) from exc
        return self._client

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception as exc:  # noqa: BLE001
                log.debug("OBS disconnect: %s", exc)
            self._client = None

    # ------------------------------------------------------------------ inspection
    def check(self) -> RecorderCheck:
        result = RecorderCheck(ok=True)
        client = self._connect()
        try:
            version = client.get_version()
            result.details.append(
                f"OBS {_attr(version, 'obs_version')} / WebSocket {_attr(version, 'obs_web_socket_version')}"
            )
            video = client.get_video_settings()
            base = (_attr(video, "base_width"), _attr(video, "base_height"))
            out = (_attr(video, "output_width"), _attr(video, "output_height"))
            num, den = _attr(video, "fps_numerator", default=0), _attr(video, "fps_denominator", default=1) or 1
            fps = num / den if den else 0
            result.details.append(f"canvas {base[0]}x{base[1]}, output {out[0]}x{out[1]} @ {fps:g} fps")
            expected = (self.settings.width, self.settings.height)
            mismatches = []
            if tuple(out) != expected:
                mismatches.append(f"OBS output resolution {out[0]}x{out[1]} != {expected[0]}x{expected[1]}")
            if tuple(base) != expected:
                mismatches.append(f"OBS canvas resolution {base[0]}x{base[1]} != {expected[0]}x{expected[1]}")
            if abs(fps - self.settings.fps) > 0.01:
                mismatches.append(f"OBS frame rate {fps:g} != {self.settings.fps}")
            for message in mismatches:
                (result.errors if self.settings.strict_resolution else result.warnings).append(message)

            status = client.get_record_status()
            if _attr(status, "output_active"):
                result.errors.append("OBS is already recording - refusing to interfere with that recording")
            try:
                directory = _attr(client.get_record_directory(), "record_directory")
                result.details.append(f"recording directory: {directory}")
            except Exception as exc:  # noqa: BLE001 - older OBS versions
                log.debug("GetRecordDirectory failed: %s", exc)

            if self.settings.scene:
                scenes = [s.get("sceneName") for s in (_attr(client.get_scene_list(), "scenes") or [])]
                if self.settings.scene not in scenes:
                    result.errors.append(
                        f"OBS scene '{self.settings.scene}' does not exist (available: {', '.join(map(str, scenes))})"
                    )
                else:
                    result.details.append(f"scene '{self.settings.scene}' found")
        except RecordingError:
            raise
        except Exception as exc:  # noqa: BLE001
            result.errors.append(f"OBS request failed: {type(exc).__name__}: {exc}")
        result.ok = not result.errors
        return result

    def _current_scene(self) -> str | None:
        response = self._client.get_current_program_scene()
        return _attr(response, "current_program_scene_name", "scene_name")

    # ------------------------------------------------------------------ control
    def start(self) -> float:
        client = self._connect()
        status = client.get_record_status()
        if _attr(status, "output_active"):
            raise RecordingError("OBS is already recording; TutorialGenerator will not interfere with it")
        if self.settings.scene:
            current = self._current_scene()
            if current != self.settings.scene:
                self._previous_scene = current
                log.info("Switching OBS program scene '%s' -> '%s'", current, self.settings.scene)
                client.set_current_program_scene(self.settings.scene)
                time.sleep(0.3)  # let the transition finish before recording starts
        client.start_record()
        self._active = True
        deadline = time.monotonic() + self.settings.start_timeout
        while time.monotonic() < deadline:
            status = client.get_record_status()
            if _attr(status, "output_active"):
                duration_ms = float(_attr(status, "output_duration", default=0) or 0)
                origin = time.monotonic() - duration_ms / 1000.0
                log.info("OBS recording started")
                return origin
            time.sleep(0.05)
        self._safe_stop()
        raise RecordingError(f"OBS did not start recording within {self.settings.start_timeout:.0f}s")

    def stop(self) -> Path:
        if not self._active:
            raise RecordingError("no recording started by TutorialGenerator is active")
        client = self._connect()
        response = client.stop_record()
        self._active = False
        path_text = _attr(response, "output_path")
        deadline = time.monotonic() + self.settings.stop_timeout
        while time.monotonic() < deadline:
            if not _attr(client.get_record_status(), "output_active"):
                break
            time.sleep(0.1)
        self._restore_scene()
        if not path_text:
            raise RecordingError("OBS did not report the recorded file path")
        path = Path(path_text)
        # Wait until OBS has finished writing (file size stable).
        last = -1
        while time.monotonic() < deadline:
            size = path.stat().st_size if path.exists() else -1
            if size > 0 and size == last:
                break
            last = size
            time.sleep(0.25)
        if not path.is_file():
            raise RecordingError(f"recorded file not found: {path}")
        if path.suffix.lower().lstrip(".") != self.settings.format:
            log.warning("OBS recorded '%s' but recording.format is '%s'", path.suffix, self.settings.format)
        log.info("OBS recording stopped: %s", path)
        return path

    def _safe_stop(self) -> None:
        try:
            if self._active and self._client is not None:
                self._client.stop_record()
        except Exception as exc:  # noqa: BLE001
            log.error("Failed to stop OBS recording: %s", exc)
        finally:
            self._active = False
            self._restore_scene()

    def _restore_scene(self) -> None:
        if self._previous_scene and self.settings.restore_scene and self._client is not None:
            try:
                self._client.set_current_program_scene(self._previous_scene)
                log.info("Restored OBS scene '%s'", self._previous_scene)
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not restore OBS scene '%s': %s", self._previous_scene, exc)
        self._previous_scene = None

    def pause(self) -> None:
        if not self._active:
            raise RecordingError("cannot pause: no recording started by TutorialGenerator")
        self._connect().pause_record()

    def resume(self) -> None:
        if not self._active:
            raise RecordingError("cannot resume: no recording started by TutorialGenerator")
        self._connect().resume_record()

    @property
    def owns_recording(self) -> bool:
        return self._active

    def status(self) -> dict[str, Any]:
        status = self._connect().get_record_status()
        return {
            "active": bool(_attr(status, "output_active")),
            "paused": bool(_attr(status, "output_paused")),
            "timecode": _attr(status, "output_timecode"),
            "owned": self._active,
        }
