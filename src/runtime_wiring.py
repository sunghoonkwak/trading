# -*- coding: utf-8 -*-
"""Composition-root wiring helpers used exclusively by ``src/main.py``."""

import logging
import os
import threading
from contextlib import nullcontext
from typing import Any, Callable, Iterable


def build_order_lifecycle_service() -> Any:
    """Compose the shared strategy-order lifecycle tracker backed by strategy_history.json."""
    from application.order_lifecycle_service import OrderLifecycleService
    from infrastructure.config import ConfigFile, file_lock, load_json, save_json

    return OrderLifecycleService(
        load=lambda: load_json(ConfigFile.STRATEGY_HISTORY, default=[], strict=True),
        save=lambda history: save_json(ConfigFile.STRATEGY_HISTORY, history),
        lock=lambda: file_lock(ConfigFile.STRATEGY_HISTORY),
    )


def build_order_reconciler(order_lifecycle_service: Any) -> Callable[..., dict[str, int]]:
    """Return a best-effort REST reconciler for unresolved strategy orders."""
    from infrastructure import runtime_settings
    from infrastructure.kis import broker as kis_broker
    from infrastructure.toss import broker as toss_broker

    def reconcile(brokers: Iterable[str] | None = None) -> dict[str, int]:
        targets = tuple(brokers) if brokers is not None else ("toss", "kis")
        results: dict[str, int] = {}
        for broker_name in targets:
            key = str(broker_name).strip().lower()
            try:
                if key == "toss":
                    results["toss"] = order_lifecycle_service.reconcile_orders(
                        "toss",
                        toss_broker.fetch_order_lifecycle_events,
                    )
                elif key == "kis":
                    if not runtime_settings.is_kis_rest_api_enabled():
                        results["kis"] = 0
                        continue
                    results["kis"] = order_lifecycle_service.reconcile_orders(
                        "kis",
                        kis_broker.fetch_order_lifecycle_events,
                    )
            except Exception as exc:
                logging.warning("[OrderReconcile] %s reconcile failed: %s", key, exc)
                results[key] = 0
        return results

    return reconcile


def build_order_admin_coordinator(order_lifecycle_service: Any = None) -> Any:
    """Compose one instance-owned cross-broker OrderAdminCoordinator."""
    from infrastructure import order_admin

    coordinator_cls = getattr(order_admin, "OrderAdminCoordinator", None)
    if coordinator_cls is None:
        return order_admin
    return coordinator_cls(
        on_order_modified=(
            order_lifecycle_service.link_replaced_order
            if order_lifecycle_service is not None
            else None
        ),
        submission_tracker=(
            order_lifecycle_service.track_submission
            if order_lifecycle_service is not None
            else None
        ),
    )


def configure_gsheet_source(config_root: str) -> None:
    """Configure the private Google Sheets service-account file path."""
    from infrastructure.gsheet import configure_service_account_file

    configure_service_account_file(os.path.join(config_root, "service-account.json"))


def build_portfolio_retrieval_service(
    *,
    publish_alert: Callable[[str, str], None],
    notify_warning: Callable[[str], None] | None = None,
) -> Any:
    """Compose the application portfolio retrieval service from infrastructure sources."""
    from application.portfolio_retrieval_service import PortfolioRetrievalService
    from infrastructure import runtime_settings
    from infrastructure.kis.worker import WorkerSerializedKisOperations
    from infrastructure.portfolio.integration import (
        build_warning_notifier,
        fetch_toss_exchange_rate,
        fetch_toss_portfolio_source,
        fetch_toss_prices,
        get_cached_gsheet_portfolio,
    )
    from infrastructure.portfolio.kis_source import KisPortfolioSourceAdapter
    from infrastructure.toss.portfolio import TOSS_ACCOUNT_KEY

    kis_adapter = KisPortfolioSourceAdapter(
        rest_api_enabled=runtime_settings.is_kis_rest_api_enabled,
        domestic_enabled=runtime_settings.is_kis_domestic_enabled,
        alert_publisher=publish_alert,
        serialized_operations=WorkerSerializedKisOperations(),
    )
    return PortfolioRetrievalService(
        fetch_kis=kis_adapter.fetch,
        fetch_toss=lambda: fetch_toss_portfolio_source(publish_alert=publish_alert),
        get_cached_gsheet=get_cached_gsheet_portfolio,
        fetch_toss_exchange_rate=fetch_toss_exchange_rate,
        fetch_toss_prices=fetch_toss_prices,
        publish_alert=publish_alert,
        publish_warning=build_warning_notifier(
            publish_alert=publish_alert,
            notify=notify_warning,
        ),
        toss_account_key=TOSS_ACCOUNT_KEY,
    )


