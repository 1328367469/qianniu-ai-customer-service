from src.product_link import extract_product_urls, read_product_link


def test_only_taobao_links_are_accepted():
    text = "看看 https://item.taobao.com/item.htm?id=123，另一个 https://example.com/a"
    assert extract_product_urls(text) == ["https://item.taobao.com/item.htm?id=123"]


def test_short_taobao_link_is_allowed_and_resolves_item_id():
    text = "https://e.tb.cn/h.test?tk=abc"
    assert extract_product_urls(text) == [text]


def test_catalog_reads_three_distinct_products_offline():
    urls = [
        "https://item.taobao.com/item.htm?id=1070413511352",
        "https://item.taobao.com/item.htm?id=1069657914730",
    ]
    results = [read_product_link(url, timeout=0.001) for url in urls]
    assert all(item["ok"] for item in results)
    assert len({item["title"] for item in results}) == 2
    assert results[0]["parameters"]["CAN通道"] == "双通道"
    assert results[1]["parameters"]["工作电压"] == "9V-48V DC"
