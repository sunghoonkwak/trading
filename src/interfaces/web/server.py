"""
Web interface adapter for the trading event viewer.
Only provides WebSocket for real-time event streaming, no REST API control.
"""
import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional, Set

import uvicorn
from fastapi import APIRouter, BackgroundTasks, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from application.ports import OrderControlService
from domain.portfolio.symbols import is_kr_asset


@dataclass(frozen=True)
class WebDependencies:
    """Runtime collaborators supplied by ``main.py``."""

    runtime_is_running: Callable[[], bool]
    set_broadcast_callback: Callable[[Callable[..., None]], None]
    load_memos: Callable[[], dict[str, list[str]]]
    save_memos: Callable[[dict[str, list[str]]], bool]
    portfolio_reader: Any
    order_service: OrderControlService
    run_portfolio_report: Callable[[Any], None]
    run_order_report: Callable[[], None]
    env_flag: Callable[[str, bool], bool]
    get_quotes_state: Callable[[], dict[str, Any]] = (
        lambda: {"tickers": [], "snapshots": []}
    )


@dataclass
class _WebRuntime:
    dependencies: WebDependencies
    manager: "ConnectionManager"
    event_loop: Optional[asyncio.AbstractEventLoop] = None


_runtime_context: ContextVar[Optional[_WebRuntime]] = ContextVar(
    "web_runtime", default=None
)


def create_web_app(dependencies: WebDependencies) -> FastAPI:
    """Build an independently composed web transport application."""
    runtime = _WebRuntime(dependencies=dependencies, manager=ConnectionManager())

    @asynccontextmanager
    async def app_lifespan(_app: FastAPI):
        runtime.event_loop = asyncio.get_running_loop()
        try:
            dependencies.set_broadcast_callback(broadcast_callback)
            logging.info("[WebServer] Registered web broadcast callback")
        except Exception as exc:
            logging.warning("[WebServer] Could not register callback: %s", exc)
        yield
        runtime.event_loop = None

    def broadcast_callback(
        msg_type: str,
        message: str,
        time_str: Optional[str] = None,
    ) -> None:
        if runtime.event_loop is None:
            logging.error("[WebServer] Cannot broadcast: event loop is unavailable")
            return
        try:
            data = _event_message_json(msg_type, message, time_str)
            asyncio.run_coroutine_threadsafe(
                runtime.manager.broadcast(data), runtime.event_loop
            )
        except Exception as exc:
            logging.error("[WebServer] Broadcast error: %s", exc)

    application = FastAPI(title="Trading Event Viewer", lifespan=app_lifespan)
    application.state.web_runtime = runtime

    @application.middleware("http")
    async def bind_runtime(request, call_next):
        token = _runtime_context.set(runtime)
        try:
            return await call_next(request)
        finally:
            _runtime_context.reset(token)

    async def websocket_with_runtime(websocket: WebSocket):
        token = _runtime_context.set(runtime)
        try:
            await websocket_endpoint(websocket)
        finally:
            _runtime_context.reset(token)

    if os.path.exists(static_dir):
        application.mount("/static", StaticFiles(directory=static_dir), name="static")
    application.include_router(router)
    application.websocket("/ws")(websocket_with_runtime)
    return application


@contextmanager
def bind_web_runtime(application: FastAPI):
    """Bind an app composition for direct adapter calls in focused tests."""
    token = _runtime_context.set(application.state.web_runtime)
    try:
        yield
    finally:
        _runtime_context.reset(token)


def _require_dependencies() -> WebDependencies:
    runtime = _runtime_context.get()
    if runtime is None:
        raise RuntimeError("Web request is not bound to an application composition.")
    return runtime.dependencies


class ConnectionManager:
    """Manages WebSocket connections for broadcasting events."""

    def __init__(self):
        self.active_connections: Set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        async with self._lock:
            self.active_connections.add(websocket)
        logging.info(f"[WebServer] Client connected. Total: {len(self.active_connections)}")

    async def disconnect(self, websocket: WebSocket):
        async with self._lock:
            self.active_connections.discard(websocket)
        logging.info(f"[WebServer] Client disconnected. Total: {len(self.active_connections)}")

    async def broadcast(self, message: str):
        """Broadcast message to all connected clients."""
        if not self.active_connections:
            # logging.debug("[WebServer] No active connections to broadcast")
            return
        async with self._lock:
            disconnected = []
            for connection in self.active_connections:
                try:
                    await connection.send_text(message)
                except Exception as e:
                    logging.warning(f"[WebServer] Broadcast failed for client: {e}")
                    disconnected.append(connection)
            for conn in disconnected:
                self.active_connections.discard(conn)


