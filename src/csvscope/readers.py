import csv
import math
import shutil
import warnings
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterable


@dataclass(frozen=True)
class Column:
    name: str
    dtype: str
    family: str


@dataclass
class Reader:
    name: str
    version: str = ""
    columns: list[Column] = field(default_factory=list)
    rows: Iterable[tuple] = ()
    count: int = 0
    ragged: int = 0
    notes: list[str] = field(default_factory=list)
    error: str | None = None
    key_error: str | None = None
    read_errors: tuple = (OSError, ValueError, csv.Error)

    def scan(self):
        try:
            for row in self.rows:
                self.count += 1
                if len(row) != len(self.columns):
                    self.ragged += 1
                    yield None
                else:
                    yield row
        except self.read_errors as error:
            self.error = str(error)


def names_without_header(width):
    return [f"column_{index}" for index in range(1, width + 1)]


def read_source(path: Path, delimiter: str | None, header: bool, stack: ExitStack):
    source = Reader("CSV")
    try:
        file = stack.enter_context(path.open(encoding="utf-8-sig", newline=""))
        records = (row for row in csv.reader(file, delimiter=delimiter or ",", strict=True) if row)
        first = next(records, [])
    except source.read_errors as error:
        source.error = str(error)
        return source

    names = first if header else names_without_header(len(first))
    source.columns = [Column(name, "text", "text") for name in names]

    def rows():
        if first and not header:
            yield tuple(first)
        for row in records:
            yield tuple(row)

    source.rows = rows()
    return source


def read_pandas(path: Path, delimiter: str | None, header: bool):
    import pandas as pd
    from pandas.api import types

    reader = Reader("pandas", pd.__version__)
    try:
        with warnings.catch_warnings(record=True) as notices:
            warnings.simplefilter("always")
            frame = pd.read_csv(path, sep=delimiter or ",", header=0 if header else None,
                                compression=None)
        reader.notes = [str(notice.message) for notice in notices]
    except (OSError, ValueError) as error:
        reader.error = str(error)
        return reader

    if not isinstance(frame.index, pd.RangeIndex):
        reader.notes.append("pandas inferred an index. The comparison covers data columns.")
    names = list(frame.columns) if header else names_without_header(len(frame.columns))

    def family(dtype, label):
        if types.is_bool_dtype(dtype):
            return "boolean"
        if types.is_integer_dtype(dtype):
            return "integer"
        if types.is_float_dtype(dtype):
            return "number"
        if types.is_datetime64_any_dtype(dtype):
            return "timestamp"
        if types.is_object_dtype(dtype):
            inferred = types.infer_dtype(frame[label], skipna=True)
            return {"string": "text", "empty": "text", "boolean": "boolean"}.get(inferred, "object")
        if types.is_string_dtype(dtype):
            return "text"
        return str(dtype)

    reader.columns = [Column(name, str(dtype), family(dtype, label))
                      for name, (label, dtype) in zip(names, frame.dtypes.items())]

    def clean(value):
        if value is pd.NA or value is pd.NaT or isinstance(value, float) and math.isnan(value):
            return None
        return value

    def rows():
        if any(frame[label].hasnans for label in frame):
            for row in frame.itertuples(index=False, name=None):
                yield tuple(map(clean, row))
        else:
            yield from frame.itertuples(index=False, name=None)

    reader.rows = rows()
    return reader


def duck_family(dtype):
    if dtype.endswith("INT"):
        return "integer"
    if dtype in {"DOUBLE", "FLOAT"} or dtype.startswith("DECIMAL"):
        return "number"
    if dtype.startswith("TIMESTAMP"):
        return "timestamp"
    return {"VARCHAR": "text", "BOOLEAN": "boolean", "DATE": "date"}.get(dtype, dtype)


def read_duckdb(path: Path, delimiter: str | None, header: bool, stack: ExitStack):
    import duckdb

    reader = Reader("DuckDB", duckdb.__version__, read_errors=(duckdb.Error, OSError, ValueError))
    try:
        connection = stack.enter_context(duckdb.connect())
        options = {}
        if delimiter is not None:
            options["delimiter"] = delimiter
        if not header:
            options["header"] = False
        # DuckDB expands globs. A literal path keeps it from opening another file.
        source = str(path)
        if any(c in source for c in "*?["):
            directory = Path(stack.enter_context(TemporaryDirectory()))
            source = str(directory / "input.csv")
            shutil.copyfile(path, source)
        relation = connection.read_csv(source, **options)
        names = relation.columns if header else names_without_header(len(relation.columns))
        for name, dtype in zip(names, map(str, relation.types)):
            reader.columns.append(Column(name, dtype, duck_family(dtype)))
    except reader.read_errors as error:
        reader.error = str(error)
        return reader

    def rows():
        if hasattr(type(relation), "iter_rows"):
            yield from relation.iter_rows(batch_size=4096)
        else:
            while batch := relation.fetchmany(4096):
                yield from batch

    reader.rows = rows()
    return reader
