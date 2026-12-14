"""OpenCV template matching on screen captures (fallback targeting mechanism)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

import numpy as np

from tutorial_generator.exceptions import AutomationError, TargetNotFoundError
from tutorial_generator.utils.logging import get_logger
from tutorial_generator.utils.timing import Clock

__all__ = ["ImageMatch", "ImageLocator", "read_image", "write_image", "match_template"]

log = get_logger("automation.image")


@dataclass(frozen=True)
class ImageMatch:
    left: int
    top: int
    width: int
    height: int
    score: float
    scale: float

    @property
    def center(self) -> tuple[int, int]:
        return self.left + self.width // 2, self.top + self.height // 2


def read_image(path: Path, grayscale: bool = False) -> np.ndarray:
    """Read an image; works with non-ASCII paths (cv2.imread does not on Windows)."""
    import cv2

    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError as exc:
        raise AutomationError(f"cannot read image {path}: {exc}") from exc
    image = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE if grayscale else cv2.IMREAD_COLOR)
    if image is None:
        raise AutomationError(f"{path} is not a readable image")
    return image


def write_image(path: Path, image: np.ndarray) -> Path:
    import cv2

    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(path.suffix or ".png", image)
    if not ok:
        raise AutomationError(f"could not encode image {path}")
    encoded.tofile(str(path))
    return path


def match_template(
    haystack: np.ndarray, template: np.ndarray, *, scales: Sequence[float] = (1.0,)
) -> tuple[float, tuple[int, int], tuple[int, int], float] | None:
    """Best normalized cross-correlation match: (score, (x, y), (w, h), scale)."""
    import cv2

    best = None
    for scale in scales:
        tmpl = template
        if abs(scale - 1.0) > 1e-3:
            tmpl = cv2.resize(template, None, fx=scale, fy=scale,
                              interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        th, tw = tmpl.shape[:2]
        if th > haystack.shape[0] or tw > haystack.shape[1] or th < 2 or tw < 2:
            continue
        result = cv2.matchTemplate(haystack, tmpl, cv2.TM_CCOEFF_NORMED)
        _min_val, max_val, _min_loc, max_loc = cv2.minMaxLoc(result)
        if not np.isfinite(max_val):
            continue
        if best is None or max_val > best[0]:
            best = (float(max_val), (int(max_loc[0]), int(max_loc[1])), (tw, th), scale)
    return best


class ImageLocator:
    def __init__(self, clock: Clock, diagnostics_dir: Path) -> None:
        self.clock = clock
        self.diagnostics_dir = diagnostics_dir

    @staticmethod
    def grab(region: tuple[int, int, int, int] | None = None) -> tuple[np.ndarray, tuple[int, int]]:
        """Capture (BGR image, (left, top)) of a region or the whole virtual screen."""
        import mss

        with mss.mss() as screen:
            if region is None:
                monitor = screen.monitors[0]
            else:
                left, top, width, height = region
                monitor = {"left": left, "top": top, "width": width, "height": height}
            shot = screen.grab(monitor)
            image = np.asarray(shot)[:, :, :3].copy()  # BGRA -> BGR
            return image, (int(monitor["left"]), int(monitor["top"]))

    def find(
        self,
        template_path: Path,
        *,
        confidence: float,
        region: tuple[int, int, int, int] | None = None,
        scales: Sequence[float] = (1.0,),
        grayscale: bool = False,
    ) -> tuple[ImageMatch | None, float]:
        """Return (match or None, best score)."""
        import cv2

        template = read_image(template_path, grayscale=grayscale)
        screen, (ox, oy) = self.grab(region)
        if grayscale:
            screen = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        best = match_template(screen, template, scales=scales)
        if best is None:
            return None, 0.0
        score, (x, y), (w, h), scale = best
        if score < confidence:
            return None, score
        return ImageMatch(ox + x, oy + y, w, h, score, scale), score

    def wait(
        self,
        template_path: Path,
        *,
        confidence: float,
        timeout: float,
        state: str = "appear",
        region: tuple[int, int, int, int] | None = None,
        scales: Sequence[float] = (1.0,),
        grayscale: bool = False,
        poll: float = 0.25,
    ) -> ImageMatch | None:
        deadline = self.clock.now() + timeout
        best_score = 0.0
        while True:
            match, score = self.find(template_path, confidence=confidence, region=region,
                                     scales=scales, grayscale=grayscale)
            best_score = max(best_score, score)
            if state == "appear" and match:
                log.debug("Image %s found at %s (score %.3f)", template_path.name, match.center, match.score)
                return match
            if state == "disappear" and not match:
                return None
            if self.clock.now() >= deadline:
                break
            self.clock.sleep(poll)
        diagnostic = self.save_diagnostic(template_path, region)
        if state == "appear":
            raise TargetNotFoundError(
                f"image '{template_path.name}' not found within {timeout:.0f}s "
                f"(best score {best_score:.3f} < confidence {confidence}); screenshot: {diagnostic}"
            )
        raise TargetNotFoundError(
            f"image '{template_path.name}' did not disappear within {timeout:.0f}s; screenshot: {diagnostic}"
        )

    def save_diagnostic(self, template_path: Path, region: tuple[int, int, int, int] | None) -> Path | None:
        try:
            screen, _ = self.grab(region)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            return write_image(self.diagnostics_dir / f"image-{template_path.stem}-{stamp}.png", screen)
        except Exception as exc:  # noqa: BLE001 - diagnostics must not hide the real error
            log.warning("Could not save image diagnostic: %s", exc)
            return None
