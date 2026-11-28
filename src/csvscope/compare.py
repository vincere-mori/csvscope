import json
from collections import Counter
from contextlib import ExitStack
from dataclasses import asdict, dataclass, field
from itertools import zip_longest
from pathlib import Path

from csvscope.readers import Reader, read_duckdb, read_pandas, read_source


def show(value):
    if value is None:
        return "null"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


@dataclass
class Pair:
    left: Reader
    right: Reader
    limit: int
    counts: Counter = field(default_factory=Counter)
    examples: dict = field(default_factory=lambda: {"Values": []})
    skipped: str | None = None

    def add(self, kind, location, left, right, detail):
        self.counts[kind] += 1
        samples = self.examples.setdefault(kind, [])
        if len(samples) < self.limit:
            samples.append(dict(kind=kind, location=str(location), left=left,
                                right=right, detail=detail))

    def schema(self):
        left_names = Counter(column.name for column in self.left.columns)
        right_names = Counter(column.name for column in self.right.columns)
        left_columns = {column.name: column for column in self.left.columns}
        right_columns = {column.name: column for column in self.right.columns}

        if self.left.count != self.right.count:
            self.add("Rows", "Record count", str(self.left.count), str(self.right.count),
                     "Different record counts")
        for name in dict.fromkeys([*left_names, *right_names]):
            if left_names[name] != right_names[name]:
                self.add("Columns", name, str(left_names[name]), str(right_names[name]),
                         "Header occurrences")
            elif self.left.name != "CSV" and left_names[name] == 1:
                left = left_columns[name]
                right = right_columns[name]
                if left.family != right.family:
                    self.add("Types", name, left.dtype, right.dtype, "Different inferred types")

        shared = {name for name in left_names if left_names[name] == right_names[name] == 1}
        left_order = [name for name in left_names if name in shared]
        right_order = [name for name in right_names if name in shared]
        if left_order != right_order:
            self.add("Columns", "Column order", ", ".join(left_order), ", ".join(right_order),
                     "Shared columns occur in a different order")

    def report(self):
        return {
            "left": self.left.name,
            "right": self.right.name,
            "counts": dict(self.counts),
            "examples": [item for group in self.examples.values() for item in group],
            "skipped": self.skipped,
        }


def column_pairs(left, right):
    left_names = Counter(column.name for column in left.columns)
    right_names = Counter(column.name for column in right.columns)
    right_index = {column.name: index for index, column in enumerate(right.columns)}
    return [(column.name, index, right_index[column.name])
            for index, column in enumerate(left.columns)
            if left_names[column.name] == right_names[column.name] == 1]


def record_differences(pair, columns, record, left_row, right_row):
    if left_row is None or right_row is None:
        return

    raw = pair.left.name == "CSV"
    changes = 0
    samples = pair.examples["Values"]
    for column, left_index, right_index in columns:
        left = left_row[left_index]
        right = right_row[right_index]
        if raw:
            if right is None:
                detail = "Text became null"
            elif left != str(right):
                detail = "Text changed on import"
            else:
                continue
        elif left != right or ((type(left) is bool) != (type(right) is bool)):
            detail = "Readers returned different values"
        else:
            continue

        changes += 1
        if len(samples) < pair.limit:
            samples.append(dict(kind="Values", location=f"{record} / {column}",
                                left=show(left), right=show(right), detail=detail))

    if changes:
        pair.counts["Values"] += changes


def positional(readers, pairs):
    indexes = [(i, j, pair, column_pairs(pair.left, pair.right)) for i, j, pair in pairs]
    for record, rows in enumerate(zip_longest(*(reader.scan() for reader in readers)), 1):
        for i, j, pair, columns in indexes:
            if columns:
                record_differences(pair, columns, record, rows[i], rows[j])

    for _, _, pair in pairs:
        if pair.left.count != pair.right.count:
            pair.skipped = "Record counts differ. Use --key to compare matching records."
            pair.counts.pop("Values", None)
            pair.examples.pop("Values", None)


def keyed_records(reader, keys):
    index = {column.name: i for i, column in enumerate(reader.columns)}
    names = Counter(column.name for column in reader.columns)
    records = {}
    unavailable = [key for key in keys if names[key] != 1]
    if unavailable and reader.error is None:
        reader.key_error = "Expected one column for each key: " + ", ".join(unavailable)
    positions = [index[key] for key in keys if key in index]

    for number, row in enumerate(reader.scan(), 1):
        if reader.key_error is not None:
            continue
        if row is None:
            reader.key_error = f"Record {number} has the wrong width for key alignment."
            continue
        values = tuple(row[position] for position in positions)
        if any(value is None or value == "" for value in values):
            reader.key_error = f"Record {number} has an empty key."
            continue
        key = tuple(str(value) for value in values)
        if key in records:
            reader.key_error = f"Record {number} repeats key {key_label(key)}."
            continue
        records[key] = row
    return records


def key_label(key):
    return show(key[0]) if len(key) == 1 else json.dumps(key, ensure_ascii=False)


def keyed(readers, pairs, keys):
    indexes = [keyed_records(reader, keys) for reader in readers]
    for i, j, pair in pairs:
        if pair.left.error or pair.right.error or pair.left.key_error or pair.right.key_error:
            pair.skipped = "Key alignment is unavailable for this pair."
            continue
        left, right = indexes[i], indexes[j]
        columns = column_pairs(pair.left, pair.right)
        for key, row in left.items():
            if key in right:
                record_differences(pair, columns, key_label(key), row, right[key])
            else:
                pair.add("Keys", key_label(key), "present", "absent", "Record only on the left")
        for key in right:
            if key not in left:
                pair.add("Keys", key_label(key), "absent", "present", "Record only on the right")


def inspect(path: Path, *, delimiter=None, header=True, keys=(), limit=12):
    with ExitStack() as stack:
        readers = [
            read_source(path, delimiter, header, stack),
            read_pandas(path, delimiter, header),
            read_duckdb(path, delimiter, header, stack),
        ]
        pairs = [(i, j, Pair(readers[i], readers[j], limit)) for i, j in ((1, 2), (0, 1), (0, 2))]
        if keys:
            keyed(readers, pairs, keys)
        else:
            positional(readers, pairs)

    for _, _, pair in pairs:
        if pair.left.error or pair.right.error:
            pair.counts.clear()
            pair.examples.clear()
            pair.skipped = "Comparison unavailable because a reader failed."
        else:
            pair.schema()

    return {
        "report_version": 1,
        "file": path.name,
        "alignment": {"mode": "key" if keys else "position", "keys": list(keys)},
        "delimiter": delimiter,
        "header": header,
        "readers": [
            {"name": reader.name, "version": reader.version, "columns": [
                asdict(column) for column in reader.columns
            ], "records": None if reader.error else reader.count, "ragged": reader.ragged,
             "error": reader.error, "key_error": reader.key_error, "notes": reader.notes}
            for reader in readers
        ],
        "comparisons": [pair.report() for _, _, pair in pairs],
    }


def totals(report):
    counts = Counter()
    for comparison in report["comparisons"]:
        counts.update(comparison["counts"])
    ragged = sum(reader["ragged"] for reader in report["readers"])
    if ragged:
        counts["Malformed records"] = ragged
    return dict(counts)


def has_errors(report):
    return any(reader["error"] or reader["key_error"] for reader in report["readers"])
