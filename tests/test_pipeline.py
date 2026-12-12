from repo2demo.compose import card
from repo2demo.record import TERMINAL_RUNNER, WEB_RUNNER


def test_trusted_recorders_parse():
    compile(TERMINAL_RUNNER, "terminal recorder", "exec")
    compile(WEB_RUNNER, "browser recorder", "exec")


def test_title_card_resolution():
    assert card("repo", ["source"]).size == (1920, 1080)
