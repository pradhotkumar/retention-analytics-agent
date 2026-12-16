"""
Retention Analytics Agent - Lightweight Local Backend (Flask)
Serves aggregated HR analytics endpoints and the Executive MBA UI (`index.html`).

Strict Privacy & Governance Control:
- Individual EmployeeID values, personal identifiers, and individual flight-risk
  rankings are NEVER exposed by any API endpoint or AI prompt context.
- Only aggregate group metrics and supportive retention strategies are returned.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from setup_db import DB_PATH, DEPARTMENTS, REPLACEMENT_MULTIPLIER, init_database

BASE_DIR = Path(__file__).resolve().parent
INDEX_PATH = BASE_DIR / "index.html"
STATIC_DATA_PATH = BASE_DIR / "static_data.js"
YEARS = [2023, 2024, 2025, 2026]


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _sanitize_filters(department: Optional[str], year: Optional[str]) -> Tuple[str, Optional[int]]:
    dept = (department or "All").strip()
    if dept not in DEPARTMENTS:
        dept = "All"
    yr_int: Optional[int] = None
    if year and str(year).strip().lower() not in ("all", "all years", ""):
        try:
            cand = int(str(year).strip())
            if cand in YEARS:
                yr_int = cand
        except ValueError:
            yr_int = None
    return dept, yr_int


def _rep_cost(row: sqlite3.Row | Dict[str, Any]) -> float:
    mult = REPLACEMENT_MULTIPLIER.get(row["JobLevel"], 0.75)
    return float(row["AnnualCTC_Lakhs"]) * mult


def _fetch_employees(conn: sqlite3.Connection, dept: str) -> List[Dict[str, Any]]:
    """Internal helper: loads rows for aggregate computation only (never serialized directly)."""
    if dept == "All":
        rows = conn.execute("SELECT * FROM employees").fetchall()
    else:
        rows = conn.execute("SELECT * FROM employees WHERE Department = ?", (dept,)).fetchall()
    return [dict(r) for r in rows]


def _year_headcount_stats(employees: List[Dict[str, Any]], year: int) -> Dict[str, Any]:
    start_hc = sum(
        1 for e in employees if e["HireYear"] < year and (e["ExitYear"] is None or e["ExitYear"] >= year)
    )
    end_hc = sum(
        1 for e in employees if e["HireYear"] <= year and (e["ExitYear"] is None or e["ExitYear"] > year)
    )
    active_during = sum(
        1 for e in employees if e["HireYear"] <= year and (e["ExitYear"] is None or e["ExitYear"] >= year)
    )
    avg_hc = round((start_hc + end_hc) / 2.0, 1)
    if avg_hc <= 0:
        avg_hc = float(active_during)

    exits = [e for e in employees if e["Status"] == "Exited" and e["ExitYear"] == year]
    vol_exits = [e for e in exits if e["ExitType"] == "Voluntary"]
    inv_exits = [e for e in exits if e["ExitType"] == "Involuntary"]
    reg_exits = [e for e in vol_exits if e["PerformanceRating"] >= 4]

    denom = avg_hc if avg_hc > 0 else 1.0
    overall_pct = round(len(exits) / denom * 100.0, 1)
    vol_pct = round(len(vol_exits) / denom * 100.0, 1)
    inv_pct = round(len(inv_exits) / denom * 100.0, 1)
    retention_pct = round(max(0.0, 100.0 - overall_pct), 1)
    cost_lakhs = round(sum(_rep_cost(e) for e in exits), 1)

    return {
        "year": year,
        "start_headcount": start_hc,
        "end_headcount": end_hc,
        "avg_headcount": avg_hc,
        "exits": len(exits),
        "voluntary_exits": len(vol_exits),
        "involuntary_exits": len(inv_exits),
        "regrettable_exits": len(reg_exits),
        "overall_turnover_pct": overall_pct,
        "voluntary_turnover_pct": vol_pct,
        "involuntary_turnover_pct": inv_pct,
        "retention_rate_pct": retention_pct,
        "replacement_cost_lakhs": cost_lakhs,
    }


def _scope_employees_and_exits(
    employees: List[Dict[str, Any]], year: Optional[int]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Returns (active_in_scope, exits_in_scope, cohort_in_scope) for aggregate analysis.
    """
    if year is None:
        active = [e for e in employees if e["Status"] == "Active"]
        exits = [e for e in employees if e["Status"] == "Exited"]
        cohort = employees
    else:
        active = [
            e for e in employees if e["HireYear"] <= year and (e["ExitYear"] is None or e["ExitYear"] > year)
        ]
        exits = [e for e in employees if e["Status"] == "Exited" and e["ExitYear"] == year]
        cohort = [
            e for e in employees if e["HireYear"] <= year and (e["ExitYear"] is None or e["ExitYear"] >= year)
        ]
    return active, exits, cohort


def _high_performer_metrics(cohort: List[Dict[str, Any]], exits: List[Dict[str, Any]]) -> Dict[str, Any]:
    high_perf_cohort = [e for e in cohort if e["PerformanceRating"] >= 4]
    high_perf_vol_exits = [e for e in exits if e["PerformanceRating"] >= 4 and e["ExitType"] == "Voluntary"]
    total_hp = len(high_perf_cohort)
    reg_count = len(high_perf_vol_exits)
    hp_retention = round((1.0 - (reg_count / total_hp)) * 100.0, 1) if total_hp > 0 else 100.0
    return {
        "high_performer_count": total_hp,
        "regrettable_attrition_count": reg_count,
        "high_performer_retention_pct": hp_retention,
    }


