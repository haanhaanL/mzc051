import csv, json, os, re
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import httpx

ID = "567563613"
DAILY = f"https://yobang.tencentmusic.com/unichartsapi/yobang/daily/chart/detail/all?itemId={ID}"
WEEKLY = f"https://yobang.tencentmusic.com/unichartsapi/v1/songs/{ID}/charts_detail"
HEAD = {"User-Agent": "Mozilla/5.0", "Referer": "https://yobang.tencentmusic.com/"}

COLS_DAILY = ["时间", "榜单", "排名", "综合得分", "涨幅",
              "播放热度", "播放热度涨幅",
              "畅销度", "畅销度涨幅",
              "推荐度", "推荐度涨幅"]
COLS_WEEKLY = COLS_DAILY + ["综合得分原值", "综合原值涨幅"]

BJ = timezone(timedelta(hours=8))
DIMS = ["播放热度", "畅销度", "推荐度"]


def _parse_raw_json(c, url):
    """把 JSON 里的数字保留为原始字面量字符串，避免 float 转换丢精度。"""
    return json.loads(c.get(url).text, parse_float=str, parse_int=str)


def get_daily(c):
    d = _parse_raw_json(c, DAILY)["data"][0]
    e = d.get("extend") or {}
    return {
        "榜单": "日榜",
        "排名": d["rank"],
        "综合得分": d["score"],
        "涨幅": d["incrScore"] or "",
        "播放热度": e.get("playIndex") or "",
        "畅销度": e.get("payIndex") or "",
        "推荐度": e.get("popIndex") or "",
    }


def get_weekly(c):
    d = _parse_raw_json(c, WEEKLY)["data"][0]
    try:
        idx = {int(x["code"]): x["index"] for x in d.get("classifyIndices") or []}
    except (TypeError, ValueError):
        idx = {int(float(x["code"])): x["index"] for x in d.get("classifyIndices") or []}
    return {
        "榜单": "周榜",
        "排名": d["curRank"],
        "综合得分": d["uniIndex"],
        "涨幅": d["indexThanPre"] or "",
        "播放热度": idx.get(1) or "",
        "畅销度": idx.get(4) or "",
        "推荐度": idx.get(5) or "",
        "综合得分原值": d.get("uniIndexNew") or "",
    }


def read_last_row(path, chart_type):
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in reversed(rows):
        if r.get("榜单") == chart_type:
            return r
    return None


def calc_delta(cur, prev):
    try:
        d = Decimal(str(cur).strip()) - Decimal(str(prev).strip())
        return f"{d:.2f}"
    except (TypeError, ValueError, ArithmeticError, AttributeError, AssertionError):
        return ""


def _to_float(v):
    try:
        return Decimal(str(v).strip())
    except (TypeError, ValueError, ArithmeticError, AssertionError):
        return None


def _dec_places(v):
    """按数值字面量统计真实小数位数（支持科学计数法，如 1.23E-2）。"""
    s = str(v).strip()
    if not s or s in ("-", "None", "null"):
        return 0
    try:
        t = Decimal(s).as_tuple()
    except (ValueError, ArithmeticError, AssertionError):
        return 0
    return max(0, -t.exponent)


def _clean(v):
    """归一化为可计算的原始字面量字符串，无效值返回 None。"""
    if v is None:
        return None
    s = str(v).strip()
    if not s or s in ("-", "None", "null"):
        return None
    return s


def _delta_keep_places(cur, prev):
    """按两个操作数中小数位更多的位数保留差值（Decimal 精确计算）。"""
    cur = _clean(cur)
    prev = _clean(prev)
    if cur is None or prev is None:
        return ""
    try:
        dp = max(_dec_places(cur), _dec_places(prev))
        d = Decimal(cur) - Decimal(prev)
        return format(d, f".{dp}f")
    except (ArithmeticError, AssertionError):
        return ""


def save(path, row):
    is_daily = row["榜单"] == "日榜"
    cols = COLS_DAILY if is_daily else COLS_WEEKLY
    last = read_last_row(path, row["榜单"])

    now = datetime.now(BJ)
    is_early_daily = (
        is_daily
        and (now.hour, now.minute) >= (0, 20)
        and (now.hour, now.minute) <= (6, 0)
    )

    is_monday_early_weekly = (
        not is_daily
        and now.weekday() == 0
        and (now.hour, now.minute) >= (0, 20)
        and (now.hour, now.minute) <= (0, 30)
    )

    score_change = (row.get("涨幅") or "").strip()
    if is_early_daily or is_monday_early_weekly:
        score_change = "-"
    else:
        if not score_change and last:
            score_change = calc_delta(row["综合得分"], last.get("综合得分"))

    is_daily_0605 = is_daily and now.hour == 6 and now.minute == 5

    dim_changes = {}
    for d in DIMS:
        if is_daily_0605:
            dim_changes[d] = "-"
        elif is_early_daily:
            dim_changes[d] = "-"
        elif is_monday_early_weekly:
            dim_changes[d] = "-"
        else:
            dim_changes[d] = calc_delta(row[d], last.get(d)) if last else ""

    raw_change = ""
    if is_monday_early_weekly:
        raw_change = "-"
    elif not is_daily and last:
        raw_change = _delta_keep_places(
            row.get("综合得分原值", ""), last.get("综合得分原值")
        )

    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new:
            w.writerow(cols)
        out = [
            now.strftime("%Y/%m/%d %H:%M"),
            row["榜单"], row["排名"], row["综合得分"], score_change,
            row["播放热度"], dim_changes["播放热度"],
            row["畅销度"], dim_changes["畅销度"],
            row["推荐度"], dim_changes["推荐度"],
        ]
        if not is_daily:
            out.append(row.get("综合得分原值", ""))
            out.append(raw_change)
        w.writerow(out)
    print("写入", path, row["榜单"], row["综合得分"], score_change)


