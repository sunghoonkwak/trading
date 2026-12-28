/**
 * Trading Event Viewer - Client JavaScript
 * WebSocket event streaming and feature-flag-gated dashboard controls
 */

// State
let ws = null;
let reconnectAttempts = 0;
let maxReconnectAttempts = 10;
let autoScroll = true;
let showMktLogs = false;
let autoRefreshOrders = false;

// Data stores
const orders = new Map();
const quotes = new Map();
const quoteRows = new Map();
const maxLogEntries = 500;
const maxQuotes = 100;
const maxOrders = 20;
let quoteListContainer = null;

// Quote board order and display names are loaded dynamically from /api/quotes
// (backed by stock_configuration.json "quote_board").
let tickerOrder = [];
const tickerNames = {};

// Cancel & action confirmation modal state
let pendingCancelOrderId = null;
let pendingCancelTicker = null;
let pendingActionCallback = null;

// Server-declared feature flags (fail-closed defaults)
const webFeatures = {
    manual_report_triggers: false,
    order_cancel: false,
};

// DOM Elements
const elements = {
    statusDot: null,
    statusText: null,
    ordersPanel: null,
    ordersCount: null,
    ordersAutoToggle: null,
    quotesPanel: null,
    quotesCount: null,
    logPanel: null,
    logCount: null,
    btnAutoScroll: null,
    mktToggle: null,
    memosPanel: null,
    btnTriggerPortfolio: null,
    btnTriggerOrder: null,
};

// Initialize on DOM load
document.addEventListener('DOMContentLoaded', () => {
    initElements();
    initMktToggle();
    initOrdersAutoToggle();
    initTriggerButtons();
    initActionConfirmModal();
    initTickerLinkHandler();
    initQuotesPanel(); // Initial draw for placeholders
    fetchWebConfig();
    connectWebSocket();
    fetchQuotesState();
    fetchMemos();

    // Auto-refresh orders every 30 seconds
    setInterval(() => {
        if (autoRefreshOrders) {
            refreshOrders(true);
        }
    }, 30000);
});

function initElements() {
    const connStatus = document.getElementById('connection-status');
    elements.statusDot = connStatus?.querySelector('.status-dot');
    elements.statusText = connStatus?.querySelector('.status-text');
    elements.ordersPanel = document.getElementById('orders-panel');
    elements.ordersCount = document.getElementById('orders-count');
    elements.ordersAutoToggle = document.getElementById('orders-auto-toggle');
    elements.quotesPanel = document.getElementById('quotes-panel');
    elements.quotesCount = document.getElementById('quotes-count');
    elements.logPanel = document.getElementById('log-panel');
    elements.logCount = document.getElementById('log-count');
    elements.btnAutoScroll = document.getElementById('btn-auto-scroll');
    elements.mktToggle = document.getElementById('mkt-toggle');
    elements.memosPanel = document.getElementById('memos-panel');
    elements.btnTriggerPortfolio = document.getElementById('btn-trigger-portfolio');
    elements.btnTriggerOrder = document.getElementById('btn-trigger-order');
}

function applyWebFeatures() {
    const showTriggers = Boolean(webFeatures.manual_report_triggers);
    if (elements.btnTriggerPortfolio) {
        elements.btnTriggerPortfolio.hidden = !showTriggers;
    }
    if (elements.btnTriggerOrder) {
        elements.btnTriggerOrder.hidden = !showTriggers;
    }
    updateOrdersPanel();
}

async function fetchWebConfig() {
    try {
        const response = await fetch('/api/config');
        if (!response.ok) return;
        const payload = await response.json();
        webFeatures.manual_report_triggers = Boolean(payload?.manual_report_triggers);
        webFeatures.order_cancel = Boolean(payload?.order_cancel);
        applyWebFeatures();
    } catch (e) {
        console.debug('Failed to fetch web feature flags:', e);
    }
}

function initTriggerButtons() {
    if (elements.btnTriggerPortfolio) {
        elements.btnTriggerPortfolio.addEventListener('click', () => {
            requestTrigger('portfolio');
        });
    }
    if (elements.btnTriggerOrder) {
        elements.btnTriggerOrder.addEventListener('click', () => {
            requestTrigger('order');
        });
    }
}

function initActionConfirmModal() {
    const yesBtn = document.getElementById('action-confirm-yes');
    const noBtn = document.getElementById('action-confirm-no');
    if (yesBtn) {
        yesBtn.addEventListener('click', async () => {
            const callback = pendingActionCallback;
            closeActionConfirmModal();
            if (callback) {
                await callback();
            }
        });
    }
    if (noBtn) {
        noBtn.addEventListener('click', closeActionConfirmModal);
    }
}

function showActionConfirm(message, onConfirm) {
    const modal = document.getElementById('action-confirm-modal');
    const msgEl = document.getElementById('action-confirm-message');
    pendingActionCallback = onConfirm;
    if (msgEl) msgEl.textContent = message;
    if (modal) modal.classList.remove('hidden');
}