def build_portfolio_service(
    *,
    config_root: str,
    display_module: Any,
    trading_config: Any,
) -> Any:
    """Compose the portfolio use case from runtime adapters."""
    from application.portfolio_service import PortfolioService
    from domain.portfolio.weights import calculate_target_weights
    from infrastructure import runtime_settings
    from infrastructure.config import ConfigFile, load_json, save_json
    from infrastructure.market_signals import get_fear_and_greed
    from infrastructure.system_state import is_kis_ready
    from interfaces.telegram.utils import send_notification

    configure_gsheet_source(config_root)
    portfolio_source = build_portfolio_retrieval_service(
        publish_alert=display_module.add_alert,
        notify_warning=send_notification,
    )
    return PortfolioService(
        is_kis_ready=is_kis_ready,
        is_kis_rest_enabled=runtime_settings.is_kis_rest_api_enabled,
        portfolio_source=portfolio_source,
        save_portfolio=lambda value: save_json(ConfigFile.PORTFOLIO, value),
        load_weights=lambda: load_json(ConfigFile.PORTFOLIO_WEIGHTS),
        calculate_targets=calculate_target_weights,
        fear_and_greed=get_fear_and_greed,
        publish_alert=display_module.add_alert,
    )


def build_strategy_execution_runtime(
    *,
    portfolio_reader_factory: Callable[[], Any],
    order_lifecycle_service: Any = None,
) -> Any:
    """Compose isolated broker runtimes wrapped by MultiBrokerStrategyExecutionRuntime."""
    from application.multi_broker_strategy_runtime import (
        MultiBrokerStrategyExecutionRuntime,
    )
    from application.strategy_broker import (
        StrategyBrokerService,
        configured_strategy_broker_names,
        scoped_strategy_config,
    )
    from application.strategy_execution import (
        StrategyExecutionDependencies,
        StrategyExecutionRuntime,
    )
    from infrastructure import market_data, market_signals
    from infrastructure.config import ConfigFile, file_lock, load_json, save_json
    from infrastructure.kis import broker as kis_broker
    from infrastructure.toss import broker as toss_broker

    def load_strategy_config():
        return load_json(ConfigFile.STRATEGY_CONFIG, default={})

    runtimes = {}
    for broker_name in configured_strategy_broker_names(load_strategy_config()):
        load_broker_config = lambda name=broker_name: scoped_strategy_config(
            load_strategy_config(), name
        )
        strategy_broker = StrategyBrokerService(
            load_strategy_config=load_broker_config,
            broker_name=broker_name,
            kis_orderable_usd=kis_broker.get_orderable_usd,
            toss_orderable_usd=toss_broker.get_orderable_usd,
            kis_place_order=kis_broker.place_overseas_order,
            toss_place_order=toss_broker.place_order,
        )
        dependencies = StrategyExecutionDependencies(
            load_strategy_config=load_broker_config,
            load_history=lambda: load_json(
                ConfigFile.STRATEGY_HISTORY, default=[], strict=True
            ),
            save_history=lambda history: save_json(ConfigFile.STRATEGY_HISTORY, history),
            fetch_prices=market_data.fetch_prices,
            strategy_broker_name=strategy_broker.get_strategy_broker_name,
            get_orderable_usd=strategy_broker.get_orderable_usd,
            execute_order=strategy_broker.place_order,
            portfolio_reader_factory=portfolio_reader_factory,
            get_market_status=market_signals.get_us_market_status,
            history_broker_name=broker_name,
            history_lock=lambda: file_lock(ConfigFile.STRATEGY_HISTORY),
            track_order_submission=(
                (lambda name=broker_name: order_lifecycle_service.track_submission(name))
                if order_lifecycle_service is not None
                else nullcontext
            ),
        )
        runtimes[broker_name] = StrategyExecutionRuntime(dependencies)
    return MultiBrokerStrategyExecutionRuntime(
        runtimes,
        configured_broker_names=lambda: configured_strategy_broker_names(
            load_strategy_config()
        ),
    )


