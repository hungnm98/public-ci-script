"""Write the run-level index.html: per suite and shard the JUnit totals, failed tests and retried
scenarios, each linked to the shard page published next to it.

Usage: aws s3 ls --recursive ... | python3 run_index.py OUTPUT [REPORTS_DIR]
  stdin: object keys relative to the run folder; REPORTS_DIR: downloaded artifacts, one folder each.
Standard library only; run with PYTHONUTF8=1 on non-UTF-8 locales.
"""
import os
import re
import sys
import xml.etree.ElementTree as ET
from urllib.parse import quote


def esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def href(path):
    return "/".join(quote(part, safe="") for part in path.split("/"))


def natural(path):
    return [p.lstrip("0").rjust(4, "0") if p.isdigit() else p for p in path.split("/")]


def minutes(seconds):
    return f"{int(seconds / 60 + 0.5)}m" if seconds >= 60 else f"{int(seconds + 0.5)}s"


def first_line(message):
    """XML parsing turns newlines in attributes into spaces, so a stack trace starts at the first indent."""
    return re.split(r"\s{2,}", message.split("\n")[0].strip())[0][:300]


def failure_message(testcase, problem):
    """The message attribute, or an excerpt of the element's text when a tool leaves it empty (Jest) or
    generic (Go's "Failed", Cucumber's "failed <scenario>")."""
    message = first_line(problem.get("message") or "")
    if message.lower() not in ("", "failed", f"failed {testcase.get('name') or ''}".lower()):
        return message
    # Cucumber repeats the steps first and puts the error after "Message:".
    text = (problem.text or "").split("\nMessage:\n")[-1]
    # Go mixes the program's log with the error, which starts at the last "x_test.go:12: ".
    text = re.split(r"\n(?=\s*\w+_test\.go:\d+: )", text)[-1]
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line and not line.startswith(("=== ", "--- ", "at "))]
    return "\n".join(lines[:6])[:600] or message


def go_reruns(root):
    """Failed testcases of a Go report that also passed: gotestsum --rerun-fails writes every attempt.
    Only Go is matched, since its test names are unique; two RSpec examples may share one name."""
    failed, passed = {}, set()
    for suite in root.iter("testsuite"):
        if suite.find("properties/property[@name='go.version']") is None:
            continue
        for testcase in suite.findall("testcase"):
            key = (testcase.get("classname"), testcase.get("name"))
            if testcase.find("failure") is not None or testcase.find("error") is not None:
                failed.setdefault(key, []).append(testcase)
            elif testcase.find("skipped") is None:
                passed.add(key)
    retried = [cases for key, cases in failed.items() if key in passed]
    # A test that never passed counts once, with its last attempt.
    repeated = [case for key, cases in failed.items() if key not in passed for case in cases[:-1]]
    return [cases[-1] for cases in retried], [case for cases in retried for case in cases] + repeated


def folder_of(artifact):
    """Artifact "backend-rspec-3" is published as "backend-rspec/3"; one without a number as "<name>/0"."""
    match = re.fullmatch(r"(.+)-(\d+)", artifact)
    return f"{match.group(1)}/{match.group(2)}" if match else f"{artifact}/0"


def xml_files(root):
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        found += [os.path.relpath(os.path.join(folder, n), root).replace(os.sep, "/")
                  for n in names if n.endswith(".xml") and not n.startswith(".")]
    return sorted(found)