function closeActionConfirmModal() {
    pendingActionCallback = null;
    const modal = document.getElementById('action-confirm-modal');
    if (modal) modal.classList.add('hidden');
}

function requestTrigger(type) {
    const promptText = type === 'order'
        ? 'Execute LIVE strategy orders now? This submits real broker orders (not a dry-run report).'
        : 'Run daily portfolio report now?';
    showActionConfirm(promptText, () => executeTrigger(type));
}

async function executeTrigger(type) {
    try {
        const response = await fetch(`/api/trigger/${encodeURIComponent(type)}`, {
            method: 'POST',
        });
        const result = await response.json();
        if (result.success) {
            addLog(result.message || `Triggered ${type}`, 'success');
        } else {
            addLog(`Trigger failed: ${result.error || 'Unknown error'}`, 'error');
        }
    } catch (e) {
        addLog(`Trigger request failed: ${e.message}`, 'error');
    }
}

function initMktToggle() {
    if (elements.mktToggle) {
        elements.mktToggle.addEventListener('click', () => {
            showMktLogs = !showMktLogs;
            elements.mktToggle.classList.toggle('active', showMktLogs);
        });
    }
}

function initOrdersAutoToggle() {
    if (elements.ordersAutoToggle) {
        elements.ordersAutoToggle.addEventListener('click', () => {
            autoRefreshOrders = !autoRefreshOrders;
            elements.ordersAutoToggle.classList.toggle('active', autoRefreshOrders);
            addLog(`Orders auto-refresh: ${autoRefreshOrders ? 'ON' : 'OFF'}`, 'info');
        });
    }
}

function initTickerLinkHandler() {
    if (!elements.quotesPanel) return;

    elements.quotesPanel.addEventListener('click', event => {
        if (!(event.target instanceof Element)) return;
        const tickerLink = event.target.closest('[data-ticker]');
        if (tickerLink) openTickerModal(tickerLink.dataset.ticker);
    });
}

