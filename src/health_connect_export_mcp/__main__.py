"""health-connect-export-mcp            run the MCP server (your AI app does this for you)
health-connect-export-mcp import X   import the export X now
health-connect-export-mcp report X   import X, then print the last two weeks as JSON (needs only Python)
health-connect-export-mcp sample X   write a made-up export to X, to try things out
"""

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path


def main() -> None:
    p = argparse.ArgumentParser(prog="health-connect-export-mcp", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command")
    sub.add_parser("import", help="import a Health Connect export").add_argument("zip", type=Path)
    report = sub.add_parser("report", help="import an export and print the last days as JSON")
    report.add_argument("zip", type=Path)
    report.add_argument("--days", type=int, default=14, choices=range(1, 101), metavar="1-100")
    sub.add_parser("sample", help="write a made-up export").add_argument("zip", type=Path)
    args = p.parse_args()

    if args.command in ("import", "report"):
        from . import history
        from .importer import BadExport, import_export
        try:
            done = import_export(args.zip)
        except BadExport as e:
            sys.exit(f"Nothing was imported. {e}")
        if args.command == "import":
            print(done)
        else:
            with closing(history.connect()) as db:
                print(json.dumps(history.report(db, args.days), indent=1))
    elif args.command == "sample":
        from .sample import write_sample
        write_sample(args.zip)
        print(f"Wrote made-up data to {args.zip}")
    else:
        from .server import mcp
        # stdio: the AI app talks to this program through stdin and stdout, so never print() here.
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