def main():
    keys = [line.rstrip("\n") for line in sys.stdin if line.strip()]
    reports_dir = sys.argv[2] if len(sys.argv) > 2 else None
    shards = {}

    def shard(folder):
        return shards.setdefault(folder, {"tests": 0, "failed": 0, "skipped": 0, "time": 0.0,
                                          "failures": [], "retried": [], "junit": False, "published": False})

    if reports_dir and os.path.isdir(reports_dir):
        for artifact in sorted(os.listdir(reports_dir)):
            base = os.path.join(reports_dir, artifact)
            if not os.path.isdir(base):
                continue
            for xml in xml_files(base):
                try:
                    root = ET.parse(os.path.join(base, xml)).getroot()
                except ET.ParseError as error:
                    print(f"Skipping invalid JUnit report {artifact}/{xml}: {error}", file=sys.stderr)
                    continue
                retried, superseded = go_reruns(root)
                for testcase in retried:
                    shard(folder_of(artifact))["retried"].append(testcase.get("name") or "")
                for testcase in root.iter("testcase"):
                    s = shard(folder_of(artifact))
                    s["junit"] = True
                    # Some reporters group thousands: "1,234.5".
                    s["time"] += float((testcase.get("time") or "0").replace(",", ""))
                    if testcase in superseded:
                        continue
                    s["tests"] += 1
                    problem = testcase.find("failure")
                    if problem is None:
                        problem = testcase.find("error")
                    if testcase.find("skipped") is not None:
                        s["skipped"] += 1
                    elif problem is not None:
                        s["failed"] += 1
                        file = testcase.get("file") or ""
                        file = file[2:] if file.startswith("./") else file
                        file = file[3:] if file.startswith("../") else file
                        s["failures"].append({"name": testcase.get("name") or "", "file": file,
                                              "message": failure_message(testcase, problem)})

    # A published folder is <suite>/<shard>; its own index.html marks it. Failure screenshots of a shard
    # whose tests all passed come from attempts that passed on retry.
    for folder in [os.path.dirname(k) for k in keys if k.endswith("/index.html")]:
        s = shard(folder)
        s["published"] = True
        for key in keys:
            if not key.startswith(folder + "/"):
                continue
            rest = key[len(folder) + 1:]
            scenario = None
            if "✗" in rest:
                match = re.search(r"✗\s*([^/]+)", rest)
                scenario = match.group(1) if match else None
            elif re.fullmatch(r"capybara/(?!log/).+\.png", rest, re.S):
                scenario = os.path.basename(rest)[:-len(".png")]
            if scenario and s["failed"] == 0 and scenario not in s["retried"]:
                s["retried"].append(scenario)

    suites = {}
    for folder in sorted(shards, key=natural):
        suites.setdefault(folder.split("/")[0], []).append(folder)

    def total(key, items=None):
        return sum(s[key] for s in (shards.values() if items is None else items))

    def link(folder, text):
        return f'<a href="{href(folder + "/index.html")}">{esc(text)}</a>' if shards[folder]["published"] else esc(text)

    suite_rows = ""
    for suite, folders in suites.items():
        items = [shards[f] for f in folders]
        failed = total("failed", items)
        retried = sum(len(s["retried"]) for s in items)
        chips = ""
        for folder in folders:
            s = shards[folder]
            state = "bad" if s["failed"] else ("warn" if s["retried"] else ("ok" if s["junit"] else "none"))
            detail = f'{s["tests"]} tests · {minutes(s["time"])}' if s["junit"] else "no JUnit"
            if s["failed"]:
                detail += f' · {s["failed"]} failed'
            elif s["retried"]:
                detail += f' · {len(s["retried"])} retried'
            chips += f'<span class="chip {state}" title="{esc(detail)}">{link(folder, folder.split("/", 1)[1])}</span>'
        suite_rows += (f'<tr><td><b>{esc(suite)}</b></td><td>{len(folders)}</td><td>{total("tests", items)}</td>\n'
                       f'<td class="{"bad" if failed else ""}">{failed}</td><td class="{"warn" if retried else ""}">{retried}</td>\n'
                       f'<td>{total("skipped", items)}</td><td>{minutes(total("time", items))}</td></tr>\n'
                       f'<tr class="chips"><td colspan="7">{chips}</td></tr>\n')

    failure_rows = [
        f'<tr><td>{link(folder, folder)}</td><td>{esc(f["name"])}<div class="sub">{esc(f["file"])}</div></td>'
        f'<td class="msg">{esc(f["message"])}</td></tr>'
        for folders in suites.values() for folder in folders for f in shards[folder]["failures"]]
    retried_rows = [
        f"<tr><td>{link(folder, folder)}</td><td>{esc(name)}</td></tr>"
        for folders in suites.values() for folder in folders
        for name in shards[folder]["retried"]]

    env = os.environ.get
    repo, run = env("GITHUB_REPOSITORY", ""), env("GITHUB_RUN_ID", "")
    cards = [("Tests", total("tests")), ("Failed", total("failed")), ("Retried, then passed", len(retried_rows)),
             ("Skipped", total("skipped")), ("Total test time", minutes(total("time")))]
    suites_table = ("<p>No artifacts were published.</p>" if not suites else
                    "<table><tr><th>Suite</th><th>Shards</th><th>Tests</th><th>Failed</th><th>Retried</th>"
                    f"<th>Skipped</th><th>Test time</th></tr>{suite_rows}</table>")
    failures_table = ("<p>None.</p>" if not failure_rows else
                      f'<table><tr><th>Shard</th><th>Test</th><th>Message</th></tr>{"".join(failure_rows)}</table>')
    retried_table = ("<p>None.</p>" if not retried_rows else
                     f'<table><tr><th>Shard</th><th>Scenario</th></tr>{"".join(retried_rows)}</table>')

    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>CI artifacts {esc(run)}</title>
