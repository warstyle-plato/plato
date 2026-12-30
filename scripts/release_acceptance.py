"""Read-only, stdlib-only fixtures from the approved main tree. No PR checkout."""
import datetime
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def git(*args):
    return subprocess.check_output(["git", *args])


def verify(number, source, base):
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (source, base)):
        raise ValueError("invalid SHA")
    if git("rev-parse", "HEAD").decode().strip() != base:
        raise ValueError("unexpected policy revision")
    tree = git("merge-tree", "--write-tree", base, source).decode().strip()
    if not re.fullmatch("[0-9a-f]{40}", tree):
        raise ValueError("merge failed")
    # Refuse even a single extra path or a different mode/blob on integration.
    original = git("merge-base", source, base).decode().strip()
    def delta(left, right):
        return git("diff", "--raw", "--no-abbrev", "--no-renames", "-z", left, right)
    if not delta(base, tree) or delta(original, source) != delta(base, tree):
        raise ValueError("candidate overlaps a changed base")
    return tree


def telegram():
    import developaid_editorial_outbox as box
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ledger"
        for env in ({}, {"DEVELOPAID_EDITORIAL_OUTBOX_ENABLED": "1"}):
            result = box.deliver_editorial_outbox(object(), path, env=env)
            if result != ("public_staging_not_approved" if env else "disabled") or path.exists():
                raise ValueError("unsafe default")
        box.initialize_ledger_once(path)
        issue = datetime.date(2026, 12, 28)
        ledger = box.Ledger(path)
        ledger.initialize(box.Edition(issue, "1"*64, ("fixture",), b""), -10012345, "a"*40)
        if ledger.claim(issue.isoformat(), 0) != "claimed":
            raise ValueError("initial claim")
        ledger.db.close()
        reopened = box.Ledger(path)
        if reopened.claim(issue.isoformat(), 0) != "attempted":
            raise ValueError("ambiguous part could be resent")
        reopened.db.close()


def schedule():
    from developaid_schedule_weighted_forecast import calculate
    from developaid_gpr_work_forecast import executive_summary
    cut = "2026-12-24"
    for start, expected in (("2026-02-20", "2028-04-22"), ("2027-03-15", "2027-06-20")):
        item = dict(id="K2-37", weight=1, start=start, end="2027-06-20", progress=0,
                    source_date="2026-12-17", object="К2", group="Благоустройство")
        forecast = calculate([item], cut, target="2027-09-30")
        view = executive_summary(dict(cut=cut, weighted_construction_forecast=forecast))
        if forecast["finish"] != expected:
            raise ValueError("duration scenario lost")
        if start < cut:
            if view["finish"] is not None or "485" not in forecast["start_warning"]:
                raise ValueError("unsupported executive date")
        elif view["finish"] != expected or forecast["start_warning"]:
            raise ValueError("future start suppressed")


if __name__ == "__main__":
    import runpy
    policy = runpy.run_path(str(Path(__file__).with_name("auto_release.py")))
    number, source, base = (os.environ[k] for k in ("NUMBER", "SOURCE", "BASE"))
    if str(int(number)) != number or policy["PROTOCOLS"][int(number)] != source:
        raise ValueError("no independently admitted source")
    tree = verify(number, source, base)
    modules = {"1352": ["developaid_editorial_outbox"],
               "1357": ["developaid_schedule_weighted_forecast", "developaid_gpr_work_forecast", "developaid_schedule_visual"]}
    with tempfile.TemporaryDirectory() as directory:
        for module in modules[number]:
            path = module + ".py"
            Path(directory, path).write_bytes(git("show", tree + ":" + path))
        sys.path.append(directory)
        {"1352": telegram, "1357": schedule}[number]()
    print("verified", number, source, base, tree)
