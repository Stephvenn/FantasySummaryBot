from fantasybot.delivery.discord import split_message


def test_split_respects_limit():
    text = "\n\n".join(["para " * 100] * 10) + "\n\n" + "x" * 4500
    chunks = split_message(text, limit=2000)
    assert all(len(c) <= 2000 for c in chunks)
    assert "".join(chunks).replace("\n", "").replace(" ", "") == text.replace("\n", "").replace(" ", "")


def test_a_table_with_blank_lines_is_never_split_across_messages():
    table = "```\n" + "\n\n".join("ROUND · WK 15\n  1 Team A  100.0 ─┐\n  4 Team B   90.0 ─┴─ Team A" for _ in range(8)) + "\n```"
    text = "# Recap\n\n" + "Intro paragraph. " * 60 + "\n\n## 🏆 The Bracket\n" + table + "\n\nAfter the table."
    chunks = split_message(text, limit=1500)
    assert len(chunks) > 1 and all(len(c) <= 1500 and c.count("```") % 2 == 0 for c in chunks)
    assert any(table in c for c in chunks) and any(c.startswith("## 🏆 The Bracket") for c in chunks)


def test_a_code_block_longer_than_a_message_is_closed_and_reopened():
    block = "```\n" + "\n".join(f"row {i:03d} " + "x" * 30 for i in range(120)) + "\n```"
    chunks = split_message("Intro\n\n" + block, limit=1000)
    assert len(chunks) >= 5 and all(len(c) <= 1000 and c.count("```") % 2 == 0 for c in chunks)
    rows = [line for c in chunks for line in c.splitlines() if line.startswith("row ")]
    assert rows == [f"row {i:03d} " + "x" * 30 for i in range(120)]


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


def test_messages_fit_even_when_discord_counts_an_emoji_as_two():
    from fantasybot.delivery.discord import LIMIT, split_message

    text = "\n\n".join(f"## 🏆 Section {i}\n" + "🔥 hot take " * 60 for i in range(12))
    chunks = split_message(text)
    assert len(chunks) > 1 and "".join(chunks).count("🔥") == text.count("🔥")
    assert max(len(c.encode("utf-16-le")) // 2 for c in chunks) <= LIMIT
    long_line = split_message("😈" * 3000)
    assert max(len(c.encode("utf-16-le")) // 2 for c in long_line) <= LIMIT and "".join(long_line) == "😈" * 3000