def build_telegram_init_kwargs(
    *,
    config_root: str | None = None,
    portfolio_service_factory: Callable[[], Any],
    strategy_runtime: Any,
    runtime_controller: Any,
    credentials_loader: Callable[[], tuple[str | None, str | None]],
    display_module: Any,
    order_admin_coordinator: Any = None,
) -> dict[str, Any]:
    """Assemble explicit Telegram adapter dependencies."""
    from application.gsheet_sync_service import GsheetSyncService
    from application.portfolio_weight_service import (
        WeightDiffDependencies,
        get_weight_diffs,
    )
    from application.strategy_execution import normalize_strategy_history_date
    from domain.portfolio.weights import get_cash_weight
    from infrastructure import market_data, market_signals
    from infrastructure import trading_configuration as stock_configuration
    from infrastructure.config import ConfigFile, file_lock, load_json, save_json
    from infrastructure.gsheet import apply_cell_updates, fetch_sync_rows
    from infrastructure.portfolio import refresh_gsheet_cache
    from infrastructure.portfolio.integration import fetch_toss_portfolio_source
    from infrastructure.runtime_settings import DEFAULT_USD_KRW_EXCHANGE_RATE
    from interfaces.telegram.gsheet import GsheetCommandDependencies
    from interfaces.telegram.memo import MemoStore
    from interfaces.telegram.portfolio import PortfolioCommandDependencies
    from interfaces.telegram.strategy import StrategyCommandDependencies

    order_admin = order_admin_coordinator or build_order_admin_coordinator()
    return {
        "portfolio_dependencies": PortfolioCommandDependencies(
            reader=portfolio_service_factory(),
            market_reader=market_data,
            order_reader=order_admin,
            get_weight_diffs=lambda scope="all": get_weight_diffs(
                scope,
                WeightDiffDependencies(
                    get_portfolio_data=lambda requested_scope: (
                        portfolio_service_factory().get_portfolio_data(
                            scope=requested_scope
                        )
                    ),
                    load_weights=lambda: load_json(ConfigFile.PORTFOLIO_WEIGHTS),
                    get_cash_weight=get_cash_weight,
                    get_fear_and_greed=market_signals.get_fear_and_greed,
                    fetch_price=market_data.fetch_price,
                    default_exchange_rate=DEFAULT_USD_KRW_EXCHANGE_RATE,
                ),
            ),
            load_stock_configuration=stock_configuration.load_stock_configuration,
            get_fear_and_greed=market_signals.get_fear_and_greed,
        ),
        "gsheet_dependencies": GsheetCommandDependencies(
            refresh_gsheet_cache=refresh_gsheet_cache,
            gsheet_sync_service=GsheetSyncService(
                fetch_toss=lambda: fetch_toss_portfolio_source(
                    publish_alert=display_module.add_alert
                ),
                fetch_sheet_rows=fetch_sync_rows,
                apply_sheet_updates=apply_cell_updates,
                refresh_gsheet_cache=refresh_gsheet_cache,
            ),
        ),
        "strategy_dependencies": StrategyCommandDependencies(
            strategy_run_service=strategy_runtime.strategy_run_service(),
            clear_history=strategy_runtime.clear_history,
            normalize_history_date=normalize_strategy_history_date,
            prepare_cash_funding=strategy_runtime.prepare_cash_funding,
            execute_cash_funding=strategy_runtime.execute_cash_funding,
            save_cash_funding_result=strategy_runtime.save_cash_funding_result,
        ),
        "strategy_run_service": strategy_runtime.strategy_run_service(),
        "memo_store": MemoStore(
            load=lambda: load_json(ConfigFile.MEMO, default={}),
            save=lambda memos: save_json(ConfigFile.MEMO, memos),
            add_alert=display_module.add_alert,
            lock=lambda: file_lock(ConfigFile.MEMO),
        ),
        "runtime_controller": runtime_controller,
        "credentials_loader": credentials_loader,
        "add_alert": display_module.add_alert,
        "history_dir": (
            os.path.join(config_root, "portfolio_history")
            if config_root
            else None
        ),
    }


