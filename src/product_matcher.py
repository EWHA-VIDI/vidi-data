"""댓글 단위 제품·브랜드·라인 매칭. 원문은 결과에 복사하지 않는다."""

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq


def normalize(text):
    return re.sub(r"[\s·-]+", "", text.lower())


class Matcher:
    def __init__(self, products):
        self.names = defaultdict(set)
        self.brands = defaultdict(set)
        self.lines = defaultdict(set)
        for p in products:
            if p["status"] not in {"active", "unknown", "discontinued"}:
                continue
            b, pid = p["brand_id"], p["product_id"]
            self.brands[normalize(p["brand"])].add((b, False))
            for a in p["brand_aliases"]:
                self.brands[normalize(a["text"])].add((b, a["needs_context"]))
            if p["line"]:
                self.lines[normalize(p["line"])].add((b, p["line"]))
            self.names[normalize(p["product_name"])].add(
                (b, pid, p["name_needs_brand"])
            )
            aliases = {normalize(a["text"]): a["needs_brand"] for a in p["aliases"]}
            for renewal in p["renewal_names"]:
                aliases.setdefault(normalize(renewal), False)
            for word, required in aliases.items():
                self.names[word].add((b, pid, required))

    def match(self, text):
        text = normalize(text)
        spans = []
        for kind, index in enumerate((self.names, self.lines, self.brands)):
            for word, values in index.items():
                if not word:
                    continue
                start = text.find(word)
                while start >= 0:
                    spans.append((-len(word), kind, start, values))
                    start = text.find(word, start + 1)
        # 제품명과 라인에 겹치는 짧은 표기는 중복 집계하지 않는다.
        context = {v[0] for _, kind, _, values in spans if kind != 2 for v in values}
        brands = {
            b
            for _, kind, _, values in spans
            if kind == 2
            for b, required in values
            if not required or b in context
        }
        products, lines, mentioned, covered = set(), set(), set(), set()
        for length, kind, start, values in sorted(spans, key=lambda hit: hit[:3]):
            positions = range(start, start - length)
            if not covered.isdisjoint(positions):
                continue
            if kind == 0:
                valid = {
                    (b, pid, None)
                    for b, pid, required in values
                    if not required or b in brands
                }
                if not valid:
                    continue
                products.update(valid)
            elif kind == 1:
                valid = {
                    (b, None, line)
                    for b, line in values
                    if b in brands or len(values) == 1
                }
                if not valid:
                    continue
                lines.update(valid)
            else:
                valid = {b for b, _ in values if b in brands}
                if not valid:
                    continue
                mentioned.update(valid)
            covered.update(positions)
        found = {b for b, _, _ in products}
        lines = {row for row in lines if row[0] not in found}
        found.update(b for b, _, _ in lines)
        return (
            sorted(products)
            + sorted(lines)
            + [(b, None, None) for b in sorted(mentioned - found)]
        )


def convert(source, target, matcher):
    schema = pa.schema(
        [
            (name, pa.string())
            for name in ("comment_id", "brand_id", "product_id", "line")
        ]
    )
    source = pq.ParquetFile(source)
    with (
        Path(target).open("xb") as stream,
        pq.ParquetWriter(stream, schema, compression="zstd") as writer,
    ):
        for batch in source.iter_batches(
            batch_size=4096, columns=["comment_id", "text"]
        ):
            rows = []
            for comment in batch.to_pylist():
                for hit in matcher.match(comment["text"]) or [(None, None, None)]:
                    rows.append(dict(zip(schema.names, (comment["comment_id"], *hit))))
            writer.write_table(pa.Table.from_pylist(rows, schema=schema))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("comments")
    parser.add_argument("output")
    args = parser.parse_args()
    dictionary = Path(__file__).resolve().parents[1] / "resources/product_dict.json"
    convert(
        args.comments,
        args.output,
        Matcher(json.loads(dictionary.read_text(encoding="utf-8"))),
    )
