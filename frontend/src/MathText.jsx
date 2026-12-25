import katex from "katex";

// Match explicit math delimiters: $$...$$, \[...\], \(...\), $...$ (skipping escaped \$ and currency like $50).
const MATH_DELIM_RE =
  /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<!\\)\$(?!\s)(?:\\.|[^$\\\n])+?(?<!\s)\$)/g;

// Single left-to-right alternation for plain text outside explicit delimiters:
// 1. Markdown bold (**...**)
// 2. Bare LaTeX commands without $ (\frac{..}{..}, \sqrt{..}, \mathbb{R}, \Delta, ...)
// 3. Bare combinatorics (C_5^3, A_n^k, C_{10}^{3}, P_n, P_5)
// 4. Bare complement (A_bar)
// 5. Bare powers (x^2, b^2, (x-2)^2, 2^k, n^k)
// 6. Bare math subscripts (x_0, y_0, Q_1, Q_3, M_e, M_o, S_max, y_min)
const INLINE_RICH_RE = new RegExp(
  [
    String.raw`(?<bold>\*\*([^*\n]+?)\*\*)`,
    String.raw`(?<bare_latex>(?:\\?(?:d|t)?frac\{(?:[^{}]|\{[^{}]*\})+\}\{(?:[^{}]|\{[^{}]*\})+\}|\\?sqrt(?:\[[^\[\]]+\])?\{(?:[^{}]|\{[^{}]*\})+\}|(?<![A-Za-z0-9_])\\?sqrt\((?:[^()]|\([^()]*\))+\)|\\?mathbb\{[RNZQ]\}|\\?(?:overline|bar|binom)\{(?:[^{}]|\{[^{}]*\})+\}|\\(?:text|mathrm)\{(?:[^{}]|\{[^{}]*\})+\}|\\(?:Delta|Omega|forall|exists|infty|pm|neq|leq|geq|le|ge|in|notin|cup|cap|subset|subseteq|supset|setminus|Rightarrow|Leftrightarrow|Leftarrow|rightarrow|iff|implies|neg|lnot|land|lor|cdot|times|div|mid|nmid|approx|equiv|varnothing|emptyset|ldots|dots|to)(?![A-Za-z])))`,
    String.raw`(?<comb>(?<![A-Za-z0-9_])(?:[CAP]_(?:\{[^{}]+\}|[A-Za-z0-9]+)\^(?:\{[^{}]+\}|[A-Za-z0-9]+)|P_(?:\{[^{}]+\}|[0-9]+|n))(?![A-Za-z0-9_]))`,
    String.raw`(?<bar>(?<![A-Za-z0-9_])([A-Za-z])_bar(?![A-Za-z0-9_]))`,
    String.raw`(?<pow>([A-Za-z0-9)])\^(\{[^{}]+\}|\([^()\s]{1,8}\)|[+-]?[0-9]+|[nk])(?![A-Za-z0-9_]))`,
    String.raw`(?<sub>(?<![A-Za-z0-9_])([A-Za-zΔδ])_(\{[^{}]+\}|0|1|2|3|n|k|i|e|o|a|Q|R|min|max|TB)(?![A-Za-z0-9_]))`,
  ].join("|"),
  "g",
);

const UNICODE_TO_LATEX = [
  [/·/g, "\\cdot "],
  [/≤/g, "\\le "],
  [/≥/g, "\\ge "],
  [/≠/g, "\\neq "],
  [/±/g, "\\pm "],
  [/×/g, "\\times "],
  [/⇒/g, "\\Rightarrow "],
  [/⇔/g, "\\Leftrightarrow "],
  [/→/g, "\\to "],
  [/∞/g, "\\infty "],
  [/∅/g, "\\varnothing "],
  [/∈/g, "\\in "],
  [/∉/g, "\\notin "],
  [/∪/g, "\\cup "],
  [/∩/g, "\\cap "],
  [/ℝ/g, "\\mathbb{R}"],
  [/ℕ/g, "\\mathbb{N}"],
  [/ℤ/g, "\\mathbb{Z}"],
  [/ℚ/g, "\\mathbb{Q}"],
  [/²/g, "^{2}"],
  [/³/g, "^{3}"],
  [/½/g, "\\frac{1}{2}"],
  [/¼/g, "\\frac{1}{4}"],
  [/¾/g, "\\frac{3}{4}"],
];

