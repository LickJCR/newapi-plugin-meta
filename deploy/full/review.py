"""Read a minimal site-owner export. No network, database or account access."""

import csv
import re
import sys
from decimal import Decimal, localcontext

from archive import require

FIELDS = ("task_id", "channel_id", "submit_time", "status", "retained_quota",
          "reserved_input_seconds", "requested_output_seconds", "read_retries", "review_reason")
FACTS = ("task_id", "channel_id", "input_video_seconds", "output_video_seconds",
         "frozen_quota_per_second", "confirmed_net_quota")


def read(stream, names):
    rows = csv.DictReader(stream, strict=True)
    require(rows.fieldnames == list(names), "请使用指定的 CSV 表头，空输入不能作为核对成功的证据")
    result = {}
    for row in rows:
        require(None not in row and all(row.values()) and
                re.fullmatch(r"task_[A-Za-z0-9_-]{1,180}", row["task_id"]) and
                re.fullmatch(r"[1-9][0-9]{0,17}", row["channel_id"]), "核对记录格式错误")
        require(row["task_id"] not in result, "同一任务存在重复记录，请先核清")
        result[row["task_id"]] = row
    return result


def number(s, lo, hi, integer=False):
    require(re.fullmatch(r"(0|[1-9][0-9]{0,17})(\.[0-9]{1,9})?", s), "计费数字格式无效")
    n = Decimal(s)
    require(lo <= n <= hi and (not integer or n == int(n)), "用量或额度超出有效范围")
    return n


def review(report, facts=None):
    # Validate the whole input before printing any rows or a 'clear' result.
    try:
        tasks = read(report, FIELDS)
        evidence = read(facts, FACTS) if facts is not None else {}
    except (csv.Error, UnicodeError):
        raise ValueError("无法读取核对 CSV，请检查编码和格式") from None
    require(evidence.keys() <= tasks.keys(), "凭证包含清单以外的任务")
    result = []
    for tid, row in tasks.items():
        require(row["status"] == "SUCCESS" and row["review_reason"] == "incomplete"
                and row["reserved_input_seconds"] == "30" and row["read_retries"] == "2",
                "清单中有不属于本流程的任务")
        number(row["submit_time"], 1, 10**12, True)
        number(row["requested_output_seconds"], 4, 30, True)
        hold = number(row["retained_quota"], 0, 10**18, True)
        note = "等待官方用量及账本凭证"
        if tid in evidence:
            e = evidence[tid]
            require(e["channel_id"] == row["channel_id"], "凭证渠道与任务不一致")
            inp = number(e["input_video_seconds"], 0, 30)
            out = number(e["output_video_seconds"], 4, 30, True)
            rate = number(e["frozen_quota_per_second"], 0, 10**15)
            net = number(e["confirmed_net_quota"], 0, 10**18, True)
            with localcontext() as ctx:
                ctx.prec = 50
                charge = rate * (inp + out)
                delta = charge - net
                if charge != int(charge):
                    note = "需核对宿主舍入规则"
                elif not delta:
                    note = "已平账，勿重复处理"
                else:
                    note = ("待复核退回 " if delta < 0 else "待复核补收 ") + str(abs(int(delta)))
        result.append(f"{tid} 渠道 {row['channel_id']} 任务额度 {hold} · {note}")
    return result


def run(path):
    if path:
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = review(sys.stdin, f)
    else:
        rows = review(sys.stdin)
    for line in rows:
        print(line)
    print(f"原版标记 {len(rows)} 条。只读，未修改账户或任务。")
    # Exit 2 is an alert on the original marker, even after manual adjustment.
    if rows:
        raise SystemExit(2)