# Directory for this adapter and its Event Viewer assets.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _env_flag(name: str, default: bool = False) -> bool:
    """Read an injected boolean feature flag."""
    return _require_dependencies().env_flag(name, default)


def _runtime_off_response():
    return {"success": False, "error": "Trading runtime is OFF"}


def _is_runtime_running() -> bool:
    return _require_dependencies().runtime_is_running()


def _get_portfolio_reader() -> Any:
    return _require_dependencies().portfolio_reader


def _event_message_json(
    msg_type: str,
    message: str,
    time_str: Optional[str] = None,
) -> str:
    event_time = time_str or datetime.now().strftime("%H:%M:%S")
    return json.dumps(
        {"type": msg_type, "data": message, "time": event_time},
        ensure_ascii=False,
    )


router = APIRouter()

# Mount static files
web_dir = BASE_DIR
static_dir = os.path.join(web_dir, "static")

class MemoDeleteRequest(BaseModel):
    date: str
    text: str


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    """Serve favicon."""
    favicon_path = os.path.join(web_dir, "favicon.ico")
    if os.path.exists(favicon_path):
        return FileResponse(favicon_path)
    return {"error": "favicon.ico not found"}


@router.get("/")
async def get_index():
    """Serve main event viewer page."""
    index_path = os.path.join(web_dir, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path, media_type="text/html")
    return {"error": "index.html not found"}


@router.get("/api/memos")
async def get_memos():
    """Fetch all memos from memo.json."""
    try:
        return _require_dependencies().load_memos()
    except Exception as e:
        logging.error(f"[WebServer] Failed to fetch memos: {e}")
        return {"error": str(e)}


@router.get("/api/quotes")
async def get_quotes():
    """Return configured quote tickers and cached real-time snapshots."""
    try:
        return _require_dependencies().get_quotes_state()
    except Exception as e:
        logging.error(f"[WebServer] Failed to fetch quotes state: {e}")
        return {"tickers": [], "snapshots": []}


@router.post("/api/memos/delete")
async def delete_memo(request: MemoDeleteRequest):
    """Delete a specific memo."""
    try:
        messages = _require_dependencies().load_memos()

        date_key = request.date
        target_text = request.text

        if date_key in messages:
            # Filter out the exact message
            original_len = len(messages[date_key])
            messages[date_key] = [msg for msg in messages[date_key] if msg != target_text]

            if len(messages[date_key]) < original_len:
                if not messages[date_key]:  # Remove date key if empty
                    del messages[date_key]
                _require_dependencies().save_memos(messages)
                return {"success": True, "message": "Memo deleted"}

        return {"success": False, "error": "Memo not found"}

    except Exception as e:
        logging.error(f"[WebServer] Failed to delete memo: {e}")
        return {"success": False, "error": str(e)}


