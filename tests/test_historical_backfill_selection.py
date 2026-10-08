from app.services.historical_backfill import HistoricalBackfillError, select_cards


def _cards(count: int):
    return [
        {"player_id": str(index), "current_price": index * 1_000, "ea_average": index * 10}
        for index in range(count)
    ]


def test_selection_is_deterministic_and_uses_available_price_range():
    first = select_cards(_cards(60))
    second = select_cards(_cards(60))
    assert [row["player_id"] for row in first] == [row["player_id"] for row in second]
    assert len(first) == 60
    assert first[0]["current_price"] == 0
    assert first[-1]["current_price"] == 59_000
    assert {row["price_bucket"] for row in first} == set(range(10))


def test_large_candidate_list_samples_across_price_deciles():
    selected = select_cards(_cards(1_000), limit=60)
    assert len(selected) == 60
    assert len({row["player_id"] for row in selected}) == 60
    assert selected[0]["current_price"] < 100_000
    assert selected[-1]["current_price"] > 900_000


def test_selection_fails_closed_below_minimum_sample_size():
    try:
        select_cards(_cards(49))
    except HistoricalBackfillError as error:
        assert "at least 50" in str(error)
    else:
        raise AssertionError("Expected the selection to reject fewer than 50 cards")


def test_selection_keeps_cards_without_a_current_price_when_the_page_list_has_them():
    rows = _cards(60)
    for row in rows[::4]:
        row["current_price"] = None
    selected = select_cards(rows)
    assert len(selected) == 60
    assert sum(row["current_price"] is None for row in selected) == 15
