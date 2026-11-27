# For AI assistants (llms.txt)

This documentation is published in a form AI assistants can read directly:

* **`/llms.txt`** at the site root is a compact, machine-friendly index of every page, following the
  [llms.txt](https://llmstxt.org) convention. Give its URL to Claude, ChatGPT or any assistant and ask
  questions about Kavach.
* **`CLAUDE.md`** in the repository tells Claude Code how the project is laid out, which commands are
  safe, and which rules it must never break (paper mode, no secrets in files, risk limits).

## Using Claude Code with Kavach

Open the Kavach folder in Claude Code and ask, for example:

* "Run kavach markets IN and explain what it means for NIFTY today"
* "Backtest my whole watchlist and summarise the expectancy"
* "Add TATAMOTORS.NS to my watchlist"

Claude Code reads `CLAUDE.md` first. It will not switch to live mode, change risk limits or touch
secrets unless you explicitly ask.