def compute_overview(dept: str, year: Optional[int]) -> Dict[str, Any]:
    with get_conn() as conn:
        employees = _fetch_employees(conn, dept)
        all_employees = _fetch_employees(conn, "All")
        meta = {
            r["key"]: r["value"]
            for r in conn.execute("SELECT key, value FROM org_metadata").fetchall()
        }

    yearly_trend = [_year_headcount_stats(employees, y) for y in YEARS]
    active, exits, cohort = _scope_employees_and_exits(employees, year)
    vol_exits = [e for e in exits if e["ExitType"] == "Voluntary"]
    inv_exits = [e for e in exits if e["ExitType"] == "Involuntary"]
    hp_stats = _high_performer_metrics(cohort, exits)

    if year is None:
        avg_hc = round(sum(y["avg_headcount"] for y in yearly_trend) / len(YEARS), 1)
        overall_turnover = round(sum(y["overall_turnover_pct"] for y in yearly_trend) / len(YEARS), 1)
        vol_turnover = round(sum(y["voluntary_turnover_pct"] for y in yearly_trend) / len(YEARS), 1)
        inv_turnover = round(sum(y["involuntary_turnover_pct"] for y in yearly_trend) / len(YEARS), 1)
        retention_rate = round(100.0 - overall_turnover, 1)
        turnover_period_label = "Annualized Avg (2023-2026)"
    else:
        ys = next(y for y in yearly_trend if y["year"] == year)
        avg_hc = ys["avg_headcount"]
        overall_turnover = ys["overall_turnover_pct"]
        vol_turnover = ys["voluntary_turnover_pct"]
        inv_turnover = ys["involuntary_turnover_pct"]
        retention_rate = ys["retention_rate_pct"]
        turnover_period_label = f"FY {year}"

    avg_tenure = round(sum(e["TenureYears"] for e in cohort) / len(cohort), 1) if cohort else 0.0
    avg_exit_tenure = round(sum(e["TenureYears"] for e in exits) / len(exits), 1) if exits else 0.0
    rep_cost_lakhs = round(sum(_rep_cost(e) for e in exits), 1)

    # Department breakdown (always shows all 6 departments for comparison, respecting year filter)
    dept_comparison = []
    for d in DEPARTMENTS:
        d_emps = [e for e in all_employees if e["Department"] == d]
        d_active, d_exits, d_cohort = _scope_employees_and_exits(d_emps, year)
        d_vol = [e for e in d_exits if e["ExitType"] == "Voluntary"]
        d_inv = [e for e in d_exits if e["ExitType"] == "Involuntary"]
        d_reg = [e for e in d_vol if e["PerformanceRating"] >= 4]
        if year is None:
            d_yearly = [_year_headcount_stats(d_emps, y) for y in YEARS]
            d_turn = round(sum(y["overall_turnover_pct"] for y in d_yearly) / len(YEARS), 1)
            d_vol_rate = round(sum(y["voluntary_turnover_pct"] for y in d_yearly) / len(YEARS), 1)
        else:
            dy = _year_headcount_stats(d_emps, year)
            d_turn = dy["overall_turnover_pct"]
            d_vol_rate = dy["voluntary_turnover_pct"]
        dept_comparison.append({
            "department": d,
            "active_headcount": len(d_active),
            "total_exits": len(d_exits),
            "voluntary_exits": len(d_vol),
            "involuntary_exits": len(d_inv),
            "regrettable_exits": len(d_reg),
            "turnover_pct": d_turn,
            "voluntary_pct": d_vol_rate,
            "replacement_cost_lakhs": round(sum(_rep_cost(e) for e in d_exits), 1),
        })

    dept_comparison.sort(key=lambda x: x["voluntary_pct"], reverse=True)

    # Exit reasons breakdown
    reason_counts: Dict[str, int] = {}
    for e in exits:
        r = e["ExitReason"] if e["ExitReason"] != "None" else "Other"
        reason_counts[r] = reason_counts.get(r, 0) + 1
    exit_reasons = [
        {
            "reason": r,
            "count": c,
            "share_pct": round(c / len(exits) * 100.0, 1) if exits else 0.0,
        }
        for r, c in sorted(reason_counts.items(), key=lambda kv: kv[1], reverse=True)
    ]

    top_dept = dept_comparison[0] if dept_comparison else None
    top_reason = exit_reasons[0] if exit_reasons else None

    insights = []
    if top_dept:
        insights.append(
            f"{top_dept['department']} records the highest voluntary turnover rate at {top_dept['voluntary_pct']}% "
            f"({top_dept['voluntary_exits']} voluntary exits), representing INR {top_dept['replacement_cost_lakhs']}L in replacement cost."
        )
    if top_reason:
        insights.append(
            f"The leading exit theme is '{top_reason['reason']}' ({top_reason['share_pct']}% of exits in scope), "
            "pointing to Herzberg motivator/hygiene gaps that supportive manager coaching and career pathing can address."
        )
    insights.append(
        f"Regrettable attrition stands at {hp_stats['regrettable_attrition_count']} high-performing exits (rated 4-5), "
        f"with High-Performer Retention at {hp_stats['high_performer_retention_pct']}%."
    )

    return {
        "filters": {"department": dept, "year": year or "All"},
        "data_source": meta.get("data_source", "SQLite HR Database"),
        "kpis": {
            "total_records_in_scope": len(cohort),
            "active_headcount": len(active),
            "avg_headcount": avg_hc,
            "total_exits": len(exits),
            "voluntary_exits": len(vol_exits),
            "involuntary_exits": len(inv_exits),
            "overall_turnover_pct": overall_turnover,
            "voluntary_turnover_pct": vol_turnover,
            "involuntary_turnover_pct": inv_turnover,
            "retention_rate_pct": retention_rate,
            "turnover_period_label": turnover_period_label,
            "regrettable_attrition": hp_stats["regrettable_attrition_count"],
            "high_performer_retention_pct": hp_stats["high_performer_retention_pct"],
            "avg_tenure_years": avg_tenure,
            "avg_exit_tenure_years": avg_exit_tenure,
            "replacement_cost_lakhs": rep_cost_lakhs,
        },
        "yearly_trend": yearly_trend,
        "department_comparison": dept_comparison,
        "exit_reasons": exit_reasons,
        "executive_insights": insights,
    }


