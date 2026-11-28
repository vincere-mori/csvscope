const links = Array.from(document.querySelectorAll("#comparisons a"));
const panels = links.map(link => document.querySelector(link.hash));

function selectComparison(selected) {
  for (const [index, link] of links.entries()) {
    const active = link === selected;
    panels[index].hidden = !active;
    if (active) {
      link.setAttribute("aria-current", "true");
    } else {
      link.removeAttribute("aria-current");
    }
  }
}

for (const [index, link] of links.entries()) {
  link.addEventListener("click", event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    selectComparison(link);
  });

  const panel = panels[index];
  const filters = panel.querySelector(".filters");
  if (!filters) continue;

  const rows = Array.from(panel.querySelectorAll("tbody tr"), row => ({
    row,
    text: row.textContent.toLocaleLowerCase(),
  }));
  const search = filters.querySelector("input");
  const kind = filters.querySelector("select");
  const shown = panel.querySelector(".shown");
  const empty = panel.querySelector(".no-match");

  const update = () => {
    const term = search.value.trim().toLocaleLowerCase();
    let count = 0;
    for (const { row, text } of rows) {
      row.hidden = (kind.value && row.dataset.kind !== kind.value) || !text.includes(term);
      count += Number(!row.hidden);
    }
    const total = Number(shown.dataset.total).toLocaleString();
    const saved = Number(shown.dataset.saved).toLocaleString();
    shown.textContent = search.value || kind.value
      ? `${count.toLocaleString()} of ${saved} examples match (${total} total differences)`
      : `${saved} of ${total} differences shown`;
    empty.hidden = count > 0;
  };

  search.addEventListener("input", update);
  kind.addEventListener("change", update);
  filters.hidden = false;
}

const fromLink = links.find(link => link.hash === window.location.hash);
const firstWithExamples = links.find((_, index) => panels[index].querySelector("table"));
selectComparison(fromLink || firstWithExamples || links[0]);
