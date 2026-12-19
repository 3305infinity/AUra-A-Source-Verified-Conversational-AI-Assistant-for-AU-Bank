"""Cost model for the AUra deployment, built only from verified AWS rates.

Every rate here was read from the AWS Price List bulk API on 2026-12-18
(`Publication Date 2026-12-18T20:17:57Z`, OfferCode per service, region
`ap-south-1` / CloudFront India). None is copied from a pricing web page or
from memory. The *quantities* are estimates and are labelled as such in the
report; the rates are not.

Run: .venv/Scripts/python.exe scripts/aws_cost_model.py
"""

from __future__ import annotations

from dataclasses import dataclass, field

# --------------------------------------------------------------------------- #
# Verified rates (USD). Source: AWS Price List bulk API, 2026-12-18.
# --------------------------------------------------------------------------- #
RATE = {
    "t3.medium_hr": 0.0448,  # AmazonEC2 ap-south-1, Linux/Shared/No License
    "t3.large_hr": 0.0896,  # AmazonEC2 ap-south-1, Linux/Shared/No License
    "gp3_gb_mo": 0.0912,  # AmazonEC2 ap-south-1, APS3-EBS:VolumeUsage.gp3
    "gp3_iops_mo": 0.0057,  # beyond the 3,000 included IOPS
    "snapshot_gb_mo": 0.05,  # APS3-EBS:SnapshotUsage (standard tier, NOT the
    # $0.0125 archive tier -- APS3-EBS:SnapshotArchiveStorage, which is a
    # different product and does not apply to ordinary snapshots)
    "t3_cpu_credit_vcpu_hr": 0.05,  # APS3-CPUCredits:t3, Linux (T3CPUCredits)
    "s3_std_gb_mo": 0.025,  # AmazonS3 ap-south-1, first 50 TB
    "s3_put_per_req": 0.000005,  # $0.005 / 1,000 PUT
    "s3_get_per_req": 0.0000004,  # $0.004 / 10,000 GET
    "ecr_gb_mo": 0.10,  # AmazonECR ap-south-1
    "cw_alarm_mo": 0.10,  # APS3-CW:AlarmMonitorUsage (standard resolution)
    "cw_logs_ingest_gb": 0.67,  # APS3-DataProcessing-Bytes, Standard log class
    "cw_logs_store_gb_mo": 0.03,  # APS3-TimedStorage-ByteHrs
    "cf_dto_gb": 0.109,  # AmazonCloudFront IN-DataTransfer-Out-Bytes
    "cf_https_per_req": 0.0000012,  # IN-Requests-Tier2-HTTPS ($0.012 / 10,000)
    "ec2_dto_gb": 0.1093,  # AWSDataTransfer ap-south-1, first 10 TB
    "secrets_mgr_mo": 0.40,  # AWSSecretsManager, per secret
    # Bedrock ap-south-1, per 1K tokens
    "nova_lite_in_1k": 0.0000710,
    "nova_lite_out_1k": 0.0002840,
    "nova_pro_in_1k": 0.0016450,
    "nova_pro_out_1k": 0.0018800,
}

DAYS = 14
HOURS_PER_MONTH = 730.0  # AWS convention for GB-month proration

# T3 instances are burstable. Each vCPU earns credits at a baseline rate and
# spends them above it; in the default `unlimited` mode, running above baseline
# for longer than the accrued balance bills SURPLUS CREDITS at the rate above.
# This is a real line that the first version of this model omitted entirely.
#
# Baselines are AWS's published per-vCPU figures for the T3 family.
T3_BASELINE = {"t3.medium": 0.20, "t3.large": 0.30}  # fraction of each vCPU
VCPUS = {"t3.medium": 2, "t3.large": 2}  # identical -- see the report

# Measured locally (REQUEST_Y_LOCAL_READINESS_REPORT.md): under concurrency 4
# the API process sat at 97.4% of a single vCPU. Expressed as whole vCPUs of
# the instance, that is the sustained draw while answering.
MEASURED_BUSY_VCPU = 0.974

# How many hours of the window are actually spent at that draw. A demo is idle
# most of the time and idle time *earns* credits back, so this is bounded
# rather than assumed: 8 h is a generous active total for a judged demo.
ACTIVE_HOURS_DEMO = 8.0


def surplus_credit_cost(instance: str, active_hours: float) -> tuple[float, str]:
    """Cost of running above baseline for `active_hours`, in `unlimited` mode.

    Ignores the accrued balance, so it is an upper bound for that many hours:
    in practice idle time earns credits that absorb part of this.
    """
    baseline_vcpu = T3_BASELINE[instance] * VCPUS[instance]
    surplus_per_hour = max(0.0, MEASURED_BUSY_VCPU - baseline_vcpu)
    cost = surplus_per_hour * active_hours * RATE["t3_cpu_credit_vcpu_hr"]
    basis = (
        f"{active_hours:g} h above baseline x "
        f"({MEASURED_BUSY_VCPU:.3f} - {baseline_vcpu:.2f}) vCPU x "
        f"${RATE['t3_cpu_credit_vcpu_hr']}/vCPU-h"
    )
    return cost, basis


