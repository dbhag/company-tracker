#!/usr/bin/env python3
"""
Usage:
  python main.py scrape          # run the full pipeline once
  python main.py scrape --days 60
  python main.py serve           # start the web dashboard at http://localhost:8000
  python main.py serve --port 8080
"""

import argparse
import sys
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")


def cmd_scrape(days: int):
    from rich.console import Console
    from src import pipeline

    console = Console()
    console.print(f"\n[bold cyan]AI Startup Tracker[/] — scraping last {days} days\n")
    for msg in pipeline.run(days_back=days):
        if msg.startswith("  ✓"):
            console.print(f"[green]{msg}[/]")
        elif msg.startswith("  → Skipped"):
            console.print(f"[yellow]{msg}[/]")
        elif msg.startswith("\nDone"):
            console.print(f"\n[bold cyan]{msg}[/]")
        else:
            console.print(msg)


def cmd_serve(port: int):
    import uvicorn
    from rich.console import Console

    Console().print(
        f"\n[bold cyan]AI Startup Tracker[/] — dashboard at "
        f"[underline]http://localhost:{port}[/]\n"
    )
    uvicorn.run("src.api:app", host="0.0.0.0", port=port, reload=False)


def main():
    parser = argparse.ArgumentParser(prog="tracker")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scrape = sub.add_parser("scrape", help="Run the scraping pipeline")
    p_scrape.add_argument("--days", type=int, default=90, help="Look-back window in days (default: 90)")

    p_serve = sub.add_parser("serve", help="Start the web dashboard")
    p_serve.add_argument("--port", type=int, default=8000, help="Port to listen on (default: 8000)")

    args = parser.parse_args()

    if args.command == "scrape":
        cmd_scrape(args.days)
    elif args.command == "serve":
        cmd_serve(args.port)


if __name__ == "__main__":
    main()
