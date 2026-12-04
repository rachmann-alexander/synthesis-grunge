"""Page layout shared by synthesis_matrix.html and screening.html.

Modelled on the static book webpage template by leo-aa88
(https://github.com/leo-aa88/static-book-webpage-template, MIT): title header, a sidebar with
theme toggle, font size and table of contents, the content on the right. Differences: all chapters
stay visible, headings are numbered, the TOC links jump to every section, and the file needs no
external resources (no Bootstrap, no web fonts), so it also works offline.
"""

from __future__ import annotations

import html


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""))


class Book:
    """Collects numbered headings and content; renders the TOC from the headings."""

    def __init__(self) -> None:
        self.toc: list[tuple[int, str, str, str]] = []  # (level, id, number, title)
        self.parts: list[str] = []
        self._counters = [0, 0, 0]

    def heading(self, level: int, anchor: str, title: str, toc: bool = True) -> str:
        """level 1 = chapter, 2 = section, 3 = subsection. Returns the heading HTML."""
        self._counters[level - 1] += 1
        for i in range(level, len(self._counters)):
            self._counters[i] = 0
        number = ".".join(str(n) for n in self._counters[:level])
        if toc:
            self.toc.append((level, anchor, number, title))
        tag = f"h{level + 1}"
        return (f'<{tag} id="{esc(anchor)}" class="lvl{level}"><span class="num">{number}</span> {esc(title)}'
                f'<a class="anchor" href="#{esc(anchor)}" title="Link to this section">¶</a></{tag}>')

    def add(self, *chunks: str) -> None:
        self.parts.extend(chunks)

    def toc_html(self) -> str:
        out, open_levels = [], 0
        for level, anchor, number, title in self.toc:
            while open_levels < level:
                out.append("<ol>")
                open_levels += 1
            while open_levels > level:
                out.append("</li></ol>")
                open_levels -= 1
            if out and out[-1] not in ("<ol>",):
                out.append("</li>")
            out.append(f'<li><a href="#{esc(anchor)}" data-target="{esc(anchor)}">'
                       f'<span class="num">{number}</span> {esc(title)}</a>')
        while open_levels > 0:
            out.append("</li></ol>")
            open_levels -= 1
        return "".join(out)

    def render(self, title: str, subtitle_html: str, extra_css: str = "", script: str = "") -> str:
        return (PAGE.replace("__TITLE__", esc(title)).replace("__SUBTITLE__", subtitle_html)
                .replace("__TOC__", self.toc_html()).replace("__CONTENT__", "".join(self.parts))
                .replace("__EXTRA_CSS__", extra_css).replace("__SCRIPT__", script))


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root {
    --bg: #ffffff; --paper: #f7f6f2; --fg: #1d1d1b; --muted: #6b6b66; --line: #e3e2dc; --strong-line: #1d1d1b;
    --head: #f1f0eb; --hit: #e8f0ea; --hit-strong: #cfe3d4; --accent: #2f6b45; --warn: #a3521b; --warn-bg: #fbeee4;
    --phase: #cfe0f3; --phase-head: #f6c343; --box: #ffffff; --rem: #6b6b66;
    --size: 15px;
  }
  body.dark-theme {
    --bg: #1b1b1a; --paper: #232321; --fg: #ecebe6; --muted: #a2a19b; --line: #3a3a36; --strong-line: #cfcec8;
    --head: #2a2a27; --hit: #1f2d23; --hit-strong: #2a3f30; --accent: #7cc795; --warn: #f0a46b; --warn-bg: #3a2a1d;
    --phase: #2c3e52; --phase-head: #8a6d1d; --box: #232321; --rem: #a2a19b;
  }
  * { box-sizing: border-box; }
  html { scroll-behavior: smooth; scroll-padding-top: 16px; }
  body { margin: 0; background: var(--bg); color: var(--fg);
         font: var(--size)/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }
  .container { max-width: 1500px; margin: 0 auto; padding: 32px 28px 80px; }
  header.book { margin-bottom: 26px; }
  header.book h1 { font-size: 2.1em; font-weight: 300; margin: 0 0 6px; line-height: 1.2; }
  header.book .lead { color: var(--muted); font-size: .95em; }
  header.book .lead b { color: var(--fg); font-weight: 600; }
  .row { display: grid; grid-template-columns: 290px minmax(0, 1fr); gap: 36px; align-items: start; }
  aside.nav { position: sticky; top: 16px; max-height: calc(100vh - 32px); overflow: auto; font-size: .9em;
              border-right: 1px solid var(--line); padding-right: 18px; }
  .controls { display: flex; gap: 8px; margin-bottom: 18px; }
  .controls button, .controls select { font: inherit; font-size: .92em; color: var(--fg); background: var(--paper);
              border: 1px solid var(--line); border-radius: 6px; padding: 5px 10px; cursor: pointer; }
  .controls button { flex: 1; }
  aside.nav h3 { font-size: .8em; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); margin: 0 0 8px; }
  aside.nav ol { list-style: none; margin: 0; padding: 0; }
  aside.nav ol ol { padding-left: 14px; }
  aside.nav a { display: block; color: var(--fg); text-decoration: none; padding: 3px 8px; border-radius: 5px;
                border-left: 2px solid transparent; }
  aside.nav a:hover { background: var(--paper); }
  aside.nav a.active { border-left-color: var(--accent); background: var(--paper); color: var(--accent); }
  aside.nav > ol > li > a { font-weight: 600; margin-top: 6px; }
  aside.nav .num { color: var(--muted); margin-right: 4px; font-variant-numeric: tabular-nums; }
  .book-content { min-width: 0; }
  .book-content h2, .book-content h3, .book-content h4 { position: relative; scroll-margin-top: 16px; }
  .book-content h2.lvl1 { font-size: 1.6em; font-weight: 400; margin: 46px 0 14px; padding-top: 22px;
                          border-top: 2px solid var(--line); }
  .book-content > h2.lvl1:first-child { margin-top: 0; padding-top: 0; border-top: 0; }
  .book-content h3.lvl2 { font-size: 1.22em; margin: 34px 0 10px; }
  .book-content h4.lvl3 { font-size: 1.05em; margin: 26px 0 8px; }
  .book-content .num { color: var(--muted); font-weight: 400; margin-right: 6px; font-variant-numeric: tabular-nums; }
  .anchor { visibility: hidden; margin-left: 8px; color: var(--muted); text-decoration: none; font-weight: 400; }
  h2:hover .anchor, h3:hover .anchor, h4:hover .anchor { visibility: visible; }
  .book-content p { margin: 6px 0 10px; }
  code { font: .82em ui-monospace, Menlo, Consolas, monospace; background: var(--head); padding: 0 4px; border-radius: 3px; }
  a { color: var(--accent); }
  .hint, .note { color: var(--muted); font-size: .88em; }
  .ok { color: var(--accent); }
  .alert { border: 1px solid var(--warn); background: var(--warn-bg); padding: 9px 13px; margin: 10px 0;
           border-radius: 6px; max-width: 1000px; font-size: .92em; }
  .alert b { color: var(--warn); }
  .alert ul { margin: 4px 0 0; padding-left: 18px; }
  .flash { animation: flash 1.6s ease-out; }
  @keyframes flash { from { background: var(--hit-strong); } to { background: transparent; } }
  @media (max-width: 900px) {
    .row { grid-template-columns: 1fr; }
    aside.nav { position: static; max-height: none; border-right: 0; border-bottom: 1px solid var(--line);
                padding: 0 0 16px; }
  }
  @media print {
    aside.nav { display: none; } .row { grid-template-columns: 1fr; }
  }
