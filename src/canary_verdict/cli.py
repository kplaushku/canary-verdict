import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="canary-verdict", description="Is the canary worse?")
    parser.parse_args(argv)
    parser.print_help()
    return 0
