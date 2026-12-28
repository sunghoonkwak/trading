from pathlib import Path

APP_JS = (
    Path(__file__).resolve().parents[3]
    / "src"
    / "interfaces"
    / "web"
    / "static"
    / "app.js"
)


INDEX_HTML = (
    Path(__file__).resolve().parents[3]
    / "src"
    / "interfaces"
    / "web"
    / "index.html"
)


def test_dashboard_does_not_build_inline_event_handlers_from_data():
    source = APP_JS.read_text(encoding="utf-8")

    assert "onclick=" not in source
    assert "showCancelConfirm(id, order.ticker)" in source
    assert "copyMemoToClipboard(memo)" in source


def test_dashboard_uses_text_nodes_for_external_order_and_memo_values():
    source = APP_JS.read_text(encoding="utf-8")

    assert "createTextSpan(order.name" in source
    assert "header.textContent = date" in source
    assert "textSpan.textContent = isExpanded ? text : displayHeader" in source
    assert "escapeHtml(acc.account_name || acc.account_id || 'Unknown')" in source


def test_quotes_panel_updates_rows_in_place_without_innerhtml_teardown():
    source = APP_JS.read_text(encoding="utf-8")

    assert "const quoteRows = new Map();" in source
    assert "row.lastEl.textContent = last;" in source
    assert "applyRangeCell(row, range, parsePrevClose(last, diff));" in source
    assert "elements.quotesPanel.innerHTML" not in source
    assert "let tickerOrder = [];" in source
    assert "DIREXION SEMICONDUCTOR DAILY 3X" not in source


def test_quotes_panel_orders_low_before_price_change_high_pnl():
    source = APP_JS.read_text(encoding="utf-8")

    expected_header = """        createTextSpan('Low(%)', 'quote-col-low'),
        createTextSpan('Price(Vol)', 'quote-col-last'),
        createTextSpan('Change(%)', 'quote-col-diff'),
        createTextSpan('High(%)', 'quote-col-high'),
        createTextSpan('My PnL', 'quote-col-pnl'),"""
    assert expected_header in source
    assert (
        "entry.append(timeEl, nameEl, tickerEl, lowEl, lastEl, diffEl, highEl, pnlEl);"
        in source
    )


def test_dashboard_hides_flagged_controls_by_default_and_clarifies_live_orders():
    html_source = INDEX_HTML.read_text(encoding="utf-8")
    js_source = APP_JS.read_text(encoding="utf-8")

    assert 'id="btn-trigger-portfolio"' in html_source
    assert 'id="btn-trigger-order"' in html_source
    assert "Order Report" not in html_source
    assert "Execute Orders" in html_source
    assert "triggerReport(" not in html_source
    assert "fetch('/api/config')" in js_source
    assert "order.state === 'PLACED' && webFeatures.order_cancel" in js_source
    assert "Execute LIVE strategy orders now?" in js_source
    assert "typeof data.error === 'string'" in js_source
