from fantasybot import __main__ as cli
from fantasybot.delivery.discord import split_message


def test_split_respects_limit():
    text = "\n\n".join(["para " * 100] * 10) + "\n\n" + "x" * 4500
    chunks = split_message(text, limit=2000)
    assert all(len(c) <= 2000 for c in chunks)
    assert "".join(chunks).replace("\n", "").replace(" ", "") == text.replace("\n", "").replace(" ", "")


def test_short_message_single_chunk():
    assert split_message("hi\n\nthere") == ["hi\n\nthere"]


def test_backfill_writes_draft_and_every_past_week(sleeper, tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("leagues:\n  - name: test\n    platform: sleeper\n    league_id: '111'\n")
    monkeypatch.setattr(cli, "make_provider", lambda lg: sleeper)
    out = tmp_path / "out"
    cli.main(["--config", str(cfg), "--backfill", "--no-llm", "--out-dir", str(out)])
    files = sorted(p.name for p in (out / "test").iterdir())
    assert files == ["draft.md", "week01-recap.md", "week02-recap.md", "week03-recap.md"]
    assert "1-0" in (out / "test" / "week01-recap.md").read_text()


def test_backfill_week_range(sleeper, tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("leagues:\n  - name: test\n    platform: sleeper\n    league_id: '111'\n")
    monkeypatch.setattr(cli, "make_provider", lambda lg: sleeper)
    out = tmp_path / "out"
    cli.main(["--config", str(cfg), "--backfill", "--from-week", "2", "--to-week", "2", "--no-llm", "--out-dir", str(out)])
    assert sorted(p.name for p in (out / "test").iterdir()) == ["week02-recap.md"]