@dataclass
class Line:
    name: str
    amount: float
    basis: str
    estimated_qty: bool = True


@dataclass
class Scenario:
    label: str
    lines: list[Line] = field(default_factory=list)

    def add(self, name: str, amount: float, basis: str, estimated_qty: bool = True) -> None:
        self.lines.append(Line(name, amount, basis, estimated_qty))

    @property
    def total(self) -> float:
        return sum(line.amount for line in self.lines)


def gb_month_fraction(days: int) -> float:
    """Storage is billed per GB-month; prorate by days."""
    return days * 24 / HOURS_PER_MONTH


def build(instance: str, hours_per_day: float, days: int = DAYS) -> Scenario:
    frac = gb_month_fraction(days)
    hourly = RATE[f"{instance}_hr"]
    running_hours = hours_per_day * days

    s = Scenario(f"{instance}, {hours_per_day:g} h/day for {days} days")

    # --- compute -----------------------------------------------------------
    s.add(
        f"EC2 {instance} compute",
        hourly * running_hours,
        f"{running_hours:g} h x ${hourly}/h",
        estimated_qty=(hours_per_day != 24),
    )

    # Surplus CPU credits, capped at the hours the instance is actually up.
    credit_hours = min(ACTIVE_HOURS_DEMO, running_hours)
    credit_cost, credit_basis = surplus_credit_cost(instance, credit_hours)
    s.add(f"T3 surplus CPU credits, ~{credit_hours:g} active h", credit_cost, credit_basis)

    # --- storage: charged whether or not the instance is running -----------
    s.add(
        "EBS gp3 root, 30 GB",
        30 * RATE["gp3_gb_mo"] * frac,
        f"30 GB x ${RATE['gp3_gb_mo']}/GB-mo x {frac:.3f}",
    )
    s.add(
        "EBS snapshots, ~12 GB avg",
        12 * RATE["snapshot_gb_mo"] * frac,
        f"12 GB x ${RATE['snapshot_gb_mo']}/GB-mo x {frac:.3f}",
    )
    s.add(
        "ECR, ~5 GB (2 image versions)",
        5 * RATE["ecr_gb_mo"] * frac,
        f"5 GB x ${RATE['ecr_gb_mo']}/GB-mo x {frac:.3f}",
    )
    s.add(
        "S3 backups, ~5 GB",
        5 * RATE["s3_std_gb_mo"] * frac,
        f"5 GB x ${RATE['s3_std_gb_mo']}/GB-mo x {frac:.3f}",
    )
    s.add(
        "S3 requests, ~20k PUT / 20k GET",
        20_000 * RATE["s3_put_per_req"] + 20_000 * RATE["s3_get_per_req"],
        "20k PUT + 20k GET",
    )

    # --- observability -----------------------------------------------------
    s.add(
        "CloudWatch, 8 standard alarms",
        8 * RATE["cw_alarm_mo"] * frac,
        f"8 x ${RATE['cw_alarm_mo']}/alarm-mo x {frac:.3f}",
    )
    log_gb = 2.0 * (hours_per_day / 24)  # logs scale with uptime
    s.add(
        f"CloudWatch logs ingest, ~{log_gb:.2f} GB",
        log_gb * RATE["cw_logs_ingest_gb"],
        f"{log_gb:.2f} GB x ${RATE['cw_logs_ingest_gb']}/GB",
    )
    s.add(
        "CloudWatch logs storage",
        log_gb * RATE["cw_logs_store_gb_mo"] * frac,
        f"{log_gb:.2f} GB x ${RATE['cw_logs_store_gb_mo']}/GB-mo",
    )

    # --- edge and transfer -------------------------------------------------
    s.add("CloudFront DTO, ~5 GB", 5 * RATE["cf_dto_gb"], f"5 GB x ${RATE['cf_dto_gb']}/GB")
    s.add(
        "CloudFront, ~200k HTTPS req",
        200_000 * RATE["cf_https_per_req"],
        f"200k x ${RATE['cf_https_per_req']}/req",
    )
    s.add(
        "EC2 data transfer out, ~1 GB",
        1 * RATE["ec2_dto_gb"],
        "AWS origin -> CloudFront is not charged; this is direct egress only",
    )

    # --- secrets -----------------------------------------------------------
    s.add(
        "SSM Parameter Store (standard)",
        0.0,
        "standard parameters are not charged",
        estimated_qty=False,
    )
    s.add(
        "Secrets Manager, 0 secrets",
        0.0,
        "not used; SSM standard chosen instead",
        estimated_qty=False,
    )

    # --- Bedrock -----------------------------------------------------------
    # 2,000 answered questions over the window. Measured prompt shape from the
    # local corpus: ~3,500 input tokens (question + retrieved passages +
    # grounding instructions), ~350 output tokens.
    questions = 2000
    in_tok_k = questions * 3500 / 1000
    out_tok_k = questions * 350 / 1000
    s.add(
        "Bedrock Nova Lite, ~2,000 questions",
        in_tok_k * RATE["nova_lite_in_1k"] + out_tok_k * RATE["nova_lite_out_1k"],
        f"{in_tok_k:.0f}K in x ${RATE['nova_lite_in_1k']}"
        f" + {out_tok_k:.0f}K out x ${RATE['nova_lite_out_1k']}",
    )
    return s


