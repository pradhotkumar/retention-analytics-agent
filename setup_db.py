"""
Database setup and data normalization for the Retention Analytics Agent.
Creates `hr_retention.db` (SQLite) with 300 historical/active employee records
(2023-2026) and recurring annual Pulse Survey records across 2023-2026.

If `WA_Fn-UseC_-HR-Employee-Attrition.csv` or `hr_300.csv` is present in the
same directory, up to 300 records are imported and normalized into the
6-department, 3-pillar (Pulse, Performance, Satisfaction) HR schema.
Otherwise, a realistic 300-record dataset is generated deterministically.
"""

from __future__ import annotations

import csv
import os
import random
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "hr_retention.db"

DEPARTMENTS = [
    "Sales",
    "Technology",
    "Operations",
    "Customer Support",
    "Finance",
    "HR",
]

EXIT_REASONS = [
    "Career growth",
    "Compensation",
    "Workload / burnout",
    "Manager relationship",
    "Personal / relocation",
    "Higher studies",
]

REPLACEMENT_MULTIPLIER = {
    "L1": 0.50,
    "L2": 0.75,
    "L3": 1.00,
    "L4": 1.50,
}

# Realistic CTC ranges in INR Lakhs by JobLevel
CTC_RANGE_BY_LEVEL = {
    "L1": (5.2, 8.8),
    "L2": (9.0, 14.5),
    "L3": (15.0, 23.5),
    "L4": (24.0, 38.0),
}

EXIT_INTERVIEW_TEMPLATES: Dict[str, List[str]] = {
    "Career growth": [
        "Felt progression to the next band stalled after two review cycles; accepted an external role with clearer leadership scope.",
        "Valued team colleagues but saw limited internal mobility or structured skill-building tracks for mid-tenure staff.",
        "Role responsibilities plateaued without a defined development roadmap or promotion timeline.",
    ],
    "Compensation": [
        "Base pay fell behind peer market offers for similar experience; appreciated benefits but cited total cash gap.",
        "Variable payout felt unpredictable relative to target attainment; joined a competitor offering a 22% market adjustment.",
        "Compensation review did not keep pace with expanded scope taken on over the past 18 months.",
    ],
    "Workload / burnout": [
        "Sustained peak-season overtime and back-to-back sprint/quarter deadlines eroded work-life recovery.",
        "Heavy ticket/quota backlog and understaffed shift coverage led to chronic fatigue despite supportive peers.",
        "Frequent after-hours escalations left minimal personal downtime; sought a role with more predictable hours.",
    ],
    "Manager relationship": [
        "Inconsistent feedback and unclear performance expectations from immediate supervisor reduced day-to-day motivation.",
        "Felt micromanaged on routine tasks while lacking coaching support during high-pressure deliverables.",
        "Desired more regular 1-on-1 career check-ins and psychological safety to raise workload concerns early.",
    ],
    "Personal / relocation": [
        "Relocating to another city for family commitments; expressed willingness to rejoin if remote/hybrid roles open.",
        "Needed flexible schedule to support family caregiving responsibilities not feasible in current shift model.",
        "Moving closer to hometown; overall experience with team and leadership remained positive.",
    ],
    "Higher studies": [
        "Admitted to a full-time MBA / specialized postgraduate program; leaving on good terms.",
        "Transitioning to full-time academic study after completing three years of foundational industry experience.",
        "Pursuing advanced graduate degree; praised early-career mentorship received in the department.",
    ],
}


def clamp(val: float, low: float, high: float) -> float:
    return max(low, min(high, val))


def clamp_int(val: float, low: int, high: int) -> int:
    return int(round(clamp(val, low, high)))


def _map_kaggle_department(raw_dept: str, raw_role: str, rng: random.Random) -> str:
    role = (raw_role or "").lower()
    dept = (raw_dept or "").lower()
    if "human resources" in dept or "human resources" in role:
        return "HR"
    if "sales" in dept or "sales" in role:
        if "representative" in role:
            return rng.choices(["Sales", "Customer Support"], weights=[0.50, 0.50])[0]
        return rng.choices(["Sales", "Customer Support", "Finance"], weights=[0.68, 0.24, 0.08])[0]
    # Research & Development mapped across Technology, Operations, Finance, Customer Support, HR
    if "research director" in role or "scientist" in role:
        return rng.choices(["Technology", "Operations", "Finance"], weights=[0.68, 0.20, 0.12])[0]
    if "manufacturing" in role:
        return rng.choices(["Operations", "Finance"], weights=[0.80, 0.20])[0]
    if "laboratory" in role:
        return rng.choices(["Technology", "Operations", "Customer Support"], weights=[0.42, 0.33, 0.25])[0]
    if "healthcare" in role:
        return rng.choices(["Operations", "Finance", "Customer Support", "HR"], weights=[0.30, 0.35, 0.25, 0.10])[0]
    if "manager" in role:
        return rng.choices(["Technology", "Operations", "Finance", "HR"], weights=[0.28, 0.28, 0.28, 0.16])[0]
    return rng.choices(
        ["Technology", "Operations", "Finance", "Customer Support", "HR"],
        weights=[0.30, 0.28, 0.18, 0.16, 0.08],
    )[0]


