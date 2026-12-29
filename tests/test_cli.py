from canary_verdict.cli import main


def test_prints_help_without_arguments(capsys):
    assert main([]) == 0
    assert "canary-verdict" in capsys.readouterr().out
