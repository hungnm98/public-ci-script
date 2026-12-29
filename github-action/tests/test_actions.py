"""Run the actions against a fake aws CLI that stores objects in a local folder."""
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = "bucket/demo/42-1"

FAKE_AWS = r'''#!/usr/bin/env python3
import fnmatch, os, shutil, sys
from pathlib import Path
if os.environ.get("FAKE_AWS_FAIL"):
    sys.exit(1)
store, args = Path(os.environ["FAKE_S3"]), sys.argv[1:]
if "head-object" in args:
    if (store / args[args.index("--bucket") + 1] / args[args.index("--key") + 1]).is_file():
        sys.exit(0)
    sys.exit("An error occurred (404) when calling the HeadObject operation: Not Found")
args = args[args.index("s3") + 1:]
local = lambda uri: store / uri[len("s3://"):]
if args[0] == "ls":
    bucket = store / args[1][len("s3://"):].split("/")[0]
    files = sorted(p for p in local(args[1]).rglob("*") if p.is_file()) if local(args[1]).is_dir() else []
    for f in files:
        print(f"2026-01-01 00:00:00 {f.stat().st_size:>10} {f.relative_to(bucket)}")
    sys.exit(0 if files else 1)
source, target = [local(a) if a.startswith("s3://") else Path(a) for a in args[1:3]]
if "--recursive" not in args:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(source, target)
    sys.exit(0)
rules = [(args[i], args[i + 1]) for i in range(len(args)) if args[i] in ("--include", "--exclude")]
for f in (p for p in source.rglob("*") if p.is_file()):
    name, keep = str(f.relative_to(source)), True
    for flag, glob in rules:
        if fnmatch.fnmatch(name, glob):
            keep = flag == "--include"
    if keep:
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(f, target / name)
'''

JUNIT = '''<testsuite><testcase name="passes" file="./spec/a_spec.rb" time="1.5"/>
<testcase name="breaks &lt;b&gt;" file="./spec/a_spec.rb" time="2"><failure message="expected 1"/></testcase></testsuite>'''


class ActionsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        for name in ("bin", "s3", "runner", "results", "reports/rspec-0"):
            (self.dir / name).mkdir(parents=True)
        aws = self.dir / "bin/aws"
        aws.write_text(FAKE_AWS)
        aws.chmod(aws.stat().st_mode | stat.S_IXUSR)
        (self.dir / "results/rspec.xml").write_text(JUNIT)
        (self.dir / "results/test.log").write_text("log")
        (self.dir / "results/capybara").mkdir()
        (self.dir / "results/capybara/login fails.png").write_text("png")
        (self.dir / "reports/rspec-0/rspec.xml").write_text(JUNIT)

    def run_action(self, action, script="publish.sh", **env):
        base = {
            "PATH": f"{self.dir}/bin:{os.environ['PATH']}", "FAKE_S3": str(self.dir / "s3"),
            "MINIO_ENDPOINT_URL": "https://minio.test", "MINIO_ARTIFACTS_BUCKET": "bucket",
            "MINIO_BUCKET": "cache", "MINIO_ACCESS_KEY_ID": "key", "MINIO_SECRET_ACCESS_KEY": "secret",
            "GITHUB_REPOSITORY": "acme/demo", "GITHUB_RUN_ID": "42", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_ACTION_PATH": str(ROOT / action), "RUNNER_TEMP": str(self.dir / "runner"),
            "GITHUB_OUTPUT": str(self.dir / "output"), "GITHUB_STEP_SUMMARY": str(self.dir / "summary"),
        }
        return subprocess.run([ROOT / action / script], env={**base, **env}, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def publish(self, **env):
        return self.run_action("minio-artifacts", **{"INPUT_PATH": str(self.dir / "results"),
                                                     "INPUT_NAME": "rspec/0", **env})

    def index(self, **env):
        return self.run_action("minio-artifacts-index", **{"INPUT_REPORTS": str(self.dir / "reports"), **env})

    def test_publishes_every_file_and_a_page(self):
        result = self.publish(INPUT_FAILED="true")
        self.assertEqual(result.returncode, 0, result.stdout)
        shard = self.dir / "s3" / RUN / "rspec/0"
        self.assertEqual(sorted(str(p.relative_to(shard)) for p in shard.rglob("*") if p.is_file()),
                         ["capybara/login fails.png", "index.html", "rspec.xml", "test.log"])
        self.assertIn("capybara/login%20fails.png", (shard / "index.html").read_text())
        url = f"https://minio.test/{RUN}/rspec/0/index.html"
        self.assertIn(f"url={url}", (self.dir / "output").read_text())
        self.assertIn(url, (self.dir / "summary").read_text())

    def test_index_links_shards_with_junit_totals(self):
        self.publish()
        result = self.index()
        self.assertEqual(result.returncode, 0, result.stdout)
        page = (self.dir / "s3" / RUN / "index.html").read_text()
        self.assertIn('href="rspec/0/index.html"', page)
        self.assertIn("Failed tests (1)", page)
        self.assertIn("breaks &lt;b&gt;", page)
        self.assertIn(f"url=https://minio.test/{RUN}/index.html", (self.dir / "output").read_text())

    def test_index_works_without_reports(self):
        self.publish()
        self.index(INPUT_REPORTS="")
        self.assertIn('href="rspec/0/index.html"', (self.dir / "s3" / RUN / "index.html").read_text())

    def test_problems_warn_without_failing_the_job(self):
        for env in ({"MINIO_ARTIFACTS_BUCKET": ""}, {"FAKE_AWS_FAIL": "1"}):
            for action in (self.publish, self.index):
                with self.subTest(env=env, action=action.__name__):
                    result = action(**env)
                    self.assertEqual(result.returncode, 0, result.stdout)
                    self.assertIn("::warning", result.stdout)
        self.assertFalse((self.dir / "output").exists())

    def index_page(self, junit):
        """The run page for one shard with this JUnit report."""
        (self.dir / "reports/rspec-0/rspec.xml").write_text(junit)
        self.publish()
        result = self.index()
        self.assertNotIn("::warning", result.stdout)
        return (self.dir / "s3" / RUN / "index.html").read_text()

    def test_failure_text_of_each_reporter(self):
        # Shapes written by the real tools, shortened.
        cases = {
            "rspec": ('<testsuite><testcase name="a" file="./spec/a_spec.rb" time="1"><failure message="expected: 1"'
                      ' type="X">stack</failure></testcase></testsuite>', '<td class="msg">expected: 1</td>'),
            "cucumber-ruby": ('<testsuite><testcase classname="Login" name="User logs in" time="1">'
                              '<failure message="failed User logs in" type="failed"><![CDATA[Scenario: User logs in\n\n'
                              'Then boom\n\nMessage:\n]]><![CDATA[no text Hello (RuntimeError)]]></failure>'
                              '</testcase></testsuite>', '<td class="msg">no text Hello (RuntimeError)</td>'),
            "jest": ('<testsuites><testsuite><testcase name="adds" time="1"><failure>Error: not equal\n\nExpected: 2\n'
                     'Received: 3\n    at Object.toBe (a.js:1)</failure></testcase></testsuite></testsuites>',
                     '<td class="msg">Error: not equal\nExpected: 2\nReceived: 3</td>'),
            "go": ('<testsuites><testsuite><testcase classname="a" name="TestA" time="1"><failure message="Failed">'
                   '=== RUN   TestA\n    a_test.go:4: want 1 got 2\n--- FAIL: TestA (0.00s)\n</failure></testcase>'
                   '</testsuite></testsuites>', '<td class="msg">a_test.go:4: want 1 got 2</td>'),
        }
        for tool, (junit, expected) in cases.items():
            with self.subTest(tool=tool):
                self.assertIn(expected, self.index_page(junit))

    def test_go_reruns_count_once(self):
        fail = '<failure message="Failed">x</failure>'
        case = '<testcase classname="p" name="{}" time="1">{}</testcase>'.format
        page = self.index_page(
            '<testsuites><testsuite><properties><property name="go.version" value="go1.26"/></properties>'
            + case("TestFlaky", fail) + case("TestBroken", fail) + case("TestFlaky", "") + "</testsuite></testsuites>")
        self.assertIn("Failed tests (1)", page)
        self.assertIn('rspec/0</a></td><td>TestFlaky</td>', page.split("Retried, then passed (")[1])
        self.assertIn("<div>Tests</div><b>2</b>", page)
        page = self.index_page(
            '<testsuites><testsuite><properties><property name="go.version" value="go1.26"/></properties>'
            + case("TestBroken", fail) * 3 + "</testsuite></testsuites>")
        self.assertIn("Failed tests (1)", page)

    def test_same_name_outside_go_never_hides_a_failure(self):
        page = self.index_page('<testsuite><testcase name="a" time="1"><failure message="x"/></testcase>'
                               '<testcase name="a" time="1"/></testsuite>')
        self.assertIn("Failed tests (1)", page)

    def test_time_with_thousands_separator(self):
        self.assertIn("21m", self.index_page('<testsuite><testcase name="slow" time="1,234.5"/></testsuite>'))

    def shard_page(self, junit):
        (self.dir / "results/rspec.xml").write_text(junit)
        self.assertNotIn("::warning", self.publish().stdout)
        return (self.dir / "s3" / RUN / "rspec/0/index.html").read_text()

    def test_shard_page_lists_every_test(self):
        page = self.shard_page(
            '<testsuites><testsuite name="m.io/app/a"><testcase name="TestOK" time="0.5"/><testcase name="TestSkip" time="0">'
            '<skipped message="later"/></testcase></testsuite><testsuite name="m.io/app/b"><testcase name="TestBad" time="1">'
            '<failure message="Failed">=== RUN TestBad\nlog line\n    b_test.go:9: want &lt;1&gt;\n--- FAIL: TestBad</failure>'
            '</testcase></testsuite></testsuites>')
        self.assertIn("Tests (3)", page)
        self.assertIn("1 failed · 1 skipped · 1 passed", page)
        # The failing package is first and open, without the common module path.
        self.assertIn('<details class="group" open><summary>b ', page)
        self.assertLess(page.index("<summary>b "), page.index("<summary>a "))
        self.assertIn('<div class="msg">b_test.go:9: want &lt;1&gt;</div>', page)
        self.assertIn("log line", page)
        self.assertIn('<div class="msg">later</div>', page)

    def test_shard_page_lists_tests_outside_a_suite(self):
        self.assertIn("Tests (1)", self.shard_page('<testsuites><testcase name="node" time="0.1"/></testsuites>'))

    def test_shard_page_marks_go_reruns(self):
        page = self.shard_page(
            '<testsuites><testsuite name="p"><properties><property name="go.version" value="go1.26"/></properties>'
            '<testcase classname="p" name="T" time="1"><failure message="Failed">x</failure></testcase>'
            '<testcase classname="p" name="T" time="1"/></testsuite></testsuites>')
        self.assertIn("Tests (1)", page)
        self.assertIn('<td class="retried">retried</td>', page)

    def cache(self, operation, path, **env):
        (self.dir / "output").unlink(missing_ok=True)
        result = self.run_action("minio-cache", "cache.sh", **{
            "INPUT_OPERATION": operation, "INPUT_PATH": str(self.dir / path), "INPUT_KEY": "demo/gems/abc",
            "INPUT_SCOPE": "lts", "INPUT_ARCHIVE_NAME": "", "INPUT_BUCKET": "", "INPUT_NAMESPACE": "",
            "INPUT_OVERWRITE": "false", "AWS_MAX_ATTEMPTS": "1", **env})
        self.assertEqual(result.returncode, 0, result.stdout)
        return result.stdout, (self.dir / "output").read_text()

    def test_cache_round_trip(self):
        self.assertIn("cache-hit=false", self.cache("restore", "restored")[1])
        self.cache("save", "results")
        self.assertIn("cache-hit=true", self.cache("restore", "restored")[1])
        self.assertEqual((self.dir / "restored/test.log").read_text(), "log")

    def test_cache_is_immutable_unless_overwritten(self):
        self.cache("save", "results")
        (self.dir / "results/test.log").write_text("new")
        self.assertIn("already exists", self.cache("save", "results")[0])
        self.cache("restore", "first")
        self.assertEqual((self.dir / "first/test.log").read_text(), "log")
        self.cache("save", "results", INPUT_OVERWRITE="true")
        self.cache("restore", "second")
        self.assertEqual((self.dir / "second/test.log").read_text(), "new")

    def test_unreachable_cache_is_a_miss(self):
        for operation in ("restore", "save"):
            stdout, output = self.cache(operation, "results", FAKE_AWS_FAIL="1")
            self.assertIn("::warning", stdout)
            self.assertIn("cache-hit=false", output)


if __name__ == "__main__":
    unittest.main()
