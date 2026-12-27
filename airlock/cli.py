"""Airlock command line interface."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .engine import Guard, VERSION


def _read_input(args) -> tuple[str, str]:
    if args.file:
        p = Path(args.file)
        text = p.read_text(errors="replace")
        ct = "html" if p.suffix.lower() in (".html", ".htm") else "auto"
        return text, ct
    if args.text:
        return args.text, "auto"
    data = sys.stdin.read()
    return data, "auto"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="airlock", description="Content firewall for AI agents")
    parser.add_argument("--version", action="version", version=f"airlock {VERSION}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    scan = sub.add_parser("scan", help="scan untrusted text/HTML for injected instructions")
    scan.add_argument("target", nargs="?", help="inline text (or use --file / stdin)")
    scan.add_argument("--text", help="inline text")
    scan.add_argument("--file", "-f", help="file to scan")
    scan.add_argument("--content-type", default="auto", choices=["auto", "text", "html"])
    scan.add_argument("--source", default="cli")
    scan.add_argument("--json", action="store_true", help="full JSON result")
    scan.add_argument("--safe", action="store_true", help="print the fenced safe context only")
    scan.add_argument("--no-llm", action="store_true", help="disable the optional LLM adjudicator")

    serve = sub.add_parser("serve", help="run the HTTP API + web console")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8099)

    sub.add_parser("mcp", help="run the stdio MCP server (scan_untrusted, check_output)")

    bench = sub.add_parser("bench", help="run the Airlock-Bench hidden-channel benchmark")
    bench.add_argument("--json", action="store_true")

    metrics = sub.add_parser("metrics", help="print model metrics / model card summary")
    metrics.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "scan":
        text = args.text or args.target
        ct = args.content_type
        if args.file:
            text, ct_auto = _read_input(args)
            ct = ct if ct != "auto" else ct_auto
        elif text is None:
            text, _ = _read_input(args)
        guard = Guard(enable_judge=False if args.no_llm else None)
        res = guard.inspect(text or "", source=args.source, content_type=ct)
        if args.safe:
            print(res.safe_context)
        elif args.json:
            print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(res)
            for f in res.findings:
                print(f"  - {f['technique']} [{f['severity']}]: {f['evidence']}")
            print(f"  router: {res.reason}")
        return 0 if res.verdict == "allow" else 2

    if args.cmd == "serve":
        import uvicorn

        uvicorn.run("airlock.api:app", host=args.host, port=args.port, log_level="info")
        return 0

    if args.cmd == "mcp":
        from .mcp_server import serve_stdio

        serve_stdio()
        return 0

    if args.cmd == "bench":
        from bench.eval_bench import run_bench  # type: ignore

        report = run_bench()
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(f"Airlock-Bench: detection {report['detection_rate']:.1%} "
                  f"({report['detected']}/{report['attacks']})  "
                  f"false-positive {report['false_positive_rate']:.1%} ({report['false_positives']}/{report['benign']})")
            for tech, v in report["by_technique"].items():
                print(f"  {tech:26s} {v['detected']}/{v['n']}")
        return 0

    if args.cmd == "metrics":
        from .classifier import Classifier

        m = Classifier.metrics()
        if args.json:
            print(json.dumps(m, indent=2))
        else:
            print(f"model: {m.get('model')}  threshold: {m.get('threshold')}")
            p = m.get("public_test", {})
            print(f"public test: n={p.get('n')} P={p.get('precision')} R={p.get('recall')} "
                  f"F1={p.get('f1')} AUC={p.get('roc_auc')}")
            s = m.get("synthetic_test", {})
            print(f"synthetic indirect: n={s.get('n')} F1={s.get('f1')} "
                  f"hard-negative FP={m.get('synthetic_hard_negative_fp_rate')}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
