// Everything that comes back from /crawl is text from somebody else's web
// page, so it only ever goes into the DOM via textContent - never innerHTML.

const $ = (id) => document.getElementById(id);

const STATUS_STYLE = {
  ok: "ok",
  blocked: "warn",
  timeout: "warn",
  http_error: "bad",
  error: "bad",
  rejected: "bad",
};

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

async function crawl(url) {
  $("error").hidden = true;
  $("result").hidden = true;
  $("loading").hidden = false;
  $("go").disabled = true;

  // keep the URL in the address bar so results can be shared/reloaded
  history.replaceState(null, "", "?url=" + encodeURIComponent(url));

  try {
    const res = await fetch("/crawl?url=" + encodeURIComponent(url));
    if (!res.ok) throw new Error("Server returned " + res.status);
    render(await res.json());
  } catch (e) {
    $("error").textContent = "Request failed: " + e.message;
    $("error").hidden = false;
  } finally {
    $("loading").hidden = true;
    $("go").disabled = false;
  }
}

function render(d) {
  const m = d.metadata || {};
  const c = d.classification || {};

  const st = $("status");
  st.textContent = d.status;
  st.className = "badge " + (STATUS_STYLE[d.status] || "bad");

  $("pagetype").textContent = c.page_type
    ? `${c.page_type.replace("_", " ")} · ${Math.round(c.confidence * 100)}%`
    : "";
  $("pagetype").hidden = !c.page_type;

  const t = [];
  if (d.http_status) t.push("HTTP " + d.http_status);
  if (d.total_ms != null) t.push(d.total_ms + " ms");
  $("timing").textContent = t.join(" · ");

  $("title").textContent =
    m.title || (d.status === "ok" ? "(no title)" : "Page content not available");
  const link = $("finalurl");
  const shown = d.final_url || d.url;
  link.textContent = shown;
  // only link out to http(s), just in case
  link.href = /^https?:\/\//i.test(shown) ? shown : "#";
  $("desc").textContent = m.description || "";
  $("desc").hidden = !m.description;

  const note = d.note || d.error;
  $("note").textContent = note || "";
  $("note").hidden = !note;

  const cats = $("categories");
  clear(cats);
  (c.categories || []).forEach((name) => cats.appendChild(el("span", name, "badge cat")));

  // topics with relative score bars
  const tl = $("topics");
  clear(tl);
  (d.topics || []).forEach((tp) => {
    const li = el("li");
    li.appendChild(el("span", tp.topic));
    const bar = el("div", null, "bar");
    const fill = el("span");
    fill.style.width = Math.max(4, Math.round(tp.score * 100)) + "%";
    bar.appendChild(fill);
    li.appendChild(bar);
    tl.appendChild(li);
  });
  $("notopics").hidden = (d.topics || []).length > 0;

  const sl = $("signals");
  clear(sl);
  (c.signals || []).forEach((s) => sl.appendChild(el("li", s)));
  if (!(c.signals || []).length) sl.appendChild(el("li", "no strong signals"));

  const stats = $("stats");
  clear(stats);
  const statRows = [
    ["Words", m.word_count],
    ["Internal links", m.links && m.links.internal],
    ["External links", m.links && m.links.external],
    ["Images", m.images],
    ["Fetch time", d.fetch_ms != null ? d.fetch_ms + " ms" : null],
    ["Redirects", d.redirects ? d.redirects.length : 0],
  ];
  statRows.forEach(([k, v]) => {
    if (v === undefined || v === null) return;
    stats.appendChild(el("dt", k));
    stats.appendChild(el("dd", String(v)));
  });

  // metadata table: only show fields that have a value
  const table = $("meta");
  clear(table);
  const og = m.open_graph || {};
  const tw = m.twitter || {};
  const rows = [
    ["Canonical", m.canonical],
    ["Language", m.language],
    ["Author", m.author],
    ["Published", m.published],
    ["Robots", m.robots],
    ["Keywords", m.keywords],
    ["Schema.org types", (m.schema_types || []).join(", ")],
    ...Object.entries(og).map(([k, v]) => ["og:" + k, v]),
    ...Object.entries(tw).map(([k, v]) => ["twitter:" + k, v]),
  ];
  let any = false;
  rows.forEach(([k, v]) => {
    if (!v) return;
    any = true;
    const tr = el("tr");
    tr.appendChild(el("th", k));
    tr.appendChild(el("td", v));
    table.appendChild(tr);
  });
  if (!any) {
    const tr = el("tr");
    tr.appendChild(el("td", "No metadata (page wasn't fetched or had none).", "muted"));
    table.appendChild(tr);
  }

  const hd = $("headings");
  clear(hd);
  const h = m.headings || {};
  let hasH = false;
  ["h1", "h2", "h3"].forEach((lvl) => {
    const list = h[lvl] || [];
    if (!list.length) return;
    hasH = true;
    const g = el("div", null, "hgroup");
    g.appendChild(el("b", lvl.toUpperCase() + " (" + list.length + ")"));
    const ul = el("ul");
    list.slice(0, 8).forEach((x) => ul.appendChild(el("li", x)));
    if (list.length > 8) ul.appendChild(el("li", "…and " + (list.length - 8) + " more", "muted"));
    g.appendChild(ul);
    hd.appendChild(g);
  });
  if (!hasH) hd.appendChild(el("p", "No headings.", "muted"));

  $("body").textContent = m.body || "(empty)";
  $("raw").textContent = JSON.stringify(d, null, 2);

  $("result").hidden = false;
}

$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  const url = $("url").value.trim();
  if (url) crawl(url);
});

document.querySelectorAll(".chip").forEach((b) =>
  b.addEventListener("click", () => {
    $("url").value = b.dataset.url;
    crawl(b.dataset.url);
  })
);

$("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("raw").textContent);
    $("copy").textContent = "Copied";
    setTimeout(() => ($("copy").textContent = "Copy"), 1500);
  } catch (_) { /* clipboard blocked, ignore */ }
});

// support /?url=... links
const initial = new URLSearchParams(location.search).get("url");
if (initial) {
  $("url").value = initial;
  crawl(initial);
}
