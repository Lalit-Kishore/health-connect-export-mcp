"""health-connect-export-mcp            run the MCP server (your AI app does this for you)
health-connect-export-mcp import X   import the export X now
health-connect-export-mcp sample X   write a made-up export to X, to try things out
"""

import argparse
import sys
from pathlib import Path


def main() -> None:
    p = argparse.ArgumentParser(prog="health-connect-export-mcp", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command")
    sub.add_parser("import", help="import a Health Connect export").add_argument("zip", type=Path)
    sub.add_parser("sample", help="write a made-up export").add_argument("zip", type=Path)
    args = p.parse_args()

    if args.command == "import":
        from .importer import BadExport, import_export
        try:
            print(import_export(args.zip))
        except BadExport as e:
            sys.exit(f"Nothing was imported. {e}")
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