# ========== 自动生成 combined_05.csv ==========
COMBINED_05 = "combined_05.csv"
COMBINED_05_COLS = COLS_WEEKLY


def _parse_time(s):
    m = re.search(r"(\d{4})/(\d{2})/(\d{2})\s+(\d{1,2}):(\d{2})", s or "")
    if not m:
        return None
    return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                    int(m.group(4)), int(m.group(5)))


def _read_rows(path):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for c in COMBINED_05_COLS:
            r[c] = r.get(c) or ""
        r["_dt"] = _parse_time(r.get("时间", ""))
    return [r for r in rows if r["_dt"]]


def _delta(cur, prev):
    a = _to_float(cur)
    b = _to_float(prev)
    if a is None or b is None:
        return ""
    return f"{a - b:.2f}"


def _is_monday_025(dt):
    return dt.weekday() == 0 and dt.hour == 0 and dt.minute == 25


def _is_monday_105(dt):
    return dt.weekday() == 0 and dt.hour == 1 and dt.minute == 5


def _is_six_five(dt):
    return dt.hour == 6 and dt.minute == 5


def _build_daily_05(rows):
    """日榜：只取 05 分，6:05 读官方涨幅，其余与前一条 05 分作差"""
    rows = sorted([r for r in rows if r["_dt"].minute == 5], key=lambda r: r["_dt"])
    out = []
    prev = None
    for r in rows:
        dt = r["_dt"]
        rec = {c: r.get(c, "") for c in COMBINED_05_COLS}
        rec["时间"] = r.get("时间", "")
        rec["榜单"] = "日榜"

        if _is_six_five(dt):
            rec["涨幅"] = r.get("涨幅", "")
            for d in DIMS:
                rec[f"{d}涨幅"] = r.get(f"{d}涨幅", "")
        else:
            if prev is None:
                rec["涨幅"] = ""
                for d in DIMS:
                    rec[f"{d}涨幅"] = ""
            else:
                rec["涨幅"] = _delta(r.get("综合得分"), prev.get("综合得分"))
                for d in DIMS:
                    rec[f"{d}涨幅"] = _delta(r.get(d), prev.get(d))

        out.append(rec)
        prev = r
    return out


def _build_weekly_05(rows):
    """
    周榜：只取 05 分。
    周一 1:05 与周一 0:25 作差（0:25 从 weekly.csv 找，不进入输出）。
    其余 05 分与前一条 05 分作差。
    综合原值涨幅按两个操作数中小数位更多的位数保留。
    """
    rows_all = sorted(rows, key=lambda r: r["_dt"])
    rows_05 = [r for r in rows_all if r["_dt"].minute == 5]

    monday_025 = {}
    for r in rows_all:
        if _is_monday_025(r["_dt"]):
            monday_025[r["_dt"].date()] = r

    out = []
    prev = None
    for r in rows_05:
        dt = r["_dt"]
        rec = {c: r.get(c, "") for c in COMBINED_05_COLS}
        rec["时间"] = r.get("时间", "")
        rec["榜单"] = "周榜"

        if _is_monday_105(dt):
            base = monday_025.get(dt.date())
            if base:
                rec["涨幅"] = _delta(r.get("综合得分"), base.get("综合得分"))
                for d in DIMS:
                    rec[f"{d}涨幅"] = _delta(r.get(d), base.get(d))
                rec["综合原值涨幅"] = _delta_keep_places(
                    r.get("综合得分原值"), base.get("综合得分原值")
                )
            else:
                rec["涨幅"] = r.get("涨幅", "")
                for d in DIMS:
                    rec[f"{d}涨幅"] = r.get(f"{d}涨幅", "")
                rec["综合原值涨幅"] = ""
        else:
            if prev is None:
                rec["涨幅"] = ""
                for d in DIMS:
                    rec[f"{d}涨幅"] = ""
                rec["综合原值涨幅"] = ""
            else:
                rec["涨幅"] = _delta(r.get("综合得分"), prev.get("综合得分"))
                for d in DIMS:
                    rec[f"{d}涨幅"] = _delta(r.get(d), prev.get(d))
                rec["综合原值涨幅"] = _delta_keep_places(
                    r.get("综合得分原值"), prev.get("综合得分原值")
                )

        out.append(rec)
        prev = r
    return out


def export_combined_05():
    daily_rows = _read_rows("daily.csv")
    weekly_rows = _read_rows("weekly.csv")

    daily_05 = _build_daily_05(daily_rows)
    weekly_05 = _build_weekly_05(weekly_rows)

    by_time = {}
    for rec in daily_05:
        by_time.setdefault(rec["时间"], {})["日榜"] = rec
    for rec in weekly_05:
        by_time.setdefault(rec["时间"], {})["周榜"] = rec

    merged = []
    for key in sorted(by_time.keys(), key=lambda k: _parse_time(k) or datetime.min):
        group = by_time[key]
        if "日榜" in group:
            merged.append(group["日榜"])
        if "周榜" in group:
            merged.append(group["周榜"])

    with open(COMBINED_05, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COMBINED_05_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(merged)

    print(f"写入 {COMBINED_05}，共 {len(merged)} 行（日榜 {len(daily_05)} 条，周榜 {len(weekly_05)} 条）")


# ========== 主流程 ==========
with httpx.Client(headers=HEAD, timeout=20) as c:
    save("daily.csv", get_daily(c))
    save("weekly.csv", get_weekly(c))

# 每次运行都重新生成 combined_05.csv（全量覆盖）
try:
    export_combined_05()
except Exception as e:
    print("combined_05.csv 生成失败：", e)
