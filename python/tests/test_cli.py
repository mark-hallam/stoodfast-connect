"""The command line: a thin adapter over the same actions."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from stoodfast import __version__
from stoodfast.cli import main


def run(capsys, *argv):
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_search_json_is_the_action_envelope(capsys):
    code, out, _ = run(capsys, "search", "hall", "factor", "--json", "--offline")
    result = json.loads(out)
    assert code == 0 and result["ok"] and result["action"] == "search_formulas"
    assert result["data"]["results"][0]["id"] == "hall-factor" and result["citation"]["license"] == "CC-BY-4.0"


def test_every_command_has_a_human_and_a_json_form(capsys):
    for argv in (["get", "hall-factor"], ["accuracy", "hall-factor"], ["cite", "hall-factor"], ["claims"],
                 ["claims", "colebrook-swamee-jain"], ["claims", "--query", "voigt"], ["related", "hall-factor"],
                 ["eval", "hall-factor", "S=0.0001", "--digits", "12"], ["search", "--symbol", "r_H"], ["info"]):
        code, out, err = run(capsys, *argv, "--offline")
        assert code == 0 and out.strip(), (argv, err)
        if argv[0] != "info":
            assert "Source:" in out and "CC-BY-4.0" in out and "Stoodfast (stoodfast.com), by Mark Hallam" in out, argv
        code, out, _ = run(capsys, *argv, "--json", "--offline")
        assert code == 0 and isinstance(json.loads(out), dict), argv


def test_eval_prints_value_form_accuracy_and_self_check(capsys):
    code, out, _ = run(capsys, "eval", "hall-factor", "S=0.0001", "--digits", "12", "--offline")
    assert code == 0 and "r_H = 1.06642586066" in out and "most exact formula" in out
    assert "proven <= 0.0055%" in out and "Self-check: reproduces 5 of the record's 20 test values" in out
    code, out, _ = run(capsys, "eval", "hall-factor", "eta=5", "--json", "--offline")
    assert json.loads(out)["data"]["form"] == "exact_definition"


def test_failures_exit_1_with_a_machine_readable_error(capsys):
    code, out, err = run(capsys, "get", "no-such-formula", "--offline")
    assert code == 1 and "no formula with id" in err and out == ""
    code, out, _ = run(capsys, "get", "../../etc/passwd", "--json", "--offline")
    assert code == 1 and json.loads(out)["error"]["code"] == "invalid_input"
    code, out, _ = run(capsys, "eval", "hall-factor", "x=1", "--json", "--offline")
    assert code == 1 and json.loads(out)["error"]["details"]["needs"]["most_exact"]["inputs"] == ["S"]
    code, _out, err = run(capsys, "eval", "metals-lattice", "T=1", "--offline")
    assert code == 1 and "no evaluable pure form" in err


def test_usage_errors_exit_2(capsys):
    assert run(capsys)[0] == 2
    with pytest.raises(SystemExit) as e:
        main(["frobnicate"])
    assert e.value.code == 2
    with pytest.raises(SystemExit):
        main(["eval", "hall-factor", "S"])
    capsys.readouterr()


def test_installed_entry_points():
    for cmd in (["stoodfast", "--version"], ["stoodfast-mcp", "--version"]):
        exe = [sys.executable, "-m", "stoodfast.cli" if cmd[0] == "stoodfast" else "stoodfast.mcp_server", cmd[1]]
        done = subprocess.run(exe, capture_output=True, text=True, timeout=60)
        assert done.returncode == 0 and __version__ in done.stdout
