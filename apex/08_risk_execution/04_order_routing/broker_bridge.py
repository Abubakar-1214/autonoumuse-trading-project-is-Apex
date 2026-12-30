"""MT5 broker bridge — the thin transport under 08.04 order routing.

Contract: apex/08_risk_execution/04_order_routing/CONTEXT.md

This module knows how to talk to the local MetaTrader 5 terminal, and nothing
about whether an order is allowed. The routing gate decides; the bridge only
executes and returns what the terminal actually said. Every call is fail-closed:
a missing package, a terminal that will not initialize, or a call that raises
returns an explicit failure dict — never a guessed success.

Read-only calls used by 08.01 / 08.02 / 08.05 / 08.07:
    terminal_status(), account(), positions(), orders(), deals(), tick(), symbol()

Sending calls (used only by 08.04 after the gate says live_allowed):
    send_order(request), cancel_order(ticket)

MT5 `order_send` returns `None` when the terminal cannot process the call, so
every Result is normalised first and `retcode` is checked, never assumed.
"""

from __future__ import annotations

from datetime import datetime, timezone

UTC = timezone.utc

TRADE_ACTION_DEAL = 1
TRADE_ACTION_REMOVE = 3
ORDER_TYPE_BUY = 0
ORDER_TYPE_SELL = 1
ORDER_TIME_GTC = 0

# MQL5 trade server return codes (https://www.mql5.com/en/docs/constants/errorswarnings/enum_trade_return_codes)
RETCODE_TEXT = {
    10004: "REQUOTE",
    10006: "REJECT",
    10007: "CANCEL",
    10008: "PLACED",
    10009: "DONE",
    10010: "DONE_PARTIAL",
    10011: "ERROR",
    10012: "TIMEOUT",
    10013: "INVALID",
    10014: "INVALID_VOLUME",
    10015: "INVALID_PRICE",
    10016: "INVALID_STOPS",
    10017: "TRADE_DISABLED",
    10018: "MARKET_CLOSED",
    10019: "NO_MONEY",
    10020: "PRICE_CHANGED",
    10021: "PRICE_OFF",
    10022: "INVALID_EXPIRATION",
    10023: "ORDER_CHANGED",
    10024: "TOO_MANY_REQUESTS",
    10025: "NO_CHANGES",
    10026: "SERVER_DISABLES_AT",
    10027: "CLIENT_DISABLES_AT",
    10028: "LOCKED",
    10029: "FROZEN",
    10030: "INVALID_FILL",
    10031: "CONNECTION",
    10032: "ONLY_REAL",
    10033: "LIMIT_ORDERS",
    10034: "LIMIT_VOLUME",
    10035: "INVALID_ORDER",
    10036: "POSITION_CLOSED",
    10038: "INVALID_CLOSE_VOLUME",
    10039: "CLOSE_ORDER_EXIST",
    10040: "LIMIT_POSITIONS",
    10041: "REJECT_CANCEL",
    10042: "LONG_ONLY",
    10043: "SHORT_ONLY",
    10044: "CLOSE_ONLY",
    10045: "FIFO_CLOSE",
}

BRIDGE_LIMITS = {
    "fail_closed": "missing package, failed initialize, None result or raised call -> explicit failure dict; never a guessed success",
    "not_a_gate": "the bridge does not decide whether an order is allowed; 08.04 routing checks every gate before send_order",
    "live_only_send": "send_order and cancel_order are called only from 08.04 after mode gate live_allowed and human confirmation",
    "single_connection": "initialize() is called once per bridge instance; shutdown() releases the terminal connection",
    "no_retry": "the bridge never retries a send; retry is a new routing attempt with idempotency",
    "read_only_helpers": "terminal_status/account/positions/orders/deals/tick/symbol are read-only MT5 calls",
}


class BridgeUnavailable(RuntimeError):
    """Raised internally when the MetaTrader5 package or terminal is not usable."""


def retcode_text(code):
    if code is None:
        return None
    return RETCODE_TEXT.get(int(code), f"UNKNOWN_{code}")


def _iso(ts):
    """Epoch seconds -> UTC ISO string; None when missing."""
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(int(ts), UTC).isoformat()
    except (OSError, OverflowError, ValueError):
        return None


def _as_dict(obj, fields):
    if obj is None:
        return None
    out = {}
    for name in fields:
        out[name] = getattr(obj, name, None)
    return out


