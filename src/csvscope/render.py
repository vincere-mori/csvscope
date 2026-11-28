from difflib import SequenceMatcher
from html import escape
from importlib.resources import files

from csvscope.compare import has_errors, totals


def alignment(report):
    keys = report["alignment"]["keys"]
    return "Key: " + ", ".join(keys) if keys else "Record position"


def reader_notes(reader):
    notes = [*reader["notes"]]
    if reader["ragged"]:
        notes.append(f"{reader['ragged']:,} records have a different width from the header.")
    return [note for note in [reader["error"], reader["key_error"], *notes] if note]


def render_text(report):
    lines = [f"{report['file']}  [{alignment(report)}]"]
    for reader in report["readers"]:
        title = " ".join(filter(None, [reader["name"], reader["version"]]))
        records = reader["records"]
        columns = len(reader["columns"])
        summary = "read failed" if records is None else f"{records:,} records, {columns:,} columns"
        lines.append(f"  {title}: {summary}")
        lines.extend(f"    {note}" for note in reader_notes(reader))

    for pair in report["comparisons"]:
        counts = ", ".join(f"{count:,} {kind.lower()}" for kind, count in pair["counts"].items())
        lines.append(f"\n{pair['left']} / {pair['right']}: {counts or pair['skipped'] or 'agree'}")
        if counts and pair["skipped"]:
            lines.append(f"  {pair['skipped']}")
        for item in pair["examples"]:
            location = compact(item["location"], 64)
            left, right = (compact(item[side], 80) for side in ("left", "right"))
            lines.append(f"  {item['kind']:<8} {location}: {left}  >>  {right}")
        hidden = sum(pair["counts"].values()) - len(pair["examples"])
        if hidden:
            lines.append(f"  {hidden:,} more findings (raise --limit to show them)")

    return "\n".join("".join(terminal_char(ch) for ch in line) for line in lines)


def terminal_char(ch):
    if ch == "\n" or ch.isprintable():
        return ch
    return ch.encode("unicode_escape").decode("ascii")


def compact(value, width):
    value = "".join(terminal_char(ch) if ch != "\n" else r"\n" for ch in value)
    return value if len(value) <= width else value[:width - 3] + "..."


def render_html(report):
    assets = files("csvscope")
    styles = assets.joinpath("report.css").read_text(encoding="utf-8")
    script = assets.joinpath("report.js").read_text(encoding="utf-8")
    filename = escape(report["file"])
    total = sum(totals(report).values())
    delimiter = report["delimiter"]
    if delimiter is None:
        dialect = "comma / auto"
    else:
        dialect = "tab" if delimiter == "\t" else repr(delimiter)
    header = "" if report["header"] else '<span class="setting">Headerless</span>'
    summary = "Incomplete" if has_errors(report) else f"{total:,} differences"

    notes = "".join(
        f"<li><strong>{escape(reader['name'])}</strong> {escape(note)}</li>"
        for reader in report["readers"] for note in reader_notes(reader)
    )
    notes = f'<ul class="notices">{notes}</ul>' if notes else ""
    navigation = "".join(
        f'<a href="#comparison-{i}">{escape(pair["left"])} / {escape(pair["right"])}'
        f'<span>{sum(pair["counts"].values()):,}</span></a>'
        for i, pair in enumerate(report["comparisons"])
    )
    readers = "".join(reader_summary(reader) for reader in report["readers"])
    panels = "".join(comparison_panel(pair, i) for i, pair in enumerate(report["comparisons"]))

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta http-equiv="Content-Security-Policy"
    content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
  <title>{filename} | csvscope</title>
  <style>{styles}</style>
