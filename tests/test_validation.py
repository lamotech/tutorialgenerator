from __future__ import annotations

from conftest import simple_tutorial
from tutorial_generator.config import load_tutorial
from tutorial_generator.validation import host_allowed, validate_tutorial


def _report(write_tutorial, project_root, data, **kwargs):
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=kwargs.get("overrides"))
    return validate_tutorial(resolved, check_environment=False)


def test_valid_tutorial(write_tutorial, project_root) -> None:
    report = _report(write_tutorial, project_root, simple_tutorial())
    assert report.ok, report.errors
    assert report.bookmarks["one"] == ["click"]


def test_duplicate_step_ids(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["steps"][1]["id"] = "one"
    report = _report(write_tutorial, project_root, data)
    assert "duplicate step id 'one'" in report.errors


def test_unknown_bookmark_reference(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["steps"][0]["actions"][0]["at"] = "missing"
    report = _report(write_tutorial, project_root, data)
    assert any("unknown bookmark 'missing'" in e and "step 'one'" in e for e in report.errors)


def test_duplicate_bookmarks_in_step_and_across_steps(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["steps"][0]["narration"] = 'A <bookmark mark="click"/> B <bookmark mark="click"/>'
    data["steps"][1]["narration"] = 'C <bookmark mark="click"/>'
    report = _report(write_tutorial, project_root, data)
    assert any("defined 2 times" in e for e in report.errors)
    assert any("already used in step 'one'" in e for e in report.errors)


def test_malformed_and_unsupported_ssml(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["steps"][1]["narration"] = "Hej <foo>x</foo>"
    report = _report(write_tutorial, project_root, data)
    assert any("unsupported SSML element <foo>" in e for e in report.errors)
    data["steps"][1]["narration"] = "Hej <prosody rate='slow'>x"
    report = _report(write_tutorial, project_root, data)
    assert any("malformed SSML" in e for e in report.errors)


def test_at_not_allowed_in_setup_and_hooks_not_in_steps(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["setup"] = [{"action": "wait", "seconds": 1, "at": 2}]
    data["steps"][1]["actions"] = [{"action": "hook.run", "command": ["cmd"]}]
    report = _report(write_tutorial, project_root, data)
    assert any("only valid in recorded steps" in e for e in report.errors)
    assert any("only allowed in setup/teardown" in e for e in report.errors)


def test_browser_action_without_launch(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["steps"][1]["actions"] = [{"action": "browser.click", "selector": "#x"}]
    report = _report(write_tutorial, project_root, data)
    assert any("no browser is open" in e for e in report.errors)


def test_allowed_hosts_enforced_statically(write_tutorial, project_root) -> None:
    data = simple_tutorial(security={"allowed_hosts": ["demo.example.com"]})
    data["setup"] = [{"action": "browser.launch"}, {"action": "browser.goto", "url": "https://evil.example.org/"}]
    report = _report(write_tutorial, project_root, data)
    assert any("not in security.allowed_hosts" in e for e in report.errors)


def test_missing_assets(write_tutorial, project_root) -> None:
    data = simple_tutorial(branding={"intro": "nope.mp4", "watermark": {"enabled": True}})
    data["steps"][1]["actions"] = [{"action": "image.click", "path": "missing.png"}]
    report = _report(write_tutorial, project_root, data)
    assert any("image 'missing.png' not found" in e for e in report.errors)
    assert any("branding.intro" in e for e in report.errors)
    assert any("watermark.enabled requires" in e for e in report.errors)


def test_sensitive_action_in_step_warns(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["steps"][0]["actions"][1]["sensitive"] = True
    report = _report(write_tutorial, project_root, data)
    assert report.ok
    assert any("sensitive action in a recorded step" in w for w in report.warnings)


def test_headless_requires_playwright_interaction(write_tutorial, project_root) -> None:
    data = simple_tutorial(browser={"headless": True})
    data["setup"] = [{"action": "browser.launch"}]
    report = _report(write_tutorial, project_root, data)
    assert any("headless requires" in e for e in report.errors)


def test_host_allowed() -> None:
    hosts = ["demo.opencase.dk", "*.example.com", "localhost"]
    assert host_allowed("https://demo.opencase.dk/x", hosts)
    assert host_allowed("http://localhost:8080", hosts)
    assert host_allowed("https://a.b.example.com", hosts)
    assert host_allowed("https://example.com", hosts)
    assert not host_allowed("https://opencase.dk", hosts)
    assert not host_allowed("https://demo.opencase.dk.evil.com", hosts)
    assert host_allowed("about:blank", hosts)
    assert host_allowed("file:///C:/x.html", hosts)
    assert not host_allowed("file:///C:/x.html", hosts, allow_file_urls=False)
    assert host_allowed("https://anything", [])
