#!/usr/bin/env -S uv run --script
"""Shuffle paragraphs in a Word document."""
import argparse
import dataclasses as dcl
import pickle
import re
import typing as t
from collections import defaultdict
from pathlib import Path

import numpy as np
from lxml import etree

from docx_worker import DocxWorker
from evutils import write_runner


@dcl.dataclass
class Paragraph:
    """A paragraph."""

    index: int
    text: str
    meat: str
    pnode: etree._Element


class DocxShuffle(DocxWorker):
    """Shuffle paragraphs in a Word document."""

    parser: argparse.ArgumentParser
    args: argparse.Namespace
    body: etree._Element
    rng: np.random.Generator
    meaty: list[Paragraph]
    unique: list[Paragraph]

    seed_path: Path

    def parse_args(self) -> None:
        """Parse command-line options."""
        parser = argparse.ArgumentParser()
        parser.add_argument(
            "input",
            type=Path,
            nargs="?",
        )
        parser.add_argument(
            "-m",
            "--model",
            type=Path,
            help=(
                "a text file with at least the same number of lines "
                "as the input, will use the ordering of the file"
            ),
        )
        parser.add_argument(
            "-s",
            "--stem",
            type=str,
            help="Common part of all output files",
        )
        parser.add_argument(
            "-S",
            "--one-time-seed",
            action="store_true",
            help="do NOT read the seed file, reshuffle every time",
        )
        parser.add_argument(
            "-c",
            "--contains",
            metavar="REGEX",
            help="only shuffle lines containing REGEX",
        )
        parser.add_argument(
            "-l",
            "--min-length",
            type=int,
            default=1,
            help="exclude lines shorter than this",
        )
        parser.add_argument(
            "-L",
            "--max-length",
            type=int,
            help="exclude lines longer than this",
        )
        parser.add_argument(
            "-C",
            "--keep-comments",
            action="store_true",
            help="do NOT strip baloons",
        )
        parser.add_argument(
            "-W",
            "--whitelist",
            metavar="STYLE",
            nargs="+",
            help="Only include paragraphs in one of these STYLEs",
        )
        group = parser.add_mutually_exclusive_group()
        group.add_argument(
            "--destyle",
            action="store_true",
            help="remove all paragraph styles",
        )
        group.add_argument(
            "--restyle",
            metavar="STLE",
            help="set all paragraphs to STYLE",
        )
        parser.add_argument(
            "-R",
            "--make-rerunner",
            action="store_true",
            help="create a rerunner script",
        )
        args = parser.parse_args()
        if args.input is None:
            docs = self.glob_docs()
            if len(docs) != 1:
                parser.error(
                    f"{len(docs)} .docx files found, please specify input",
                )
            (args.input,) = docs
            print(f"Working on the only .docx here, {args.input}")

        if not args.stem:
            args.stem = args.input.stem

        self.parser = parser
        self.args = args

    def pre_work(self) -> Path:
        """Return path of docx to read."""
        self.parse_args()
        print(f"Reading {self.args.input}")
        return self.args.input

    def work(self) -> None:
        """DO the actual work."""
        self.randomize()

        if not self.args.keep_comments:
            etree.strip_elements(
                self.doc,
                self.wtag("commentReference"),
                self.wtag("commentRangeStart"),
                self.wtag("commentRangeEnd"),
            )

        self.body = self.must_find(self.doc, "./w:body")
        self.parse_text()

        shuffled = list(self.unique)
        self.rng.shuffle(shuffled)
        self.write_order(shuffled, "shuffled")

        self.make_rerunner()

        self.write_order(
            sorted(self.unique, key=lambda p: p.meat),
            "sorted",
        )
        self.write_order(
            sorted(self.unique, key=lambda p: "".join(reversed(p.meat))),
            "detros",
        )
        self.write_order(
            sorted(self.unique, key=lambda p: len(p.meat)),
            "growing",
        )

        if not self.args.model:
            return

        with self.args.model.open("r", encoding="utf-8") as mfo:
            model_lines = []
            for unstripped in mfo:
                line = unstripped.strip()
                if line and not line.startswith("#"):
                    line = re.sub(r"\w", r"", line.lower())
                    model_lines.append(line)
        if (n_model := len(model_lines)) != (n_meat := len(self.meaty)):
            print(f"Cannot use model (n={n_model}) to sort text (n={n_meat})")
            return

        self.write_order(
            [self.meaty[idx] for idx in np.argsort(model_lines)],
            "msort",
        )

    def parse_text(self) -> None:
        """Read and normalize the contexts of the .docx file."""
        pnodes = list(self.get_raw_pnodes())
        self.meaty = []
        meat_paras: dict[str, list[Paragraph]] = defaultdict(list)

        self.color_background()
        if self.args.destyle:
            self.destyle()
        elif self.args.restyle:
            self.restyle()

        for pnode in pnodes:
            text = "".join(
                tnode.text
                for tnode in self.pnode_tnodes(pnode)
                if tnode.text
            )
            if len(text) < self.args.min_length:
                continue
            if self.args.max_length:
                if len(text) > self.args.max_length:
                    continue
            if self.args.contains:
                if not re.search(self.args.contains, text):
                    continue
            meat = re.sub(r"[^א-תa-zA-Z]", "", text)
            if not meat:
                continue

            paragraph = Paragraph(
                index=len(self.meaty) + 1,
                text=text,
                meat=meat,
                pnode=pnode,
            )
            self.meaty.append(paragraph)
            meat_paras[meat].append(paragraph)

        self.unique = [
            paras[self.rng.integers(len(paras))]
            for paras in meat_paras.values()
        ]

        print(f"Number of unique lines: {len(self.unique)} of {len(self.meaty)}")

    def get_raw_pnodes(self) -> t.Generator[etree._Element]:
        """Get all paragraph nodes up for shuffling."""
        if not self.args.whitelist:
            yield from self.xpath(self.body, "./w:p")

        sname_expr = " or ".join(f"@w:val='{name}'" for name in self.args.whitelist)
        snode_expr = f"//w:style[w:name[{sname_expr}]]"
        sid_expr = " or ".join(
            f"@w:val='{snode.attrib.get(self.wtag("styleId"))}'"
            for snode in self.xpath(self.styles, snode_expr)
        )
        pnode_expr = f"./w:p[w:pPr/w:pStyle[{sid_expr}]]"
        yield from self.xpath(self.body, pnode_expr)

    def color_background(self) -> None:
        """Change paper color in the shuffled files."""
        if self.find(self.body, "./w:background") is None:
            node = self.make_w(
                "background",
                attrib={
                    "color": "FF2CC",
                    "themeColor": "accent4",
                    "themeTint": "33",
                },
            )
            self.body.append(node)

    def destyle(self) -> None:
        """Remove all paragraph style references."""
        for node in self.xpath(self.body, "./w:p/w:pPr/w:pStyle"):
            if (parent := node.getparent()) is not None:
                parent.remove(node)

    def restyle(self) -> None:
        """Replace all paragraph styles."""
        style_id = self.find_style_id(self.args.restyle)
        if not style_id:
            self.parser.error('Cannot find style "{self.args.restyle}".')
        for node in self.xpath(self.body, "./w:p/w:pPr/w:pStyle"):
            node.attrib[self.wtag("val")] = style_id

    def randomize(self) -> None:
        """Read/Write random seed file."""
        self.rng = np.random.default_rng()
        self.seed_path = self.args.input.with_suffix(".seed")

        if not self.args.one_time_seed:
            if self.load_rng():
                return

        self.save_rng()

    def load_rng(self) -> bool:
        """Try to load the saved RNG state."""
        try:
            with self.seed_path.open("rb") as fobj:
                loaded = pickle.load(fobj)  # noqa: S301
                if not isinstance(loaded, np.random.Generator):
                    print(f"Incompatible {self.seed_path}, regenerating")
                    raise TypeError
            print(f"Random state loaded from {self.seed_path}")

            self.rng = loaded
        except (FileNotFoundError, TypeError, pickle.UnpicklingError):
            return False
        else:
            return True

    def save_rng(self) -> None:
        """Save RNG state."""
        print(f"Saving random state to {self.seed_path}")
        with self.seed_path.open("wb") as fobj:
            pickle.dump(self.rng, fobj)

    def write_order(self, order: list[Paragraph], infix: str) -> None:
        """Replace paragraphs with new order, write a file."""
        for pnode in list(self.xpath(self.body, "./w:p")):
            self.body.remove(pnode)
        self.body.extend(p.pnode for p in order)

        doc_path = self.args.input.with_stem(f"{self.args.stem}-{infix}")
        map_path = doc_path.with_suffix(".sortmap")
        txt_path = doc_path.with_suffix(".sorttxt")
        print(f"Writing {doc_path.name} / {map_path.suffix} / {txt_path.suffix}")
        self.write(doc_path)
        map_path.write_text("\n".join(
            str(p.index)
            for p in order
        ))
        txt_path.write_text("\n".join(
            p.text
            for p in order
        ))

    def make_rerunner(self) -> None:
        """Create rerunner script."""
        if not self.args.make_rerunner:
            return

        rerunner = self.args.input.with_name(self.args.input.name + ".rerun")
        print(f"Writing {rerunner}")
        write_runner(rerunner, self.parser, self.args)


if __name__ == "__main__":
    DocxShuffle().main()

# /// script
# dependencies = ["numpy", "lxml", "lxml-stubs"]
#
# [tool.ty.environment]
# root = ["."]
# ///