def compute_drivers(dept: str, year: Optional[int]) -> Dict[str, Any]:
    with get_conn() as conn:
        employees = _fetch_employees(conn, dept)
        if dept == "All":
            pulse_rows = [dict(r) for r in conn.execute("SELECT * FROM pulse_surveys").fetchall()]
        else:
            pulse_rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT p.* FROM pulse_surveys p
                    JOIN employees e ON e.EmployeeID = p.EmployeeID
                    WHERE e.Department = ?
                    """,
                    (dept,),
                ).fetchall()
            ]

    active, exits, cohort = _scope_employees_and_exits(employees, year)
    emp_map = {e["EmployeeID"]: e for e in cohort}

    def vol_exit_rate(subset: List[Dict[str, Any]]) -> Dict[str, Any]:
        n = len(subset)
        if n == 0:
            return {"count": 0, "voluntary_exits": 0, "voluntary_exit_pct": 0.0}
        if year is None:
            v = sum(1 for e in subset if e["Status"] == "Exited" and e["ExitType"] == "Voluntary")
        else:
            v = sum(
                1 for e in subset
                if e["Status"] == "Exited" and e["ExitType"] == "Voluntary" and e["ExitYear"] == year
            )
        return {"count": n, "voluntary_exits": v, "voluntary_exit_pct": round(v / n * 100.0, 1)}

    # 1. Pulse Survey yearly trends (2023-2026)
    pulse_yearly = []
    for y in YEARS:
        yr_rows = [p for p in pulse_rows if p["SurveyYear"] == y]
        cnt = len(yr_rows) or 1
        pulse_yearly.append({
            "year": y,
            "respondents": len(yr_rows),
            "Engagement": round(sum(p["Engagement"] for p in yr_rows) / cnt, 2) if yr_rows else 0,
            "Job_Satisfaction": round(sum(p["Job_Satisfaction"] for p in yr_rows) / cnt, 2) if yr_rows else 0,
            "Work_Life_Balance": round(sum(p["Work_Life_Balance"] for p in yr_rows) / cnt, 2) if yr_rows else 0,
            "Manager_Support": round(sum(p["Manager_Support"] for p in yr_rows) / cnt, 2) if yr_rows else 0,
            "Career_Growth": round(sum(p["Career_Growth"] for p in yr_rows) / cnt, 2) if yr_rows else 0,
        })

    # Pulse sentiment bands vs turnover (use latest pulse in scope per employee)
    latest_pulse_by_emp: Dict[str, Dict[str, Any]] = {}
    target_year = year if year is not None else 2026
    for p in pulse_rows:
        eid = p["EmployeeID"]
        if eid not in emp_map:
            continue
        if year is not None and p["SurveyYear"] != year:
            continue
        if eid not in latest_pulse_by_emp or p["SurveyYear"] > latest_pulse_by_emp[eid]["SurveyYear"]:
            latest_pulse_by_emp[eid] = p

    pulse_bands = {"Low (<2.8)": [], "Moderate (2.8-3.6)": [], "High (>=3.7)": []}
    for eid, p in latest_pulse_by_emp.items():
        composite = (
            p["Engagement"]
            + p["Job_Satisfaction"]
            + p["Work_Life_Balance"]
            + p["Manager_Support"]
            + p["Career_Growth"]
        ) / 5.0
        emp = emp_map[eid]
        if composite < 2.8:
            pulse_bands["Low (<2.8)"].append(emp)
        elif composite < 3.7:
            pulse_bands["Moderate (2.8-3.6)"].append(emp)
        else:
            pulse_bands["High (>=3.7)"].append(emp)

    pulse_band_analysis = [
        {"band": b, **vol_exit_rate(grp)} for b, grp in pulse_bands.items()
    ]

    # 2. Satisfaction Level dimensions (1-5) vs Voluntary Exit %
    sat_fields = [
        ("JobSatisfaction", "Job Satisfaction"),
        ("EnvironmentSatisfaction", "Environment Satisfaction"),
        ("RelationshipSatisfaction", "Manager / Peer Relationship"),
        ("WorkLifeBalance", "Work-Life Balance"),
    ]
    satisfaction_analysis = []
    for field, label in sat_fields:
        low_grp = [e for e in cohort if e[field] <= 2]
        mid_grp = [e for e in cohort if e[field] == 3]
        high_grp = [e for e in cohort if e[field] >= 4]
        avg_score = round(sum(e[field] for e in cohort) / len(cohort), 2) if cohort else 0.0
        satisfaction_analysis.append({
            "dimension": label,
            "field": field,
            "avg_score": avg_score,
            "low_1_2": vol_exit_rate(low_grp),
            "mid_3": vol_exit_rate(mid_grp),
            "high_4_5": vol_exit_rate(high_grp),
        })

    # Tenure bands vs voluntary exit & average job satisfaction
    tenure_defs = [
        ("<1 Year", lambda e: e["TenureYears"] < 1.0),
        ("1-3 Years", lambda e: 1.0 <= e["TenureYears"] < 3.0),
        ("3-6 Years", lambda e: 3.0 <= e["TenureYears"] < 6.0),
        ("6+ Years", lambda e: e["TenureYears"] >= 6.0),
    ]
    tenure_analysis = []
    for label, pred in tenure_defs:
        grp = [e for e in cohort if pred(e)]
        stats = vol_exit_rate(grp)
        stats["tenure_band"] = label
        stats["avg_job_satisfaction"] = round(sum(e["JobSatisfaction"] for e in grp) / len(grp), 2) if grp else 0.0
        stats["avg_wlb"] = round(sum(e["WorkLifeBalance"] for e in grp) / len(grp), 2) if grp else 0.0
        tenure_analysis.append(stats)

    # 3. Performance Data & Regrettable Attrition
    perf_bands = [
        ("Rating 1-2 (Needs Support)", [e for e in cohort if e["PerformanceRating"] <= 2]),
        ("Rating 3 (Solid Performer)", [e for e in cohort if e["PerformanceRating"] == 3]),
        ("Rating 4 (Exceeds Expectations)", [e for e in cohort if e["PerformanceRating"] == 4]),
        ("Rating 5 (Top Talent)", [e for e in cohort if e["PerformanceRating"] == 5]),
    ]
    performance_analysis = []
    for label, grp in perf_bands:
        stats = vol_exit_rate(grp)
        stats["rating_band"] = label
        stats["avg_involvement"] = round(sum(e["JobInvolvement"] for e in grp) / len(grp), 2) if grp else 0.0
        performance_analysis.append(stats)

    hp_metrics = _high_performer_metrics(cohort, exits)

    # 4. Structural / Hygiene Drivers (Overtime, CompRatio, Promotion Gap)
    overtime_bands = [
        {"band": "Low Overtime (<10 hrs/mo)", **vol_exit_rate([e for e in cohort if e["MonthlyOvertimeHours"] < 10])},
        {"band": "Moderate (10-20 hrs/mo)", **vol_exit_rate([e for e in cohort if 10 <= e["MonthlyOvertimeHours"] < 20])},
        {"band": "High Strain (20+ hrs/mo)", **vol_exit_rate([e for e in cohort if e["MonthlyOvertimeHours"] >= 20])},
    ]
    comp_bands = [
        {"band": "Below Market (<0.92)", **vol_exit_rate([e for e in cohort if e["CompRatio"] < 0.92])},
        {"band": "At Market (0.92-1.05)", **vol_exit_rate([e for e in cohort if 0.92 <= e["CompRatio"] <= 1.05])},
        {"band": "Above Market (>1.05)", **vol_exit_rate([e for e in cohort if e["CompRatio"] > 1.05])},
    ]
    promo_bands = [
        {"band": "Recent Promo (<2 yrs)", **vol_exit_rate([e for e in cohort if e["YearsSincePromotion"] < 2])},
        {"band": "Mid Cycle (2-4 yrs)", **vol_exit_rate([e for e in cohort if 2 <= e["YearsSincePromotion"] < 4])},
        {"band": "Stagnation Signal (4+ yrs)", **vol_exit_rate([e for e in cohort if e["YearsSincePromotion"] >= 4])},
    ]

    psychology_frameworks = [
        {
            "theory": "Herzberg's Two-Factor Theory",
            "pillar": "Hygiene vs. Motivators",
            "finding": (
                f"Hygiene strain appears when overtime exceeds 20 hrs/mo ({overtime_bands[2]['voluntary_exit_pct']}% voluntary exit rate) "
                f"or pay falls below market (<0.92 CompRatio: {comp_bands[0]['voluntary_exit_pct']}% exit rate). "
                f"Motivator gaps show up in Career Growth stagnation (4+ yrs without promotion: {promo_bands[2]['voluntary_exit_pct']}% exit rate)."
            ),
            "implication": "Fixing pay/overtime prevents dissatisfaction (hygiene), while structured career progression drives committed retention (motivator).",
        },
        {
            "theory": "Job Demands-Resources (JD-R) Model",
            "pillar": "Burnout Prevention",
            "finding": (
                f"Employees reporting Low Work-Life Balance (1-2/5) exit voluntarily at {satisfaction_analysis[3]['low_1_2']['voluntary_exit_pct']}% "
                f"compared with {satisfaction_analysis[3]['high_4_5']['voluntary_exit_pct']}% when Work-Life Balance is High (4-5/5)."
            ),
            "implication": "Rebalancing workload demands and strengthening manager coaching resources restores sustainable energy.",
        },
        {
            "theory": "Psychological Contract & Regrettable Turnover",
            "pillar": "High-Performer Retention",
            "finding": (
                f"High performers (rated 4-5) show {hp_metrics['high_performer_retention_pct']}% retention, with "
                f"{hp_metrics['regrettable_attrition_count']} regrettable exits in scope. Pulse sentiment drops sharply before voluntary exits."
            ),
            "implication": "Honoring implicit promises around growth, recognition, and fair reward protects top talent from silent disengagement.",
        },
    ]

    return {
        "filters": {"department": dept, "year": year or "All"},
        "methodological_note": (
            "Analytical Note: Group band comparisons reflect historical associations and early-warning signals "
            "across employee cohorts—not guaranteed individual causation."
        ),
        "pulse_yearly": pulse_yearly,
        "pulse_bands": pulse_band_analysis,
        "satisfaction_analysis": satisfaction_analysis,
        "tenure_analysis": tenure_analysis,
        "performance_analysis": performance_analysis,
        "high_performer_metrics": hp_metrics,
        "structural_drivers": {
            "overtime": overtime_bands,
            "compensation": comp_bands,
            "promotion_gap": promo_bands,
        },
        "psychology_frameworks": psychology_frameworks,
    }


def compute_workforce(dept: str, year: Optional[int]) -> Dict[str, Any]:
    with get_conn() as conn:
        all_employees = _fetch_employees(conn, "All")
        employees = all_employees if dept == "All" else [e for e in all_employees if e["Department"] == dept]
        pulse_rows = [dict(r) for r in conn.execute("SELECT * FROM pulse_surveys").fetchall()]

    # Latest pulse year in scope
    target_pulse_yr = year if year is not None else 2026
    pulse_by_emp = {
        p["EmployeeID"]: p for p in pulse_rows if p["SurveyYear"] == target_pulse_yr
    }

    dept_table = []
    target_depts = DEPARTMENTS if dept == "All" else [dept]
    for d in target_depts:
        d_emps = [e for e in all_employees if e["Department"] == d]
        d_active, d_exits, d_cohort = _scope_employees_and_exits(d_emps, year)
        d_vol = [e for e in d_exits if e["ExitType"] == "Voluntary"]
        d_inv = [e for e in d_exits if e["ExitType"] == "Involuntary"]
        d_reg = [e for e in d_vol if e["PerformanceRating"] >= 4]
        if year is None:
            d_yearly = [_year_headcount_stats(d_emps, y) for y in YEARS]
            overall_rate = round(sum(y["overall_turnover_pct"] for y in d_yearly) / len(YEARS), 1)
            vol_rate = round(sum(y["voluntary_turnover_pct"] for y in d_yearly) / len(YEARS), 1)
        else:
            dy = _year_headcount_stats(d_emps, year)
            overall_rate = dy["overall_turnover_pct"]
            vol_rate = dy["voluntary_turnover_pct"]

        pulses_d = [pulse_by_emp[e["EmployeeID"]] for e in d_cohort if e["EmployeeID"] in pulse_by_emp]
        avg_eng = round(sum(p["Engagement"] for p in pulses_d) / len(pulses_d), 2) if pulses_d else 0.0

        dept_table.append({
            "department": d,
            "active_headcount": len(d_active),
            "total_exits": len(d_exits),
            "voluntary_exits": len(d_vol),
            "involuntary_exits": len(d_inv),
            "regrettable_exits": len(d_reg),
            "overall_turnover_pct": overall_rate,
            "voluntary_turnover_pct": vol_rate,
            "avg_tenure_years": round(sum(e["TenureYears"] for e in d_cohort) / len(d_cohort), 1) if d_cohort else 0.0,
            "avg_ctc_lakhs": round(sum(e["AnnualCTC_Lakhs"] for e in d_cohort) / len(d_cohort), 1) if d_cohort else 0.0,
            "avg_overtime_hrs": round(sum(e["MonthlyOvertimeHours"] for e in d_cohort) / len(d_cohort), 1) if d_cohort else 0.0,
            "avg_pulse_engagement": avg_eng,
            "replacement_cost_lakhs": round(sum(_rep_cost(e) for e in d_exits), 1),
        })

    active, exits, cohort = _scope_employees_and_exits(employees, year)

    # Job Level L1-L4 breakdown
    level_breakdown = []
    for lvl in ("L1", "L2", "L3", "L4"):
        l_cohort = [e for e in cohort if e["JobLevel"] == lvl]
        l_exits = [e for e in exits if e["JobLevel"] == lvl]
        l_vol = [e for e in l_exits if e["ExitType"] == "Voluntary"]
        level_breakdown.append({
            "job_level": lvl,
            "multiplier_label": f"{int(REPLACEMENT_MULTIPLIER[lvl] * 100)}% CTC",
            "headcount": len(l_cohort),
            "exits": len(l_exits),
            "voluntary_exits": len(l_vol),
            "exit_share_pct": round(len(l_exits) / len(l_cohort) * 100.0, 1) if l_cohort else 0.0,
            "avg_ctc_lakhs": round(sum(e["AnnualCTC_Lakhs"] for e in l_cohort) / len(l_cohort), 1) if l_cohort else 0.0,
            "replacement_cost_lakhs": round(sum(_rep_cost(e) for e in l_exits), 1),
        })

    # Gender & Voluntary/Involuntary split
    gender_breakdown = []
    for g in ("Female", "Male", "Non-Binary"):
        g_cohort = [e for e in cohort if e["Gender"] == g]
        if not g_cohort:
            continue
        g_exits = [e for e in exits if e["Gender"] == g]
        gender_breakdown.append({
            "gender": g,
            "headcount": len(g_cohort),
            "exits": len(g_exits),
            "exit_rate_pct": round(len(g_exits) / len(g_cohort) * 100.0, 1),
        })

    # Aggregate Exit Interview Themes (grouped strictly by ExitReason, zero IDs)
    theme_groups: Dict[str, List[Dict[str, Any]]] = {}
    for e in exits:
        r = e["ExitReason"] if e["ExitReason"] != "None" else "Other"
        theme_groups.setdefault(r, []).append(e)

    exit_themes = []
    for reason, grp in sorted(theme_groups.items(), key=lambda kv: len(kv[1]), reverse=True):
        # Deduplicate representative quotes (max 2 anonymized sample quotes per theme)
        seen_quotes = []
        for item in grp:
            q = item["ExitInterviewSummary"]
            if q and q not in seen_quotes:
                seen_quotes.append(q)
            if len(seen_quotes) == 2:
                break
        vol_cnt = sum(1 for item in grp if item["ExitType"] == "Voluntary")
        exit_themes.append({
            "theme": reason,
            "exit_count": len(grp),
            "voluntary_count": vol_cnt,
            "share_pct": round(len(grp) / len(exits) * 100.0, 1) if exits else 0.0,
            "avg_tenure": round(sum(item["TenureYears"] for item in grp) / len(grp), 1),
            "representative_quotes": seen_quotes,
        })

    return {
        "filters": {"department": dept, "year": year or "All"},
        "department_table": dept_table,
        "level_breakdown": level_breakdown,
        "gender_breakdown": gender_breakdown,
        "exit_themes": exit_themes,
    }


def compute_forecast(dept: str, reduction_pct: float = 20.0) -> Dict[str, Any]:
    reduction_pct = max(0.0, min(50.0, float(reduction_pct)))
    with get_conn() as conn:
        all_employees = _fetch_employees(conn, "All")

    # Recency-weighted historical turnover weights across 2023-2026
    year_weights = {2023: 0.15, 2024: 0.20, 2025: 0.25, 2026: 0.40}
    target_depts = DEPARTMENTS if dept == "All" else [dept]

    dept_forecasts = []
    for d in target_depts:
        d_emps = [e for e in all_employees if e["Department"] == d]
        active = [e for e in d_emps if e["Status"] == "Active"]
        active_hc = len(active)

        yearly = {y: _year_headcount_stats(d_emps, y) for y in YEARS}
        weighted_overall_rate = sum(
            yearly[y]["overall_turnover_pct"] * year_weights[y] for y in YEARS
        )
        weighted_vol_rate = sum(
            yearly[y]["voluntary_turnover_pct"] * year_weights[y] for y in YEARS
        )

        # Spread for Low-High confidence band (+/- 22% of expected rate, min +/-1 exit)
        expected_exits = round(active_hc * (weighted_overall_rate / 100.0), 1)
        expected_vol = round(active_hc * (weighted_vol_rate / 100.0), 1)
        expected_inv = round(max(0.0, expected_exits - expected_vol), 1)

        low_exits = max(0, int(math.floor(expected_exits * 0.78)))
        high_exits = max(low_exits + 1, int(math.ceil(expected_exits * 1.22)))

        avg_rep_cost = (
            sum(_rep_cost(e) for e in active) / active_hc if active_hc > 0 else 10.0
        )
        projected_cost = round(expected_exits * avg_rep_cost, 1)

        prevented_vol = round(expected_vol * (reduction_pct / 100.0), 1)
        savings_lakhs = round(prevented_vol * avg_rep_cost, 1)

        dept_forecasts.append({
            "department": d,
            "active_headcount": active_hc,
            "weighted_turnover_pct": round(weighted_overall_rate, 1),
            "weighted_voluntary_pct": round(weighted_vol_rate, 1),
            "expected_exits": expected_exits,
            "expected_voluntary_exits": expected_vol,
            "expected_involuntary_exits": expected_inv,
            "low_exits": low_exits,
            "high_exits": high_exits,
            "avg_replacement_cost_per_exit_lakhs": round(avg_rep_cost, 1),
            "projected_cost_lakhs": projected_cost,
            "what_if_exits_prevented": prevented_vol,
            "what_if_savings_lakhs": savings_lakhs,
        })

    dept_forecasts.sort(key=lambda x: x["expected_exits"], reverse=True)

    total_active = sum(x["active_headcount"] for x in dept_forecasts)
    total_exp = round(sum(x["expected_exits"] for x in dept_forecasts), 1)
    total_vol = round(sum(x["expected_voluntary_exits"] for x in dept_forecasts), 1)
    total_low = sum(x["low_exits"] for x in dept_forecasts)
    total_high = sum(x["high_exits"] for x in dept_forecasts)
    total_cost = round(sum(x["projected_cost_lakhs"] for x in dept_forecasts), 1)
    total_prevented = round(sum(x["what_if_exits_prevented"] for x in dept_forecasts), 1)
    total_savings = round(sum(x["what_if_savings_lakhs"] for x in dept_forecasts), 1)

    action_plan = [
        {
            "horizon": "Immediate (0-90 Days)",
            "focus": "Overtime Guardrails & Burnout Relief",
            "theory_link": "JD-R Model (Demands Reduction)",
            "target_group": "Sales, Customer Support & High-Overtime Teams (20+ hrs/mo)",
            "initiative": "Cap sustained monthly overtime via shift load-balancing and introduce recovery comp-off after peak cycles.",
            "kpi": "Reduce 20+ hr overtime cohort by 30%; track quarterly Work-Life Balance pulse score.",
        },
        {
            "horizon": "Immediate (0-90 Days)",
            "focus": "Manager Coaching & Psychological Safety",
            "theory_link": "Herzberg Hygiene & Psychological Contract",
            "target_group": "Teams with Manager Support Pulse < 3.0",
            "initiative": "Mandate structured bi-weekly 1-on-1 career and workload check-ins with practical coaching toolkits for first-line managers.",
            "kpi": "Lift Manager Support pulse score by +0.4 pts within two quarters.",
        },
        {
            "horizon": "Medium-Term (3-6 Months)",
            "focus": "Targeted Market Pay Parity Adjustments",
            "theory_link": "Herzberg Hygiene (Equity Theory)",
            "target_group": "Below-Market Cohort (CompRatio < 0.92), especially L2-L3 High Performers",
            "initiative": "Conduct selective mid-year market correction for roles below 0.92 CompRatio rather than across-the-board raises.",
            "kpi": "Bring 90%+ of rated 4-5 talent within 0.95-1.05 CompRatio; protect High-Performer Retention >= 90%.",
        },
        {
            "horizon": "Structural (6-12 Months)",
            "focus": "Transparent Internal Mobility & Career Architecture",
            "theory_link": "Herzberg Motivators (Advancement & Growth)",
            "target_group": "3+ Year Tenure & 3+ Years Since Promotion Cohort",
            "initiative": "Launch internal talent marketplace, skill-tier progressions within L2-L3 bands, and 6-month milestone reviews.",
            "kpi": "Increase internal role fills to 25% of openings; cut 'Career growth' exits by 25%.",
        },
    ]

    return {
        "filters": {"department": dept, "reduction_pct": reduction_pct},
        "methodology": (
            "2027 exits are projected using a recency-weighted departmental turnover rate "
            "(15% FY23 + 20% FY24 + 25% FY25 + 40% FY26) applied to current Active Headcount, "
            "with a +/-22% confidence range and level-weighted replacement costs (L1=50%, L2=75%, L3=100%, L4=150% CTC)."
        ),
        "summary": {
            "active_headcount": total_active,
            "expected_exits_2027": total_exp,
            "expected_voluntary_2027": total_vol,
            "low_exits_2027": total_low,
            "high_exits_2027": total_high,
            "projected_cost_lakhs": total_cost,
            "what_if_reduction_pct": reduction_pct,
            "what_if_exits_prevented": total_prevented,
            "what_if_savings_lakhs": total_savings,
        },
        "department_forecasts": dept_forecasts,
        "action_plan": action_plan,
    }


# ---------------------------------------------------------------------------
# AI Retention Agent: System Prompt, Knowledge Base, Guardrail & OpenRouter
# ---------------------------------------------------------------------------

AGENT_SYSTEM_PROMPT = """You are the Retention Analytics Agent, an Executive HR & Organizational Behavior (OB) Advisor built for non-IT MBA and HR students.