</head>
<body>
  <div class="report">
    <header class="titlebar">
      <div class="title"><span class="brand">csvscope</span><h1>{filename}</h1></div>
      <span class="status">{summary}</span>
    </header>
    <div class="workspace">
      <aside class="sidebar">
        <nav aria-labelledby="comparison-label" id="comparisons">
          <h2 id="comparison-label">Comparisons</h2>
          {navigation}
        </nav>
        <section class="readers" aria-labelledby="readers-label">
          <h2 id="readers-label">Readers</h2>
          {readers}
        </section>
      </aside>
      <main id="findings">
        {notes}
        {panels}
      </main>
    </div>
    <footer class="statusbar">
      <span class="setting">{escape(alignment(report))}</span>
      <span class="setting">Delimiter: {escape(dialect)}</span>
      {header}
    </footer>
  </div>
  <script>{script}</script>
</body>
</html>
"""


def reader_summary(reader):
    count = reader["records"]
    columns = len(reader["columns"])
    outcome = "Read failed" if count is None else f"{count:,} rows / {columns:,} columns"
    fields = "".join(
        f"<li><code>{escape(column['name'])}</code><span>{escape(column['dtype'])}</span></li>"
        for column in reader["columns"]
    )
    fields = f"<ul>{fields}</ul>" if fields else '<p class="empty">No columns available.</p>'
    version = f'<small>{escape(reader["version"])}</small>' if reader["version"] else ""
    name = escape(reader["name"])
    return (f"<details><summary>{name}{version}<span>{outcome}</span></summary>"
            f"{fields}</details>")


def comparison_panel(pair, index):
    left, right = escape(pair["left"]), escape(pair["right"])
    total = sum(pair["counts"].values())
    shown = len(pair["examples"])
    skip = f'<p class="notice">{escape(pair["skipped"])}</p>' if pair["skipped"] else ""
    info = "No examples saved." if total else "No differences in this comparison."
    if pair["skipped"] and not total:
        info = ""
    findings = f'<p class="empty">{info}</p>' if info else ""
    if shown:
        options = "".join(f"<option>{escape(kind)}</option>" for kind in pair["counts"])
        rows = "".join(finding_row(item) for item in pair["examples"])
        findings = f"""
        <div class="filters" hidden>
          <label for="search-{index}">Find</label>
          <input id="search-{index}" type="search" placeholder="Row, column or value">
          <label for="kind-{index}" class="sr-only">Check</label>
          <select id="kind-{index}"><option value="">All checks</option>{options}</select>
        </div>
        <div class="table-scroll" tabindex="0" role="region" aria-label="Differences">
          <table>
            <thead><tr>
              <th scope="col">Record / column</th>
              <th scope="col">Check</th>
              <th scope="col">{left}</th>
              <th scope="col">{right}</th>
            </tr></thead>
            <tbody>{rows}</tbody>
          </table>
        </div>
        <p class="empty no-match" hidden>No matches.</p>
        <p class="shown" data-saved="{shown}" data-total="{total}" role="status">
          {shown:,} of {total:,} differences shown
        </p>
        """
    return f"""
      <section class="comparison" id="comparison-{index}" aria-labelledby="heading-{index}">
        <h2 id="heading-{index}">{left} <span>/</span> {right}</h2>
        {skip}{findings}
      </section>
    """


def finding_row(item):
    kind, detail = escape(item["kind"]), escape(item["detail"])
    left, right = highlight(item["left"], item["right"])
    return (
        f'<tr data-kind="{kind}">'
        f'<td><code>{escape(item["location"])}</code></td>'
        f'<td><span title="{detail}">{kind}</span></td>'
        f'<td><code>{left}</code></td><td><code>{right}</code></td></tr>'
    )


def highlight(left, right):
    if max(len(left), len(right)) > 200:
        return f"<mark>{escape(left)}</mark>", f"<mark>{escape(right)}</mark>"

    sides = [[], []]
    for operation, i, j, k, m in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        for output, part in zip(sides, (left[i:j], right[k:m])):
            if part:
                value = escape(part)
                output.append(value if operation == "equal" else f"<mark>{value}</mark>")
    return "".join(sides[0]), "".join(sides[1])
