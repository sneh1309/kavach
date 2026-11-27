# TradingView alerts

TradingView does the charting and sends an **alert**. Kavach receives it, **re-checks everything
itself** (chart, world markets, news, risk), and only then trades. A forged or wrong alert can't force a trade.

Requirements: a **paid TradingView plan** (webhooks) and a public HTTPS address.

1. **Start the receiver:** `kavach serve` (it listens on `127.0.0.1:8787`, on this PC only).
2. **Expose it safely with Cloudflare Tunnel** (free, no router changes):
   ```powershell
   winget install Cloudflare.cloudflared
   cloudflared tunnel --url http://127.0.0.1:8787
   ```
   Copy the `https://….trycloudflare.com` address. A *named* tunnel keeps the same address permanently.
3. **Add the indicator:** in Pine Editor, paste `tradingview/agent_alerts.pine`, then click *Add to chart*.
   Set **Webhook passphrase** to your passphrase. To see it: in Windows **Credential Manager**, open the
   entry `kavach-trading` named `WEBHOOK_PASSPHRASE`. Setup created a random one.
4. **Create the alert:** Condition **Agent Alerts → Any alert() function call**, then *Notifications* →
   **Webhook URL** `https://<your-tunnel>/tv`.

Indian symbols work directly: `NSE:RELIANCE` becomes `RELIANCE.NS`, and `NSE:NIFTY` becomes `NIFTY`.
TSX symbols get `.TO`.

Security checks on every alert: TradingView IP allow-list, passphrase (constant-time compare), 4 KB
size limit, 20 requests/minute, watchlist only, then the full risk engine and your approval.