function replaceParenSqrtToLatex(expr) {
  if (!expr || !expr.includes("sqrt")) return expr;
  const re = /(?<![A-Za-z0-9_])\\?sqrt\s*\(/g;
  let out = "";
  let pos = 0;
  let match;
  while ((match = re.exec(expr)) !== null) {
    out += expr.slice(pos, match.index);
    const openIdx = re.lastIndex - 1;
    let depth = 0;
    let closeIdx = -1;
    for (let i = openIdx; i < expr.length; i++) {
      if (expr[i] === "(") depth++;
      else if (expr[i] === ")") {
        depth--;
        if (depth === 0) {
          closeIdx = i;
          break;
        }
      }
    }
    if (closeIdx === -1) {
      out += expr.slice(match.index, re.lastIndex);
      pos = re.lastIndex;
      continue;
    }
    const inner = replaceParenSqrtToLatex(expr.slice(openIdx + 1, closeIdx));
    out += `\\sqrt{${inner}}`;
    pos = closeIdx + 1;
    re.lastIndex = pos;
  }
  out += expr.slice(pos);
  return out;
}

function normalizeLatexQuirks(expr) {
  let out = replaceParenSqrtToLatex(expr.trim())
    .replace(
      /(?<!\\)\b(sqrt(?=\s*[\[{])|(?:d|t)?frac(?=\s*\{)|(?:overline|bar|mathbb|binom|text|mathrm|vec)(?=\s*\{))/g,
      "\\$1",
    )
    .replace(/(?<!\\)\b(left(?=\s*(?:[(\[|]|\\\{))|right(?=\s*(?:[)\]|]|\\\})))/g, "\\$1")
    .replace(/\\(?=[Α-Ωα-ω])/g, "")
    .replace(/(?<!\\)\bDelta\b/g, "\\Delta")
    .replace(/(?<!\\)\bOmega\b/g, "\\Omega");
  for (const [pattern, replacement] of UNICODE_TO_LATEX) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

function normalizePlainText(text) {
  return text
    .replace(/\\n(?![a-z])/g, "\n")
    .replace(/<=>/g, "⇔")
    .replace(/=>/g, "⇒")
    .replace(/<=/g, "≤")
    .replace(/>=/g, "≥")
    .replace(/!=/g, "≠")
    // Notation typed without LaTeX, as in the syllabus.
    .replace(/(?<![\\A-Za-z])Delta(?![A-Za-z])/g, "Δ")
    .replace(/(?<![\\A-Za-z])Omega(?![A-Za-z])/g, "Ω")
    .replace(/(?<![\\A-Za-z])delta(?=_[a-z]\b)/g, "δ")
    .replace(/(?<=\b[A-Z]) cap (?=[A-Z]\b)/g, " ∩ ")
    .replace(/(?<=\b[A-Z]) cup (?=[A-Z]\b)/g, " ∪ ")
    .replace(/(?<=thuộc )\(in\)/g, "(∈)")
    .replace(/(?<=tập con )\(subset\)/g, "(⊂)");
}

function stripBraces(value) {
  return /^(\{.*\}|\(.*\))$/.test(value) ? value.slice(1, -1) : value;
}

// KaTeX builds letters such as "ẵ" from loose accents that end up misplaced. \\char draws the letter itself.
const VIETNAMESE_LETTERS = Object.fromEntries(
  [..."ăâđêôơưáàảãạắằẳẵặấầẩẫậéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ"]
    .flatMap((letter) => [letter, letter.toUpperCase()])
    .map((letter) => [letter, `{\\char"${letter.codePointAt(0).toString(16).toUpperCase()}}`]),
);

function renderLatexHtml(expr, displayMode) {
  return katex.renderToString(normalizeLatexQuirks(expr.normalize("NFC")), {
    displayMode,
    throwOnError: false,
    strict: "ignore",
    trust: false,
    macros: { ...VIETNAMESE_LETTERS },
  });
}

function renderPlainRich(segment, keyPrefix, depth = 0) {
  const normalized = normalizePlainText(segment);
  const nodes = [];
  let lastIndex = 0;
  const re = new RegExp(INLINE_RICH_RE.source, "g");
  let match;
  let idx = 0;

  while ((match = re.exec(normalized)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(normalized.slice(lastIndex, match.index));
    }
    const groups = match.groups || {};
    const key = `${keyPrefix}-${idx++}`;

    if (groups.bold !== undefined) {
      const inner = groups.bold.slice(2, -2);
      nodes.push(
        <strong key={key}>
          {depth < 2 ? renderMathNodes(inner, `${key}-b`, depth + 1) : inner}
        </strong>,
      );
    } else if (groups.bare_latex !== undefined) {
      nodes.push(
        <span
          key={key}
          className="math-inline"
          dangerouslySetInnerHTML={{ __html: renderLatexHtml(groups.bare_latex, false) }}
        />,
      );
    } else if (groups.comb !== undefined) {
      nodes.push(
        <span
          key={key}
          className="math-inline"
          dangerouslySetInnerHTML={{ __html: renderLatexHtml(groups.comb, false) }}
        />,
      );
    } else if (groups.bar !== undefined) {
      const letter = groups.bar.slice(0, 1);
      nodes.push(
        <span
          key={key}
          className="math-inline"
          dangerouslySetInnerHTML={{ __html: renderLatexHtml(`\\bar{${letter}}`, false) }}
        />,
      );
    } else if (groups.pow !== undefined) {
      const caretIdx = groups.pow.indexOf("^");
      const base = groups.pow.slice(0, caretIdx);
      const exp = stripBraces(groups.pow.slice(caretIdx + 1));
      nodes.push(
        <span key={key} className="math-script">
          {base}
          <sup>{exp}</sup>
        </span>,
      );
    } else if (groups.sub !== undefined) {
      const underIdx = groups.sub.indexOf("_");
      const base = groups.sub.slice(0, underIdx);
      const sub = stripBraces(groups.sub.slice(underIdx + 1));
      nodes.push(
        <span key={key} className="math-script">
          {base}
          <sub>{sub}</sub>
        </span>,
      );
    } else {
      nodes.push(match[0]);
    }

    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < normalized.length) {
    nodes.push(normalized.slice(lastIndex));
  }
  return nodes;
}

function renderMathNodes(raw, keyPrefix, depth = 0) {
  const nodes = [];
  let lastIndex = 0;
  const re = new RegExp(MATH_DELIM_RE.source, "g");
  let match;
  let idx = 0;

  while ((match = re.exec(raw)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(...renderPlainRich(raw.slice(lastIndex, match.index), `${keyPrefix}-t-${idx}`, depth));
    }
    const token = match[0];
    let expr = "";
    let displayMode = false;
    if (token.startsWith("$$") && token.endsWith("$$")) {
      expr = token.slice(2, -2);
      displayMode = true;
    } else if (token.startsWith("\\[") && token.endsWith("\\]")) {
      expr = token.slice(2, -2);
      displayMode = true;
    } else if (token.startsWith("\\(") && token.endsWith("\\)")) {
      expr = token.slice(2, -2);
      displayMode = false;
    } else if (token.startsWith("$") && token.endsWith("$")) {
      expr = token.slice(1, -1);
      displayMode = false;
    }

    nodes.push(
      <span
        key={`${keyPrefix}-m-${idx++}`}
        className={displayMode ? "math-block" : "math-inline"}
        dangerouslySetInnerHTML={{ __html: renderLatexHtml(expr, displayMode) }}
      />,
    );
    lastIndex = match.index + token.length;
  }

  if (lastIndex < raw.length) {
    nodes.push(...renderPlainRich(raw.slice(lastIndex), `${keyPrefix}-end-${idx}`, depth));
  }
  return nodes;
}

export default function MathText({ text, className }) {
  if (text == null || text === "") return null;
  const nodes = renderMathNodes(String(text), "mt", 0);
  if (className) {
    return <span className={className}>{nodes}</span>;
  }
  return <>{nodes}</>;
}
