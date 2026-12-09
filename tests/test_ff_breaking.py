from intelligence.news.ff_breaking import _NewsParser, _is_relevant


def test_ff_breaking_parser_extracts_news_links_and_relevance():
    parser = _NewsParser()
    parser.feed(
        """
        <a href="/news/12345">Fed hints at emergency rate cut as Treasury yields fall</a>
        <a href="/news/99999">Local stock market closes higher</a>
        """
    )
    parser.close()
    assert len(parser.items) == 2
    assert parser.items[0]["headline"].startswith("Fed hints")
    assert _is_relevant(parser.items[0]["headline"]) is True
    assert _is_relevant(parser.items[1]["headline"]) is False