def wire_telegram_notification_adapters(*, display_module: Any) -> None:
    """Connect KIS and Toss adapters to the initialized Telegram sender."""
    from infrastructure.kis.event_handler import (
        configure_notification_sender as configure_kis_event_notification_sender,
    )
    from infrastructure.kis.vendor_callbacks import (
        configure_notification_sender as configure_kis_vendor_notification_sender,
    )
    from infrastructure.toss.ws.event_handler import (
        configure_notification_sender as configure_toss_ws_notification_sender,
    )
    from interfaces.telegram.utils import send_notification

    configure_kis_event_notification_sender(send_notification)
    configure_kis_vendor_notification_sender(send_notification)
    configure_toss_ws_notification_sender(send_notification)


def _build_websocket_state_publisher(update_state: Any, websocket_status_enum: Any) -> Any:
    """Create a broker WebSocket status publisher from a shared state mapping."""
    status_by_name = {
        "connected": websocket_status_enum.CONNECTED,
        "connecting": websocket_status_enum.CONNECTING,
        "reconnecting": websocket_status_enum.RECONNECTING,
        "disconnected": websocket_status_enum.DISCONNECTED,
        "error": websocket_status_enum.ERROR,
    }

    def publish_state(status_name: str, error: str | None = None) -> None:
        status = status_by_name.get(status_name)
        if status is not None:
            update_state(
                ws_status=status,
                **({"last_error": error} if error else {}),
            )

    return publish_state


def build_toss_websocket_runtime(
    *,
    display_module: Any,
    trading_config: Any = None,
    quote_tracker: Any = None,
    order_lifecycle_service: Any = None,
    order_admin_coordinator: Any = None,
) -> tuple[Any, Any]:
    """Compose the Toss WebSocket client and non-blocking order/trade handler."""
    from infrastructure import trading_configuration as default_trading_config
    from infrastructure.portfolio.avg_price_cache import PortfolioAvgPriceCache
    from infrastructure.system_state import WebSocketStatus, update_toss_state
    from infrastructure.toss.account_cache import get_default_account_seq
    from infrastructure.toss.ws import (
        TossEventHandler,
        TossQuoteTracker,
        TossWebSocketClient,
    )
    from interfaces.telegram.utils import send_notification

    order_admin = order_admin_coordinator or build_order_admin_coordinator(
        order_lifecycle_service
    )
    config_module = trading_config or default_trading_config
    tracker = quote_tracker or TossQuoteTracker(
        stock_info_lookup=config_module.get_stock_info,
        avg_price_provider=PortfolioAvgPriceCache().get_avg_price,
    )

    publish_toss_ws_state = _build_websocket_state_publisher(
        update_toss_state,
        WebSocketStatus,
    )

    def build_subscriptions(access_token: str) -> list[tuple[str, list[str]]]:
        account_seq = get_default_account_seq(access_token)
        subs: list[tuple[str, list[str]]] = [("personal:order", [str(account_seq)])]
        us_tickers = config_module.get_enabled_tickers("US")
        if us_tickers:
            subs.append(("trade:us", us_tickers))
        kr_tickers = config_module.get_enabled_tickers("KR")
        if kr_tickers:
            subs.append(("trade:kr", kr_tickers))
        return subs

    def warm_up_subscribed_trades(
        access_token: str,
        subscribed_topics: list[str],
    ) -> None:
        trade_symbols = [
            topic.split(":", 2)[2]
            for topic in subscribed_topics
            if (topic.startswith("trade:us:") or topic.startswith("trade:kr:"))
            and len(topic.split(":", 2)) == 3
        ]
        if trade_symbols:
            tracker.schedule_warm_up(trade_symbols, access_token=access_token)

    event_handler = TossEventHandler(
        notification_sender=send_notification,
        alert_publisher=display_module.add_alert,
        open_order_sync=order_admin.sync_open_orders,
        stock_info_lookup=config_module.get_stock_info,
        trade_handler=tracker.handle_trade_frame,
        order_event_recorder=(
            order_lifecycle_service.record_broker_event
            if order_lifecycle_service is not None
            else None
        ),
    )

    reconcile_toss = (
        build_order_reconciler(order_lifecycle_service)
        if order_lifecycle_service is not None
        else None
    )

    def on_reconnected() -> None:
        event_handler.schedule_open_order_sync()
        if reconcile_toss is not None:
            threading.Thread(
                target=reconcile_toss,
                kwargs={"brokers": ("toss",)},
                daemon=True,
                name="TossOrderReconcileThread",
            ).start()

    ws_client = TossWebSocketClient(
        on_message=event_handler.handle_frame,
        subscription_provider=build_subscriptions,
        on_reconnected=on_reconnected,
        on_subscribed=warm_up_subscribed_trades,
        on_state_change=publish_toss_ws_state,
        on_alert=display_module.add_alert,
        on_notification=send_notification,
    )
    return ws_client, event_handler