@router.get("/api/holdings/{ticker}")
async def get_holdings_data(ticker: str):
    """Fetch holdings data for a specific ticker from portfolio.json."""
    if not _is_runtime_running():
        logging.info("[WebServer] Ignoring holdings lookup because trading runtime is OFF")
        return _runtime_off_response()

    try:
        loop = asyncio.get_running_loop()
        data_result = await loop.run_in_executor(
            None,
            _get_portfolio_reader().get_portfolio_data,
        )

        if data_result.get('error'):
             logging.warning(f"[WebServer] Portfolio data error: {data_result['error']}")
             # Return error immediately if data service fails, or return empty?
             # For now, let's proceed with empty list so at least 'found: False' is returned properly
             pass

        holdings = data_result.get('holdings', [])

        # Filter for the specific ticker (case-insensitive)
        matches = [h for h in holdings if h.get('ticker', '').upper() == ticker.upper()]

        if not matches:
            # Try case-insensitive name match as fallback
            matches = [h for h in holdings if h.get('name', '').upper() == ticker.upper()]

        if not matches:
            return {"found": False}

        # Calculate aggregates
        total_qty = sum(h.get('qty', 0) for h in matches)
        total_stk_eval = sum(h.get('cur_price', 0) * h.get('qty', 0) for h in matches)
        total_invest = sum(h.get('avg_price', 0) * h.get('qty', 0) for h in matches)

        avg_price = total_invest / total_qty if total_qty > 0 else 0
        cur_price = matches[0].get('cur_price', 0) # Assume same current price for same ticker

        pnl = total_stk_eval - total_invest
        pnl_rate = (pnl / total_invest * 100) if total_invest > 0 else 0

        # Determine currency from holding/portfolio metadata first, then symbol shape.
        matched_ticker = matches[0].get('ticker', ticker)
        merged_info = data_result.get('merged_data', {}).get(matched_ticker, {})
        asset_info = data_result.get('asset_info', {}).get(matched_ticker, {})
        currency = (
            "KRW"
            if is_kr_asset(
                ticker=matched_ticker,
                currency=(
                    matches[0].get('currency')
                    or merged_info.get('currency')
                    or asset_info.get('currency')
                ),
                market=matches[0].get('market') or asset_info.get('market'),
            )
            else "USD"
        )

        # Map account IDs to names
        accounts_list = data_result.get('accounts', [])
        acc_map = {acc['id']: acc['name'] for acc in accounts_list}

        # Enrich matches with account names
        start_breakdown = []
        for m in matches:
            # Create a copy to avoid modifying original data if that matters (it stays in scope though)
            item = m.copy()
            acc_id = item.get('account_id')
            item['account_name'] = acc_map.get(acc_id, acc_id) # Fallback to ID if name not found
            start_breakdown.append(item)

        return {
            "found": True,
            "ticker": matches[0].get('ticker'),
            "name": matches[0].get('name'),
            "qty": total_qty,
            "avg_price": avg_price,
            "cur_price": cur_price,
            "total_val": total_stk_eval,
            "invested": total_invest,
            "pnl": pnl,
            "pnl_rate": pnl_rate,
            "currency": currency,
            "accounts": start_breakdown # Return enriched breakdown
        }

    except Exception as e:
        logging.error(f"[WebServer] detailed holdings error: {e}")
        return {"error": str(e)}


