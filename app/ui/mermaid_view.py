"""Render Mermaid diagrams in Streamlit (reliable inside expanders/tabs)."""
from __future__ import annotations

import json
import uuid

import streamlit.components.v1 as components

from ..core.mermaid_generator import normalize_mermaid_source


def render_mermaid(source: str, *, height: int = 360, key: str | None = None) -> None:
    """Render Mermaid via inline HTML; retries when the parent tab/expander becomes visible."""
    _ = key  # reserved for newer Streamlit; Docker image 1.38 components.html has no key=
    mermaid = normalize_mermaid_source(source)
    payload = json.dumps(mermaid)
    render_id = f"mmd-{uuid.uuid4().hex[:8]}"
    html_content = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<style>
  html, body {{ margin: 0; padding: 8px; background: transparent; color: #e6edf3; }}
  #wrap {{ min-height: 40px; width: 100%; }}
  #svg-out svg {{ max-width: 100%; height: auto; }}
  pre.err {{ color: #f85149; white-space: pre-wrap; font-size: 12px; margin: 0; }}
</style>
</head>
<body>
<div id="wrap"><div id="svg-out"></div></div>
<script type="module">
const src = {payload};
const wrap = document.getElementById("wrap");
const out = document.getElementById("svg-out");
let done = false;

const showError = (msg) => {{
  wrap.innerHTML = "<pre class='err'>" + msg + "</pre>";
  done = true;
}};

const boot = async () => {{
  let mermaid;
  try {{
    mermaid = await import("https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.esm.min.mjs");
    mermaid.default.initialize({{ startOnLoad: false, theme: "dark", securityLevel: "strict" }});
  }} catch (e) {{
    showError("Falha ao carregar biblioteca Mermaid (rede/CDN): " + (e.message || String(e)));
    return;
  }}

  const render = async () => {{
    if (done) return true;
    const box = wrap.getBoundingClientRect();
    if (box.width < 8) return false;
    try {{
      const {{ svg }} = await mermaid.default.render("{render_id}-" + Date.now(), src);
      out.innerHTML = svg;
      done = true;
      return true;
    }} catch (e) {{
      showError(e.message || String(e));
      return true;
    }}
  }};

  const tryRender = () => {{ render().then((ok) => {{ if (ok) {{ ro.disconnect(); clearInterval(poll); }} }}); }};
  const ro = new ResizeObserver(tryRender);
  ro.observe(document.documentElement);
  tryRender();
  let attempts = 0;
  const poll = setInterval(() => {{
    attempts += 1;
    tryRender();
    if (done || attempts > 30) clearInterval(poll);
  }}, 500);
}};

boot();
</script>
</body>
</html>"""
    components.html(html_content, height=height, scrolling=True)


__all__ = ["render_mermaid"]
