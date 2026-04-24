"""
Professional dark-themed real-time GUI for the Binance Scalper Bot.
Run with:  python gui.py

Architecture:
  - Bot runs in a background daemon thread (asyncio event loop)
  - GUI lives on the main thread (tkinter requirement)
  - gui_bridge.Queue carries events from bot → GUI, polled every 300 ms
"""
from __future__ import annotations

import sys
import threading
import tkinter as tk
from tkinter import ttk
from datetime import datetime
from typing import Optional

# ── Color palette (dark trading-terminal theme) ───────────────────────────────
BG     = "#0d1117"
PANEL  = "#161b22"
BORDER = "#21262d"
SEP    = "#30363d"
TEXT   = "#e6edf3"
DIM    = "#8b949e"
GREEN  = "#3fb950"
RED    = "#f85149"
YELLOW = "#d29922"
BLUE   = "#58a6ff"
ORANGE = "#f0883e"

# ── Fonts ─────────────────────────────────────────────────────────────────────
F    = ("Consolas", 10)
FB   = ("Consolas", 10, "bold")
FS   = ("Consolas", 9)
FLG  = ("Consolas", 26, "bold")
FMD  = ("Consolas", 13, "bold")


# ── Tiny helpers ──────────────────────────────────────────────────────────────

def _lbl(parent, text="", fg=TEXT, bg=PANEL, font=F, **kw) -> tk.Label:
    return tk.Label(parent, text=text, fg=fg, bg=bg, font=font, **kw)

def _hsep(parent) -> tk.Frame:
    return tk.Frame(parent, bg=SEP, height=1)

def _vsep(parent) -> tk.Frame:
    return tk.Frame(parent, bg=SEP, width=1)

def _btn(parent, text, cmd, bg, fg=BG, font=FB, **kw) -> tk.Button:
    return tk.Button(
        parent, text=text, command=cmd,
        bg=bg, fg=fg, activebackground=bg, activeforeground=fg,
        font=font, relief="flat", cursor="hand2",
        padx=10, pady=5, **kw,
    )


# ── Main GUI class ────────────────────────────────────────────────────────────

class ScalperGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self._bot_thread: Optional[threading.Thread] = None
        self._current_price: float = 0.0
        self._prev_price: float    = 0.0
        self._open_trades: dict[str, dict] = {}  # trade_id → info dict
        self._dry_run_on = True

        self._setup_window()
        self._setup_treeview_style()
        self._build_ui()
        self._poll()   # start 300 ms polling loop

    # ── Window ────────────────────────────────────────────────────────────────

    def _setup_window(self) -> None:
        self.root.title("Binance Scalper Bot")
        self.root.configure(bg=BG)
        self.root.geometry("1180x940")
        self.root.minsize(960, 720)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_treeview_style(self) -> None:
        s = ttk.Style()
        s.theme_use("clam")
        for name in ("Open.Treeview", "Hist.Treeview"):
            s.configure(name,
                background=PANEL, foreground=TEXT,
                fieldbackground=PANEL, borderwidth=0,
                rowheight=22, font=FS,
            )
            s.configure(f"{name}.Heading",
                background=BORDER, foreground=DIM,
                borderwidth=0, relief="flat",
                font=("Consolas", 9, "bold"),
            )
            s.map(name,
                background=[("selected", "#1f3a5f")],
                foreground=[("selected", TEXT)],
            )
        s.configure("Vertical.TScrollbar",
            background=BORDER, troughcolor=PANEL,
            borderwidth=0, arrowcolor=DIM,
        )

    # ── Layout builder ────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        m = tk.Frame(self.root, bg=BG)
        m.pack(fill=tk.BOTH, expand=True, padx=10, pady=8)
        m.columnconfigure(0, weight=1)
        # let history table and log expand vertically
        m.rowconfigure(10, weight=2)
        m.rowconfigure(14, weight=1)

        r = 0
        self._build_header(m);          r += 1
        _hsep(m).grid(row=r, column=0, sticky="ew", pady=(2, 6)); r += 1
        self._build_cards(m);           r += 1
        _hsep(m).grid(row=r, column=0, sticky="ew", pady=(6, 4)); r += 1
        self._build_signal_row(m);      r += 1
        _hsep(m).grid(row=r, column=0, sticky="ew", pady=(4, 4)); r += 1
        self._build_open_trades(m, r);  r += 2
        _hsep(m).grid(row=r, column=0, sticky="ew", pady=(4, 4)); r += 1
        self._build_history(m, r);      r += 2
        _hsep(m).grid(row=r, column=0, sticky="ew", pady=(4, 4)); r += 1
        self._build_controls(m, r);     r += 1
        self._build_log(m, r)

    # ── Header bar ────────────────────────────────────────────────────────────

    def _build_header(self, p: tk.Frame) -> None:
        hdr = tk.Frame(p, bg=PANEL, padx=12, pady=8)
        hdr.grid(row=0, column=0, sticky="ew")
        hdr.columnconfigure(1, weight=1)

        _lbl(hdr, "BINANCE SCALPER BOT", fg=BLUE, bg=PANEL,
             font=("Consolas", 15, "bold")).grid(row=0, column=0, sticky="w")

        mid = tk.Frame(hdr, bg=PANEL)
        mid.grid(row=0, column=1)
        self._symbol_lbl = _lbl(mid, "—", bg=PANEL, font=FMD)
        self._symbol_lbl.pack(side=tk.LEFT, padx=12)
        self._mode_lbl = _lbl(mid, "DRY RUN", fg=YELLOW, bg="#2a1f05",
                               font=FB, padx=6, pady=2)
        self._mode_lbl.pack(side=tk.LEFT, padx=4)

        right = tk.Frame(hdr, bg=PANEL)
        right.grid(row=0, column=2, sticky="e")
        self._dot_canvas = tk.Canvas(right, width=14, height=14,
                                     bg=PANEL, highlightthickness=0)
        self._dot_canvas.pack(side=tk.LEFT, padx=(0, 4))
        self._dot = self._dot_canvas.create_oval(2, 2, 12, 12, fill=RED, outline="")
        self._status_lbl = _lbl(right, "STOPPED", fg=RED, bg=PANEL, font=FB)
        self._status_lbl.pack(side=tk.LEFT)

    # ── Cards row  (Price | Indicators | Session) ─────────────────────────────

    def _build_cards(self, p: tk.Frame) -> None:
        row = tk.Frame(p, bg=BG)
        row.grid(row=2, column=0, sticky="ew")
        row.columnconfigure((0, 2, 4), weight=1, uniform="card")

        self._build_price_card(row, col=0)
        _vsep(row).grid(row=0, column=1, sticky="ns", padx=4)
        self._build_indicators_card(row, col=2)
        _vsep(row).grid(row=0, column=3, sticky="ns", padx=4)
        self._build_session_card(row, col=4)

    def _build_price_card(self, p: tk.Frame, col: int) -> None:
        c = tk.Frame(p, bg=PANEL, padx=14, pady=10)
        c.grid(row=0, column=col, sticky="nsew")
        _lbl(c, "LIVE PRICE", fg=DIM, bg=PANEL, font=FS).pack(anchor="w")
        self._price_lbl = _lbl(c, "—", fg=TEXT, bg=PANEL, font=FLG)
        self._price_lbl.pack(anchor="w", pady=(2, 0))
        self._change_lbl = _lbl(c, "—", fg=DIM, bg=PANEL, font=FB)
        self._change_lbl.pack(anchor="w")
        tk.Frame(c, bg=PANEL, height=6).pack()
        r = tk.Frame(c, bg=PANEL)
        r.pack(anchor="w")
        _lbl(r, "Spread ", fg=DIM, bg=PANEL, font=FS).pack(side=tk.LEFT)
        self._spread_lbl = _lbl(r, "—", fg=TEXT, bg=PANEL, font=FS)
        self._spread_lbl.pack(side=tk.LEFT)
        r2 = tk.Frame(c, bg=PANEL)
        r2.pack(anchor="w", pady=(2, 0))
        _lbl(r2, "Daily P&L ", fg=DIM, bg=PANEL, font=FS).pack(side=tk.LEFT)
        self._daily_pnl_lbl = _lbl(r2, "$0.0000", fg=DIM, bg=PANEL, font=FS)
        self._daily_pnl_lbl.pack(side=tk.LEFT)

    def _build_indicators_card(self, p: tk.Frame, col: int) -> None:
        c = tk.Frame(p, bg=PANEL, padx=14, pady=10)
        c.grid(row=0, column=col, sticky="nsew")
        _lbl(c, "INDICATORS", fg=DIM, bg=PANEL, font=FS).pack(anchor="w")
        self._ind_widgets: dict[str, tk.Label] = {}
        for label, attr in [
            ("EMA(9)",  "ema_fast"),
            ("EMA(21)", "ema_slow"),
            ("Trend",   "trend"),
            ("RSI(7)",  "rsi"),
            ("Volume",  "vol"),
        ]:
            r = tk.Frame(c, bg=PANEL)
            r.pack(anchor="w", pady=2)
            _lbl(r, f"{label:<9}", fg=DIM, bg=PANEL, font=FS).pack(side=tk.LEFT)
            w = _lbl(r, "—", fg=TEXT, bg=PANEL, font=FS)
            w.pack(side=tk.LEFT)
            self._ind_widgets[attr] = w

    def _build_session_card(self, p: tk.Frame, col: int) -> None:
        c = tk.Frame(p, bg=PANEL, padx=14, pady=10)
        c.grid(row=0, column=col, sticky="nsew")
        _lbl(c, "SESSION", fg=DIM, bg=PANEL, font=FS).pack(anchor="w")
        self._sess_widgets: dict[str, tk.Label] = {}
        for label, attr in [
            ("Trades",    "trades"),
            ("Win Rate",  "winrate"),
            ("Total P&L", "pnl"),
            ("Best",      "best"),
            ("Worst",     "worst"),
        ]:
            r = tk.Frame(c, bg=PANEL)
            r.pack(anchor="w", pady=2)
            _lbl(r, f"{label:<10}", fg=DIM, bg=PANEL, font=FS).pack(side=tk.LEFT)
            w = _lbl(r, "—", fg=TEXT, bg=PANEL, font=FS)
            w.pack(side=tk.LEFT)
            self._sess_widgets[attr] = w

    # ── Signal condition pills ────────────────────────────────────────────────

    def _build_signal_row(self, p: tk.Frame) -> None:
        row = tk.Frame(p, bg=PANEL, padx=10, pady=6)
        row.grid(row=4, column=0, sticky="ew")

        _lbl(row, "SIGNALS  ", fg=DIM, bg=PANEL, font=FS).pack(side=tk.LEFT)

        self._pills: dict[str, tk.Label] = {}
        for name in ["Price Dip", "EMA Up", "RSI≤38", "Vol Spike",
                     "Bullish", "Spread OK", "Slot", "Budget"]:
            w = _lbl(row, f"  {name}  ", fg=DIM, bg=BORDER, font=FS, pady=3)
            w.pack(side=tk.LEFT, padx=2)
            self._pills[name] = w

        _lbl(row, "   →  ", fg=DIM, bg=PANEL, font=FB).pack(side=tk.LEFT)
        self._signal_lbl = _lbl(row, "NO SIGNAL", fg=DIM, bg=PANEL, font=FB)
        self._signal_lbl.pack(side=tk.LEFT)

    # ── Open trades table ─────────────────────────────────────────────────────

    def _build_open_trades(self, p: tk.Frame, row: int) -> None:
        hf = tk.Frame(p, bg=BG)
        hf.grid(row=row, column=0, sticky="ew", pady=(0, 2))
        self._open_hdr = _lbl(hf, "OPEN TRADES (0)", fg=BLUE, bg=BG, font=FB)
        self._open_hdr.pack(side=tk.LEFT, padx=2)

        cols = ("ID", "Entry", "TP", "SL", "Age", "Unrealized P&L")
        widths = (82, 115, 115, 115, 70, 130)

        wrapper = tk.Frame(p, bg=PANEL)
        wrapper.grid(row=row + 1, column=0, sticky="ew")
        wrapper.columnconfigure(0, weight=1)

        self._open_tree = ttk.Treeview(wrapper, columns=cols,
                                        show="headings", height=3,
                                        style="Open.Treeview")
        for col, w in zip(cols, widths):
            self._open_tree.heading(col, text=col)
            self._open_tree.column(col, width=w, minwidth=w, anchor="center")
        self._open_tree.grid(row=0, column=0, sticky="ew")

    # ── Trade history table ───────────────────────────────────────────────────

    def _build_history(self, p: tk.Frame, row: int) -> None:
        hf = tk.Frame(p, bg=BG)
        hf.grid(row=row, column=0, sticky="ew", pady=(0, 2))
        _lbl(hf, "TRADE HISTORY (last 100)", fg=BLUE, bg=BG, font=FB).pack(
            side=tk.LEFT, padx=2)

        cols   = ("Time", "Entry", "Exit", "Net P&L", "Reason", "Hold")
        widths = (80, 115, 115, 105, 105, 75)

        wrapper = tk.Frame(p, bg=PANEL)
        wrapper.grid(row=row + 1, column=0, sticky="nsew")
        wrapper.columnconfigure(0, weight=1)
        wrapper.rowconfigure(0, weight=1)

        self._hist_tree = ttk.Treeview(wrapper, columns=cols,
                                        show="headings", height=6,
                                        style="Hist.Treeview")
        for col, w in zip(cols, widths):
            self._hist_tree.heading(col, text=col)
            self._hist_tree.column(col, width=w, minwidth=w, anchor="center")

        sb = ttk.Scrollbar(wrapper, orient="vertical",
                           command=self._hist_tree.yview)
        self._hist_tree.configure(yscrollcommand=sb.set)
        self._hist_tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

        # Color tags for profit / loss rows
        self._hist_tree.tag_configure("profit", foreground=GREEN)
        self._hist_tree.tag_configure("loss",   foreground=RED)
        self._hist_tree.tag_configure("flat",   foreground=YELLOW)

    # ── Controls bar ─────────────────────────────────────────────────────────

    def _build_controls(self, p: tk.Frame, row: int) -> None:
        bar = tk.Frame(p, bg=BG)
        bar.grid(row=row, column=0, sticky="ew", pady=(0, 6))

        self._start_btn = _btn(bar, "▶  START", self.start_bot, GREEN)
        self._start_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._stop_btn = _btn(bar, "■  STOP", self.stop_bot, RED)
        self._stop_btn.pack(side=tk.LEFT, padx=(0, 14))
        self._stop_btn.configure(state="disabled")

        self._dr_btn = _btn(bar, "DRY RUN: ON", self._toggle_dry_run, YELLOW)
        self._dr_btn.pack(side=tk.LEFT, padx=(0, 6))

        _btn(bar, "Clear Log", self._clear_log, BORDER, fg=TEXT,
             font=FS).pack(side=tk.RIGHT)
        _btn(bar, "Clear History", self._clear_history, BORDER, fg=TEXT,
             font=FS).pack(side=tk.RIGHT, padx=(0, 6))

    # ── Log panel ─────────────────────────────────────────────────────────────

    def _build_log(self, p: tk.Frame, row: int) -> None:
        _lbl(p, "LOG", fg=DIM, bg=BG, font=FS).grid(
            row=row, column=0, sticky="w", padx=4, pady=(0, 2))

        self._log = tk.Text(
            p, bg=PANEL, fg=DIM, font=("Consolas", 9),
            height=7, state="disabled", relief="flat",
            insertbackground=TEXT, selectbackground="#1f3a5f",
        )
        self._log.grid(row=row + 1, column=0, sticky="nsew")

        self._log.tag_configure("INFO",    foreground=TEXT)
        self._log.tag_configure("WARNING", foreground=YELLOW)
        self._log.tag_configure("ERROR",   foreground=RED)
        self._log.tag_configure("DEBUG",   foreground=DIM)
        self._log.tag_configure("BUY",     foreground=GREEN)
        self._log.tag_configure("SELL",    foreground=ORANGE)
        self._log.tag_configure("ts",      foreground=DIM)

    # ── Event polling (main thread) ───────────────────────────────────────────

    def _poll(self) -> None:
        import gui_bridge
        for event in gui_bridge.get_events():
            self._dispatch(event)
        self._refresh_open_ages()
        self.root.after(300, self._poll)

    def _dispatch(self, e: dict) -> None:
        t = e.get("type")
        if   t == "tick":          self._on_tick(e)
        elif t == "price":         self._on_price(e)
        elif t == "trade_opened":  self._on_trade_opened(e)
        elif t == "trade_closed":  self._on_trade_closed(e)
        elif t == "session":       self._on_session(e)
        elif t == "log":           self._on_log(e)
        elif t == "status":        self._on_status(e)

    # ── Event handlers ────────────────────────────────────────────────────────

    def _on_price(self, e: dict) -> None:
        self._update_price(e.get("price", 0.0))
        self._spread_lbl.config(text=f"{e.get('spread_pct', 0):.4f}%")

    def _on_tick(self, e: dict) -> None:
        self._update_price(e.get("price", 0.0))
        self._spread_lbl.config(text=f"{e.get('spread_pct', 0):.4f}%")

        # Indicators
        w = self._ind_widgets
        w["ema_fast"].config(text=f"{e.get('ema_fast', 0):,.4f}")
        w["ema_slow"].config(text=f"{e.get('ema_slow', 0):,.4f}")
        trend = e.get("ema_trend", "—")
        w["trend"].config(
            text=f"{'▲ ' if trend == 'UP' else '▼ '}{trend}",
            fg=GREEN if trend == "UP" else RED,
        )
        rsi = e.get("rsi", 50.0)
        w["rsi"].config(
            text=f"{rsi:.1f}",
            fg=RED if rsi <= 38 else (GREEN if rsi >= 72 else YELLOW),
        )
        vol = e.get("vol_ratio", 0.0)
        w["vol"].config(
            text=f"{vol:.2f}x",
            fg=GREEN if vol >= 1.5 else DIM,
        )

        # Signal pills
        slot_ok   = e.get("open_trades", 0) < e.get("max_open_trades", 3)
        cond_map  = {
            "Price Dip": e.get("cond_price_dip",      False),
            "EMA Up":    e.get("cond_ema_up",          False),
            "RSI≤38":    e.get("cond_rsi_oversold",    False),
            "Vol Spike": e.get("cond_vol_spike",       False),
            "Bullish":   e.get("cond_bullish_candle",  False),
            "Spread OK": e.get("cond_tight_spread",    False),
            "Slot":      slot_ok,
            "Budget":    True,
        }
        for name, met in cond_map.items():
            self._pills[name].config(
                bg=GREEN if met else BORDER,
                fg=BG   if met else DIM,
            )
        if e.get("buy_signal"):
            self._signal_lbl.config(text="BUY SIGNAL!", fg=GREEN)
        else:
            all_met = sum(cond_map.values())
            self._signal_lbl.config(
                text=f"NO SIGNAL  ({all_met}/8)",
                fg=YELLOW if all_met >= 5 else DIM,
            )

        pnl = e.get("daily_pnl", 0.0)
        self._daily_pnl_lbl.config(
            text=f"${pnl:+.4f}",
            fg=GREEN if pnl >= 0 else RED,
        )

    def _update_price(self, price: float) -> None:
        if price <= 0:
            return
        if self._current_price > 0:
            change = (price - self._current_price) / self._current_price * 100
            color  = GREEN if price >= self._current_price else RED
            arrow  = "▲" if change >= 0 else "▼"
            self._change_lbl.config(
                text=f"{arrow} {abs(change):.3f}%",
                fg=GREEN if change >= 0 else RED,
            )
        else:
            color = TEXT
        self._price_lbl.config(text=f"${price:,.4f}", fg=color)
        self._current_price = price

    def _on_trade_opened(self, e: dict) -> None:
        tid = e.get("trade_id", "")
        self._open_trades[tid] = {
            "entry":      e.get("entry_price", 0.0),
            "tp":         e.get("tp_price", 0.0),
            "sl":         e.get("sl_price", 0.0),
            "qty":        e.get("quantity", 0.0),
            "entry_time": datetime.fromisoformat(
                e.get("entry_time", datetime.now().isoformat())
            ),
        }
        self._open_tree.insert("", "end", iid=tid, values=(
            tid,
            f"{e.get('entry_price', 0):,.4f}",
            f"{e.get('tp_price', 0):,.4f}",
            f"{e.get('sl_price', 0):,.4f}",
            "0m00s",
            "$0.0000",
        ))
        self._open_hdr.config(text=f"OPEN TRADES ({len(self._open_trades)})")
        self._append_log("BUY",
            f"Trade opened  {tid}  entry={e.get('entry_price', 0):.4f}"
            f"  TP={e.get('tp_price', 0):.4f}  SL={e.get('sl_price', 0):.4f}")

    def _on_trade_closed(self, e: dict) -> None:
        tid = e.get("trade_id", "")
        self._open_trades.pop(tid, None)
        try:
            self._open_tree.delete(tid)
        except Exception:
            pass
        self._open_hdr.config(text=f"OPEN TRADES ({len(self._open_trades)})")

        net       = e.get("net_pnl", 0.0)
        hold_secs = int(e.get("hold_secs", 0))
        mins, sec = divmod(hold_secs, 60)
        tag       = "profit" if net > 0 else ("loss" if net < 0 else "flat")

        self._hist_tree.insert("", 0, values=(
            datetime.now().strftime("%H:%M:%S"),
            f"{e.get('entry_price', 0):,.4f}",
            f"{e.get('exit_price',  0):,.4f}",
            f"${net:+.4f}",
            e.get("reason", "—"),
            f"{mins}m{sec:02d}s",
        ), tags=(tag,))

        rows = self._hist_tree.get_children()
        if len(rows) > 100:
            self._hist_tree.delete(rows[-1])

        self._append_log(
            "BUY" if net > 0 else "SELL",
            f"Trade closed  {tid}  {net:+.4f} USDT  ({e.get('reason', '')})",
        )

    def _on_session(self, e: dict) -> None:
        total = e.get("total", 0)
        wins  = e.get("wins", 0)
        pnl   = e.get("total_pnl", 0.0)
        best  = e.get("best_trade", 0.0)
        worst = e.get("worst_trade", 0.0)
        wr    = (wins / total * 100) if total > 0 else 0.0

        w = self._sess_widgets
        w["trades"].config(text=f"{total}  ({wins}W  {total - wins}L)")
        w["winrate"].config(
            text=f"{wr:.1f}%",
            fg=GREEN if wr >= 60 else (YELLOW if wr >= 40 else RED),
        )
        w["pnl"].config(
            text=f"${pnl:+.4f}",
            fg=GREEN if pnl >= 0 else RED,
        )
        w["best"].config(text=f"${best:+.4f}",  fg=GREEN)
        w["worst"].config(text=f"${worst:+.4f}", fg=RED)

    def _on_log(self, e: dict) -> None:
        self._append_log(e.get("level", "INFO"), e.get("text", ""))

    def _on_status(self, e: dict) -> None:
        running = e.get("running", False)
        if running:
            self._dot_canvas.itemconfig(self._dot, fill=GREEN)
            self._status_lbl.config(text="RUNNING", fg=GREEN)
            self._start_btn.config(state="disabled")
            self._stop_btn.config(state="normal")
            self._dr_btn.config(state="disabled")
        else:
            self._dot_canvas.itemconfig(self._dot, fill=RED)
            self._status_lbl.config(text="STOPPED", fg=RED)
            self._start_btn.config(state="normal")
            self._stop_btn.config(state="disabled")
            self._dr_btn.config(state="normal")

    # ── Open-trades age + unrealized P&L refresh ──────────────────────────────

    def _refresh_open_ages(self) -> None:
        now = datetime.now()
        for tid, info in list(self._open_trades.items()):
            try:
                secs       = int((now - info["entry_time"]).total_seconds())
                mins, sec  = divmod(secs, 60)
                upnl       = (self._current_price - info["entry"]) * info["qty"]
                self._open_tree.set(tid, "Age", f"{mins}m{sec:02d}s")
                self._open_tree.set(tid, "Unrealized P&L",
                    f"${upnl:+.4f}" if self._current_price > 0 else "—")
            except Exception:
                pass

    # ── Controls ──────────────────────────────────────────────────────────────

    def _toggle_dry_run(self) -> None:
        self._dry_run_on = not self._dry_run_on
        if self._dry_run_on:
            self._dr_btn.config(text="DRY RUN: ON",  bg=YELLOW, fg=BG)
        else:
            self._dr_btn.config(text="DRY RUN: OFF", bg=BORDER, fg=TEXT,
                                activebackground=BORDER)

    def start_bot(self) -> None:
        if self._bot_thread and self._bot_thread.is_alive():
            return

        import config
        import gui_bridge
        config.DRY_RUN = self._dry_run_on
        gui_bridge.clear()

        # Reset open-trades display
        for iid in self._open_tree.get_children():
            self._open_tree.delete(iid)
        self._open_trades.clear()
        self._open_hdr.config(text="OPEN TRADES (0)")

        # Update header badges
        self._symbol_lbl.config(text=config.SYMBOL)
        if config.DRY_RUN:
            self._mode_lbl.config(text="DRY RUN", fg=YELLOW, bg="#2a1f05")
        else:
            self._mode_lbl.config(text="  LIVE  ", fg=RED, bg="#1a0505")

        self._on_status({"running": True})

        def _run() -> None:
            import asyncio
            import trader

            trader._running = True
            # Reset shared state so a re-start is clean
            from data_manager import DataManager
            from risk_guard import RiskGuard
            trader._dm = DataManager()
            trader._rg = RiskGuard()

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            trader._bot_loop = loop
            try:
                loop.run_until_complete(trader.main())
            except Exception as exc:
                import gui_bridge
                gui_bridge.push("log", level="ERROR", text=str(exc))
            finally:
                import gui_bridge
                gui_bridge.push("status", running=False)
                loop.close()

        self._bot_thread = threading.Thread(target=_run, daemon=True,
                                            name="scalper-bot")
        self._bot_thread.start()

    def stop_bot(self) -> None:
        try:
            import trader
            trader.stop_from_gui()
        except Exception:
            pass

    def _clear_log(self) -> None:
        self._log.configure(state="normal")
        self._log.delete("1.0", "end")
        self._log.configure(state="disabled")

    def _clear_history(self) -> None:
        for iid in self._hist_tree.get_children():
            self._hist_tree.delete(iid)

    def _append_log(self, level: str, text: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self._log.configure(state="normal")
        self._log.insert("end", f"[{ts}] ", "ts")
        self._log.insert("end", f"{text}\n", level)
        self._log.configure(state="disabled")
        self._log.see("end")

    def _on_close(self) -> None:
        try:
            import trader
            trader.stop_from_gui()
        except Exception:
            pass
        self.root.after(500, self.root.destroy)


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    root = tk.Tk()
    ScalperGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
