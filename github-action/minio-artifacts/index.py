"""Write index.html into a directory: failures first, images inline, reports embedded, every file linked.

Usage: python3 index.py DIR TITLE   (standard library only; run with PYTHONUTF8=1 on non-UTF-8 locales)
"""
import os
import re
import sys
from urllib.parse import quote


def esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def href(path):
    return "/".join(quote(part, safe="") for part in path.split("/"))


def link(path, text=None):
    return f'<a href="{href(path)}">{esc(path if text is None else text)}</a>'


def image(path):
    return f'<a href="{href(path)}"><img src="{href(path)}" alt="{esc(path)}" loading="lazy"></a>'


def list_files(root):
    """Files below root, relative and sorted, hidden ones left out like a shell glob."""
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in names:
            if not name.startswith("."):
                found.append(os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/"))
    return sorted(f for f in found if f != "index.html")


def main():
    root, title = sys.argv[1], sys.argv[2]
    files = list_files(root)
    env = os.environ.get

    # Detox names a failed test's folder with a cross; Capybara saves a screenshot and page per failed scenario.
    failed = [f for f in files if "✗" in f or (f.startswith("capybara/") and not f.startswith("capybara/log/"))]
    reports = [f for f in files if f.endswith(".html") and f not in failed]

    groups = {}
    for f in failed:
        groups.setdefault(os.path.dirname(f), []).append(f)
    failed_html = ""
    for folder, entries in groups.items():
        images = [f for f in entries if re.search(r"\.(png|jpe?g|gif)$", f, re.I)]
        others = [f for f in entries if f not in images]
        failed_html += (f'<section class="fail"><h3>{esc(folder)}</h3>\n'
                        f'<div class="shots">{"".join(image(f) for f in images)}</div>\n'
                        f'<ul>{"".join(f"<li>{link(f, os.path.basename(f))}</li>" for f in others)}</ul></section>\n')

    # Reports open inline, growing with their content, so a click on a scenario never leaves the page.
    reports_html = "".join(
        f'<h2>{esc(os.path.basename(f))} <small>{link(f, "open in a new tab")}</small></h2>\n'
        f'<iframe class="report" src="{href(f)}" title="{esc(f)}"></iframe>\n'
        for f in reports)

    repo, run = env("GITHUB_REPOSITORY", ""), env("GITHUB_RUN_ID", "")
    server = env("GITHUB_SERVER_URL", "https://github.com")
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{esc(title)}</title>
<style>
  body{{font:14px/1.5 system-ui,sans-serif;margin:24px;color:#1f2328}}
  h1{{font-size:20px}} h2{{font-size:16px;margin-top:28px}} h3{{font-size:14px;margin:0 0 8px}}
  .fail{{border:1px solid #f1aeb5;background:#fff5f5;border-radius:6px;padding:12px;margin:12px 0}}
  .shots img{{max-width:320px;max-height:560px;margin:0 8px 8px 0;border:1px solid #d0d7de}}
  ul{{margin:4px 0;padding-left:20px}} a{{color:#0969da}} small{{font-weight:400;margin-left:8px}}
  .report{{width:100%;height:900px;border:1px solid #d0d7de;border-radius:6px}}
</style></head><body>
<h1>{esc(title)}</h1>
<p>{esc(repo)} · run <a href="{esc(server)}/{esc(repo)}/actions/runs/{esc(run)}">{esc(run)}</a> · {esc(env("GITHUB_REF_NAME", ""))}</p>
<h2>Failures ({len(groups)})</h2>
{failed_html if groups else "<p>No failure screenshots.</p>"}
{reports_html}
<h2>All files ({len(files)})</h2>
<ul>{"".join(f"<li>{link(f)}</li>" for f in files)}</ul>
<script>
  // Same origin, so each report frame can take the height of its content as features expand.
  // Reports such as Cucumber's fill 100vh, so the frame is collapsed before measuring or it could never shrink.
  const followed = new WeakSet();
  const follow = (frame) => {{
    const doc = frame.contentDocument;
    // Skip the about:blank placeholder a frame holds before its report loads.
    if (!doc || !doc.body || doc.location.href === "about:blank" || followed.has(doc)) return;
    followed.add(doc);
    // The frame always takes the report's full height, so a vertical scrollbar inside it is only ever a leftover.
    doc.documentElement.style.overflowY = "hidden";
    let queued = false;
    const fit = () => {{
      queued = false;
      frame.style.height = "0px";
      const height = Math.max(400, doc.documentElement.scrollHeight);
      frame.style.height = height + "px";
      // A horizontal scrollbar (wide tag lines) takes height of its own; add it so no inner vertical scroll is left.
      const covered = doc.documentElement.scrollHeight - doc.documentElement.clientHeight;
      if (covered > 0) frame.style.height = height + covered + "px";
    }};
    const later = () => {{ if (!queued) {{ queued = true; requestAnimationFrame(fit); }} }};
    new MutationObserver(later).observe(doc.body, {{ childList: true, subtree: true, attributes: true }});
    fit();
  }};
  document.querySelectorAll("iframe.report").forEach((frame) => {{
    frame.addEventListener("load", () => follow(frame));
    if (frame.contentDocument && frame.contentDocument.readyState === "complete") follow(frame);
  }});
</script>
</body></html>
"""
    with open(os.path.join(root, "index.html"), "w", encoding="utf-8") as out:
        out.write(page)


if __name__ == "__main__":
    main()
