from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "android-companion" / "app" / "src" / "main"
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def test_companion_declares_only_minimal_android_permissions() -> None:
    manifest = ET.parse(ROOT / "AndroidManifest.xml").getroot()
    permissions = {
        element.attrib.get(ANDROID_NS + "name")
        for element in manifest.findall("uses-permission")
    }
    assert permissions == {"android.permission.INTERNET"}
    application = manifest.find("application")
    assert application is not None
    assert application.attrib[ANDROID_NS + "allowBackup"] == "false"
    assert application.attrib[ANDROID_NS + "usesCleartextTraffic"] == "false"
    assert (
        application.attrib[ANDROID_NS + "networkSecurityConfig"]
        == "@xml/network_security_config"
    )


def test_companion_network_policy_allows_only_explicit_loopback_http() -> None:
    config = ET.parse(ROOT / "res/xml/network_security_config.xml").getroot()
    base = config.find("base-config")
    assert base is not None
    assert base.attrib["cleartextTrafficPermitted"] == "false"
    domains = config.find("domain-config")
    assert domains is not None
    assert domains.attrib["cleartextTrafficPermitted"] == "true"
    names = {item.text for item in domains.findall("domain")}
    assert names == {"127.0.0.1", "localhost"}


def test_privileged_and_accessibility_adapters_expose_no_execution_path() -> None:
    kotlin_root = ROOT / "java/ai/xgpt/companion"
    privileged = (kotlin_root / "ShizukuCapabilityAdapter.kt").read_text(encoding="utf-8")
    accessibility = (kotlin_root / "XgptAccessibilityService.kt").read_text(encoding="utf-8")
    forbidden = ("ProcessBuilder", "Runtime.getRuntime().exec", "sh -c", "su -c", "execShell")
    for token in forbidden:
        assert token not in privileged
        assert token not in accessibility
    assert "Shizuku.pingBinder()" in privileged
    assert "Shizuku.checkSelfPermission()" in privileged
    assert "Shizuku.requestPermission(REQUEST_CODE)" in privileged
    assert "event.text" not in accessibility
    assert "event.packageName" not in accessibility
    assert "Log." not in accessibility


def test_accessibility_service_is_not_allowed_to_read_screen_content() -> None:
    config = ET.parse(ROOT / "res/xml/accessibility_service_config.xml").getroot()
    assert config.attrib[ANDROID_NS + "canRetrieveWindowContent"] == "false"
    assert config.attrib[ANDROID_NS + "canPerformGestures"] == "false"
    assert config.attrib[ANDROID_NS + "accessibilityEventTypes"] == "typeWindowStateChanged"