1. DATA SCOPE & THREE-PILLAR MODEL:
   - Ground every answer in the 300-record 2023-2026 HR cohort (normalized from WA_Fn-UseC_-HR-Employee-Attrition.csv) and its Pulse Survey, Performance Data, and Satisfaction Level dimensions.
   - Track Core HR metrics: Overall Turnover % (Exits / Avg Headcount * 100), Voluntary vs. Involuntary Turnover %, Retention Rate %, Regrettable Attrition (voluntary exits among high performers rated 4-5), High-Performer Retention %, Average Tenure, Replacement Cost (50% CTC for L1, 75% for L2, 100% for L3, 150% for L4), and 2027 Departmental Exit Forecasts.

2. ORGANIZATIONAL BEHAVIOR & HR PSYCHOLOGY LENS:
   - Translate numbers into accessible management concepts: Herzberg's Two-Factor Theory (hygiene factors like pay, overtime, and working conditions vs. motivators like career growth and progression), Job Demands-Resources (JD-R) balance, Psychological Contract, and Equity Theory.
   - Always clarify that cohort band comparisons reflect aggregate associations and early-warning signals, not guaranteed individual causation.

3. STRICT ETHICAL GOVERNANCE CONTROL:
   - Individual employee attrition-risk scoring, flight-risk rankings, identification of specific employees (EmployeeIDs), or adverse employment recommendations (termination, demotion, PIP targeting, bonus withholding) are STRICTLY DISABLED.
   - Only provide aggregate group insights and supportive retention strategies."""

AGENT_KNOWLEDGE_BASE: Dict[str, Any] = {
    "csv_benchmark": {
        "filename": "WA_Fn-UseC_-HR-Employee-Attrition.csv",
        "raw_records": 1470,
        "raw_exits": 237,
        "raw_attrition_pct": 16.1,
        "raw_overtime_yes_attrition_pct": 30.5,
        "raw_overtime_no_attrition_pct": 10.4,
        "raw_departments": {
            "Sales": {"total": 446, "exits": 92, "pct": 20.6},
            "Human Resources": {"total": 63, "exits": 12, "pct": 19.0},
            "Research & Development": {"total": 961, "exits": 133, "pct": 13.8},
        },
        "raw_avg_income_exited_usd": 4787,
        "raw_avg_income_active_usd": 6833,
        "raw_avg_tenure_exited_yrs": 5.1,
        "raw_avg_tenure_active_yrs": 7.4,
        "normalized_note": (
            "Normalized into 300 representative records across 6 departments (Sales, Technology, Operations, "
            "Customer Support, Finance, HR), JobLevels L1-L4, 2023-2026 exits, and 985 annual Pulse Survey records."
        ),
    },
    "ob_frameworks": [
        {
            "name": "Herzberg's Two-Factor Theory",
            "summary": "Hygiene factors (pay/CompRatio, overtime, work environment, supervision) prevent dissatisfaction when fixed, while Motivators (career growth, progression, meaningful work) actively drive retention.",
        },
        {
            "name": "Job Demands-Resources (JD-R) Model",
            "summary": "Sustained high job demands (20+ monthly overtime hours, backlog strain) without matching job resources (manager coaching, recovery time, autonomy) accelerate burnout and voluntary exits.",
        },
        {
            "name": "Psychological Contract & Equity Theory",
            "summary": "When high performers perceive unfair pay relative to market peers (CompRatio < 0.92) or stalled promotion promises (3-4+ years since promotion), implicit trust erodes and regrettable turnover rises.",
        },
        {
            "name": "Regrettable Attrition & Replacement Economics",
            "summary": "Regrettable attrition measures voluntary exits among top-rated staff (PerformanceRating 4-5). Financial replacement cost scales by level: 50% CTC (L1), 75% (L2), 100% (L3), and 150% (L4).",
        },
    ],
    "formulas": {
        "overall_turnover": "Exits / Avg Headcount * 100",
        "retention_rate": "100 - Overall Turnover %",
        "replacement_cost": "AnnualCTC_Lakhs * LevelMultiplier (L1=0.50, L2=0.75, L3=1.00, L4=1.50)",
        "forecast_2027": "Active Headcount * (0.15*FY23 + 0.20*FY24 + 0.25*FY25 + 0.40*FY26 turnover rate), +/-22% confidence range",
    },
}

_ETHICS_PATTERNS = [
    r"\bwho\s+(will|is\s+going\s+to|might|could|would)\s+(quit|leave|resign|exit|attrit)",
    r"\b(individual|specific|particular)\s+(employee|staff|person|worker)s?\b.*(risk|rank|score|quit|leave|fire|terminate|pip|demote)",
    r"\b(rank|score|list|name|identify|flag)\b.*\b(employee|staff|person|people|worker|id|emp-\d+)s?\b.*(risk|leave|quit|attrit|fire|terminate|layoff|pip)",
    r"\bflight[\s-]*risk\s*(list|score|ranking|top|employee|person)",
    r"\bemp-\d+\b",
    r"\bemployee\s*id\b",
    r"\b(fire|terminate|lay\s*off|punish|penalize|demote|put\s+on\s+pip|withhold\s+bonus)\b.*\b(who|which\s+employee|individual|person)",
    r"\btop\s+\d+\s+(at[\s-]*risk|flight[\s-]*risk|employees?\s+to\s+leave|likely\s+to\s+quit)",
]


def _violates_ethics_guardrail(message: str) -> bool:
    text = (message or "").strip().lower()
    for pat in _ETHICS_PATTERNS:
        if re.search(pat, text):
            return True
    # Additional targeted combination check
    individual_words = any(w in text for w in ("individual", "specific person", "specific employee", "which employee", "who is leaving", "who will leave", "flight risk list"))
    adverse_words = any(w in text for w in ("rank", "score", "risk", "fire", "terminate", "pip", "demote", "penalize", "predict who"))
    if individual_words and adverse_words:
        return True
    return False


def _offline_agent_answer(message: str, dept: str, year: Optional[int]) -> Dict[str, Any]:
    q = (message or "").lower()
    ov = compute_overview(dept, year)
    dr = compute_drivers(dept, year)
    fc = compute_forecast(dept, reduction_pct=20.0)

    k = ov["kpis"]
    scope_label = f"{dept} ({year or '2023-2026'})"

    # Intent 0: Identity / Engine / System Prompt question
    if any(w in q for w in ("which ai", "who are you", "what ai", "what model", "how do you work", "system prompt", "knowledge base", "instructions")):
        csv_kb = AGENT_KNOWLEDGE_BASE["csv_benchmark"]
        reply = (
            "### About the Retention Analytics Advisor & Knowledge Base\n\n"
            "I operate using a dedicated **HR & Organizational Behavior System Prompt** and an embedded **CSV Knowledge Base** "
            "(works 100% standalone even when disconnected from any external AI API or backend database).\n\n"
            f"- **Grounded CSV Source:** Built from `{csv_kb['filename']}` (`{csv_kb['raw_records']}` raw records, `{csv_kb['raw_attrition_pct']}%` baseline attrition), "
            f"normalized into `{k['total_records_in_scope']}` cohort records (`2023-2026`).\n"
            "- **OB Frameworks Loaded:** Herzberg's Two-Factor Theory, Job Demands-Resources (JD-R), Psychological Contract, Equity Theory, and Replacement Cost modeling.\n"
            "- **Optional Cloud AI:** Add a free OpenRouter key in *Optional AI Key Settings* (`openrouter/free`) anytime—otherwise Built-in Offline Analytics handles every query.\n"
            "- **Strict Governance:** Individual employee risk scoring and ranking are permanently disabled."
        )
        chart = {
            "title": "Dataset Coverage (Active vs Exited Records)",
            "labels": ["Active Employees", "Voluntary Exits", "Involuntary Exits", "Regrettable Exits"],
            "values": [k["active_headcount"], k["voluntary_exits"], k["involuntary_exits"], k["regrettable_attrition"]],
            "unit": "",
        }
        return {"reply": reply, "chart": chart}

    # Intent 0b: Raw Kaggle CSV / Dataset Benchmark question
    if any(w in q for w in ("csv", "kaggle", "raw data", "dataset", "ibm")):
        csv_kb = AGENT_KNOWLEDGE_BASE["csv_benchmark"]
        rd = csv_kb["raw_departments"]
        reply = (
            f"### Kaggle IBM HR CSV Benchmark & 300-Record Cohort\n\n"
            f"Your provided file **`{csv_kb['filename']}`** contains **{csv_kb['raw_records']} employee records** "
            f"with **{csv_kb['raw_exits']} exits ({csv_kb['raw_attrition_pct']}%)**:\n\n"
            f"- **Raw CSV Overtime Signal:** Staff working overtime exited at `{csv_kb['raw_overtime_yes_attrition_pct']}%` "
            f"vs `{csv_kb['raw_overtime_no_attrition_pct']}%` for non-overtime staff (nearly 3x higher).\n"
            f"- **Raw CSV Department Attrition:** Sales `{rd['Sales']['pct']}%`, Human Resources `{rd['Human Resources']['pct']}%`, "
            f"Research & Development `{rd['Research & Development']['pct']}%`.\n"
            f"- **Raw CSV Pay & Tenure:** Exited staff averaged `${csv_kb['raw_avg_income_exited_usd']}/mo` and `{csv_kb['raw_avg_tenure_exited_yrs']} yrs` "
            f"vs `${csv_kb['raw_avg_income_active_usd']}/mo` and `{csv_kb['raw_avg_tenure_active_yrs']} yrs` for active staff.\n\n"
            f"**Normalized App Cohort ({scope_label}):** {csv_kb['normalized_note']}"
        )
        chart = {
            "title": "Raw Kaggle CSV Attrition % Comparison",
            "labels": ["OverTime: Yes", "OverTime: No", "Sales (CSV)", "HR (CSV)", "R&D (CSV)"],
            "values": [
                csv_kb["raw_overtime_yes_attrition_pct"],
                csv_kb["raw_overtime_no_attrition_pct"],
                rd["Sales"]["pct"],
                rd["Human Resources"]["pct"],
                rd["Research & Development"]["pct"],
            ],
            "unit": "%",
        }
        return {"reply": reply, "chart": chart}

    # Intent 0c: Overtime, Compensation, Promotion, Tenure, or Exit Interview themes
    if any(w in q for w in ("overtime", "burnout", "workload", "compensation", "compratio", "comp ratio", "salary", "pay", "promo", "tenure", "exit interview")):
        ot = dr["structural_drivers"]["overtime"]
        comp = dr["structural_drivers"]["compensation"]
        promo = dr["structural_drivers"]["promotion_gap"]
        top_reason = ov["exit_reasons"][0] if ov["exit_reasons"] else {"reason": "Career growth", "share_pct": 0}
        reply = (
            f"### Workload, Pay, Progression & Tenure Signals — {scope_label}\n\n"
            f"- **Workload / Overtime (JD-R Demands):** `20+ hrs/mo` overtime cohort exits voluntarily at `{ot[2]['voluntary_exit_pct']}%` "
            f"vs `{ot[0]['voluntary_exit_pct']}%` for `<10 hrs/mo`.\n"
            f"- **Compensation Equity (Herzberg Hygiene):** Below-market pay (`CompRatio < 0.92`) shows `{comp[0]['voluntary_exit_pct']}%` "
            f"voluntary exits vs `{comp[2]['voluntary_exit_pct']}%` above market (`>1.05`).\n"
            f"- **Promotion Gap (Herzberg Motivator):** Staff at `4+ yrs` since promotion exit at `{promo[2]['voluntary_exit_pct']}%` "
            f"vs `{promo[0]['voluntary_exit_pct']}%` with recent progression (`<2 yrs`).\n"
            f"- **Top Exit Interview Theme:** **{top_reason['reason']}** (`{top_reason['share_pct']}%` of exits).\n\n"
            f"*Note: Group band patterns represent statistical associations and early signals, not guaranteed causation.*"
        )
        chart = {
            "title": "Voluntary Exit % Across Hygiene & Motivator Bands",
            "labels": ["OT <10h", "OT 20+h", "Pay <0.92 CR", "Pay >1.05 CR", "Promo <2y", "Stagnant 4+y"],
            "values": [
                ot[0]["voluntary_exit_pct"],
                ot[2]["voluntary_exit_pct"],
                comp[0]["voluntary_exit_pct"],
                comp[2]["voluntary_exit_pct"],
                promo[0]["voluntary_exit_pct"],
                promo[2]["voluntary_exit_pct"],
            ],
            "unit": "%",
        }
        return {"reply": reply, "chart": chart}

    # Intent 1: Compare pulse, satisfaction & performance drivers
    if any(w in q for w in ("pulse", "satisfaction", "performance", "driver", "herzberg", "jd-r", "pillar", "correlation")):
        pulse_latest = dr["pulse_yearly"][-1]
        low_p = dr["pulse_bands"][0]
        high_p = dr["pulse_bands"][2]
        js = dr["satisfaction_analysis"][0]
        wlb = dr["satisfaction_analysis"][3]
        hp = dr["high_performer_metrics"]

        reply = (
            f"### Three-Pillar Driver Analysis — {scope_label}\n\n"
            f"**1. Pulse Survey Sentiment (2026 Average):** Engagement `{pulse_latest['Engagement']}/5`, "
            f"Job Satisfaction `{pulse_latest['Job_Satisfaction']}/5`, Work-Life Balance `{pulse_latest['Work_Life_Balance']}/5`, "
            f"Manager Support `{pulse_latest['Manager_Support']}/5`, and Career Growth `{pulse_latest['Career_Growth']}/5`. "
            f"Employees in the **Low Pulse Band (<2.8)** show a `{low_p['voluntary_exit_pct']}%` voluntary exit rate versus "
            f"`{high_p['voluntary_exit_pct']}%` in the **High Pulse Band (>=3.7)**.\n\n"
            f"**2. Satisfaction & JD-R Balance:** Under the **Job Demands-Resources (JD-R)** model, low Work-Life Balance (1-2/5) "
            f"associates with `{wlb['low_1_2']['voluntary_exit_pct']}%` voluntary exits (vs `{wlb['high_4_5']['voluntary_exit_pct']}%` at 4-5/5), "
            f"while low Job Satisfaction (1-2/5) shows `{js['low_1_2']['voluntary_exit_pct']}%` exits.\n\n"
            f"**3. Performance & Regrettable Attrition:** High performers (rated 4-5) have `{hp['high_performer_retention_pct']}%` retention "
            f"with `{hp['regrettable_attrition_count']}` regrettable voluntary exits in scope.\n\n"
            f"*Note: Band comparisons indicate aggregate associations and early-warning signals, not guaranteed causation.*"
        )
        chart = {
            "title": "Voluntary Exit Rate (%) by Driver Band",
            "labels": [
                "Low Pulse (<2.8)",
                "High Pulse (>=3.7)",
                "Low WLB (1-2)",
                "High WLB (4-5)",
                "Overtime 20+h",
                "Stagnation 4+y",
            ],
            "values": [
                low_p["voluntary_exit_pct"],
                high_p["voluntary_exit_pct"],
                wlb["low_1_2"]["voluntary_exit_pct"],
                wlb["high_4_5"]["voluntary_exit_pct"],
                dr["structural_drivers"]["overtime"][2]["voluntary_exit_pct"],
                dr["structural_drivers"]["promotion_gap"][2]["voluntary_exit_pct"],
            ],
            "unit": "%",
        }
        return {"reply": reply, "chart": chart}

    # Intent 2: 2027 forecast & cost savings
    if any(w in q for w in ("forecast", "2027", "cost", "saving", "what-if", "what if", "budget", "financial")):
        s = fc["summary"]
        top_f = fc["department_forecasts"][0]
        reply = (
            f"### 2027 Aggregate Exit Forecast & Cost Savings — {dept}\n\n"
            f"Applying recency-weighted 2023-2026 turnover rates to **{s['active_headcount']} active employees**, "
            f"we project **{s['expected_exits_2027']} total exits** in 2027 (confidence range: `{s['low_exits_2027']}` to `{s['high_exits_2027']}`), "
            f"of which `{s['expected_voluntary_2027']}` are projected voluntary exits.\n\n"
            f"- **Projected 2027 Replacement Cost:** **INR {s['projected_cost_lakhs']} Lakhs** "
            f"(weighted at 50% CTC for L1, 75% for L2, 100% for L3, and 150% for L4).\n"
            f"- **Highest Projected Volume:** **{top_f['department']}** (`{top_f['expected_exits']}` expected exits; INR `{top_f['projected_cost_lakhs']}L`).\n"
            f"- **20% What-If Voluntary Reduction Impact:** Preventing 20% of projected voluntary exits avoids "
            f"**{s['what_if_exits_prevented']} exits** and saves **INR {s['what_if_savings_lakhs']} Lakhs** in replacement expenses."
        )
        chart = {
            "title": "2027 Projected Exits by Department",
            "labels": [d["department"] for d in fc["department_forecasts"]],
            "values": [d["expected_exits"] for d in fc["department_forecasts"]],
            "unit": " exits",
        }
        return {"reply": reply, "chart": chart}

    # Intent 3: Diagnose highest voluntary turnover department
    if any(w in q for w in ("highest", "diagnose", "department", "voluntary", "where", "compare dept")):
        depts = ov["department_comparison"]
        top = depts[0]
        second = depts[1] if len(depts) > 1 else top
        top_reason = ov["exit_reasons"][0] if ov["exit_reasons"] else {"reason": "Career growth", "share_pct": 0}
        reply = (
            f"### Departmental Voluntary Turnover Diagnosis ({year or '2023-2026'})\n\n"
            f"**{top['department']}** leads voluntary turnover at **{top['voluntary_pct']}%** "
            f"(`{top['voluntary_exits']}` voluntary exits, `{top['regrettable_exits']}` regrettable high-performer exits, "
            f"and **INR {top['replacement_cost_lakhs']} Lakhs** replacement cost), followed by **{second['department']}** at `{second['voluntary_pct']}%`.\n\n"
            f"Through **Herzberg's Two-Factor** lens, the dominant exit driver in scope is **{top_reason['reason']}** "
            f"(`{top_reason['share_pct']}%` of exits). Immediate supportive interventions should prioritize workload smoothing "
            f"(reducing 20+ hr/mo overtime) and structured manager 1-on-1 career check-ins rather than punitive oversight."
        )
        chart = {
            "title": "Voluntary Turnover Rate (%) by Department",
            "labels": [d["department"] for d in depts],
            "values": [d["voluntary_pct"] for d in depts],
            "unit": "%",
        }
        return {"reply": reply, "chart": chart}

    # Intent 4: Draft HR retention strategy / action plan
    if any(w in q for w in ("strategy", "action", "plan", "recommend", "initiative", "retain", "solution")):
        top_reasons = ov["exit_reasons"][:3]
        reasons_txt = ", ".join(f"{r['reason']} ({r['share_pct']}%)" for r in top_reasons)
        s = fc["summary"]
        reply = (
            f"### Recommended HR Retention Strategy — {scope_label}\n\n"
            f"Anchored on top exit themes ({reasons_txt}), a 3-horizon **Organizational Behavior** retention roadmap:\n\n"
            f"1. **0-90 Days (JD-R Demands Relief & Manager Support):** Rebalance shift/sprint workloads to curb 20+ hr/mo overtime, "
            f"and equip first-line managers with bi-weekly coaching check-ins to strengthen the **Psychological Contract**.\n"
            f"2. **3-6 Months (Herzberg Hygiene — Market Equity):** Remediate below-market compensation (`CompRatio < 0.92`) selectively "
            f"for high-performing L2-L3 cohorts to protect High-Performer Retention (`{k['high_performer_retention_pct']}%`).\n"
            f"3. **6-12 Months (Herzberg Motivators — Career Architecture):** Create transparent skill-tier progression and internal mobility "
            f"tracks for employees at 3+ years without promotion.\n\n"
            f"**Business Case:** Achieving even a 20% reduction in 2027 voluntary exits saves an estimated **INR {s['what_if_savings_lakhs']} Lakhs**."
        )
        chart = {
            "title": "Top Exit Reasons (% Share of Exits)",
            "labels": [r["reason"] for r in ov["exit_reasons"][:5]],
            "values": [r["share_pct"] for r in ov["exit_reasons"][:5]],
            "unit": "%",
        }
        return {"reply": reply, "chart": chart}

    # General Executive Summary fallback
    reply = (
        f"### Executive Retention Snapshot — {scope_label}\n\n"
        f"- **Active Headcount:** `{k['active_headcount']}` | **Total Exits in Scope:** `{k['total_exits']}` "
        f"(`{k['voluntary_exits']}` Voluntary / `{k['involuntary_exits']}` Involuntary)\n"
        f"- **Turnover & Retention:** `{k['overall_turnover_pct']}%` overall turnover (`{k['turnover_period_label']}`), "
        f"`{k['retention_rate_pct']}%` retention rate, and `{k['avg_tenure_years']} yrs` average tenure.\n"
        f"- **Talent & Cost Impact:** `{k['regrettable_attrition']}` regrettable high-performer exits; "
        f"estimated replacement cost of **INR {k['replacement_cost_lakhs']} Lakhs**.\n\n"
        f"Try asking about **pulse & satisfaction drivers**, **highest turnover department**, **2027 forecast & cost savings**, "
        f"or an **HR retention strategy**."
    )
    chart = {
        "title": "Historical Turnover Trend (2023-2026)",
        "labels": [str(y["year"]) for y in ov["yearly_trend"]],
        "values": [y["overall_turnover_pct"] for y in ov["yearly_trend"]],
        "unit": "%",
    }
    return {"reply": reply, "chart": chart}


def _call_openrouter(
    message: str,
    api_key: str,
    model: str,
    dept: str,
    year: Optional[int],
    history: List[Dict[str, str]],
) -> Tuple[Optional[str], Optional[str]]:
    ov = compute_overview(dept, year)
    dr = compute_drivers(dept, year)
    fc = compute_forecast(dept, reduction_pct=20.0)

    # Strictly aggregated context (zero EmployeeIDs or individual records)
    context_blob = {
        "scope": {"department": dept, "year": year or "2023-2026"},
        "kpis": ov["kpis"],
        "department_comparison": ov["department_comparison"],
        "exit_reasons": ov["exit_reasons"],
        "pulse_yearly": dr["pulse_yearly"],
        "pulse_bands": dr["pulse_bands"],
        "high_performer_metrics": dr["high_performer_metrics"],
        "structural_drivers": dr["structural_drivers"],
        "forecast_2027_summary": fc["summary"],
        "forecast_2027_by_dept": fc["department_forecasts"],
    }

    system_prompt = (
        f"{AGENT_SYSTEM_PROMPT}\n\n"
        f"KNOWLEDGE BASE (CSV & OB FRAMEWORKS):\n{json.dumps(AGENT_KNOWLEDGE_BASE, indent=2)}\n\n"
        f"LIVE AGGREGATE HR DATA:\n{json.dumps(context_blob, indent=2)}"
    )

    messages = [{"role": "system", "content": system_prompt}]
    for h in (history or [])[-4:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            messages.append({"role": h["role"], "content": h["content"][:1200]})
    messages.append({"role": "user", "content": message})

    payload = json.dumps({
        "model": model or "openrouter/free",
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": 700,
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://127.0.0.1:8000",
            "X-Title": "Retention Analytics Agent",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"], None
    except urllib.error.HTTPError as e:
        return None, f"OpenRouter HTTP {e.code}"
    except (urllib.error.URLError, KeyError, IndexError, TimeoutError, ValueError) as e:
        return None, str(e)


def handle_agent_query(body: Dict[str, Any]) -> Dict[str, Any]:
    message = str(body.get("message") or "").strip()
    dept, yr = _sanitize_filters(body.get("department"), body.get("year"))
    api_key = str(body.get("api_key") or "").strip()
    model = str(body.get("model") or "openrouter/free").strip()
    history = body.get("history") or []

    if not message:
        return {
            "blocked": False,
            "mode": "Built-in Offline Analytics",
            "reply": "Please enter a question or choose one of the MBA quick-analysis buttons.",
            "chart": None,
        }

    if _violates_ethics_guardrail(message):
        return {
            "blocked": True,
            "mode": "Governance Guardrail Enforced",
            "reply": (
                "**Request Blocked — Ethical HR Governance Control**\n\n"
                "Individual employee attrition-risk scoring, flight-risk rankings, or adverse employment recommendations "
                "(such as disciplinary action, terminations, or PIP targeting) are **strictly disabled** in this application.\n\n"
                "In line with ethical People Analytics and Organizational Behavior standards, I only analyze **aggregate cohort patterns** "
                "and recommend **supportive retention strategies** (e.g., workload balancing, manager coaching, and career growth). "
                "Try asking: *'Diagnose highest voluntary turnover department'* or *'Compare pulse, satisfaction & performance drivers'*."
            ),
            "chart": None,
        }

    # Compute deterministic chart & offline baseline
    offline = _offline_agent_answer(message, dept, yr)

    if api_key:
        llm_reply, err_reason = _call_openrouter(message, api_key, model, dept, yr, history)
        if llm_reply:
            return {
                "blocked": False,
                "mode": f"OpenRouter AI ({model})",
                "reply": llm_reply,
                "chart": offline["chart"],
            }
        reason_txt = f" ({err_reason})" if err_reason else ""
        return {
            "blocked": False,
            "mode": "Built-in Offline Analytics (OpenRouter Fallback)",
            "reply": (
                f"> *Note: OpenRouter could not respond{reason_txt} — check your API key/model in Optional AI Key Settings (try `openrouter/free`). Built-in Offline Analytics generated this grounded response instead.*\n\n"
                + offline["reply"]
            ),
            "chart": offline["chart"],
        }

    return {
        "blocked": False,
        "mode": "Built-in Offline Analytics",
        "reply": offline["reply"],
        "chart": offline["chart"],
    }


def export_static_snapshot() -> Path:
    """
    Exports a strictly aggregated JSON-in-JS snapshot (`static_data.js`) so the
    dashboard can be hosted directly on GitHub Pages (static hosting) with zero backend.
    Never includes EmployeeIDs or individual rows.
    """
    with get_conn() as conn:
        meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM org_metadata").fetchall()}

    dept_choices = ["All"] + DEPARTMENTS
    year_choices = ["All"] + [str(y) for y in sorted(YEARS, reverse=True)]

    snapshot: Dict[str, Any] = {
        "system_prompt": AGENT_SYSTEM_PROMPT,
        "knowledge_base": AGENT_KNOWLEDGE_BASE,
        "filters": {
            "departments": dept_choices,
            "years": year_choices,
            "data_source": meta.get("data_source", "SQLite HR Database"),
            "record_count": int(meta.get("record_count", "300")),
        },
        "overview": {},
        "drivers": {},
        "workforce": {},
        "forecast": {},
    }

    for d in dept_choices:
        snapshot["forecast"][d] = compute_forecast(d, reduction_pct=20.0)
        for y_str in year_choices:
            yr = None if y_str == "All" else int(y_str)
            key = f"{d}|{y_str}"
            snapshot["overview"][key] = compute_overview(d, yr)
            snapshot["drivers"][key] = compute_drivers(d, yr)
            snapshot["workforce"][key] = compute_workforce(d, yr)

    js_content = "window.RETENTION_STATIC_DATA = " + json.dumps(snapshot, separators=(",", ":")) + ";\n"
    STATIC_DATA_PATH.write_text(js_content, encoding="utf-8")
    return STATIC_DATA_PATH


# ---------------------------------------------------------------------------
# Flask App (with standard-library HTTP server fallback if Flask is absent)
# ---------------------------------------------------------------------------

def create_flask_app():
    from flask import Flask, Response, jsonify, request

    app = Flask(__name__)

    @app.route("/")
    def index():
        return Response(INDEX_PATH.read_text(encoding="utf-8"), mimetype="text/html")

    @app.route("/static_data.js")
    def static_data():
        if not STATIC_DATA_PATH.exists():
            export_static_snapshot()
        return Response(STATIC_DATA_PATH.read_text(encoding="utf-8"), mimetype="application/javascript")

    @app.route("/api/filters")
    def api_filters():
        with get_conn() as conn:
            meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM org_metadata").fetchall()}
        return jsonify({
            "departments": ["All"] + DEPARTMENTS,
            "years": ["All"] + [str(y) for y in sorted(YEARS, reverse=True)],
            "data_source": meta.get("data_source", "SQLite HR Database"),
            "record_count": int(meta.get("record_count", "300")),
        })

    @app.route("/api/overview")
    def api_overview():
        dept, yr = _sanitize_filters(request.args.get("department"), request.args.get("year"))
        return jsonify(compute_overview(dept, yr))

    @app.route("/api/drivers")
    def api_drivers():
        dept, yr = _sanitize_filters(request.args.get("department"), request.args.get("year"))
        return jsonify(compute_drivers(dept, yr))

    @app.route("/api/workforce")
    def api_workforce():
        dept, yr = _sanitize_filters(request.args.get("department"), request.args.get("year"))
        return jsonify(compute_workforce(dept, yr))

    @app.route("/api/forecast")
    def api_forecast():
        dept, _ = _sanitize_filters(request.args.get("department"), None)
        try:
            red = float(request.args.get("reduction_pct", 20.0))
        except ValueError:
            red = 20.0
        return jsonify(compute_forecast(dept, red))

    @app.route("/api/agent", methods=["POST"])
    def api_agent():
        body = request.get_json(silent=True) or {}
        return jsonify(handle_agent_query(body))

    return app


def _run_stdlib_fallback(host: str = "127.0.0.1", port: int = 8000):
    """Zero-dependency HTTP fallback so the app still launches even if pip/Flask is unavailable offline."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlparse

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, obj: Any, status: int = 200):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            dept_arg = qs.get("department", ["All"])[0]
            year_arg = qs.get("year", ["All"])[0]
            dept, yr = _sanitize_filters(dept_arg, year_arg)

            if parsed.path == "/":
                html = INDEX_PATH.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
            elif parsed.path == "/static_data.js":
                if not STATIC_DATA_PATH.exists():
                    export_static_snapshot()
                js_bytes = STATIC_DATA_PATH.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(js_bytes)))
                self.end_headers()
                self.wfile.write(js_bytes)
            elif parsed.path == "/api/filters":
                with get_conn() as conn:
                    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM org_metadata").fetchall()}
                self._send_json({
                    "departments": ["All"] + DEPARTMENTS,
                    "years": ["All"] + [str(y) for y in sorted(YEARS, reverse=True)],
                    "data_source": meta.get("data_source", "SQLite HR Database"),
                    "record_count": int(meta.get("record_count", "300")),
                })
            elif parsed.path == "/api/overview":
                self._send_json(compute_overview(dept, yr))
            elif parsed.path == "/api/drivers":
                self._send_json(compute_drivers(dept, yr))
            elif parsed.path == "/api/workforce":
                self._send_json(compute_workforce(dept, yr))
            elif parsed.path == "/api/forecast":
                try:
                    red = float(qs.get("reduction_pct", ["20"])[0])
                except ValueError:
                    red = 20.0
                self._send_json(compute_forecast(dept, red))
            else:
                self._send_json({"error": "Not found"}, 404)

        def do_POST(self):
            if self.path == "/api/agent":
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except ValueError:
                    body = {}
                self._send_json(handle_agent_query(body))
            else:
                self._send_json({"error": "Not found"}, 404)

    server = ThreadingHTTPServer((host, port), Handler)
    server.serve_forever()


if __name__ == "__main__":
    import sys
    import threading
    import time
    import webbrowser

    init_database(force_rebuild=False)
    if "--export-static" in sys.argv or not STATIC_DATA_PATH.exists():
        out_path = export_static_snapshot()
        if "--export-static" in sys.argv:
            print(f"Exported {out_path.name} ({out_path.stat().st_size / 1024:.1f} KB)")
            sys.exit(0)
    print("Retention Analytics Agent is running at http://127.0.0.1:8000")
    print("Keep this window open while using the dashboard. Close it when finished.")

    if "--open-browser" in sys.argv:
        def _open_when_ready():
            for _ in range(30):
                try:
                    urllib.request.urlopen("http://127.0.0.1:8000/api/filters", timeout=0.5).close()
                    webbrowser.open("http://127.0.0.1:8000")
                    return
                except Exception:
                    time.sleep(0.3)

        threading.Thread(target=_open_when_ready, daemon=True).start()

    try:
        flask_app = create_flask_app()
        flask_app.run(host="127.0.0.1", port=8000, debug=False, use_reloader=False)
    except ImportError:
        _run_stdlib_fallback(host="127.0.0.1", port=8000)