// WebSocket Connection
function connectWebSocket() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}/ws`;

    ws = new WebSocket(wsUrl);

    ws.onopen = () => {
        updateConnectionStatus(true);
        reconnectAttempts = 0;
        addLog('Connected to server', 'success');
        // Request existing orders and cached quotes on connection
        ws.send('sync_orders');
        fetchQuotesState();
    };

    ws.onclose = () => {
        updateConnectionStatus(false);
        addLog('Disconnected from server', 'warning');
        scheduleReconnect();
    };

    ws.onerror = () => {
        addLog('Connection error', 'error');
    };

    ws.onmessage = (event) => {
        try {
            const data = JSON.parse(event.data);
            handleMessage(data);
        } catch (e) {
            console.error('Failed to parse message:', e);
        }
    };
}

function scheduleReconnect() {
    if (reconnectAttempts < maxReconnectAttempts) {
        reconnectAttempts++;
        const delay = Math.min(1000 * Math.pow(2, reconnectAttempts), 30000);
        addLog(`Reconnecting in ${delay / 1000}s...`, 'info');
        setTimeout(connectWebSocket, delay);
    }
}

function updateConnectionStatus(connected) {
    if (elements.statusDot) {
        elements.statusDot.className = `status-dot ${connected ? 'connected' : 'disconnected'}`;
    }
    if (elements.statusText) {
        elements.statusText.textContent = connected ? 'Connected' : 'Disconnected';
    }
}

// Message Handling
function handleMessage(data) {
    const { type, data: content, time } = data;

    switch (type) {
        case 'ODR':
            handleOrderMessage(content, time);
            break;
        case 'MKT':
            handleMarketMessage(content, time);
            break;
        case 'SYS':
            addLog(content, 'info', time);
            break;
        case 'ALT':
            handleAlertMessage(content, time);
            break;
        case 'CLR':
            handleClearMessage(content);
            break;
        default:
            addLog(content, 'info', time);
    }
}

function handleAlertMessage(content, time) {
    let level = 'info';
    if (content.includes('SUCCESS')) level = 'success';
    else if (content.includes('ERROR')) level = 'error';
    else if (content.includes('WARNING')) level = 'warning';
    addLog(content, level, time);
}

function handleOrderMessage(content, time) {
    const parts = content.split('|');

    if (parts[0]?.trim() === 'REMOVED') {
        const orderId = parts[1]?.trim();
        if (orderId) {
            orders.delete(orderId);
            updateOrdersPanel();
        }
        return;
    }

    if (parts.length >= 6) {
        const fields = parts.map(p => p.trim());
        const [name, ticker, side, qty] = fields;
        let broker = 'KIS';
        let price;
        let state;
        let orderId;

        if (fields.length >= 8) {
            [, , , , broker, price, state, orderId] = fields;
        } else {
            [, , , , price, state, orderId] = fields;
        }

        const id = orderId || `${ticker}_${Date.now()}`;

        orders.set(id, {
            time: time || new Date().toLocaleTimeString('en-US', { hour12: false }),
            name, ticker, side, qty, broker, price, state
        });

        while (orders.size > maxOrders) {
            const firstKey = orders.keys().next().value;
            orders.delete(firstKey);
        }

        updateOrdersPanel();
    }
}

function handleMarketMessage(content, time) {
    const parts = content.split('|');
    if (parts.length < 2) return;

    let ticker = parts[1]?.trim();
    if (!ticker) return;

    if (ticker.length > 6 && ['DNAS', 'DNYS', 'DAMS'].includes(ticker.substring(0, 4))) {
        ticker = ticker.substring(4);
    }

    applyQuoteUpdate(ticker, content, time);
    addLog(content, 'mkt', time);
}

function handleClearMessage(content) {
    if (content.trim() === 'ORDERS') {
        orders.clear();
        updateOrdersPanel();
    } else if (content.trim() === 'QUOTES') {
        quotes.clear();
        resetQuotesPanel();
    }
}

async function fetchQuotesState() {
    try {
        const response = await fetch('/api/quotes');
        if (!response.ok) return;
        const payload = await response.json();

        if (Array.isArray(payload.tickers)) {
            tickerOrder = payload.tickers
                .map(item => item?.ticker?.trim())
                .filter(Boolean);
            payload.tickers.forEach(item => {
                const ticker = item?.ticker?.trim();
                if (!ticker) return;
                if (item.name) {
                    tickerNames[ticker] = item.name;
                }
                ensureQuoteRow(ticker, tickerNames[ticker] || ticker);
            });
            syncQuoteRowOrder();
            updateQuotesCount();
        }

        if (Array.isArray(payload.snapshots)) {
            payload.snapshots.forEach(snap => {
                if (snap?.ticker && snap?.data) {
                    applyQuoteUpdate(snap.ticker, snap.data, snap.time);
                }
            });
        }
    } catch (e) {
        console.debug('Failed to fetch initial quotes state:', e);
    }
}

// UI Updates
function updateOrdersPanel() {
    if (!elements.ordersPanel) return;

    if (orders.size === 0) {
        renderEmptyState(elements.ordersPanel, 'No orders');
    } else {
        const entries = Array.from(orders.entries()).reverse();
        const fragment = document.createDocumentFragment();
        entries.forEach(([id, order]) => {
            const sideClass = order.side.toUpperCase().includes('BUY') ? 'buy' : 'sell';
            const entry = document.createElement('div');
            entry.className = `order-entry ${sideClass}`;
            entry.append(
                createTextSpan(order.time, 'time', 'margin-right:8px'),
                createTextSpan(order.name, '', 'width:220px;overflow:hidden;text-overflow:ellipsis;display:inline-block'),
                createTickerLink(order.ticker, 'width:55px;display:inline-block'),
                createTextSpan(
                    order.side,
                    '',
                    `width:70px;display:inline-block;color:${sideClass === 'buy' ? 'var(--accent-success)' : 'var(--accent-danger)'}`,
                ),
                createTextSpan(formatNumber(order.price), '', 'width:70px;text-align:right;display:inline-block'),
                createTextSpan(order.qty, '', 'width:72px;text-align:right;display:inline-block'),
                createTextSpan(order.broker || 'KIS', '', 'width:48px;text-align:center;display:inline-block;color:var(--text-dim)'),
            );

            const state = createTextSpan(order.state, '', 'margin-left:auto;color:var(--text-dim)');
            if (order.state === 'PLACED' && webFeatures.order_cancel) {
                const cancelLink = document.createElement('button');
                cancelLink.className = 'cancel-link';
                cancelLink.type = 'button';
                cancelLink.textContent = 'Cancel';
                cancelLink.addEventListener('click', () => showCancelConfirm(id, order.ticker));
                state.appendChild(cancelLink);
            }
            entry.appendChild(state);
            fragment.appendChild(entry);
        });
        elements.ordersPanel.replaceChildren(fragment);
    }

    if (elements.ordersCount) {
        elements.ordersCount.textContent = orders.size;
    }
}

function initQuotesPanel() {
    if (!elements.quotesPanel) return;

    const header = document.createElement('div');
    header.className = 'quote-header';
    header.append(
        createTextSpan('Time', 'quote-col-time'),
        createTextSpan('Name', 'quote-col-name'),
        createTextSpan('Ticker', 'quote-col-ticker'),
        createTextSpan('Low(%)', 'quote-col-low'),
        createTextSpan('Price(Vol)', 'quote-col-last'),
        createTextSpan('Change(%)', 'quote-col-diff'),
        createTextSpan('High(%)', 'quote-col-high'),
        createTextSpan('My PnL', 'quote-col-pnl'),
    );

    quoteListContainer = document.createElement('div');
    quoteListContainer.className = 'quote-list';

    elements.quotesPanel.replaceChildren(header, quoteListContainer);
    quoteRows.clear();

    tickerOrder.forEach(ticker => {
        ensureQuoteRow(ticker, tickerNames[ticker] || ticker);
    });
    updateQuotesCount();
}

function resetQuotesPanel() {
    quoteRows.forEach(row => {
        row.timeEl.textContent = '--:--:--';
        row.lastEl.textContent = '---';
        row.lastEl.className = 'quote-col-last quote-dim';
        row.diffEl.textContent = '---';
        row.diffEl.className = 'quote-col-diff quote-dim';
        row.lowEl.textContent = '---';
        row.lowEl.className = 'quote-col-low quote-dim';
        row.highEl.textContent = '---';
        row.highEl.className = 'quote-col-high quote-dim';
        row.pnlEl.textContent = '-';
        row.pnlEl.className = 'quote-col-pnl quote-dim';
    });
}

function updateQuotesCount() {
    if (elements.quotesCount) {
        elements.quotesCount.textContent = quoteRows.size;
    }
}

function syncQuoteRowOrder() {
    if (!quoteListContainer || tickerOrder.length === 0) return;
    const expected = [
        ...tickerOrder.filter(t => quoteRows.has(t)),
        ...Array.from(quoteRows.keys())
            .filter(t => !tickerOrder.includes(t))
            .sort(),
    ];
    const current = Array.from(quoteListContainer.children).map(
        el => el.dataset.quoteTicker || ''
    );
    const alreadyOrdered =
        expected.length === current.length &&
        expected.every((ticker, idx) => current[idx] === ticker);
    if (alreadyOrdered) return;
    expected.forEach(ticker => {
        const row = quoteRows.get(ticker);
        if (row) quoteListContainer.appendChild(row.entry);
    });
}

function ensureQuoteRow(ticker, name) {
    if (!quoteListContainer) {
        initQuotesPanel();
    }
    if (!quoteListContainer) return null;

    const existing = quoteRows.get(ticker);
    if (existing) {
        return existing;
    }

    if (quoteRows.size >= maxQuotes) {
        return null;
    }

    const displayName = truncateName(name || tickerNames[ticker] || ticker, 25);
    const entry = document.createElement('div');
    entry.className = 'quote-entry';
    entry.dataset.quoteTicker = ticker;

    const timeEl = createTextSpan('--:--:--', 'time quote-col-time');
    const nameEl = createTextSpan(displayName, 'quote-col-name');
    nameEl.title = name || tickerNames[ticker] || ticker;

    const tickerEl = createTextSpan(ticker, 'ticker-link quote-col-ticker');
    tickerEl.dataset.ticker = ticker;

    const lastEl = createTextSpan('---', 'quote-col-last quote-dim');
    const diffEl = createTextSpan('---', 'quote-col-diff quote-dim');
    const lowEl = createTextSpan('---', 'quote-col-low quote-dim');
    const highEl = createTextSpan('---', 'quote-col-high quote-dim');
    const pnlEl = createTextSpan('-', 'quote-col-pnl quote-dim');

    entry.append(timeEl, nameEl, tickerEl, lowEl, lastEl, diffEl, highEl, pnlEl);

    const fixedIdx = tickerOrder.indexOf(ticker);
    if (fixedIdx !== -1) {
        let inserted = false;
        for (const child of quoteListContainer.children) {
            const childTicker = child.dataset.quoteTicker || '';
            const childIdx = tickerOrder.indexOf(childTicker);
            if (childIdx === -1 || childIdx > fixedIdx) {
                quoteListContainer.insertBefore(entry, child);
                inserted = true;
                break;
            }
        }
        if (!inserted) {
            quoteListContainer.appendChild(entry);
        }
    } else {
        let inserted = false;
        for (const child of quoteListContainer.children) {
            const childTicker = child.dataset.quoteTicker || '';
            if (tickerOrder.indexOf(childTicker) === -1 && childTicker.localeCompare(ticker) > 0) {
                quoteListContainer.insertBefore(entry, child);
                inserted = true;
                break;
            }
        }
        if (!inserted) {
            quoteListContainer.appendChild(entry);
        }
    }

    const row = {
        entry,
        timeEl,
        nameEl,
        tickerEl,
        lastEl,
        diffEl,
        lowEl,
        highEl,
        pnlEl,
    };
    quoteRows.set(ticker, row);
    updateQuotesCount();
    return row;
}

function parseLeadingNumber(text) {
    if (!text) return null;
    const head = text.split('(')[0].replace(/,/g, '').trim();
    if (!head || head === '---' || head === '-') return null;
    const num = Number(head);
    return Number.isFinite(num) ? num : null;
}

function parsePrevClose(lastText, diffText) {
    const lastNum = parseLeadingNumber(lastText);
    const diffNum = parseLeadingNumber(diffText);
    if (lastNum === null || diffNum === null) return null;
    const prevClose = lastNum - diffNum;
    return prevClose > 0 ? prevClose : null;
}

function formatRangeWithRate(priceText, priceNum, prevClose) {
    if (priceNum === null || prevClose === null || prevClose <= 0) {
        return priceText;
    }
    const rate = ((priceNum - prevClose) / prevClose) * 100;
    const rounded = Math.round(rate * 100) / 100;
    if (rounded === 0) {
        return `${priceText}(0.00%)`;
    }
    const sign = rounded > 0 ? '+' : '-';
    return `${priceText}(${sign}${Math.abs(rounded).toFixed(2)}%)`;
}

function applyRangeCell(row, rangeText, prevClose) {
    const tildeIndex = rangeText.indexOf('~');
    if (tildeIndex === -1) {
        row.lowEl.textContent = rangeText || '---';
        row.lowEl.className = 'quote-col-low quote-dim';
        row.highEl.textContent = '---';
        row.highEl.className = 'quote-col-high quote-dim';
        return;
    }

    const lowText = rangeText.slice(0, tildeIndex).trim();
    const highText = rangeText.slice(tildeIndex + 1).trim();
    const lowNum = parseLeadingNumber(lowText);
    const highNum = parseLeadingNumber(highText);

    row.lowEl.textContent = formatRangeWithRate(lowText, lowNum, prevClose);
    row.highEl.textContent = formatRangeWithRate(highText, highNum, prevClose);

    if (prevClose === null) {
        row.lowEl.className = 'quote-col-low';
        row.highEl.className = 'quote-col-high';
        return;
    }

    row.lowEl.className =
        lowNum === null
            ? 'quote-col-low'
            : `quote-col-low ${lowNum > prevClose + 1e-9 ? 'value-up' : 'value-down'}`;
    row.highEl.className =
        highNum === null
            ? 'quote-col-high'
            : `quote-col-high ${highNum > prevClose + 1e-9 ? 'value-up' : 'value-down'}`;
}

function applySignedColorClass(element, baseClass, value) {
    if (!value || value === '-' || value === '---') {
        element.className = `${baseClass} quote-dim`;
    } else if (value.includes('-')) {
        element.className = `${baseClass} value-down`;
    } else if (value.includes('+')) {
        element.className = `${baseClass} value-up`;
    } else {
        element.className = `${baseClass} quote-dim`;
    }
}

function applyQuoteUpdate(ticker, content, time) {
    const displayTime = time || new Date().toLocaleTimeString('en-US', { hour12: false });
    quotes.set(ticker, { content, time: displayTime });

    const parts = content.split('|');
    if (parts.length < 6) return;

    const name = parts[0]?.trim() || tickerNames[ticker] || ticker;
    const last = parts[2]?.trim() || '---';
    const diff = parts[3]?.trim() || '---';
    const range = parts[4]?.trim() || '---';
    const pnl = parts[5]?.trim() || '-';

    const row = ensureQuoteRow(ticker, name);
    if (!row) return;

    // Update only dynamic cells in place; static name & ticker button DOM stay untouched.
    row.timeEl.textContent = displayTime;

    row.lastEl.textContent = last;
    row.lastEl.className =
        last === '---' ? 'quote-col-last quote-dim' : 'quote-col-last value-neutral';

    row.diffEl.textContent = diff;
    applySignedColorClass(row.diffEl, 'quote-col-diff', diff);

    applyRangeCell(row, range, parsePrevClose(last, diff));

    row.pnlEl.textContent = pnl;
    applySignedColorClass(row.pnlEl, 'quote-col-pnl', pnl);
}

function truncateName(name, maxLen) {
    if (!name) return '';
    if (name.length <= maxLen) return name;
    return name.substring(0, maxLen - 3) + '...';
}

function colorizeQuote(content) {
    let result = escapeHtml(content);
    result = result.replace(/Last:([^|]+)/g, 'Last:<span class="value-neutral">$1</span>');
    result = result.replace(/Diff:([^|]*-[^|]+)/g, 'Diff:<span class="value-down">$1</span>');
    result = result.replace(/Diff:([^|]+)/g, 'Diff:<span class="value-up">$1</span>');
    return result;
}

function formatLogContent(message) {
    if (!message.includes('|')) return escapeHtml(message);

    const parts = message.split('|');
    // Common widths based on the column purpose:
    // [Name] | [Ticker] | [Last(Vol)] | [Diff(Rate%)] | [Low~High] | [MyPnL%]
    return parts.map((part, index) => {
        let width = 'auto';
        let textAlign = 'left';

        if (parts.length >= 6) { // Market data format: Name|Ticker|Price(Vol)|Diff(Rate)|Range|PnL
            if (index === 0) width = '180px'; // Name
            else if (index === 1) width = '55px';  // Ticker
            else if (index === 2) { width = '125px'; textAlign = 'right'; } // Price(Vol)
            else if (index === 3) { width = '140px'; textAlign = 'right'; } // Diff(Rate)
            else if (index === 4) { width = '140px'; textAlign = 'right'; } // Day L~H
            else if (index === 5) { width = '75px'; textAlign = 'right'; } // My PnL
        } else {
            // Generic pipe-delimited (Orders, Sync)
            if (index === 0) width = '100px';
            else if (index === 1) width = '60px';
            else if (index === 2) width = '150px';
            else width = '80px';
        }

        return `<span style="width:${width}; display:inline-block; text-align:${textAlign}; vertical-align:top; margin-right:8px">${escapeHtml(part.trim())}</span>`;
    }).join(''); // Space-based separation for cleaner look
}

function addLog(message, level = 'info', time = null) {
    if (!elements.logPanel) return;

    // Filter MKT logs if toggle is off
    if (level === 'mkt' && !showMktLogs) return;

    const timestamp = time || new Date().toLocaleTimeString('en-US', { hour12: false });
    const entry = document.createElement('div');
    entry.className = `log-entry ${level}`;

    // Apply special formatting only for market data logs
    const formattedContent = (level === 'mkt')
        ? formatLogContent(message)
        : escapeHtml(message);

    entry.innerHTML = `<span class="time">${escapeHtml(timestamp)}</span>${formattedContent}`;

    elements.logPanel.appendChild(entry);

    while (elements.logPanel.children.length > maxLogEntries) {
        elements.logPanel.removeChild(elements.logPanel.firstChild);
    }

    if (autoScroll) {
        elements.logPanel.scrollTop = elements.logPanel.scrollHeight;
    }

    if (elements.logCount) {
        elements.logCount.textContent = elements.logPanel.children.length;
    }
}

// UI Controls
function toggleAutoScroll() {
    autoScroll = !autoScroll;
    if (elements.btnAutoScroll) {
        elements.btnAutoScroll.textContent = `Auto-Scroll: ${autoScroll ? 'ON' : 'OFF'}`;
    }
}

function clearLogs() {
    if (elements.logPanel) {
        elements.logPanel.innerHTML = '';
        addLog('Logs cleared', 'info');
    }
}

function refreshOrders(isAuto = false) {
    if (ws && ws.readyState === WebSocket.OPEN) {
        orders.clear();
        updateOrdersPanel();
        ws.send('sync_orders');
        if (!isAuto) {
            addLog('Refreshing orders...', 'info');
        }
    } else {
        if (!isAuto) {
            addLog('Cannot refresh: WebSocket not connected', 'warning');
        }
    }
}

// Utilities
function renderEmptyState(container, message) {
    const emptyState = document.createElement('div');
    emptyState.className = 'empty-state';
    emptyState.textContent = message;
    container.replaceChildren(emptyState);
}

function createTextSpan(value, className = '', style = '') {
    const span = document.createElement('span');
    span.className = className;
    span.style.cssText = style;
    span.textContent = value ?? '';
    return span;
}

function createTickerLink(ticker, style = '') {
    const tickerLink = createTextSpan(ticker, 'ticker-link', style);
    tickerLink.addEventListener('click', () => openTickerModal(ticker));
    return tickerLink;
}

function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text ?? '';
    return div.innerHTML;
}

function escapeAttribute(text) {
    return escapeHtml(text).replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function formatNumber(value) {
    if (!value) return value;
    const num = parseFloat(value.replace(/,/g, ''));
    if (isNaN(num)) return value;
    return num.toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 4 });
}


// --- Modal & TradingView Logic ---

function openTickerModal(ticker) {
    if (!ticker) return;

    const modal = document.getElementById('ticker-modal');
    if (modal) {
        modal.classList.remove('hidden');
        document.getElementById('modal-title').textContent = ticker;

        loadTradingViewChart(ticker);
        loadHoldingsData(ticker);
    }
}

function closeTickerModal() {
    const modal = document.getElementById('ticker-modal');
    if (modal) {
        modal.classList.add('hidden');
        // Clear chart to stop resource usage?
        // document.getElementById('tv-chart-container').innerHTML = '';
        // Keeping it might be faster if re-opened. Let's leave it
    }
}

function loadTradingViewChart(ticker) {
    const containerId = 'tv-chart-container';
    const container = document.getElementById(containerId);
    if (!container) return;

    container.innerHTML = ''; // Clear previous

    // Determine exchange (heuristic)
    let symbol = ticker;
    if (/^\d{6}$/.test(ticker)) {
        // Korean stock usually 6 digits
        symbol = `KRX:${ticker}`;
    } else {
        // For US/Overseas, simply use the ticker. TradingView is smart enough to find the main listing
        // This solves issues where ETFs are on NYSE Arca (e.g. SOXL) instead of NASDAQ
        symbol = ticker;
    }

    new TradingView.widget({
        "autosize": true,
        "symbol": symbol,
        "interval": "D",
        "timezone": "Asia/Seoul",
        "theme": "dark",
        "style": "1",
        "locale": "en",
        "enable_publishing": false,
        "allow_symbol_change": true,
        "container_id": containerId,
        "studies": [
            { "id": "MASimple@tv-basicstudies", "inputs": { "length": 5 } },
            { "id": "MASimple@tv-basicstudies", "inputs": { "length": 20 } },
            { "id": "MASimple@tv-basicstudies", "inputs": { "length": 100 } },
            { "id": "MASimple@tv-basicstudies", "inputs": { "length": 125 } },
            { "id": "MASimple@tv-basicstudies", "inputs": { "length": 200 } }
        ]
    });
}

async function loadHoldingsData(ticker) {
    const container = document.getElementById('modal-holdings');
    if (!container) return;

    container.innerHTML = '<div class="loading-holdings">Loading holdings data...</div>';

    try {
        const response = await fetch(`/api/holdings/${encodeURIComponent(ticker)}`);
        const data = await response.json();

        if (data.error) {
            const errEl = document.createElement('div');
            errEl.className = 'empty-state';
            errEl.textContent = `Holdings unavailable: ${data.error}`;
            container.replaceChildren(errEl);
            return;
        }

        if (!data.found) {
            renderEmptyState(container, 'No holdings found for this asset.');
            return;
        }

        // Build Table Structure
        let html = `
            <table class="holdings-table">
                <thead>
                    <tr>
                        <th>Account</th>
                        <th>Total Value</th>
                        <th>Avg Price</th>
                        <th>Quantity</th>
                        <th>P/L</th>
                    </tr>
                </thead>
                <tbody>
        `;

        // 1. Summary Row
        const pnlColor = data.pnl >= 0 ? 'var(--accent-success)' : 'var(--accent-danger)';
        html += `
            <tr class="summary-row">
                <td>Total</td>
                <td>${escapeHtml(formatPrice(data.total_val, data.currency))}</td>
                <td>${escapeHtml(formatPrice(data.avg_price, data.currency))}</td>
                <td>${escapeHtml(data.qty)}</td>
                <td><span style="color:${pnlColor}">${escapeHtml(formatPrice(data.pnl, data.currency))} (${escapeHtml(data.pnl_rate.toFixed(2))}%)</span></td>
            </tr>
        `;

        // 2. Account Rows
        if (data.accounts && data.accounts.length > 0) {
            data.accounts.forEach(acc => {
                const qty = acc.qty || 0;
                const avg = acc.avg_price || 0;
                const cur = data.cur_price || 0; // Use aggregate current price

                const val = qty * cur;
                const invest = qty * avg;
                const pnl = val - invest;
                const pnlRate = invest > 0 ? (pnl / invest * 100) : 0;
                const accPnlColor = pnl >= 0 ? 'var(--accent-success)' : 'var(--accent-danger)';

                html += `
                    <tr>
                        <td>${escapeHtml(acc.account_name || acc.account_id || 'Unknown')}</td>
                        <td>${escapeHtml(formatPrice(val, data.currency))}</td>
                        <td>${escapeHtml(formatPrice(avg, data.currency))}</td>
                        <td>${escapeHtml(qty)}</td>
                        <td><span style="color:${accPnlColor}">${escapeHtml(formatPrice(pnl, data.currency))} (${escapeHtml(pnlRate.toFixed(2))}%)</span></td>
                    </tr>
                `;
            });
        }

        html += `
                </tbody>
            </table>
        `;

        container.innerHTML = html;

    } catch (e) {
        container.innerHTML = `<div class="log-entry error">Error loading data: ${escapeHtml(e.message)}</div>`;
    }
}

function createCard(label, value) {
    return `
        <div class="holding-card">
            <span class="label">${label}</span>
            <span class="value">${value}</span>
        </div>
    `;
}

function formatPrice(val, currency) {
    if (typeof val !== 'number') return val;
    const code = currency || 'USD';
    const digits = code === 'KRW' ? 0 : 2;
    return val.toLocaleString('en-US', {
        style: 'currency',
        currency: code,
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
    });
}

// --- Cancel Order Modal Logic ---

function showCancelConfirm(orderId, ticker) {
    pendingCancelOrderId = orderId;
    pendingCancelTicker = ticker;

    const modal = document.getElementById('cancel-confirm-modal');
    const tickerSpan = document.getElementById('cancel-ticker');

    if (tickerSpan) tickerSpan.textContent = ticker;
    if (modal) modal.classList.remove('hidden');
}

function closeCancelModal() {
    pendingCancelOrderId = null;
    pendingCancelTicker = null;

    const modal = document.getElementById('cancel-confirm-modal');
    if (modal) modal.classList.add('hidden');
}

async function confirmCancel() {
    if (!pendingCancelOrderId) {
        closeCancelModal();
        return;
    }

    const orderId = pendingCancelOrderId;
    const ticker = pendingCancelTicker;
    closeCancelModal();

    addLog(`Cancelling order for ${ticker}...`, 'info');

    try {
        const response = await fetch(`/api/orders/${orderId}/cancel`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' }
        });

        const result = await response.json();

        if (result.success) {
            addLog(`Order cancelled: ${ticker}`, 'success');
            // Remove from local orders map
            orders.delete(orderId);
            updateOrdersPanel();
        } else {
            addLog(`Cancel failed: ${result.error || 'Unknown error'}`, 'error');
        }
    } catch (e) {
        addLog(`Cancel error: ${e.message}`, 'error');
    }
}

// Close modal on outside click
document.addEventListener('click', (e) => {
    const tickerModal = document.getElementById('ticker-modal');
    const cancelModal = document.getElementById('cancel-confirm-modal');
    const actionModal = document.getElementById('action-confirm-modal');

    if (e.target === tickerModal) {
        closeTickerModal();
    }
    if (e.target === cancelModal) {
        closeCancelModal();
    }
    if (e.target === actionModal) {
        closeActionConfirmModal();
    }
});


// --- Memo Logic ---

async function fetchMemos() {
    if (!elements.memosPanel) return;
    renderEmptyState(elements.memosPanel, 'Loading...');

    try {
        const response = await fetch('/api/memos');
        const data = await response.json();
        if (!response.ok || (data && typeof data.error === 'string')) {
            const errEl = document.createElement('div');
            errEl.className = 'log-entry error';
            errEl.textContent = `Error: ${data?.error || response.statusText}`;
            elements.memosPanel.replaceChildren(errEl);
            return;
        }
        renderMemos(data);
    } catch (e) {
        const errEl = document.createElement('div');
        errEl.className = 'log-entry error';
        errEl.textContent = `Error: ${e.message}`;
        elements.memosPanel.replaceChildren(errEl);
    }
}

function renderMemos(data) {
    if (!elements.memosPanel) return;

    if (!data || Object.keys(data).length === 0) {
        renderEmptyState(elements.memosPanel, 'No memos found.');
        return;
    }

    const fragment = document.createDocumentFragment();
    const dates = Object.keys(data).sort().reverse();

    dates.forEach(date => {
        const group = document.createElement('div');
        group.className = 'memo-date-group';
        const header = document.createElement('div');
        header.className = 'memo-date-header';
        header.textContent = date;
        group.appendChild(header);
        const msgs = data[date];
        if (!Array.isArray(msgs)) return;

        msgs.forEach(msg => {
            const memo = String(msg);
            const firstColon = memo.indexOf(' : ');
            let time = '';
            let text = memo;

            if (firstColon !== -1) {
                time = memo.substring(0, firstColon);
                text = memo.substring(firstColon + 3);
            }

            const maxLen = 60;
            let displayHeader = text;
            if (text.length > maxLen) {
                displayHeader = text.substring(0, maxLen) + '...';
            }

            const entry = document.createElement('div');
            entry.className = 'memo-entry';
            const timeSpan = createTextSpan(time, 'memo-time');
            const textSpan = createTextSpan(displayHeader, 'memo-text clickable');
            textSpan.title = 'Click to copy';
            textSpan.addEventListener('click', () => copyMemoToClipboard(memo));
            const actions = document.createElement('div');
            actions.className = 'memo-actions';

            if (text.length > maxLen) {
                const toggleButton = document.createElement('button');
                toggleButton.className = 'memo-toggle-btn';
                toggleButton.type = 'button';
                toggleButton.textContent = '🔽';
                toggleButton.addEventListener('click', () => {
                    const isExpanded = entry.classList.toggle('expanded');
                    textSpan.textContent = isExpanded ? text : displayHeader;
                    toggleButton.textContent = isExpanded ? '🔼' : '🔽';
                });
                actions.appendChild(toggleButton);
            }

            const deleteButton = document.createElement('button');
            deleteButton.className = 'memo-delete-btn';
            deleteButton.type = 'button';
            deleteButton.title = 'Delete';
            deleteButton.textContent = '🗑️';
            deleteButton.addEventListener('click', () => deleteMemo(date, memo));
            actions.appendChild(deleteButton);
            entry.append(timeSpan, textSpan, actions);
            group.appendChild(entry);
        });
        fragment.appendChild(group);
    });

    elements.memosPanel.replaceChildren(fragment);
}

async function copyMemoToClipboard(text) {
    try {
        await navigator.clipboard.writeText(text);
        addLog('✅ Memo copied to clipboard', 'success');
    } catch (err) {
        // Fallback for non-secure contexts
        const textArea = document.createElement("textarea");
        textArea.value = text;
        document.body.appendChild(textArea);
        textArea.select();
        try {
            document.execCommand('copy');
            addLog('✅ Memo copied to clipboard', 'success');
        } catch (err2) {
            addLog(`❌ Failed to copy: ${err}`, 'error');
        }
        document.body.removeChild(textArea);
    }
}

async function deleteMemo(date, text) {
    showActionConfirm('Delete this memo?', async () => {
        try {
            const response = await fetch('/api/memos/delete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ date, text })
            });
            const result = await response.json();
            if (result.success) {
                fetchMemos(); // Refresh list
            } else {
                addLog(`Failed to delete memo: ${result.error || 'Unknown error'}`, 'error');
            }
        } catch (e) {
            addLog(`Memo delete error: ${e.message}`, 'error');
        }
    });
}