def configure_kis_runtime_adapters(
    *,
    display_module: Any,
    trading_config: Any,
    order_lifecycle_service: Any = None,
    order_admin_coordinator: Any = None,
) -> None:
    """Register KIS state publishers, WebSocket subscriptions, vendor hooks, and worker."""
    from infrastructure.credentials import get_secrets_from_password
    from infrastructure.kis import configure_kis_vendor_hooks
    from infrastructure.kis import event_handler as kis_event_handler
    from infrastructure.kis.rest_client import configure_state_publisher
    from infrastructure.kis.vendor_callbacks import configure_runtime_collaborators
    from infrastructure.kis.worker import (
        configure_alert_publisher as configure_kis_worker_alert_publisher,
    )
    from infrastructure.kis.worker import (
        configure_rest_api_enabled as configure_kis_worker_rest_api_enabled,
    )
    from infrastructure.kis.worker import (
        configure_state_publisher as configure_kis_worker_state_publisher,
    )
    from infrastructure.kis.ws_manager import (
        configure_alert_publisher as configure_ws_alert_publisher,
    )
    from infrastructure.kis.ws_manager import (
        configure_event_handler,
        configure_subscription_provider,
    )
    from infrastructure.kis.ws_manager import (
        configure_state_publisher as configure_ws_state_publisher,
    )
    from infrastructure.system_state import (
        AuthStatus,
        ThreadStatus,
        WebSocketStatus,
        update_kis_state,
    )

    order_admin = order_admin_coordinator or build_order_admin_coordinator(
        order_lifecycle_service
    )

    status_by_phase = {
        "authenticating": AuthStatus.AUTHENTICATING,
        "authenticated": AuthStatus.AUTHENTICATED,
        "failed": AuthStatus.FAILED,
    }

    def publish_kis_auth_state(phase: str, error: str | None = None) -> None:
        is_websocket = phase.startswith("ws_")
        status = status_by_phase[phase.removeprefix("ws_")]
        update_kis_state(
            **({"ws_auth_status": status} if is_websocket else {"auth_status": status}),
            **({"last_error": error} if error else {}),
        )

    publish_websocket_state = _build_websocket_state_publisher(
        update_kis_state,
        WebSocketStatus,
    )

    worker_thread_status_by_name = {
        "running": ThreadStatus.RUNNING,
        "stopped": ThreadStatus.STOPPED,
    }

    def publish_worker_thread_state(status_name: str) -> None:
        status = worker_thread_status_by_name.get(status_name)
        if status is not None:
            update_kis_state(thread_status=status)

    from infrastructure import runtime_settings
    from infrastructure.kis.market_codes import get_kis_market_prefix

    configure_subscription_provider(
        domestic_enabled=runtime_settings.is_kis_domestic_enabled,
        domestic_tickers=lambda: (
            trading_config.get_enabled_tickers("KR")
            if runtime_settings.is_kis_market_ws_enabled()
            else []
        ),
        overseas_tickers=lambda: (
            trading_config.get_enabled_tickers("US")
            if runtime_settings.is_kis_market_ws_enabled()
            else []
        ),
        market_prefix=get_kis_market_prefix,
    )
    configure_ws_alert_publisher(display_module.add_alert)
    configure_ws_state_publisher(publish_websocket_state)
    configure_event_handler(kis_event_handler.on_result)

    configure_syncer = getattr(kis_event_handler, "configure_open_order_syncer", None)
    if callable(configure_syncer):
        configure_syncer(order_admin.sync_open_orders)

    if order_lifecycle_service is not None:
        configure_recorder = getattr(
            kis_event_handler, "configure_order_event_recorder", None
        )
        if callable(configure_recorder):
            configure_recorder(order_lifecycle_service.record_broker_event)

    configure_state_publisher(publish_kis_auth_state)
    configure_runtime_collaborators(
        credential_provider=get_secrets_from_password,
        alert_publisher=display_module.add_alert,
        websocket_state_publisher=publish_websocket_state,
    )

    configure_kis_vendor_hooks()
    configure_kis_worker_alert_publisher(display_module.add_alert)
    configure_kis_worker_rest_api_enabled(runtime_settings.is_kis_rest_api_enabled)
    configure_kis_worker_state_publisher(publish_worker_thread_state)


