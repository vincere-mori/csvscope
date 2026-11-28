import json
from pathlib import Path

from csvscope.cli import main
from csvscope.compare import Pair, inspect, keyed, positional
from csvscope.readers import Column, Reader

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "orders.csv"


def test_sample_exposes_leading_zero_and_null_conversion():
    report = inspect(EXAMPLE, keys=("order_id",), limit=20)
    source, pandas, duckdb = report["readers"]
    assert [reader["records"] for reader in (source, pandas, duckdb)] == [4, 4, 4]
    assert all(not reader["error"] for reader in report["readers"])

    _, source_pandas, _ = report["comparisons"]
    assert any(item["left"] == '"01001"' and item["right"] == "1001"
               for item in source_pandas["examples"])
    assert any(item["left"] == '"NA"' and item["right"] == "null"
               for item in source_pandas["examples"])


def test_limits_samples_without_changing_counts():
    baseline = inspect(EXAMPLE)
    limited = inspect(EXAMPLE, limit=0)
    for original, pair in zip(baseline["comparisons"], limited["comparisons"]):
        assert original["counts"] == pair["counts"]
        assert pair["examples"] == []


def test_headerless_bom_and_multiline_fields(tmp_path):
    path = tmp_path / "no header.tsv"
    path.write_text('alpha\t"line one\nline two"\nbeta\tend\n', encoding="utf-8-sig")
    report = inspect(path, delimiter="\t", header=False)
    for reader in report["readers"]:
        assert reader["error"] is None
        assert reader["records"] == 2
        assert [column["name"] for column in reader["columns"]] == ["column_1", "column_2"]
    assert all(not pair["counts"].get("Rows") for pair in report["comparisons"])


def test_literal_path_with_bracket(tmp_path):
    path = tmp_path / "orders[1].csv"
    path.write_bytes(EXAMPLE.read_bytes())
    (tmp_path / "orders1.csv").write_text("x\nother\n", encoding="utf-8")
    report = inspect(path)
    assert [reader["records"] for reader in report["readers"]] == [4, 4, 4]


def test_duplicate_key_is_incomplete(tmp_path, capsys):
    path = tmp_path / "duplicates.csv"
    path.write_text("id,value\na,1\na,2\n", encoding="utf-8")
    assert main([str(path), "--key", "id", "--format", "json"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert all(reader["key_error"] for reader in report["readers"])
    assert all(not pair["counts"].get("Values") for pair in report["comparisons"])


def test_diff_and_read_error_exit_codes(tmp_path, capsys):
    assert main([str(EXAMPLE), "--fail-on-diff"]) == 1
    assert "01001" in capsys.readouterr().out
    empty = tmp_path / "empty.csv"
    empty.touch()
    assert main([str(empty)]) == 2
    assert "read failed" in capsys.readouterr().out


def test_delimiter_override_keeps_single_column_records():
    report = inspect(EXAMPLE.with_name("dialect.csv"), delimiter=",")
    assert [reader["records"] for reader in report["readers"]] == [2, 2, 2]
    assert [len(reader["columns"]) for reader in report["readers"]] == [1, 1, 1]


def test_html_escapes_csv_content(tmp_path):
    path = tmp_path / "markup.csv"
    path.write_text("id,<b>status</b>\na,NA\nb,paid\n", encoding="utf-8")
    output = tmp_path / "report.html"
    assert main([str(path), "--html", str(output)]) == 0
    document = output.read_text(encoding="utf-8")
    assert "<b>status</b>" not in document
    assert "&lt;b&gt;status&lt;/b&gt;" in document
    assert 'id="findings"' in document


def test_positional_skips_shift_and_keyed_compares_surviving_rows():
    def readers():
        fields = [Column("id", "str", "text"), Column("value", "str", "text")]
        return [
            Reader("pandas", columns=fields, rows=[("a", "10"), ("b", "20"), ("c", "30")]),
            Reader("DuckDB", columns=fields, rows=[("b", "21"), ("c", "30")]),
        ]

    left, right = readers()
    pair = Pair(left, right, 8)
    positional([left, right], [(0, 1, pair)])
    assert (left.count, right.count) == (3, 2)
    assert pair.skipped
    assert not pair.counts.get("Values")

    left, right = readers()
    pair = Pair(left, right, 8)
    keyed([left, right], [(0, 1, pair)], ("id",))
    assert pair.counts == {"Values": 1, "Keys": 1}
    assert pair.examples["Values"][0]["location"] == '"b" / value'
