from pathlib import Path

from src import line, smc_chart_v3, supabot_llm


def test_right_rail_labels_never_swap_order_or_leave_the_axis():
    prices = [(3612.2, "TP2"), (3616.2, "TP1"), (3612.2, "PDL"), (3607.8, "V"), (3600.2, "low")]
    placed = smc_chart_v3.layout_labels(prices, 3600.0, 3625.0, 3.0)
    ys = [y for _, y, _, _ in placed]
    assert ys == sorted(ys, reverse=True) and all(3600.0 <= y <= 3625.0 for y in ys)
    assert all(a - b >= 3.0 - 1e-9 for a, b in zip(ys, ys[1:]))
    assert [t for _, _, t, _ in placed] == ["TP1", "TP2 · PDL", "V", "low"]


def test_crowded_axis_shrinks_gap_instead_of_dropping_labels():
    placed = smc_chart_v3.layout_labels([(100 + i, str(i)) for i in range(30)], 100, 129, 5)
    assert len(placed) == 30 and placed[0][1] <= 129 and placed[-1][1] >= 100 - 1e-9


def test_line_splits_by_utf16_units():
    text = "📈" * 6000
    messages = line._text_messages(text)
    assert "".join(m["text"] for m in messages) == text
    assert all(line._utf16_len(m["text"]) <= 5000 for m in messages)


def test_headline_is_sanitised_before_the_prompt():
    assert supabot_llm._clean_headline("Fed <script>x</script>\x00 holds\nrates") == "Fed x holds rates"


def test_outbox_hardening_revokes_public_execute_and_caps_attempts():
    sql = next(Path("supabase/migrations").glob("*delivery_outbox_hardening.sql")).read_text()
    assert sql.count("from public, anon, authenticated") == 3 and "'DEAD'" in sql


def test_rail_label_queue_is_per_axes():
    class Ax:
        def get_ylim(self):
            return (0.0, 10.0)

    first, second = Ax(), Ax()
    smc_chart_v3._rlabel(first, 5, "A", "red")
    assert len(first._rlabels) == 1 and not hasattr(second, "_rlabels")
