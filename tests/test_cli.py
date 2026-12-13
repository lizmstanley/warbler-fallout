import pytest

from warbler_fallout.cli import main


def test_main_with_no_arguments_returns_zero() -> None:
    assert main([]) == 0


def test_help_exits_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])
    assert exit_info.value.code == 0
    assert "warbler-fallout" in capsys.readouterr().out