def _pick_exit_reason(
    dept: str,
    overtime_hrs: float,
    comp_ratio: float,
    years_since_promo: float,
    rel_sat: int,
    tenure: float,
    rng: random.Random,
) -> str:
    weights = {
        "Career growth": 1.2 + (0.6 if years_since_promo >= 3 else 0.0),
        "Compensation": 1.0 + (0.9 if comp_ratio < 0.92 else 0.0),
        "Workload / burnout": 0.9 + (1.2 if overtime_hrs >= 18 else 0.0) + (0.4 if dept in ("Sales", "Customer Support", "Technology") else 0.0),
        "Manager relationship": 0.7 + (0.8 if rel_sat <= 2 else 0.0),
        "Personal / relocation": 0.6,
        "Higher studies": 0.4 + (0.5 if tenure <= 2.5 else 0.0),
    }
    reasons = list(weights.keys())
    w = [weights[r] for r in reasons]
    return rng.choices(reasons, weights=w, k=1)[0]


def _build_employee_from_kaggle(row: Dict[str, str], idx: int, rng: random.Random) -> Dict:
    emp_id = f"EMP-{idx:04d}"
    dept = _map_kaggle_department(row.get("Department", ""), row.get("JobRole", ""), rng)

    raw_lvl = int(row.get("JobLevel") or 1)
    level_num = min(4, max(1, raw_lvl if raw_lvl <= 4 else 4))
    job_level = f"L{level_num}"

    gender = row.get("Gender", "Female")
    if gender not in ("Female", "Male", "Non-Binary"):
        gender = "Female" if rng.random() < 0.48 else "Male"

    tenure = float(row.get("YearsAtCompany") or rng.uniform(0.5, 10.0))
    tenure = round(clamp(tenure + rng.uniform(-0.3, 0.4), 0.3, 20.0), 1)

    overtime_flag = (row.get("OverTime") or "No").strip().lower() == "yes"
    if overtime_flag:
        overtime_hrs = round(rng.uniform(16.0, 36.0), 1)
    else:
        overtime_hrs = round(rng.uniform(0.0, 10.0), 1)

    # MonthlyIncome in Kaggle ranges ~1009 to 19999 -> derive CompRatio around 1.0
    raw_income = float(row.get("MonthlyIncome") or 5000)
    expected_by_lvl = {1: 3000.0, 2: 5500.0, 3: 9500.0, 4: 15000.0}[level_num]
    comp_ratio = round(clamp(0.84 + (raw_income / expected_by_lvl - 1.0) * 0.25 + rng.uniform(-0.06, 0.06), 0.76, 1.26), 2)

    ctc_min, ctc_max = CTC_RANGE_BY_LEVEL[job_level]
    ctc_mid = (ctc_min + ctc_max) / 2.0
    annual_ctc = round(clamp(ctc_mid * comp_ratio + rng.uniform(-0.6, 0.6), ctc_min, ctc_max), 2)

    years_since_promo = float(row.get("YearsSinceLastPromotion") or 0)
    years_since_promo = round(clamp(min(years_since_promo, tenure), 0.0, 9.0), 1)

    # Convert Kaggle 1-4 scale to rich 1-5 HR scale
    def scale_1_to_5(raw_val: str, bias: float = 0.0) -> int:
        v = int(raw_val or 3)
        mapped = {1: 1.4, 2: 2.5, 3: 3.6, 4: 4.6}.get(v, 3.3) + bias + rng.uniform(-0.45, 0.55)
        return clamp_int(mapped, 1, 5)

    job_sat = scale_1_to_5(row.get("JobSatisfaction", "3"), -0.3 if overtime_flag else 0.1)
    env_sat = scale_1_to_5(row.get("EnvironmentSatisfaction", "3"), 0.0)
    rel_sat = scale_1_to_5(row.get("RelationshipSatisfaction", "3"), 0.0)
    wlb = scale_1_to_5(row.get("WorkLifeBalance", "3"), -0.5 if overtime_flag else 0.2)

    # Expand PerformanceRating (Kaggle only has 3 and 4) onto 1-5 scale realistically
    raw_perf = int(row.get("PerformanceRating") or 3)
    if raw_perf >= 4:
        perf_rating = rng.choices([4, 5], weights=[0.68, 0.32])[0]
    else:
        perf_rating = rng.choices([2, 3, 4], weights=[0.12, 0.62, 0.26])[0]

    job_inv = scale_1_to_5(row.get("JobInvolvement", "3"), 0.15 if perf_rating >= 4 else -0.1)

    is_exited = (row.get("Attrition") or "No").strip().lower() == "yes"
    if is_exited:
        status = "Exited"
        # Distribute exits across 2023-2026 with slight realistic rise in 2024/2025 and moderation in 2026
        exit_year = rng.choices([2023, 2024, 2025, 2026], weights=[0.22, 0.26, 0.28, 0.24])[0]
        # Involuntary exits ~18% (more likely if PerformanceRating <= 2)
        if perf_rating <= 2 and rng.random() < 0.65:
            exit_type = "Involuntary"
        elif rng.random() < 0.14:
            exit_type = "Involuntary"
        else:
            exit_type = "Voluntary"

        if exit_type == "Involuntary":
            exit_reason = rng.choices(
                ["Workload / burnout", "Manager relationship", "Career growth"],
                weights=[0.35, 0.40, 0.25],
            )[0]
            summary = (
                "Involuntary separation following formal performance-improvement or role restructuring cycle; "
                "HR noted alignment and role-fit gaps during offboarding."
            )
        else:
            exit_reason = _pick_exit_reason(dept, overtime_hrs, comp_ratio, years_since_promo, rel_sat, tenure, rng)
            summary = rng.choice(EXIT_INTERVIEW_TEMPLATES[exit_reason])

        hire_year = max(2010, int(exit_year - max(1, round(tenure))))
    else:
        status = "Active"
        exit_year = None
        exit_type = "None"
        exit_reason = "None"
        summary = ""
        hire_year = max(2008, int(2026 - round(tenure)))

    return {
        "EmployeeID": emp_id,
        "Department": dept,
        "JobLevel": job_level,
        "Gender": gender,
        "TenureYears": tenure,
        "MonthlyOvertimeHours": overtime_hrs,
        "CompRatio": comp_ratio,
        "YearsSincePromotion": years_since_promo,
        "AnnualCTC_Lakhs": annual_ctc,
        "Status": status,
        "HireYear": min(2026, hire_year),
        "ExitYear": exit_year,
        "ExitType": exit_type,
        "ExitReason": exit_reason,
        "ExitInterviewSummary": summary,
        "JobSatisfaction": job_sat,
        "EnvironmentSatisfaction": env_sat,
        "RelationshipSatisfaction": rel_sat,
        "WorkLifeBalance": wlb,
        "PerformanceRating": perf_rating,
        "JobInvolvement": job_inv,
    }


