"""Write index.html into a directory: failures first, images inline, every JUnit test, reports embedded,
every file linked.

Usage: python3 index.py DIR TITLE   (standard library only; run with PYTHONUTF8=1 on non-UTF-8 locales)
"""
import os
import re
import sys
import xml.etree.ElementTree as ET

# The whole repository is checked out for an action, so the two actions can share code.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "minio-artifacts-index"))
from run_index import esc, failure_message, go_reruns, href  # noqa: E402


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


def seconds(testcase):
    return float((testcase.get("time") or "0").replace(",", ""))


def junit_tests(root, files):
    """Every test of the JUnit files as (group, name, state, seconds, message, output)."""
    tests = []
    for file in (f for f in files if f.endswith(".xml")):
        try:
            tree = ET.parse(os.path.join(root, file)).getroot()
        except ET.ParseError as error:
            print(f"Skipping invalid XML {file}: {error}", file=sys.stderr)
            continue
        retried, superseded = go_reruns(tree)
        retried = {(t.get("classname"), t.get("name")) for t in retried}
        # Node's own test runner writes tests outside any testsuite.
        suites = [s for s in tree.iter() if s.find("testcase") is not None]
        for suite in suites:
            for t in suite.findall("testcase"):
                if t in superseded:
                    continue
                # Go and Jest write a suite per package or file; RSpec writes one, with the file in classname.
                group = (len(suites) > 1 and suite.get("name")) or suite.tag == "testsuite" and t.get("classname") \
                    or suite.get("name") or file
                problem = t.find("failure") if t.find("failure") is not None else t.find("error")
                skipped = t.find("skipped")
                state, message, output = "passed", "", ""
                if skipped is not None:
                    state, message = "skipped", skipped.get("message") or (skipped.text or "").strip()
                elif problem is not None:
                    state, message = "failed", failure_message(t, problem)
                    output = (problem.text or "").strip()
                elif (t.get("classname"), t.get("name")) in retried:
                    state = "retried"
                tests.append((group, (t.get("name") or "").strip(), state, seconds(t), message, output))
    return tests


def tests_section(tests):
    if not tests:
        return ""
    groups = {}
    for test in tests:
        groups.setdefault(test[0], []).append(test)
    # Go packages all start with the module path.
    first, last = min(groups), max(groups)
    same = next((i for i, (a, b) in enumerate(zip(first, last)) if a != b), len(first))
    prefix = first[:same].rpartition("/")[0] + "/" if len(groups) > 1 else ""
    order = {"failed": 0, "retried": 1, "skipped": 2, "passed": 3}
    count = {state: sum(t[2] == state for t in tests) for state in order}
    body = ""
    # Groups with failures come first and open; so do failed tests in their group.
    for group, items in sorted(groups.items(), key=lambda g: (all(t[2] != "failed" for t in g[1]), g[0])):
        rows = ""
        for _, name, state, time, message, output in sorted(items, key=lambda t: order[t[2]]):
            note = f'<div class="msg">{esc(message)}</div>' if message else ""
            if output and output != message:
                note += f"<details><summary>Output</summary><pre>{esc(output)}</pre></details>"
            rows += (f'<tr data-state="{state}"><td class="{state}">{state}</td><td>{esc(name)}{note}</td>'
                     f"<td>{time:.2f}s</td></tr>\n")
        failed = sum(t[2] == "failed" for t in items)
        body += (f'<details class="group"{" open" if failed else ""}><summary>{esc(group[len(prefix):] if len(prefix) > 1 else group)} <small>{len(items)} tests'
                 f'{f", <b class=failed>{failed} failed</b>" if failed else ""}, {sum(t[3] for t in items):.1f}s</small>'
                 f"</summary><table>{rows}</table></details>\n")
    options = "".join(f'<option value="{state}">{state} ({count[state]})</option>' for state in order if count[state])
    return (f'<h2>Tests ({len(tests)})</h2>\n<p>{" · ".join(f"{count[s]} {s}" for s in order if count[s])}</p>\n'
            f'<p><input id="find" type="search" placeholder="Find a test or package" aria-label="Find a test or package"> '
            f'<select id="state" aria-label="State"><option value="">all states</option>{options}</select></p>\n{body}')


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
  .group{{border-bottom:1px solid #d1d9e0;padding:6px 0}} summary{{cursor:pointer}} .group>summary{{font-weight:600;overflow-wrap:anywhere}}
  table{{border-collapse:collapse;width:100%;margin:6px 0}} td{{padding:4px 8px;border-top:1px solid #eaeef2;vertical-align:top;overflow-wrap:anywhere}}
  td:first-child,td:last-child{{width:70px;white-space:nowrap}} td:last-child{{text-align:right;color:#59636e}}
  .passed{{color:#1a7f37}} .failed{{color:#cf222e;font-weight:600}} .retried{{color:#9a6700;font-weight:600}} .skipped{{color:#59636e}}
  .msg,pre{{font:12px/1.5 ui-monospace,monospace;white-space:pre-wrap}} pre{{background:#f6f8fa;padding:8px;margin:4px 0}}
  #find{{width:320px;max-width:100%}} #find,#state{{font:inherit;padding:4px 8px}}
  .report{{width:100%;height:900px;border:1px solid #d0d7de;border-radius:6px}}
</style></head><body>
<h1>{esc(title)}</h1>
<p>{esc(repo)} · run <a href="{esc(server)}/{esc(repo)}/actions/runs/{esc(run)}">{esc(run)}</a> · {esc(env("GITHUB_REF_NAME", ""))}</p>
<h2>Failure screenshots ({len(groups)})</h2>
{failed_html if groups else "<p>No failure screenshots.</p>"}
{tests_section(junit_tests(root, files))}
{reports_html}
<h2>All files ({len(files)})</h2>
<ul>{"".join(f"<li>{link(f)}</li>" for f in files)}</ul>
<script>
  // Typing or picking a state keeps the matching tests and opens their groups.
  const find = document.getElementById("find"), state = document.getElementById("state");
  const filter = () => {{
    const text = find.value.trim().toLowerCase(), active = text || state.value;
    document.querySelectorAll(".group").forEach((group) => {{
      const named = group.querySelector("summary").textContent.toLowerCase().includes(text);
      let shown = 0;
      group.querySelectorAll("tr").forEach((row) => {{
        const keep = (!state.value || row.dataset.state === state.value) &&
          (named || row.textContent.toLowerCase().includes(text));
        row.hidden = !keep;
        shown += keep;
      }});
      group.hidden = !shown;
      group.open = active ? shown > 0 : !!group.querySelector('tr[data-state="failed"]');
    }});
  }};
  if (find) {{ find.addEventListener("input", filter); state.addEventListener("change", filter); }}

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
