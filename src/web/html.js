// SPDX-FileCopyrightText: 2026 JLay2026
// SPDX-License-Identifier: MIT
//
// html`<div class=${c}>${kids}</div>`: JSX-like templates for Preact with
// no build step. Only what the studio uses:
//   - elements and components: <div ...>...</div>, <${Comp} a=${b} />;
//     a closing tag ends the open element, whatever its name;
//   - attributes: a=${value}, a="text", a="text ${value} more", a=text,
//     and bare a (true);
//   - text and ${value} children (strings, numbers, vnodes, arrays,
//     null/false for nothing);
//   - several roots give an array.
// Whitespace that contains a line break is dropped at the start and end of
// a text run, so templates can be indented freely. Each template is parsed
// once and cached by its strings array.

const SLOT = ""; // stands for one ${} while parsing; private use, never typed
const cache = new WeakMap();

function parse(strings) {
  const src = strings.join(SLOT);
  let at = 0;
  let slot = 0;
  const fail = (what) => {
    throw new SyntaxError(`html\`\`: ${what} at ${JSON.stringify(src.slice(Math.max(0, at - 20), at + 20))}`);
  };
  const space = () => { while (/\s/.test(src[at] || "")) at++; };
  const name = () => {
    const from = at;
    while (at < src.length && !/[\s=>/]/.test(src[at]) && src[at] !== SLOT) at++;
    if (at === from) fail("expected a name");
    return src.slice(from, at);
  };
  const take = () => { at++; return { v: slot++ }; };

  function value() {
    if (src[at] === SLOT) return take();
    const quote = src[at];
    if (quote !== '"' && quote !== "'") {
      const from = at;
      while (at < src.length && !/[\s>]/.test(src[at]) && !src.startsWith("/>", at)) at++;
      return { s: src.slice(from, at) };
    }
    at++;
    const parts = [];
    let text = "";
    while (src[at] !== quote) {
      if (at >= src.length) fail("unclosed attribute value");
      if (src[at] === SLOT) {
        if (text) parts.push(text);
        text = "";
        parts.push(take());
      } else text += src[at++];
    }
    at++;
    if (text) parts.push(text);
    if (parts.length === 1 && typeof parts[0] !== "string") return parts[0]; // "${x}": x as is
    return parts.every((p) => typeof p === "string") ? { s: parts.join("") } : { join: parts };
  }

  function element() {
    at++; // <
    const tag = src[at] === SLOT ? take() : { s: name() };
    const props = [];
    for (;;) {
      space();
      if (src.startsWith("/>", at)) { at += 2; return { tag, props, kids: [] }; }
      if (src[at] === ">") { at++; return { tag, props, kids: nodes(true) }; }
      if (at >= src.length) fail("unclosed tag");
      const key = name();
      if (src[at] === "=") { at++; props.push([key, value()]); } else props.push([key, true]);
    }
  }

  // Children up to the closing tag (inner) or the end of the template.
  function nodes(inner) {
    const out = [];
    let text = "";
    const flush = () => {
      const t = text.replace(/^\s*\n\s*|\s*\n\s*$/g, "");
      if (t) out.push({ s: t });
      text = "";
    };
    while (at < src.length) {
      if (src[at] === "<") {
        flush();
        if (src[at + 1] === "/") {
          if (!inner) fail("closing tag with nothing open");
          const end = src.indexOf(">", at);
          if (end < 0) fail("unclosed closing tag");
          slot += src.slice(at, end).split(SLOT).length - 1; // </${Comp}>
          at = end + 1;
          return out;
        }
        out.push(element());
      } else if (src[at] === SLOT) {
        flush();
        out.push(take());
      } else text += src[at++];
    }
    if (inner) fail("element not closed");
    flush();
    return out;
  }

  return nodes(false);
}

function build(node, values, h) {
  if (node.s !== undefined) return node.s;
  if (node.v !== undefined) return values[node.v];
  let props = null;
  for (const [key, val] of node.props) {
    props ||= {};
    props[key] = val === true ? true
      : val.s !== undefined ? val.s
      : val.v !== undefined ? values[val.v]
      : val.join.map((p) => (typeof p === "string" ? p : values[p.v] ?? "")).join("");
  }
  const tag = node.tag.s !== undefined ? node.tag.s : values[node.tag.v];
  return h(tag, props, ...node.kids.map((k) => build(k, values, h)));
}

export function bind(h) {
  return function html(strings, ...values) {
    let tree = cache.get(strings);
    if (!tree) cache.set(strings, (tree = parse(strings)));
    const out = tree.map((n) => build(n, values, h));
    return out.length === 1 ? out[0] : out;
  };
}