def bedrock_alt(questions: int = 2000) -> dict[str, float]:
    in_tok_k = questions * 3500 / 1000
    out_tok_k = questions * 350 / 1000
    return {
        "Nova Lite": in_tok_k * RATE["nova_lite_in_1k"] + out_tok_k * RATE["nova_lite_out_1k"],
        "Nova Pro": in_tok_k * RATE["nova_pro_in_1k"] + out_tok_k * RATE["nova_pro_out_1k"],
    }


def show(s: Scenario, gst: float = 0.18) -> None:
    print(f"\n{'=' * 78}\n{s.label}\n{'=' * 78}")
    for line in s.lines:
        mark = "" if line.estimated_qty else " (exact)"
        print(f"  {line.name:<38} ${line.amount:>7.3f}   {line.basis}{mark}")
    print(f"  {'-' * 74}")
    print(f"  {'SUBTOTAL (ex-tax)':<38} ${s.total:>7.2f}")
    print(f"  {'+ 18% GST if AISPL-billed':<38} ${s.total * gst:>7.2f}")
    print(f"  {'TOTAL (incl. 18% GST)':<38} ${s.total * (1 + gst):>7.2f}")


if __name__ == "__main__":
    scenarios = [
        build("t3.medium", 24),
        build("t3.medium", 6),
        build("t3.large", 24),
        build("t3.large", 6),
    ]
    for s in scenarios:
        show(s)

    print(f"\n{'=' * 78}\nMonthly equivalent (30 days, 24/7)\n{'=' * 78}")
    for inst in ("t3.medium", "t3.large"):
        m = build(inst, 24, days=30)
        print(f"  {inst:<12} ex-tax ${m.total:>7.2f}   incl. 18% GST ${m.total * 1.18:>7.2f}")

    print(f"\n{'=' * 78}\nCost while EC2 is STOPPED (storage still accrues), 14 days\n{'=' * 78}")
    frac = gb_month_fraction(14)
    stopped = (
        30 * RATE["gp3_gb_mo"] * frac
        + 12 * RATE["snapshot_gb_mo"] * frac
        + 5 * RATE["ecr_gb_mo"] * frac
        + 5 * RATE["s3_std_gb_mo"] * frac
        + 8 * RATE["cw_alarm_mo"] * frac
    )
    print(
        f"  EBS + snapshots + ECR + S3 + alarms      ${stopped:>7.2f} ex-tax"
        f"  (${stopped * 1.18:.2f} incl. GST)"
    )
    print("  Stopping the instance does NOT stop any of these.")

    print(f"\n{'=' * 78}\nBedrock model comparison, 2,000 questions\n{'=' * 78}")
    for name, cost in bedrock_alt().items():
        print(f"  {name:<12} ${cost:>7.2f} ex-tax")

    print(f"\n{'=' * 78}\nT3 surplus CPU credits -- the unbudgeted tail\n{'=' * 78}")
    print(
        "  The scenarios above assume "
        f"{ACTIVE_HOURS_DEMO:g} h of active use. If the instance instead runs\n"
        f"  at the measured {MEASURED_BUSY_VCPU:.3f} vCPU draw for the whole 14-day window:"
    )
    for inst in ("t3.medium", "t3.large"):
        worst, _ = surplus_credit_cost(inst, 24 * DAYS)
        compute = RATE[f"{inst}_hr"] * 24 * DAYS
        print(
            f"    {inst:<12} ${worst:>7.2f} of credits on top of ${compute:.2f} of compute"
            f"  (+{worst / compute * 100:.0f}%)"
        )
    print(
        "\n  This is an upper bound: idle time earns credits back, and a demo is\n"
        "  idle most of the time. It is included because the number is not small\n"
        "  and because `unlimited` is the DEFAULT for T3 -- surplus is billed\n"
        "  silently unless the instance is launched with\n"
        "    --credit-specification CpuCredits=standard\n"
        "  which throttles to baseline instead of charging. For a fixed $100\n"
        "  allocation, `standard` makes the bill predictable and the latency\n"
        "  worse; `unlimited` does the reverse. Choose deliberately."
    )
