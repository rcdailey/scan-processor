import pytest

from scan_processor import settings

FULL = {
    "UPLOAD_TOKEN": "u",
    "OPENCLOUD_URL": "https://cloud.example.test/",
    "OPENCLOUD_SPACE_ID": "space$id",
    "OPENCLOUD_USER": "scan-processor",
    "OPENCLOUD_APP_TOKEN": "t",
    "CLAUDE_CODE_OAUTH_TOKEN": "c",
    "REPORT_FROM": "scans@example.test",
    "REPORT_TO": "me@example.test",
    "PI_SSH_HOST": "pi.example.test",
    "PI_SSH_KEY": "key",
    "PI_UPLOAD_URL": "https://scans.example.test/batches",
}


def test_missing_variables_are_all_named() -> None:
    env = {k: v for k, v in FULL.items() if k not in ("UPLOAD_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")}
    with pytest.raises(settings.SettingsError, match="UPLOAD_TOKEN, CLAUDE_CODE_OAUTH_TOKEN"):
        settings.load(env)


def test_a_trailing_newline_from_the_secret_store_is_not_part_of_a_value() -> None:
    value = "two words"
    loaded = settings.load({**FULL, "OPENCLOUD_APP_TOKEN": f"{value}\n"})
    assert loaded.opencloud_app_token == value


def test_reports_go_to_each_listed_address() -> None:
    loaded = settings.load({**FULL, "REPORT_TO": "a@example.test, b@example.test,"})
    assert loaded.report_to == ("a@example.test", "b@example.test")


@pytest.mark.parametrize("value", ["a@example.test; b@example.test", "Me <a@example.test>", ","])
def test_an_unusable_recipient_list_stops_the_start(value: str) -> None:
    with pytest.raises(settings.SettingsError, match="REPORT_TO"):
        settings.load({**FULL, "REPORT_TO": value})


def test_defaults_fill_optional_values() -> None:
    loaded = settings.load(FULL)
    assert loaded.claude_model == "claude-opus-5-5"
    assert loaded.claude_effort == "high"
    assert loaded.space_dav_url == "https://cloud.example.test/dav/spaces/space$id"
