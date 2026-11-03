from fantasybot.delivery.discord import split_message


def test_split_respects_limit():
    text = "\n\n".join(["para " * 100] * 10) + "\n\n" + "x" * 4500
    chunks = split_message(text, limit=2000)
    assert all(len(c) <= 2000 for c in chunks)
    assert "".join(chunks).replace("\n", "").replace(" ", "") == text.replace("\n", "").replace(" ", "")


def test_short_message_single_chunk():
    assert split_message("hi\n\nthere") == ["hi\n\nthere"]


def test_backfill_writes_draft_and_every_past_week(cli_main, tmp_path):
    cli_main("--backfill", "--no-llm", "--out-dir", "out")
    out = tmp_path / "out" / "test-league"
    assert sorted(p.name for p in out.iterdir()) == ["draft.md", "week01-recap.md", "week02-recap.md", "week03-recap.md"]
    assert "1-0" in (out / "week01-recap.md").read_text()


def test_backfill_week_range(cli_main, tmp_path):
    cli_main("--backfill", "--from-week", "2", "--to-week", "2", "--no-llm", "--out-dir", "out")
    assert sorted(p.name for p in (tmp_path / "out" / "test-league").iterdir()) == ["week02-recap.md"]
