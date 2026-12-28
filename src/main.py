# -*- coding: utf-8 -*-
"""
Main Trading System Entry Point

Initializes and orchestrates all sub-systems (KIS, Telegram, Scheduler, Web).
"""
import logging
import os
import sys
import threading
import time

from infrastructure.http_defaults import install_requests_default_timeout

install_requests_default_timeout()

# Force-disable any global requests-cache to prevent SQLite multi-thread errors
try:
    import requests_cache
    if requests_cache.is_installed():
        requests_cache.uninstall_cache()
except ImportError:
    pass

import runtime_wiring
from application.runtime_service import RuntimeCommandResult, RuntimeController
from infrastructure import display, event_bus, event_pipe, lock_manager, runtime_settings
from infrastructure import trading_configuration as trading_config
from infrastructure.logger import LogManager
from infrastructure.runtime_settings import CONFIG_ROOT


class TradingSystem:
    """Main application class for the KIS Trading System."""

    def __init__(self):
        self.base_dir = os.path.dirname(os.path.abspath(__file__))
        self.shutdown_event = threading.Event()
        self._runtime_lock = threading.Lock()
        self._runtime_running = False
        self._web_server_started = False
        self._scheduler_runner = None
        self._strategy_runtime = None
        self._order_lifecycle_service = None
        self._order_admin = None
        self._toss_ws_client = None
        self._toss_event_handler = None
        self._toss_quote_tracker = None

    def setup_logging(self):
        """Configures system-wide logging via LogManager."""
        log_file = LogManager.setup(self.base_dir)
        display.log_file_path = log_file

    def load_telegram_credentials(self) -> tuple[str | None, str | None]:
        """Load private Telegram credentials from the composition root."""
        try:
            path = os.path.join(CONFIG_ROOT, "telegram.txt")
            with open(path, "r") as file:
                token, chat_id = file.read().split(",")[:2]
            return token.strip(), chat_id.strip()
        except Exception as error:
            logging.error("Error loading Telegram credentials: %s", error)
            return None, None

    def _build_portfolio_service(self):
        """Compose the portfolio use case from runtime adapters."""
        return runtime_wiring.build_portfolio_service(
            config_root=CONFIG_ROOT,
            display_module=display,
            trading_config=trading_config,
        )

    def _configure_gsheet_source(self):
        """Compose the private Google Sheets credential path."""
        runtime_wiring.configure_gsheet_source(CONFIG_ROOT)

    def _get_order_lifecycle_service(self):
        if self._order_lifecycle_service is None:
            self._order_lifecycle_service = (
                runtime_wiring.build_order_lifecycle_service()
            )
        return self._order_lifecycle_service

    def _get_order_admin(self):
        if self._order_admin is None:
            self._order_admin = runtime_wiring.build_order_admin_coordinator(
                self._get_order_lifecycle_service()
            )
        return self._order_admin

    def _reconcile_strategy_orders(self):
        try:
            reconcile = runtime_wiring.build_order_reconciler(
                self._get_order_lifecycle_service()
            )
            updated = reconcile()
            if any(updated.values()):
                logging.info("[Runtime] Reconciled strategy order statuses: %s", updated)
        except Exception as exc:
            logging.warning("[Runtime] Strategy order reconciliation failed: %s", exc)

    def _configure_strategy_execution_service(self):
        """Compose strategy execution collaborators from runtime adapters."""
        if self._strategy_runtime is not None:
            return
        self._strategy_runtime = runtime_wiring.build_strategy_execution_runtime(
            portfolio_reader_factory=self._build_portfolio_service,
            order_lifecycle_service=self._get_order_lifecycle_service(),
        )

    def initialize_telegram(self):
        """Initializes the Telegram bot thread."""
        print("[Startup] Step 1: Initializing Telegram Bot...")
        from infrastructure.system_state import ThreadStatus, update_telegram_state
        from interfaces.telegram.bot import initialize_telegram

        self._configure_strategy_execution_service()
        assert self._strategy_runtime is not None
        update_telegram_state(thread_status=ThreadStatus.STARTING)
        telegram_kwargs = runtime_wiring.build_telegram_init_kwargs(
            config_root=CONFIG_ROOT,
            portfolio_service_factory=self._build_portfolio_service,
            strategy_runtime=self._strategy_runtime,
            runtime_controller=RuntimeController(
                start=self.start_trading_runtime,
                stop=self.stop_trading_runtime,
                is_running=self.is_trading_runtime_running,
            ),
            credentials_loader=self.load_telegram_credentials,
            display_module=display,
            order_admin_coordinator=self._get_order_admin(),
        )
        if initialize_telegram(**telegram_kwargs):
            runtime_wiring.wire_telegram_notification_adapters(display_module=display)
            update_telegram_state(thread_status=ThreadStatus.RUNNING, bot_connected=True)
            logging.info("[Startup] Telegram Bot initialized")
            print("[Startup] ✓ Telegram Bot initialized")
            return True
        else:
            update_telegram_state(thread_status=ThreadStatus.ERROR, last_error="Failed")
            logging.critical("[Startup] Telegram initialization failed")
            print("[Startup] ✗ Telegram init failed")
            return False

    def initialize_gsheet_cache(self):
        """Warms the Google Sheets source cache once during startup."""
        print("[Startup] Step 1b: Loading GSheet cache...")
        try:
            from infrastructure.portfolio import refresh_gsheet_cache

            self._configure_gsheet_source()
            result = refresh_gsheet_cache()
            if result["success"]:
                logging.info(
                    "[Startup] GSheet cache loaded: %s holdings, %s cash rows",
                    result["holdings_count"],
                    result["cash_count"],
                )
                print("[Startup] ✓ GSheet cache loaded")
            else:
                logging.warning(
                    "[Startup] GSheet cache loaded with warnings: %s",
                    result["error"],
                )
                print("[Startup] ⚠ GSheet cache loaded with warnings")
        except Exception as e:
            logging.error(f"[Startup] GSheet cache initialization failed: {e}")
            print("[Startup] ✗ GSheet cache init failed (continuing...)")

    def initialize_kis(self):
        """Initializes KIS API and WebSocket connection."""
        print("[Startup] Step 2: Initializing KIS API...")
        try:
            runtime_wiring.configure_kis_runtime_adapters(
                display_module=display,
                trading_config=trading_config,
                order_lifecycle_service=self._get_order_lifecycle_service(),
                order_admin_coordinator=self._get_order_admin(),
            )
            from infrastructure.kis.worker import (
                initialize_websocket_and_pipe,
                is_kis_thread_running,
                request_kis_auth,
                request_kis_ws_auth,
                start_kis_thread,
                wait_for_response,
            )

            if not is_kis_thread_running():
                if start_kis_thread():
                    print("[Startup] ✓ KIS Thread started")
                else:
                    print("[Startup] ✗ KIS Thread failed")
                    return False

            time.sleep(0.5)

            # REST & WS Auth
            if runtime_settings.is_kis_rest_api_enabled():
                auth_id = request_kis_auth()
                auth_response = wait_for_response(auth_id, timeout=30.0)
                if not auth_response or not auth_response.success:
                    error = auth_response.error if auth_response else "timeout"
                    logging.error(f"[Startup] REST API authentication failed: {error}")
                    print("[Startup] ✗ REST API authentication failed")
                    return False
                print("[Startup] ✓ REST API authenticated")
            else:
                print("[Startup] - REST API disabled; skipping REST authentication")

            ws_auth_id = request_kis_ws_auth()
            ws_auth_response = wait_for_response(ws_auth_id, timeout=30.0)
            if not ws_auth_response or not ws_auth_response.success:
                error = ws_auth_response.error if ws_auth_response else "timeout"
                logging.error(f"[Startup] WebSocket authentication failed: {error}")
                print("[Startup] ✗ WebSocket authentication failed")
                return False
            print("[Startup] ✓ WebSocket authenticated")

            # Pipe Server & WS Init
            if event_pipe.create_pipe_server():
                event_bus.set_ipc_sink(event_pipe.enqueue_pipe_message)
                def wait_client():
                    if event_pipe.wait_for_client(): event_pipe.start_writer_thread()
                threading.Thread(target=wait_client, daemon=True).start()

            if not initialize_websocket_and_pipe():
                logging.error("[Startup] WebSocket and event pipe initialization failed")
                print("[Startup] ✗ KIS WebSocket initialization failed")
                return False
            print("[Startup] ✓ KIS fully initialized")
            return True
        except Exception as e:
            logging.error(f"[Startup] KIS error: {e}")
            return False

    def initialize_toss(self):
        """Initializes Toss access token for today's trading session."""
        print("[Startup] Step 3: Initializing Toss API...")
        try:
            from infrastructure.credentials import load_credentials
            from infrastructure.toss.auth import (
                configure_auth_configuration,
                ensure_daily_token,
                refresh_access_token,
            )
            from infrastructure.toss.client import (
                configure_failure_notifier,
                configure_token_refresher,
            )
            from interfaces.telegram.utils import send_notification

            configure_auth_configuration(
                config_root=CONFIG_ROOT,
                credentials_loader=load_credentials,
            )
            configure_failure_notifier(send_notification)
            configure_token_refresher(refresh_access_token)
            token_path = ensure_daily_token()
            logging.info(f"[Startup] Toss token ready: {token_path}")
            print("[Startup] ✓ Toss API token ready")

            if runtime_settings.is_toss_websocket_enabled():
                from infrastructure.portfolio.avg_price_cache import PortfolioAvgPriceCache
                from infrastructure.toss.ws import TossQuoteTracker

                avg_price_cache = PortfolioAvgPriceCache()
                quote_tracker = TossQuoteTracker(
                    stock_info_lookup=trading_config.get_stock_info,
                    avg_price_provider=avg_price_cache.get_avg_price,
                )
                ws_client, event_handler = runtime_wiring.build_toss_websocket_runtime(
                    display_module=display,
                    trading_config=trading_config,
                    quote_tracker=quote_tracker,
                    order_lifecycle_service=self._get_order_lifecycle_service(),
                    order_admin_coordinator=self._get_order_admin(),
                )
                event_handler.start()
                if not ws_client.start():
                    event_handler.stop()
                    logging.error("[Startup] Toss WebSocket initialization failed")
                    print("[Startup] ✗ Toss WebSocket initialization failed")
                    return False
                self._toss_ws_client = ws_client
                self._toss_event_handler = event_handler
                self._toss_quote_tracker = quote_tracker
                print("[Startup] ✓ Toss WebSocket started")
            else:
                print("[Startup] - Toss WebSocket disabled via TOSS_ENABLE_WS")
            return True
        except Exception as e:
            logging.error(f"[Startup] Toss error: {e}")
            print("[Startup] ✗ Toss API initialization failed")
            return False

    def start_scheduler(self) -> bool:
        """Starts the background task scheduler."""
        print("[Startup] Step 4: Starting Scheduler Service...")
        try:
            self._configure_strategy_execution_service()
            assert self._strategy_runtime is not None
            self._scheduler_runner = runtime_wiring.build_scheduler_runner(
                config_root=CONFIG_ROOT,
                portfolio_reader=self._build_portfolio_service(),
                strategy_runtime=self._strategy_runtime,
                reconcile_orders=runtime_wiring.build_order_reconciler(
                    self._get_order_lifecycle_service()
                ),
            )
            self._scheduler_runner.start()
            print("[Startup] ✓ Scheduler started")
            return True
        except Exception:
            logging.exception("[Startup] Scheduler error")
            return False

    def start_web_server(self):
        """Starts the Web Event Viewer dashboard."""
        if self._web_server_started:
            print("[Startup] - Web Event Viewer already started")
            return
        print("[Startup] Step 5: Starting Web Event Viewer...")
        from infrastructure.runtime_settings import DEFAULT_HOST, DEFAULT_WEB_PORT

        try:
            from interfaces.web import start_web_server

            web_app = runtime_wiring.build_web_app(
                config_root=CONFIG_ROOT,
                portfolio_reader=self._build_portfolio_service(),
                runtime_is_running=self.is_trading_runtime_running,
                event_pipe_module=event_bus,
                run_manual_order_report=self._run_manual_order_report,
                get_quotes_state=self._get_quotes_state,
                order_admin_coordinator=self._get_order_admin(),
            )
            threading.Thread(
                target=start_web_server,
                kwargs={
                    "application": web_app,
                    "host": DEFAULT_HOST,
                    "port": DEFAULT_WEB_PORT,
                },
                daemon=True,
            ).start()
            self._web_server_started = True
            print("[Startup] ✓ Web Event Viewer started in background")
        except Exception:
            logging.exception("[Startup] Web server failed to start")

    def _run_manual_order_report(self):
        if self._scheduler_runner is None:
            raise RuntimeError("Scheduler runtime is not running.")
        self._scheduler_runner.run_daily_order_report()

    def _get_quotes_state(self) -> dict[str, object]:
        tickers = [
            {
                "ticker": stock["ticker"],
                "name": stock["name"],
                "market": stock["market"],
            }
            for stock in trading_config.get_quote_board_stocks()
        ]
        snapshots = (
            self._toss_quote_tracker.get_snapshots()
            if self._toss_quote_tracker is not None
            else []
        )
        return {"tickers": tickers, "snapshots": snapshots}

    def _notify_startup_failure(self, component: str):
        """Send a best-effort Telegram alert for fail-closed startup errors."""
        try:
            from interfaces.telegram.utils import send_notification

            send_notification(
                "🚨 <b>Startup failure</b>\n"
                f"Component: {component}\n"
                "Trading runtime remains OFF. Telegram and web control plane remain available."
            )
        except Exception as e:
            logging.error("[Startup] Failed to send startup failure alert: %s", e)

    def shutdown(self):
        """Gracefully shuts down all systems."""
        print("\n[System] Shutting down...")
        self.stop_trading_runtime()
        try:
            from interfaces.telegram.bot import shutdown_telegram
            shutdown_telegram()
        except: pass
        print("[System] Goodbye!")

    def is_trading_runtime_running(self) -> bool:
        return self._runtime_running

    def start_trading_runtime(self) -> RuntimeCommandResult:
        """Start trading services while keeping Telegram as the control plane."""
        with self._runtime_lock:
            if self._runtime_running:
                return RuntimeCommandResult(
                    success=True,
                    message="Trading runtime is already ON.",
                    already_in_state=True,
                )

            logging.info("[Runtime] Starting trading runtime by operator command")
            self.initialize_gsheet_cache()
            time.sleep(0.5)
            if not self.initialize_kis():
                logging.critical("[Runtime] KIS initialization failed; runtime remains OFF")
                self._notify_startup_failure("KIS")
                self._stop_runtime_dependencies()
                return RuntimeCommandResult(
                    success=False,
                    component="KIS",
                    message="KIS initialization failed. Trading runtime remains OFF.",
                )

            time.sleep(0.5)
            if not self.initialize_toss():
                logging.critical("[Runtime] Toss initialization failed; runtime remains OFF")
                self._notify_startup_failure("Toss")
                self._stop_runtime_dependencies()
                return RuntimeCommandResult(
                    success=False,
                    component="Toss",
                    message="Toss initialization failed. Trading runtime remains OFF.",
                )

            from infrastructure.order_admin import sync_open_orders

            if not sync_open_orders():
                logging.critical("[Runtime] Open-order synchronization failed")
                self._notify_startup_failure("Order sync")
                self._stop_runtime_dependencies()
                return RuntimeCommandResult(
                    success=False,
                    component="Order sync",
                    message="Open-order synchronization failed. Trading runtime remains OFF.",
                )
            print("[Startup] ✓ Orders synced")
            self._reconcile_strategy_orders()
            time.sleep(0.5)
            if not self.start_scheduler():
                logging.critical("[Runtime] Scheduler startup failed")
                self._notify_startup_failure("Scheduler")
                self._stop_runtime_dependencies()
                return RuntimeCommandResult(
                    success=False,
                    component="Scheduler",
                    message="Scheduler startup failed. Trading runtime remains OFF.",
                )
            self._runtime_running = True
            logging.info("[Runtime] Trading runtime is ON")
            return RuntimeCommandResult(
                success=True,
                message="Trading runtime is ON.",
            )

    def _stop_runtime_dependencies(self):
        try:
            if self._scheduler_runner is not None:
                self._scheduler_runner.stop()
                self._scheduler_runner = None
        except Exception as e:
            logging.warning("[Runtime] Scheduler stop skipped or failed: %s", e)
        try:
            if self._toss_ws_client is not None:
                self._toss_ws_client.stop()
                self._toss_ws_client = None
        except Exception as e:
            logging.warning("[Runtime] Toss WebSocket stop skipped or failed: %s", e)
        try:
            if self._toss_event_handler is not None:
                self._toss_event_handler.stop()
                self._toss_event_handler = None
        except Exception as e:
            logging.warning("[Runtime] Toss event handler stop skipped or failed: %s", e)
        self._toss_quote_tracker = None
        try:
            from infrastructure.kis.worker import stop_kis_thread
            stop_kis_thread()
        except Exception as e:
            logging.warning("[Runtime] KIS worker stop skipped or failed: %s", e)

    def stop_trading_runtime(self) -> RuntimeCommandResult:
        """Stop trading services without stopping Telegram."""
        with self._runtime_lock:
            if not self._runtime_running:
                return RuntimeCommandResult(
                    success=True,
                    message="Trading runtime is already OFF.",
                    already_in_state=True,
                )

            logging.info("[Runtime] Stopping trading runtime by operator command")
            self._stop_runtime_dependencies()
            self._runtime_running = False
            return RuntimeCommandResult(
                success=True,
                message="Trading runtime is OFF. Telegram control remains available.",
            )

    def run(self):
        """Main execution loop."""
        self.setup_logging()
        from infrastructure.kis.logger import install_kis_logging

        install_kis_logging()
        print("=== KIS Real-time Trading System ===\n")

        # Ensure the script is only run within a Docker container
        if os.environ.get('ENV_MODE') != 'docker':
            print("\n[ERROR] This application must be run using Docker (docker-compose).")
            print("Direct execution of src/main.py on the host environment is strictly prohibited to prevent conflicts.")
            sys.exit(1)

        # Lock Check
        if not lock_manager.acquire_lock(self.base_dir):
            print("\n[ERROR] Another instance is already running!")
            print("Please stop the existing process (or Docker container) before starting a new one.\n")
            sys.exit(1)

        if not self.initialize_telegram():
            logging.critical("[Startup] Telegram initialization failed; refusing to start trading runtime")
            print("\n[ERROR] Telegram initialization failed. Trading runtime will not start.")
            self.shutdown()
            sys.exit(1)
        self.start_web_server()

        print("\n[Startup] Control plane is ready. Trading runtime is OFF.")
        try:
            while not self.shutdown_event.is_set():
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n[Shutdown] Keyboard Interrupt")
        finally:
            self.shutdown()


if __name__ == "__main__":
    app = TradingSystem()
    app.run()
