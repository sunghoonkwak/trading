"""Terminal and event-viewer display adapter."""
import logging
from datetime import datetime
from typing import Optional

from infrastructure.event_bus import publish_event
from infrastructure.text_format import get_fixed_width

COLOR_RESET = "\033[0m"
COLOR_RED = "\033[91m"
COLOR_GREEN = "\033[92m"
COLOR_YELLOW = "\033[93m"
COLOR_CYAN = "\033[96m"
COLOR_GRAY = "\033[90m"


def add_alert(message: str, level: str = "INFO", time_str: Optional[str] = None):
    """Print an alert and forward it to the event bus."""
    timestamp = time_str if time_str else datetime.now().strftime("%H:%M:%S")

    logging.info(f"[Alert] [{level}] {message}")

    color = COLOR_GRAY
    if level == "ERROR":
        color = COLOR_RED
    elif level == "WARNING":
        color = COLOR_YELLOW
    elif level == "SUCCESS":
        color = COLOR_GREEN
    print(f"alert:[{timestamp}] {color}{message}{COLOR_RESET}")
    publish_event("ALT", f"[{level}] {message}", time_str)


def update_order_state(
    order_id: str,
    ticker: str,
    name: str,
    side: str,
    price: str,
    qty: str,
    state: str,
    notify: bool = True,
    time_str: Optional[str] = None,
    broker: str = "KIS",
):
    """Send an order update to the event viewer via the event bus."""
    fixed_name = get_fixed_width(name, 20)
    order_msg = f"{fixed_name}|{ticker}|{side}|{qty}|{broker}|{price}|{state}|{order_id}"
    publish_event("ODR", order_msg, time_str)

    if notify:
        add_alert(f"{side} {ticker} {qty} @ {price} [{state}]", "INFO", time_str)


def remove_order_state(order_id: str):
    """Remove an order from the event viewer."""
    publish_event("ODR", f"REMOVED|{order_id}")


def clear_order_states():
    """Clear all orders in the event viewer."""
    publish_event("CLR", "ORDERS")