<style>
  body{{font:14px/1.5 system-ui,sans-serif;margin:24px;color:#1f2328;max-width:1200px}}
  h1{{font-size:20px}} h2{{font-size:16px;margin-top:28px}} a{{color:#0969da}}
  .cards{{display:flex;gap:12px;flex-wrap:wrap}} .card{{background:#f6f8fa;border-radius:6px;padding:10px 16px;min-width:120px}}
  .card div{{font-size:12px;color:#59636e}} .card b{{font-size:20px;font-weight:600}}
  table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #d1d9e0;vertical-align:top}}
  th{{font-size:12px;color:#59636e;font-weight:600}} .chips td{{border-bottom:1px solid #d1d9e0;padding-top:0}}
  .chip{{display:inline-block;margin:2px 4px 2px 0;padding:1px 8px;border-radius:10px;font-size:12px;background:#f6f8fa;border:1px solid #d1d9e0}}
  .chip.ok{{background:#dafbe1;border-color:#aceebb}} .chip.warn{{background:#fff8c5;border-color:#eed888}} .chip.bad{{background:#ffebe9;border-color:#ffcecb}}
  .bad{{color:#cf222e;font-weight:600}} .warn{{color:#9a6700;font-weight:600}} .sub{{font-size:12px;color:#59636e}} .msg{{font-family:ui-monospace,monospace;font-size:12px;white-space:pre-wrap}}
</style></head><body>
<h1>CI artifacts</h1>
<p>{esc(repo)} · <a href="{esc(env("GITHUB_SERVER_URL", "https://github.com"))}/{repo}/actions/runs/{run}">run {esc(run)}</a> · {esc(env("GITHUB_REF_NAME", ""))} · {esc(env("GITHUB_SHA", "")[:11])}</p>
<div class="cards">{"".join(f'<div class="card"><div>{esc(label)}</div><b>{esc(value)}</b></div>' for label, value in cards)}</div>
<h2>Suites</h2>
<p class="sub">Each shard: green passed, yellow passed after a retry, red failed, gray no JUnit. Hover for counts, click for screenshots, logs and reports.</p>
{suites_table}
<h2>Failed tests ({len(failure_rows)})</h2>
{failures_table}
<h2>Retried, then passed ({len(retried_rows)})</h2>
{retried_table}
</body></html>
"""
    with open(sys.argv[1], "w", encoding="utf-8") as out:
        out.write(page)


if __name__ == "__main__":
    main()