async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time event streaming."""
    runtime = _runtime_context.get()
    if runtime is None:
        raise RuntimeError("WebSocket is not bound to an application composition.")
    await runtime.manager.connect(websocket)
    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text('{"type":"SYS","data":"pong"}')
            elif data == "sync_orders":
                await _sync_orders_for_client()
    except WebSocketDisconnect:
        await runtime.manager.disconnect(websocket)
    except Exception as e:
        logging.error(f"[WebServer] WebSocket error: {e}")
        await runtime.manager.disconnect(websocket)


async def _sync_orders_for_client():
    """Sync open orders only while the trading runtime is ON."""
    if not _is_runtime_running():
        logging.info("[WebServer] Ignoring order sync because trading runtime is OFF")
        return _runtime_off_response()

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        None, _require_dependencies().order_service.sync_open_orders
    )
    return {"success": True}


@router.post("/api/orders/{order_id}/cancel")
async def cancel_order(order_id: str):
    """Cancel an open order by its order ID."""
    if not _env_flag("WEB_ENABLE_ORDER_CANCEL"):
        return {"success": False, "error": "Order cancel endpoint is disabled"}

    if not _is_runtime_running():
        logging.info("[WebServer] Ignoring cancel order because trading runtime is OFF")
        return _runtime_off_response()

    try:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, _cancel_order_sync, order_id)
        return result
    except Exception as e:
        logging.error(f"[WebServer] Cancel order error: {e}")
        return {"success": False, "error": str(e)}


@router.post("/api/trigger/portfolio")
async def trigger_portfolio_report(background_tasks: BackgroundTasks):
    """Trigger daily portfolio report manually."""
    if not _env_flag("WEB_ENABLE_MANUAL_REPORT_TRIGGERS"):
        return {"success": False, "error": "Manual report trigger endpoint is disabled"}

    if not _is_runtime_running():
        logging.info("[WebServer] Ignoring portfolio trigger because trading runtime is OFF")
        return _runtime_off_response()

    try:
        # Run in background to not block response.
        background_tasks.add_task(
            _require_dependencies().run_portfolio_report,
            _get_portfolio_reader(),
        )
        return {"success": True, "message": "Portfolio report triggered"}
    except Exception as e:
        logging.error(f"[WebServer] Trigger portfolio error: {e}")
        return {"success": False, "error": str(e)}


@router.post("/api/trigger/order")
async def trigger_order_report(background_tasks: BackgroundTasks):
    """Trigger daily order report manually."""
    if not _env_flag("WEB_ENABLE_MANUAL_REPORT_TRIGGERS"):
        return {"success": False, "error": "Manual report trigger endpoint is disabled"}

    if not _is_runtime_running():
        logging.info("[WebServer] Ignoring order trigger because trading runtime is OFF")
        return _runtime_off_response()

    try:
        # Run in background to not block response
        background_tasks.add_task(_require_dependencies().run_order_report)
        return {"success": True, "message": "Order report triggered"}
    except Exception as e:
        logging.error(f"[WebServer] Trigger order error: {e}")
        return {"success": False, "error": str(e)}


def _cancel_order_sync(order_id: str):
    """Synchronously cancel an order by ID."""
    def mask_order_id(value):
        value = str(value)
        if len(value) <= 12:
            return value
        return f"{value[:6]}...{value[-6:]}"

    def first_order_id(row_lower):
        for key in ("odno", "ord_no", "orderid"):
            value = row_lower.get(key)
            if value is not None and str(value).strip() and str(value) != "nan":
                return str(value)
        return ""

    try:
        df, _, _, _ = _require_dependencies().order_service.fetch_open_orders()
        if df.empty:
            logging.warning(
                "[WebServer] cancel requested for %s but no open orders were returned",
                mask_order_id(order_id),
            )
            return {"success": False, "error": "No open orders found"}

        # Find the order by ID
        target_order = None
        market = None
        for _, row in df.iterrows():
            row_lower = {k.lower(): v for k, v in row.items()}
            odno = first_order_id(row_lower)
            if str(odno) == str(order_id):
                target_order = row
                market = row.get('_market', 'US')
                break

        if target_order is None:
            logging.warning(
                "[WebServer] cancel order not found: requested=%s rows=%s",
                mask_order_id(order_id),
                len(df),
            )
            return {"success": False, "error": f"Order {order_id} not found"}

        logging.info(
            "[WebServer] cancel matched order: requested=%s market=%s",
            mask_order_id(order_id),
            market,
        )

        # Execute cancellation (action_type='2' means cancel)
        df_res, err_msg = _require_dependencies().order_service.execute_manage_action(
            str(market or "US"), '2', target_order, None
        )

        if err_msg:
            return {"success": False, "error": err_msg}

        # Check if cancellation was successful
        if not df_res.empty:
            cols = {c.lower(): c for c in df_res.columns}
            if 'odno' in cols or 'ord_no' in cols:
                return {"success": True, "message": "Order cancelled successfully"}

        return {"success": True, "message": "Cancel request submitted"}

    except Exception as e:
        logging.error(f"[WebServer] _cancel_order_sync error: {e}")
        return {"success": False, "error": str(e)}


def start_web_server(
    application: FastAPI,
    host: str = "0.0.0.0",
    port: int = 8080,
    use_ssl: bool = True,
):
    """Start the web server with optional HTTPS support."""
    # Configure uvicorn to log to the same file as main app
    log_config = uvicorn.config.LOGGING_CONFIG
    log_config["handlers"]["default"]["stream"] = "ext://sys.stdout"
    log_config["handlers"]["access"]["stream"] = "ext://sys.stdout"

    # SSL certificate paths
    cert_file = os.path.join(web_dir, "certs", "cert.pem")
    key_file = os.path.join(web_dir, "certs", "key.pem")

    ssl_enabled = use_ssl and os.path.exists(cert_file) and os.path.exists(key_file)
    protocol = "https" if ssl_enabled else "http"
    logging.info(f"[WebServer] Starting on {protocol}://{host}:{port}")

    if ssl_enabled:
        uvicorn.run(
            application,
            host=host,
            port=port,
            ssl_certfile=cert_file,
            ssl_keyfile=key_file,
            log_level="warning",
            access_log=False
        )
    else:
        if use_ssl:
            logging.warning("[WebServer] SSL requested but certs not found, falling back to HTTP")
        uvicorn.run(
            application,
            host=host,
            port=port,
            log_level="warning",
            access_log=False
        )


if __name__ == "__main__":
    raise SystemExit("Create the web app from the production composition root.")
