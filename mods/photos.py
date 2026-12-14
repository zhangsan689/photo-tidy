# -*- coding: utf-8 -*-
"""照片整理命令，转给原来的 phototidy 包。"""

from __future__ import annotations

import phototidy.cli as cli


def main(argv):
    original = cli.build_parser

    def with_prog():
        parser = original()
        parser.prog = "mendkit photos"
        return parser

    cli.build_parser = with_prog
    try:
        return cli.main(argv)
    finally:
        cli.build_parser = original