def _normalise_result(result, mt5=None):
    """MqlTradeResult -> plain dict; None/exception -> unavailable failure dict."""
    if result is None:
        error = None
        if mt5 is not None:
            try:
                error = mt5.last_error()
            except Exception:  # noqa: BLE001
                error = None
        return {
            "ok": False,
            "retcode": None,
            "retcode_text": None,
            "order": None,
            "deal": None,
            "volume": None,
            "price": None,
            "comment": None,
            "request_id": None,
            "unavailable": True,
            "error": str(error) if error is not None else "order_send returned None",
        }
    retcode = getattr(result, "retcode", None)
    return {
        "ok": retcode in (10008, 10009, 10010),
        "retcode": retcode,
        "retcode_text": retcode_text(retcode),
        "order": getattr(result, "order", None),
        "deal": getattr(result, "deal", None),
        "volume": getattr(result, "volume", None),
        "price": getattr(result, "price", None),
        "comment": getattr(result, "comment", None),
        "request_id": getattr(result, "request_id", None),
        "unavailable": False,
        "error": None,
    }


class MT5Bridge:
    """Thin fail-closed wrapper around the MetaTrader5 Python package.

    Pass an already-imported module as `mt5_module` in tests; otherwise the
    package is imported lazily on the first call.
    """

    def __init__(self, mt5_module=None):
        self._mt5 = mt5_module
        self._initialized = False

    def _module(self):
        if self._mt5 is None:
            try:
                import MetaTrader5 as mt5  # noqa: N813
            except Exception as exc:  # noqa: BLE001
                raise BridgeUnavailable(f"MetaTrader5 package unavailable: {exc}") from exc
            self._mt5 = mt5
        return self._mt5

    def initialize(self):
        """Initialize the terminal connection. Returns (ok, detail)."""
        try:
            mt5 = self._module()
        except BridgeUnavailable as exc:
            return False, str(exc)
        if self._initialized:
            return True, "already initialized"
        try:
            ok = mt5.initialize()
        except Exception as exc:  # noqa: BLE001
            return False, f"initialize raised: {exc}"
        if not ok:
            try:
                error = mt5.last_error()
            except Exception:  # noqa: BLE001
                error = None
            return False, f"initialize failed: {error}"
        self._initialized = True
        return True, "initialized"

    def ready(self):
        """(ok, detail) — terminal connected and trade_allowed true. Used by routing."""
        ok, detail = self.initialize()
        if not ok:
            return False, detail
        try:
            info = self._mt5.terminal_info()
        except Exception as exc:  # noqa: BLE001
            return False, f"terminal_info raised: {exc}"
        if info is None:
            return False, "terminal_info returned None"
        connected = bool(getattr(info, "connected", False))
        trade_allowed = bool(getattr(info, "trade_allowed", False))
        if not connected:
            return False, "terminal not connected"
        if not trade_allowed:
            return False, "terminal trade_allowed false"
        return True, f"terminal connected, trade_allowed true (build {getattr(info, 'build', None)})"

    def shutdown(self):
        if self._mt5 is not None and self._initialized:
            try:
                self._mt5.shutdown()
            except Exception:  # noqa: BLE001
                pass
        self._initialized = False

    # ------------------------------------------------------------ read-only

    def terminal_status(self):
        ok, detail = self.initialize()
        if not ok:
            return {"available": False, "reason": detail}
        try:
            info = self._mt5.terminal_info()
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "reason": f"terminal_info raised: {exc}"}
        payload = _as_dict(
            info,
            ("company", "name", "connected", "trade_allowed", "build", "community_account", "community_connection"),
        )
        if payload is None:
            return {"available": False, "reason": "terminal_info returned None"}
        payload["available"] = True
        return payload

    def account(self):
        ok, detail = self.initialize()
        if not ok:
            return {"available": False, "reason": detail}
        try:
            info = self._mt5.account_info()
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "reason": f"account_info raised: {exc}"}
        if info is None:
            return {"available": False, "reason": "account_info returned None (account not logged in?)"}
        payload = _as_dict(
            info,
            (
                "login",
                "trade_mode",
                "leverage",
                "limit_orders",
                "margin_so_mode",
                "trade_allowed",
                "trade_expert",
                "margin_mode",
                "currency_digits",
                "fifo_close",
                "balance",
                "credit",
                "profit",
                "equity",
                "margin",
                "margin_free",
                "margin_level",
                "margin_so_call",
                "margin_so_so",
                "currency",
                "server",
                "company",
            ),
        )
        payload["available"] = True
        if isinstance(payload.get("login"), (int, float)):
            payload["login"] = str(int(payload["login"]))[:2] + "***"
        return payload

    def positions(self, symbol=None):
        ok, detail = self.initialize()
        if not ok:
            return {"available": False, "reason": detail, "positions": []}
        try:
            rows = self._mt5.positions_get(symbol=symbol) if symbol else self._mt5.positions_get()
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "reason": f"positions_get raised: {exc}", "positions": []}
        fields = (
            "ticket",
            "time",
            "type",
            "magic",
            "identifier",
            "volume",
            "price_open",
            "sl",
            "tp",
            "price_current",
            "profit",
            "symbol",
            "comment",
        )
        items = [] if rows is None else [dict(_as_dict(row, fields), time=_iso(getattr(row, "time", None))) for row in rows]
        return {"available": True, "positions": items}

    def orders(self, symbol=None):
        ok, detail = self.initialize()
        if not ok:
            return {"available": False, "reason": detail, "orders": []}
        try:
            rows = self._mt5.orders_get(symbol=symbol) if symbol else self._mt5.orders_get()
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "reason": f"orders_get raised: {exc}", "orders": []}
        fields = (
            "ticket",
            "time_setup",
            "type",
            "magic",
            "volume_initial",
            "volume_current",
            "price_open",
            "sl",
            "tp",
            "price_current",
            "symbol",
            "comment",
        )
        items = [] if rows is None else [dict(_as_dict(row, fields), time_setup=_iso(getattr(row, "time_setup", None))) for row in rows]
        return {"available": True, "orders": items}

    def deals(self, from_ts=None, to_ts=None):
        ok, detail = self.initialize()
        if not ok:
            return {"available": False, "reason": detail, "deals": []}
        if from_ts is None or to_ts is None:
            return {"available": False, "reason": "deals() needs an explicit from/to window", "deals": []}
        try:
            rows = self._mt5.history_deals_get(from_ts, to_ts)
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "reason": f"history_deals_get raised: {exc}", "deals": []}
        fields = (
            "ticket",
            "order",
            "time",
            "type",
            "entry",
            "magic",
            "position_id",
            "volume",
            "price",
            "commission",
            "swap",
            "profit",
            "symbol",
            "comment",
        )
        items = [] if rows is None else [dict(_as_dict(row, fields), time=_iso(getattr(row, "time", None))) for row in rows]
        return {"available": True, "deals": items}

    def tick(self, symbol):
        """(quote_or_None, detail) — {bid, ask, time} from symbol_info_tick."""
        ok, detail = self.initialize()
        if not ok:
            return None, detail
        try:
            self._mt5.symbol_select(symbol, True)
        except Exception:  # noqa: BLE001 — select is best-effort; tick call decides
            pass
        try:
            raw = self._mt5.symbol_info_tick(symbol)
        except Exception as exc:  # noqa: BLE001
            return None, f"symbol_info_tick raised: {exc}"
        if raw is None:
            return None, f"symbol_info_tick({symbol!r}) returned None"
        bid = getattr(raw, "bid", None)
        ask = getattr(raw, "ask", None)
        if not bid or not ask:
            return None, f"tick for {symbol!r} has no bid/ask"
        return {
            "bid": float(bid),
            "ask": float(ask),
            "time": _iso(getattr(raw, "time", None)),
            "time_msc": getattr(raw, "time_msc", None),
        }, None

    def symbol(self, symbol):
        ok, detail = self.initialize()
        if not ok:
            return {"available": False, "reason": detail}
        try:
            self._mt5.symbol_select(symbol, True)
            raw = self._mt5.symbol_info(symbol)
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "reason": f"symbol_info raised: {exc}"}
        if raw is None:
            return {"available": False, "reason": f"symbol_info({symbol!r}) returned None"}
        payload = _as_dict(
            raw,
            (
                "name",
                "description",
                "path",
                "digits",
                "point",
                "spread",
                "trade_mode",
                "volume_min",
                "volume_step",
                "volume_max",
                "trade_allowed",
                "trade_expert",
                "filling_mode",
                "visible",
            ),
        )
        payload["available"] = True
        return payload

    # ---------------------------------------------------------------- sending

    def send_order(self, request):
        """Send one MQL5 order request. Returns a normalised result dict, never raises."""
        ok, detail = self.initialize()
        if not ok:
            return {"ok": False, "retcode": None, "retcode_text": None, "unavailable": True, "error": detail}
        try:
            result = self._mt5.order_send(dict(request))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "retcode": None, "retcode_text": None, "unavailable": True, "error": str(exc)}
        return _normalise_result(result, self._mt5)

    def cancel_order(self, ticket, symbol=None):
        """Remove a pending order (TRADE_ACTION_REMOVE). Returns a normalised result dict."""
        ok, detail = self.initialize()
        if not ok:
            return {"ok": False, "retcode": None, "retcode_text": None, "unavailable": True, "error": detail}
        request = {"action": TRADE_ACTION_REMOVE, "order": ticket}
        if symbol:
            request["symbol"] = symbol
        try:
            result = self._mt5.order_send(request)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "retcode": None, "retcode_text": None, "unavailable": True, "error": str(exc)}
        return _normalise_result(result, self._mt5)