def _generate_synthetic_employees(n: int = 300, seed: int = 42) -> List[Dict]:
    rng = random.Random(seed)
    dept_weights = {
        "Sales": 0.22,
        "Technology": 0.26,
        "Operations": 0.20,
        "Customer Support": 0.16,
        "Finance": 0.09,
        "HR": 0.07,
    }
    depts = list(dept_weights.keys())
    dw = list(dept_weights.values())

    # Base voluntary propensity by department (Sales & Customer Support higher)
    dept_attrition_bias = {
        "Sales": 0.30,
        "Customer Support": 0.28,
        "Technology": 0.21,
        "Operations": 0.18,
        "Finance": 0.14,
        "HR": 0.12,
    }

    records: List[Dict] = []
    for idx in range(1, n + 1):
        emp_id = f"EMP-{idx:04d}"
        dept = rng.choices(depts, weights=dw, k=1)[0]
        job_level = rng.choices(["L1", "L2", "L3", "L4"], weights=[0.36, 0.34, 0.20, 0.10])[0]
        gender = rng.choices(["Female", "Male", "Non-Binary"], weights=[0.46, 0.51, 0.03])[0]
        tenure = round(clamp(rng.expovariate(1 / 4.2) + 0.4, 0.3, 17.5), 1)
        overtime_hrs = round(
            clamp(
                rng.gauss(19 if dept in ("Sales", "Customer Support", "Technology") else 10, 8),
                0.0,
                38.0,
            ),
            1,
        )
        comp_ratio = round(clamp(rng.gauss(0.98, 0.09), 0.76, 1.25), 2)
        ctc_min, ctc_max = CTC_RANGE_BY_LEVEL[job_level]
        annual_ctc = round(clamp(((ctc_min + ctc_max) / 2.0) * comp_ratio, ctc_min, ctc_max), 2)
        years_since_promo = round(clamp(rng.uniform(0.0, min(tenure, 7.0)), 0.0, 7.0), 1)

        # Correlated HR psychology scores (JD-R & Herzberg)
        ot_penalty = 0.8 if overtime_hrs >= 20 else 0.0
        comp_bonus = 0.4 if comp_ratio >= 1.02 else (-0.4 if comp_ratio < 0.90 else 0.0)
        promo_penalty = 0.5 if years_since_promo >= 3.0 else 0.0

        job_sat = clamp_int(rng.gauss(3.5 + comp_bonus - promo_penalty - ot_penalty * 0.4, 0.95), 1, 5)
        env_sat = clamp_int(rng.gauss(3.5 - ot_penalty * 0.3, 0.9), 1, 5)
        rel_sat = clamp_int(rng.gauss(3.6, 0.95), 1, 5)
        wlb = clamp_int(rng.gauss(3.6 - ot_penalty * 1.1, 0.9), 1, 5)
        perf_rating = rng.choices([2, 3, 4, 5], weights=[0.10, 0.48, 0.29, 0.13])[0]
        job_inv = clamp_int(rng.gauss(3.4 + (0.4 if perf_rating >= 4 else 0.0), 0.85), 1, 5)

        exit_prob = dept_attrition_bias[dept]
        if job_sat <= 2:
            exit_prob += 0.16
        if wlb <= 2 or overtime_hrs >= 22:
            exit_prob += 0.14
        if comp_ratio < 0.90:
            exit_prob += 0.10
        if years_since_promo >= 3.0:
            exit_prob += 0.08
        if job_sat >= 4 and wlb >= 4:
            exit_prob -= 0.12
        exit_prob = clamp(exit_prob, 0.06, 0.65)

        is_exited = rng.random() < exit_prob
        if is_exited:
            status = "Exited"
            exit_year = rng.choices([2023, 2024, 2025, 2026], weights=[0.22, 0.27, 0.28, 0.23])[0]
            exit_type = "Involuntary" if (perf_rating <= 2 and rng.random() < 0.60) or rng.random() < 0.14 else "Voluntary"
            if exit_type == "Involuntary":
                exit_reason = rng.choices(["Workload / burnout", "Manager relationship", "Career growth"], weights=[0.35, 0.40, 0.25])[0]
                summary = (
                    "Involuntary separation following structured performance review or organizational realignment; "
                    "offboarding highlighted expectation clarity gaps."
                )
            else:
                exit_reason = _pick_exit_reason(dept, overtime_hrs, comp_ratio, years_since_promo, rel_sat, tenure, rng)
                summary = rng.choice(EXIT_INTERVIEW_TEMPLATES[exit_reason])
            hire_year = max(2010, int(exit_year - max(1, round(tenure))))
        else:
            status = "Active"
            exit_year = None
            exit_type = "None"
            exit_reason = "None"
            summary = ""
            hire_year = max(2008, int(2026 - round(tenure)))

        records.append({
            "EmployeeID": emp_id,
            "Department": dept,
            "JobLevel": job_level,
            "Gender": gender,
            "TenureYears": tenure,
            "MonthlyOvertimeHours": overtime_hrs,
            "CompRatio": comp_ratio,
            "YearsSincePromotion": years_since_promo,
            "AnnualCTC_Lakhs": annual_ctc,
            "Status": status,
            "HireYear": min(2026, hire_year),
            "ExitYear": exit_year,
            "ExitType": exit_type,
            "ExitReason": exit_reason,
            "ExitInterviewSummary": summary,
            "JobSatisfaction": job_sat,
            "EnvironmentSatisfaction": env_sat,
            "RelationshipSatisfaction": rel_sat,
            "WorkLifeBalance": wlb,
            "PerformanceRating": perf_rating,
            "JobInvolvement": job_inv,
        })
    return records


