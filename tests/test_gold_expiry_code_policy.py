from src import scraper


def test_gold_option_expiration_code_whitelist_accepts_monthly_and_weekly_roots():
    assert scraper._is_gold_options_expiration_code("OGU6")
    assert scraper._is_gold_options_expiration_code("OG1V6")
    assert scraper._is_gold_options_expiration_code("G1MV6")
    assert scraper._is_gold_options_expiration_code("G5TZ6")
    assert scraper._is_gold_options_expiration_code("G2WZ6")
    assert scraper._is_gold_options_expiration_code("G3RV6")
    assert scraper._is_gold_options_expiration_code(" ogu6 ")


def test_gold_option_expiration_code_whitelist_rejects_non_gold_or_malformed_roots():
    for code in (
        "GCZ6", "GCU6", "ESZ6", "CLZ6", "G5TZ6W",
        "G6TZ6", "OGQ6X", "OG0V6", "",
    ):
        assert not scraper._is_gold_options_expiration_code(code), code