__EXTRA_CSS__
</style>
</head>
<body>
<div class="container">
  <header class="book">
    <h1>__TITLE__</h1>
    <div class="lead">__SUBTITLE__</div>
  </header>
  <div class="row">
    <aside class="nav">
      <div class="controls">
        <button id="toggleTheme" type="button">Toggle theme</button>
        <select id="fontSize" title="Font size">
          <option value="13px">Small</option>
          <option value="15px" selected>Medium</option>
          <option value="17px">Large</option>
        </select>
      </div>
      <h3>Contents</h3>
      <nav id="toc">__TOC__</nav>
    </aside>
    <section class="book-content" id="content">
__CONTENT__
    </section>
  </div>
</div>
<script>
// Theme and font size: preferences are remembered per browser if storage is available.
(function () {
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} },
  };
  const dark = store.get('sg-theme') ? store.get('sg-theme') === 'dark'
             : window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  if (dark) document.body.classList.add('dark-theme');
  document.getElementById('toggleTheme').addEventListener('click', () => {
    const on = document.body.classList.toggle('dark-theme');
    store.set('sg-theme', on ? 'dark' : 'light');
  });
  const size = document.getElementById('fontSize');
  const saved = store.get('sg-size');
  if (saved) size.value = saved;
  const apply = () => { document.documentElement.style.setProperty('--size', size.value); store.set('sg-size', size.value); };
  size.addEventListener('change', apply);
  apply();

  // Highlight the section currently in view in the table of contents.
  const links = Array.from(document.querySelectorAll('#toc a'));
  const targets = links.map(a => document.getElementById(a.dataset.target)).filter(Boolean);
  function spy() {
    let current = targets[0];
    for (const t of targets) { if (t.getBoundingClientRect().top < 120) current = t; else break; }
    links.forEach(a => a.classList.toggle('active', current && a.dataset.target === current.id));
  }
  window.addEventListener('scroll', spy, {passive: true});
  spy();
})();
__SCRIPT__
</script>
</body>
</html>
"""