def _load_from_csv(csv_path: Path, max_records: int = 300, seed: int = 42) -> List[Dict]:
    rng = random.Random(seed)
    with open(csv_path, mode="r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    # Stratified sample of 300 rows preserving Kaggle's attrition mix (~16-24% exits)
    exited_rows = [r for r in rows if (r.get("Attrition") or "").strip().lower() == "yes"]
    active_rows = [r for r in rows if (r.get("Attrition") or "").strip().lower() != "yes"]

    rng.shuffle(exited_rows)
    rng.shuffle(active_rows)

    if len(rows) <= max_records:
        selected = rows
    else:
        # Target ~24% exited (72 exits + 228 active = 300) for rich 4-year (2023-2026) historical analysis
        n_exited = min(len(exited_rows), 72)
        n_active = max_records - n_exited
        selected = exited_rows[:n_exited] + active_rows[:n_active]
        rng.shuffle(selected)

    return [_build_employee_from_kaggle(r, i + 1, rng) for i, r in enumerate(selected)]


def _generate_pulse_surveys(employees: List[Dict], seed: int = 42) -> List[Dict]:
    """
    Generate recurring annual Pulse Survey scores (2023-2026) for each employee
    while they were active in that survey year.
    """
    rng = random.Random(seed + 99)
    pulse_rows: List[Dict] = []

    # Macro yearly sentiment shifts (2023 post-expansion strain, 2024 workload dip, 2025 recovery, 2026 stabilizing)
    year_macro = {
        2023: 0.08,
        2024: -0.14,
        2025: -0.05,
        2026: 0.12,
    }

    for emp in employees:
        hire_y = emp["HireYear"]
        exit_y = emp["ExitYear"]

        for yr in (2023, 2024, 2025, 2026):
            if hire_y > yr:
                continue
            if exit_y is not None and exit_y < yr:
                continue

            # Employees approaching an exit show measurable early-warning sentiment dip
            exit_dip = 0.0
            if exit_y is not None:
                if exit_y == yr:
                    exit_dip = -0.75 if emp["ExitType"] == "Voluntary" else -0.45
                elif exit_y == yr + 1:
                    exit_dip = -0.35

            macro = year_macro[yr]
            base_js = emp["JobSatisfaction"] + macro + exit_dip
            base_wlb = emp["WorkLifeBalance"] + macro + exit_dip * 0.9
            base_mgr = emp["RelationshipSatisfaction"] + macro + exit_dip * 0.8
            base_growth = (
                3.8
                - (0.45 if emp["YearsSincePromotion"] >= 3 else 0.0)
                + (0.3 if emp["PerformanceRating"] >= 4 else 0.0)
                + macro
                + exit_dip * 0.85
            )
            base_eng = (emp["JobInvolvement"] * 0.5 + emp["JobSatisfaction"] * 0.5) + macro + exit_dip

            pulse_rows.append({
                "EmployeeID": emp["EmployeeID"],
                "SurveyYear": yr,
                "Engagement": round(clamp(base_eng + rng.uniform(-0.4, 0.4), 1.0, 5.0), 2),
                "Job_Satisfaction": round(clamp(base_js + rng.uniform(-0.4, 0.4), 1.0, 5.0), 2),
                "Work_Life_Balance": round(clamp(base_wlb + rng.uniform(-0.4, 0.4), 1.0, 5.0), 2),
                "Manager_Support": round(clamp(base_mgr + rng.uniform(-0.4, 0.4), 1.0, 5.0), 2),
                "Career_Growth": round(clamp(base_growth + rng.uniform(-0.4, 0.4), 1.0, 5.0), 2),
            })

    return pulse_rows


def init_database(force_rebuild: bool = False) -> Tuple[Path, str, int]:
    if DB_PATH.exists() and not force_rebuild:
        conn = sqlite3.connect(DB_PATH)
        try:
            cnt = conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
            src_row = conn.execute("SELECT value FROM org_metadata WHERE key='data_source'").fetchone()
            src = src_row[0] if src_row else "SQLite Database"
            return DB_PATH, src, cnt
        except sqlite3.Error:
            pass
        finally:
            conn.close()

    if DB_PATH.exists():
        DB_PATH.unlink()

    csv_candidates = [BASE_DIR / "hr_300.csv", BASE_DIR / "WA_Fn-UseC_-HR-Employee-Attrition.csv"]
    chosen_csv: Optional[Path] = next((p for p in csv_candidates if p.exists()), None)

    if chosen_csv is not None:
        employees = _load_from_csv(chosen_csv, max_records=300)
        source_label = f"Normalized from {chosen_csv.name} (300 records, 2023-2026)"
    else:
        employees = _generate_synthetic_employees(n=300)
        source_label = "Synthetic HR Benchmark Dataset (300 records, 2023-2026)"

    pulses = _generate_pulse_surveys(employees)

    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        cur.executescript(
            """
            CREATE TABLE employees (
                EmployeeID TEXT PRIMARY KEY,
                Department TEXT NOT NULL,
                JobLevel TEXT NOT NULL,
                Gender TEXT NOT NULL,
                TenureYears REAL NOT NULL,
                MonthlyOvertimeHours REAL NOT NULL,
                CompRatio REAL NOT NULL,
                YearsSincePromotion REAL NOT NULL,
                AnnualCTC_Lakhs REAL NOT NULL,
                Status TEXT NOT NULL,
                HireYear INTEGER NOT NULL,
                ExitYear INTEGER,
                ExitType TEXT NOT NULL,
                ExitReason TEXT NOT NULL,
                ExitInterviewSummary TEXT NOT NULL,
                JobSatisfaction INTEGER NOT NULL,
                EnvironmentSatisfaction INTEGER NOT NULL,
                RelationshipSatisfaction INTEGER NOT NULL,
                WorkLifeBalance INTEGER NOT NULL,
                PerformanceRating INTEGER NOT NULL,
                JobInvolvement INTEGER NOT NULL
            );

            CREATE TABLE pulse_surveys (
                PulseID INTEGER PRIMARY KEY AUTOINCREMENT,
                EmployeeID TEXT NOT NULL,
                SurveyYear INTEGER NOT NULL,
                Engagement REAL NOT NULL,
                Job_Satisfaction REAL NOT NULL,
                Work_Life_Balance REAL NOT NULL,
                Manager_Support REAL NOT NULL,
                Career_Growth REAL NOT NULL,
                FOREIGN KEY (EmployeeID) REFERENCES employees(EmployeeID)
            );

            CREATE TABLE org_metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE INDEX idx_emp_dept ON employees(Department);
            CREATE INDEX idx_emp_status ON employees(Status, ExitYear);
            CREATE INDEX idx_pulse_year ON pulse_surveys(SurveyYear);
            """
        )

        cur.executemany(
            """
            INSERT INTO employees (
                EmployeeID, Department, JobLevel, Gender, TenureYears,
                MonthlyOvertimeHours, CompRatio, YearsSincePromotion, AnnualCTC_Lakhs,
                Status, HireYear, ExitYear, ExitType, ExitReason, ExitInterviewSummary,
                JobSatisfaction, EnvironmentSatisfaction, RelationshipSatisfaction,
                WorkLifeBalance, PerformanceRating, JobInvolvement
            ) VALUES (
                :EmployeeID, :Department, :JobLevel, :Gender, :TenureYears,
                :MonthlyOvertimeHours, :CompRatio, :YearsSincePromotion, :AnnualCTC_Lakhs,
                :Status, :HireYear, :ExitYear, :ExitType, :ExitReason, :ExitInterviewSummary,
                :JobSatisfaction, :EnvironmentSatisfaction, :RelationshipSatisfaction,
                :WorkLifeBalance, :PerformanceRating, :JobInvolvement
            )
            """,
            employees,
        )

        cur.executemany(
            """
            INSERT INTO pulse_surveys (
                EmployeeID, SurveyYear, Engagement, Job_Satisfaction,
                Work_Life_Balance, Manager_Support, Career_Growth
            ) VALUES (
                :EmployeeID, :SurveyYear, :Engagement, :Job_Satisfaction,
                :Work_Life_Balance, :Manager_Support, :Career_Growth
            )
            """,
            pulses,
        )

        cur.executemany(
            "INSERT INTO org_metadata (key, value) VALUES (?, ?)",
            [
                ("data_source", source_label),
                ("record_count", str(len(employees))),
                ("pulse_count", str(len(pulses))),
                ("created_at", datetime.now().isoformat(timespec="seconds")),
            ],
        )
        conn.commit()
        cur.execute("VACUUM")
    finally:
        conn.close()

    return DB_PATH, source_label, len(employees)


if __name__ == "__main__":
    path, src, count = init_database(force_rebuild=True)
    size_kb = path.stat().st_size / 1024.0
    print(f"Created {path.name} ({size_kb:.1f} KB) | {count} employees | {src}")