def build_portfolio_runner(*, config_root: str) -> Any:
    """Compose the daily portfolio report runner shared by scheduler and web UI."""
    from infrastructure import market_signals
    from infrastructure.portfolio.history_store import FilePortfolioHistoryStore
    from infrastructure.runtime_settings import DEFAULT_USD_KRW_EXCHANGE_RATE
    from interfaces.scheduler.portfolio_runner import (
        SchedulerPortfolioRunner,
        SchedulerReportDependencies,
    )
    from interfaces.telegram.portfolio_formatter import format_portfolio_summary
    from interfaces.telegram.utils import send_notification

    return SchedulerPortfolioRunner(
        send_notification,
        SchedulerReportDependencies(
            history_store=FilePortfolioHistoryStore(
                os.path.join(config_root, "portfolio_history")
            ),
            default_exchange_rate=DEFAULT_USD_KRW_EXCHANGE_RATE,
            get_fear_and_greed=market_signals.get_fear_and_greed,
        ),
        format_portfolio_summary,
    )


def build_scheduler_runner(
    *,
    config_root: str,
    portfolio_reader: Any,
    strategy_runtime: Any,
    reconcile_orders: Callable[[], Any] | None = None,
) -> Any:
    """Compose SchedulerRunner with explicit strategy and portfolio runners."""
    from infrastructure import market_signals
    from interfaces.scheduler.order_runner import SchedulerOrderRunner
    from interfaces.scheduler.runner import SchedulerRunner
    from interfaces.telegram.report_formatter import (
        format_rebalancing_report,
        format_strategy_report,
    )
    from interfaces.telegram.utils import send_notification

    return SchedulerRunner(
        portfolio_reader=portfolio_reader,
        order_runner=SchedulerOrderRunner(
            strategy_run_service=strategy_runtime.strategy_run_service(),
            notify=send_notification,
            format_strategy_report=format_strategy_report,
            format_rebalancing_report=format_rebalancing_report,
            get_rebalancing_window=market_signals.get_us_rebalancing_window,
        ),
        portfolio_runner=build_portfolio_runner(config_root=config_root),
        reconcile_orders=reconcile_orders,
    )


def build_web_app(
    *,
    config_root: str,
    portfolio_reader: Any,
    runtime_is_running: Callable[[], bool],
    event_pipe_module: Any,
    run_manual_order_report: Callable[[], None],
    get_quotes_state: Callable[[], dict[str, Any]] | None = None,
    order_admin_coordinator: Any = None,
) -> Any:
    """Compose the FastAPI web dashboard application with explicit dependencies."""
    from application.order_management_service import OrderManagementService
    from infrastructure.config import ConfigFile, file_lock, load_json, save_json
    from infrastructure.runtime_settings import ENV_TRUE_VALUES
    from interfaces.web import WebDependencies, create_web_app

    order_admin = order_admin_coordinator or build_order_admin_coordinator()
    portfolio_runner = build_portfolio_runner(config_root=config_root)
    return create_web_app(
        WebDependencies(
            runtime_is_running=runtime_is_running,
            set_broadcast_callback=event_pipe_module.set_web_broadcast_callback,
            load_memos=lambda: load_json(ConfigFile.MEMO, default={}),
            save_memos=lambda memos: save_json(ConfigFile.MEMO, memos),
            memo_lock=lambda: file_lock(ConfigFile.MEMO),
            portfolio_reader=portfolio_reader,
            order_service=OrderManagementService(
                sync_open_orders=order_admin.sync_open_orders,
                fetch_open_orders=order_admin.fetch_open_orders,
                execute_manage_action=order_admin.execute_manage_action,
            ),
            run_portfolio_report=portfolio_runner.run_daily_portfolio_report,
            run_order_report=run_manual_order_report,
            env_flag=lambda name, default=False: (
                os.environ.get(name, "").strip().lower() in ENV_TRUE_VALUES
                if name in os.environ
                else default
            ),
            get_quotes_state=get_quotes_state
            or (lambda: {"tickers": [], "snapshots": []}),
        )
    )
