"""Read-only, stdlib-only fixtures from the approved main tree. No PR checkout."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def git(*args):
    return subprocess.check_output(["git", *args])


SALES_DELTAS = {
    1364: {
        "804b03ee2ef0d6f665cb7ed17330b50fe6a914950dcbc9c57ec123c0b1b2f63c",  # after none
        "e97e6e113d971d241188456581884be822d66e8e333ad4108c1ba517acdff240",  # after (1365,)
        "3f271b06ebe178bd92f22684e504ce41978999c690d83443527b7aab4cc8c7b8",  # after (1365, 1366)
        "9fc70a3983322e95ae257e554d231583aea437fcc863afc3f0a4d17c52f74bdd",  # after (1366,)
    },
    1365: {
        "facbf8975bfdd9fe6bffd4a0b58d6ca20d91662b6bda1b1cfd54588021b381f8",  # after (1364,)
        "a5f9e17d0cf65c7a2d03ff877b928529b2d0ab520ded8d3dc6d75bde2fa82c54",  # after (1364, 1366)
        "c7f45338f288473c9b7513f153b883802f7afc79bdce322f5806536a63e802eb",  # after none
        "2a5115bd20ee064c46b1cb42a548629d0f5ade5bc7ca45c244ad20b4f5cd3fae",  # after (1366,)
    },
    1366: {
        "8b8455aaff7eee5e7bf7242a0e78f326fb2b39b44b5eed846b0c6dbab5071ee2",  # after (1364, 1365)
        "2835c9f34776999c680ff5629540a889e0ea3d3885f467241fb707f7adf97923",  # after (1364,)
        "efc3d479f6850e5e78d24e44804feb9e91bc58147357d64f45f2809fdab60cf8",  # after (1365,)
        "c879245f811c5ed37bd41e5cc5a9ae889f7cdbe35f98eeb7ef556eff60991320",  # after none
    },
}


def check_sales_delta(number, delta):
    if hashlib.sha256(delta).hexdigest() not in SALES_DELTAS[number]:
        raise ValueError("unreviewed sales integration")


def verify(number, source, base, sales=None):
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
    if int(number) in (sales or {}):
        if sales[int(number)] != source:
            raise ValueError("unexpected sales SHA")
        # Every combination of the three overlapping, independently reviewed
        # patches is pinned, including the complete before/after blob IDs.
        check_sales_delta(int(number), delta(base, tree))
    elif not delta(base, tree) or delta(original, source) != delta(base, tree):
        raise ValueError("candidate overlaps a changed base")
    return tree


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


COPY_FILES = ("developaid_gpr_work_forecast.py", "developaid_monitor_page.py")
START = "Старт работ не подтверждён."
ALTERNATIVES = (START, "Начало работ не подтверждено.", "Нет подтверждения начала работ.")
FRONT_DELTA = "8b50b429231a2ed181adf6f4c80f0d4edaa6b4b42fea31248c5ef3bc0015f912"


def check_copy(before, after):
    # Require one unambiguous, identical transition on both user surfaces.
    def variant(blobs):
        matches = [word for word in ALTERNATIVES if all(
            blob.count(word.encode()) == 1 for blob in blobs)]
        if len(matches) != 1:
            raise ValueError("ambiguous wording")
        return matches[0].encode()
    old, new = variant(before), variant(after)
    if old == new or [b.replace(old, new) for b in before] != after:
        raise ValueError("unexpected change")


def classify(base, tree, fronts):
    delta = git("diff", "--raw", "--no-abbrev", "--no-renames", "-z", base, tree)
    if fronts:
        if hashlib.sha256(delta).hexdigest() != FRONT_DELTA:
            raise ValueError("unexpected forecast delta")
        return
    if git("diff", "--no-renames", "--name-only", "-z", base, tree) != (
            "\0".join(COPY_FILES) + "\0").encode():
        raise ValueError("unexpected scope")
    def files(ref):
        values = []
        for name in COPY_FILES:
            if not git("ls-tree", ref, "--", name).startswith(b"100644 blob "):
                raise ValueError("unexpected mode")
            values.append(git("show", ref + ":" + name))
        return values
    check_copy(files(base), files(tree))


def groups():
    from developaid_schedule_weighted_forecast import calculate, front_balance
    from datetime import date
    rows = [dict(id=k, weight=2, group="K3", start="2026-10-01", end="2027-04-01",
                 source_date="2026-12-17", progress=p, origin="weekly_gpr")
            for k, p in (("A", .5), ("B", 0))]
    history = {"A": [(date(2026, 11, 6), .48, "weekly_gpr"),
                     (date(2026, 12, 17), .5, "weekly_gpr")]}
    result = calculate(rows, "2026-12-29", target="2027-09-30", history=history)
    view = front_balance(rows, result)
    a, b = view["groups"]["K3"]
    if (a["remaining"] != 1 or not a["observed"] or b["remaining"] != 2
            or not b["needs_start"] or b["observed"] is not None
            or b["observed_pp"] is not None or view["post_rnv"] is not None
            or "недостаточно данных" not in view["details"][1]):
        raise ValueError("coverage or RNV regression")


def sales_fixture(number, tree):
    import types
    room = types.ModuleType("salesroom")
    # Only the pinned salesroom blob is loaded. No PR dependencies or tests.
    exec(git("show", tree + ":market_search/salesroom.py"), room.__dict__)
    row = "Текущих броней: 2 квартира № 15, 41 кв.м. паркинг № 9, 15 кв.м. дата сделки 01.02.2027"
    if number == 1364:
        lots = room.booked_lots(row)
        if len(lots) != 1 or lots[0]["deal_day"] or room.parking_dates(row)["9"][1] != "2027-02-01":
            raise ValueError("mixed booking regression")
    elif number == 1365:
        data = room.append_message(None, "2027-02-01", "", row)
        data = room.append_message(data, "2027-02-02", "", "Текущих броней: 2 квартира № 15")
        if (not room.booking_coverage(data, "2027-02-02")
                or room.booking_coverage(data, "2027-02-01")
                or room.booked_lots("Текущих броней: 0") != []
                or room.booked_lots("Текущих броней: 2 квартира № 15") is not None):
            raise ValueError("missing report regression")
    elif number == 1366:
        for label in ("Север", "Юг", "", "Север / Юг"):
            text = f"Добрый вечер! Отчёт за 01.02.2027 г. {label} Встречи за день - 1 " + row
            if room.report_in_scope(text, "Север", "Север") != (label == "Север"):
                raise ValueError("sales isolation regression")
    else:
        raise ValueError("unknown fixture")


if __name__ == "__main__":
    import runpy
    policy = runpy.run_path(str(Path(__file__).with_name("auto_release.py")))
    number, source, base = (os.environ[k] for k in ("NUMBER", "SOURCE", "BASE"))
    if not re.fullmatch("[1-9][0-9]*", number):
        raise ValueError("invalid PR")
    tree = verify(number, source, base, policy["SALES"])
    if int(number) in policy["SALES"]:
        sales_fixture(int(number), tree)
        print("verified sales", number, source, base, tree)
        sys.exit(0)
    fronts = number == "1358" and source == policy["FRONTS"]
    classify(base, tree, fronts)
    # Load only after verifying the exact reviewed delta or regenerating every
    # changed byte from trusted main. No PR tests, site hooks or checkout.
    with tempfile.TemporaryDirectory() as directory:
        for path in ("developaid_schedule_weighted_forecast.py", COPY_FILES[0],
                     "developaid_schedule_visual.py"):
            Path(directory, path).write_bytes(git("show", tree + ":" + path))
        sys.path.append(directory)
        schedule()
        if fronts:
            groups()
    print("verified", number, source, base, tree)
