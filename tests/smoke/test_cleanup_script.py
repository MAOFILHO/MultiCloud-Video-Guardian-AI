"""
Behaviour tests for aws_resource_cleanup.sh against a fake `aws` CLI.

No cloud credentials needed: a stub `aws` executable on PATH keeps a tiny
S3 state (one versioned bucket) in a JSON file and answers --query with
jmespath, like the real CLI. SQS queues and DynamoDB tables report
"not found" so only the S3 path is exercised.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent
SCRIPT = PROJECT_ROOT / "aws_resource_cleanup.sh"

FAKE_AWS = r'''
import json, os, sys
import jmespath

state_path = os.environ["FAKE_AWS_STATE"]
state = json.load(open(state_path))
args = sys.argv[1:]

def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default

def save():
    json.dump(state, open(state_path, "w"))

def out(resp):
    query = opt("--query")
    if query:
        try:
            resp = jmespath.search(query, resp)
        except jmespath.exceptions.JMESPathError as e:
            print(f"Bad value for --query: {e}", file=sys.stderr)
            sys.exit(255)
    if opt("--output", "json") == "text":
        if isinstance(resp, list):
            print("\t".join(str(x) for x in resp))
        else:
            print("None" if resp is None else resp)
    else:
        print(json.dumps(resp))
    sys.exit(0)

def listing():
    resp = {}
    if state["versions"]:
        resp["Versions"] = [dict(v, IsLatest=False) for v in state["versions"]]
    if state["markers"]:
        resp["DeleteMarkers"] = [dict(m, IsLatest=True) for m in state["markers"]]
    return resp

cmd = args[:2]
if cmd == ["sts", "get-caller-identity"]:
    out({"Account": "123456789012"})
if cmd == ["configure", "get"]:
    print("us-west-2"); sys.exit(0)
if cmd == ["s3api", "head-bucket"]:
    sys.exit(0 if state["bucket"] else 254)
if cmd == ["s3api", "list-objects-v2"]:
    out({})  # every key is hidden behind a delete marker
if cmd == ["s3api", "list-object-versions"]:
    out(listing())
if cmd == ["s3api", "get-bucket-versioning"]:
    out({"Status": "Enabled"})
if cmd == ["s3", "rm"]:
    sys.exit(0)  # no current objects to remove
if cmd == ["s3api", "delete-objects"]:
    req = json.load(open(opt("--delete").removeprefix("file://")))
    gone = {(o["Key"], o["VersionId"]) for o in (req.get("Objects") or [])}
    state["versions"] = [v for v in state["versions"] if (v["Key"], v["VersionId"]) not in gone]
    state["markers"] = [m for m in state["markers"] if (m["Key"], m["VersionId"]) not in gone]
    save(); out({"Deleted": [{"Key": k, "VersionId": v} for k, v in gone]})
if cmd == ["s3", "rb"]:
    if state["rb_fails"] or state["versions"] or state["markers"]:
        print("remove_bucket failed: BucketNotEmpty", file=sys.stderr); sys.exit(1)
    state["bucket"] = False; save(); print("remove_bucket: ok"); sys.exit(0)
if cmd[0] in ("sqs", "dynamodb"):
    print("not found", file=sys.stderr); sys.exit(254)
print(f"fake aws: unhandled {args}", file=sys.stderr)
sys.exit(2)
'''


def run_cleanup(tmp_path, rb_fails=False):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "aws"
    fake.write_text(f"#!{sys.executable}\n{FAKE_AWS}")
    fake.chmod(0o755)

    state_file = tmp_path / "state.json"
    state_file.write_text(json.dumps({
        "bucket": True,
        "rb_fails": rb_fails,
        "versions": [{"Key": "videos/a.mp4", "VersionId": "v1"}],
        "markers": [{"Key": "videos/a.mp4", "VersionId": "m1"}],
    }))

    env = dict(os.environ,
               PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
               FAKE_AWS_STATE=str(state_file),
               AWS_REGION="us-west-2",
               TMPDIR=str(tmp_path))
    proc = subprocess.run(["bash", str(SCRIPT)], input="yes\n", env=env,
                          capture_output=True, text=True, timeout=120)
    return proc, json.loads(state_file.read_text())


@pytest.mark.skipif(sys.platform == "win32", reason="needs bash")
def test_cleanup_empties_and_deletes_versioned_bucket(tmp_path):
    proc, state = run_cleanup(tmp_path)
    output = proc.stdout + proc.stderr
    assert "syntax error" not in output, output
    assert state["versions"] == [] and state["markers"] == [], output
    assert state["bucket"] is False, output
    assert proc.returncode == 0, output


@pytest.mark.skipif(sys.platform == "win32", reason="needs bash")
def test_cleanup_reports_failure_when_bucket_survives(tmp_path):
    proc, state = run_cleanup(tmp_path, rb_fails=True)
    output = proc.stdout + proc.stderr
    assert state["bucket"] is True
    assert "deleted successfully" not in output, output
    assert proc.returncode != 0, output
