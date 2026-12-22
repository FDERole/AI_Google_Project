// Markdown and Python highlighting. All text is escaped first, so model output can never add HTML.
"use strict";

function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

const PYTHON_TOKENS = new RegExp([
  /(?<comment>#[^\n]*)/,
  /(?<string>\b[rbfu]{0,2}(?:"""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$))|\b[rbfu]{1,2}(?:"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?)|"""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$)|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?)/,
  /(?<keyword>\b(?:and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield|None|True|False)\b)/,
  /(?<number>\b\d[\d_]*(?:\.\d+)?(?:e[+-]?\d+)?\b)/,
  /(?<call>\b[A-Za-z_]\w*(?=\())/,
].map((r) => r.source).join("|"), "g");

function highlightPython(code) {
  let html = "", last = 0;
  for (const match of code.matchAll(PYTHON_TOKENS)) {
    const kind = Object.keys(match.groups).find((name) => match.groups[name] !== undefined);
    html += escapeHtml(code.slice(last, match.index)) + `<span class="t-${kind}">${escapeHtml(match[0])}</span>`;
    last = match.index + match[0].length;
  }
  return html + escapeHtml(code.slice(last));
}

function inline(text) {
  // Models sometimes write $O(n^2)$ even when asked not to.
  text = text.replace(/\$([^$\n]{1,60})\$/g, (all, math) => (/^\\?[A-Za-z]*\(|\\|\^|^\S.*[=+×].*\S$/.test(math) ? math.replace(/\\(?=[A-Za-z])/g, "") : all));
  return text.split(/(`[^`]+`)/).map((part) => {
    if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) return `\u0000${escapeHtml(part.slice(1, -1))}\u0001`;
    return escapeHtml(part);
  }).join("")
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^\w*])\*([^*\s](?:[^*]*[^*\s])?)\*(?![\w*])/g, "$1<em>$2</em>")
    .replace(/\u0000/g, "<code>").replace(/\u0001/g, "</code>");
}

function codeBlock(code) {
  return `<div class="code"><button type="button" class="copy">Copy</button><pre><code>${highlightPython(code)}</code></pre></div>`;
}

function cells(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split(/(?<!\\)\|/).map((c) => inline(c.trim().replace(/\\\|/g, "|")));
}

const LIST_ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

function renderList(lines) {
  // lines: [{indent, ordered, start, text}]
  const base = lines[0].indent, ordered = lines[0].ordered;
  const items = [];
  for (const line of lines) {
    if (line.indent > base + 1 && items.length) items[items.length - 1].children.push(line);
    else items.push({ text: line.text, children: [] });
  }
  const open = ordered ? `<ol start="${lines[0].start}">` : "<ul>";
  return open + items.map((i) => `<li>${inline(i.text)}${i.children.length ? renderList(i.children) : ""}</li>`).join("") + (ordered ? "</ol>" : "</ul>");
}

function renderMarkdown(source) {
  const lines = source.replace(/\r/g, "").split("\n");
  const html = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^(\s*)```/);
    if (fence) {
      const body = [];
      for (i++; i < lines.length && !/^\s*```\s*$/.test(lines[i]); i++) body.push(lines[i].startsWith(fence[1]) ? lines[i].slice(fence[1].length) : lines[i]);
      i++;
      html.push(codeBlock(body.join("\n")));
    } else if (!line.trim()) {
      i++;
    } else if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) {
      html.push("<hr>"); i++;
    } else if (/^#{1,6}\s/.test(line)) {
      html.push(`<h3>${inline(line.replace(/^#+\s+/, "").replace(/\s#+$/, ""))}</h3>`); i++;
    } else if (/^\s*\|/.test(line) && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1] || "")) {
      const head = cells(line).map((c) => `<th>${c}</th>`).join("");
      const rows = [];
      for (i += 2; i < lines.length && /^\s*\|/.test(lines[i]); i++) rows.push(`<tr>${cells(lines[i]).map((c) => `<td>${c}</td>`).join("")}</tr>`);
      html.push(`<div class="table" tabindex="0"><table><thead><tr>${head}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`);
    } else if (LIST_ITEM.test(line)) {
      const items = [];
      for (; i < lines.length; i++) {
        const item = lines[i].match(LIST_ITEM);
        if (item) items.push({ indent: item[1].length, ordered: /\d/.test(item[2]), start: parseInt(item[2], 10) || 1, text: item[3] });
        else if (/^\s+\S/.test(lines[i]) && !/^\s*```/.test(lines[i])) items[items.length - 1].text += " " + lines[i].trim();
        else if (!lines[i].trim() && LIST_ITEM.test(lines[i + 1] || "")) continue;
        else break;
      }
      html.push(renderList(items));
    } else if (/^\s*>/.test(line)) {
      const quote = [];
      for (; i < lines.length && /^\s*>/.test(lines[i]); i++) quote.push(lines[i].replace(/^\s*>\s?/, ""));
      html.push(`<blockquote>${renderMarkdown(quote.join("\n"))}</blockquote>`);
    } else {
      const text = [];
      do text.push(lines[i++]); while (i < lines.length && lines[i].trim() && !/^\s*(```|>|\|)|^#{1,6}\s/.test(lines[i]) && !LIST_ITEM.test(lines[i]));
      html.push(`<p>${text.map((t) => inline(t.trim())).join("<br>")}</p>`);
    }
  }
  return html.join("");
}
