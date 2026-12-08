"""One workflow, five fixed steps: scope, analyze, retrieve, assess, explain; then a person
approves. Plain functions, no framework.

The model is used in two places only: understanding the question (scope) and writing text from
evidence it is handed (the brief, the action plan). Every number comes from SQL and Python
("a deterministic component and a textual component", judge Kaznachey, Sept 16, 2026). The
verdict on whether the evidence is sufficient is computed by code, not by the model. If the
model is unavailable, rule-based scope and templated text take over, and the result says so."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from app import config, llm, rehearsal
from app.db import DB
from app.retrieval import Retriever

# ----------------------------------------------------------------------------- thresholds
# All computed rules live here so they can be read out in Q&A. They are screening rules on a
# 5-point scale and on rates, not significance tests: team-level findings are "watch items";
# inference is site-level (judge Kaznachey, Sept 16).
SURVEY_MATERIAL = 0.30   # team-level item mean change treated as material (5-point scale)
SITE_MATERIAL = 0.20     # site or company level: about two standard errors of a mean difference at n = 50 (SD 0.5)
SITE_LEAD = 0.05         # auto-detect picks a site only when its largest fall leads the runner-up by this much
OPS_SIGNAL_ABS = 0.05    # late-dose rate change of 5 points or more ...
OPS_SIGNAL_RATIO = 1.5   # ... and at least 1.5x the earlier rate
STAFFING_LOW = 0.90      # actual headcount below 90% of scheduled
COMMENT_BREADTH = 3      # a comment theme corroborates only with 3 or more separate comments
MIX_EXPLAINS = 0.30      # residual change after adjusting for who responded, below this = not real

# ----------------------------------------------------------------------------- data classes

@dataclass
class Evidence:
    id: str
    kind: str                 # survey_delta, survey_delta_site, suppressed, ops_hour, ops_missed, staffing, tenure_mix,
                              # tenure_pattern, signal_check, site_heatmap, site_items, comment_themes, comment, doc, owner
    statement: str            # one sentence, with the numbers the brief may quote
    sql: str | None = None
    rows: list[dict] = field(default_factory=list)
    source: str = ""
    value: dict = field(default_factory=dict)
    origin: str = "computed"  # computed (SQL + Python) | retrieved (verbatim text)


@dataclass
class Scope:
    intent: str               # diagnose_drop, review_decline_real, tenure_pattern, owner_lookup, metric_lookup, site_overview, unsupported
    site: str | None = None
    team: str | None = None
    shift: str | None = None
    team_id: int | None = None
    items: list[str] = field(default_factory=list)
    waves: list[int] = field(default_factory=lambda: [1, 2])
    unknown_entities: list[str] = field(default_factory=list)
    unsupported_reason: str | None = None
    mode: str = "rules"
    rule_decline: bool = False   # declined by a deterministic rule (cause not in the data, period not in the data); the model cannot undo it


@dataclass
class Assessment:
    """Computed by code from the evidence. The model never decides this."""
    verdict: str              # supported | insufficient | no_material_change | suppressed_insufficient | not_applicable
    label: str
    level: str = "team"       # team | site
    n: dict = field(default_factory=dict)
    survey_signal: bool = False
    ops_signal: bool = False
    staffing_signal: bool = False
    comment_signal: bool = False
    theme: str | None = None
    process: str | None = None
    reasons: list[str] = field(default_factory=list)


@dataclass
class Brief:
    obstacle: str
    evidence_for: list[dict]
    evidence_against: list[dict]
    missing: list[str]
    owner: str
    proposed_test: str
    limits: str
    mode: str = "fallback"     # "llm" or "fallback"
    check_notes: list[str] = field(default_factory=list)


@dataclass
class ActionPlan:
    """Gallup's State of the Team shape: one performance goal, one focus item, three or four
    actions with owners, a review cadence, and the item's discussion questions."""
    goal: str
    focus_item: str
    focus_label: str
    actions: list[dict]           # {action, owner_role, owner_name, due}
    success_measure: str
    review_cadence: str
    team_questions: list[str]
    questions_source: str
    mode: str = "fallback"
    check_notes: list[str] = field(default_factory=list)


@dataclass
class Result:
    status: str               # ok, refused, suppressed
    question: str
    scope: Scope | None
    evidence: list[Evidence]
    brief: Brief | None
    message: str = ""
    notes: list[str] = field(default_factory=list)
    assessment: Assessment | None = None


# v0.8: absence, turnover (quits) and safety (injuries) are answered from the team-month operating records the
# screens show (app/metrics.py). What stays declined is what the data cannot answer: compensation, finance,
# patient experience and outcomes (no patient-level data of any kind); the cause of a quit or an injury (no exit
# reasons, no incident causes); periods before 2026.
UNSUPPORTED_TERMS = {
    "salary": "compensation data", "pay": "compensation data", "wages": "compensation data",
    "revenue": "financial data", "profit": "financial data",
    "hcahps": "patient experience data", "patient satisfaction": "patient experience data", "patient experience": "patient experience data",
    "readmission": "patient outcome data", "mortality": "patient outcome data", "infection rate": "patient outcome data",
}
SURVEY_WORDS = re.compile(r"\b(scores?|engagement|survey|items?|q\d{2}|respon\w*|wave|materials|opinions?|recognition)\b", re.I)
CAUSAL_WORDS = re.compile(r"\b(why|cause[sd]?|causing|root cause|reasons?|because|explains?|behind)\b", re.I)
LOOKUP_WORDS = re.compile(r"\b(how many|how much|what (was|were|is|are) the|number of|count|rate|compare|comparison|per 10|trend)\b", re.I)
OUT_OF_PERIOD = re.compile(r"\blast year\b|\b(19|20)(0\d|1\d|2[0-5])\b|\b(2027|2028)\b", re.I)
NO_CAUSE_DATA = {"quits": "The data has monthly counts of voluntary quits (turnover) but no exit reasons, and the tool does not attribute causes.",
                 "injuries": "The data has monthly counts of days-away injuries (safety) but no incident causes, and the tool does not attribute causes."}

ITEM_KEYWORDS = {
    "q02": ["materials", "equipment", "tools"], "q07": ["opinion", "opinions", "count"],
    "q01": ["expected", "expectations"], "q04": ["recognition", "praise"], "q12": ["learn", "grow"],
    "q11": ["progress"], "q06": ["development"], "q05": ["cares"], "q03": ["best"],
}

COMMON_CAPS = {"Why", "What", "How", "Which", "Who", "Where", "When", "Is", "Are", "Did", "Does", "Do", "Can",
               "Show", "Give", "Tell", "Compare", "The", "In", "At", "For", "On", "Q12", "Wave", "Day", "Night",
               "March", "September", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
               "I", "We", "A", "An", "And", "Or", "Of", "To", "Our", "Please", "AM", "PM", "Gallup", "Lanford", "Across",
               "Med", "Surg", "Med-Surg", "ICU", "ED", "EVS", "RN", "Pharmacy", "Telemetry", "Resp", "Therapy",
               "January", "February", "April", "June", "July", "August", "October", "November", "December", "Sept", "From", "Between"}

# Comment themes are counted by keyword in code so that breadth (how many separate comments) is a
# number, not a model impression (judge Chang, Sept 15: "weight by breadth, not length").
THEMES = {
    "restock": {"label": "medication cabinet restock", "process": "Medication cabinet restocking schedule",
                "keywords": ["restock", "re-stock", "cabinet", "dispensing", "empty bin", "bins are empty", "bins are not filled", "cabinet is empty",
                             "call pharmacy", "wait for pharmacy", "waiting on pharmacy", "pass runs late", "pass is late", "06:00 pass", "six o'clock pass", "med pass"]},
    "equipment": {"label": "equipment and maintenance", "process": "IV pump and equipment maintenance",
                  "keywords": ["iv pump", "pumps", "pump", "biomed", "clinical engineering", "out for service", "computer on wheels", "computers on wheels",
                               "equipment", "ticket", "parts are on order", "supplies"]},
    "schedule": {"label": "scheduling and staffing", "process": "Nurse staffing and float policy",
                 "keywords": ["schedule", "self-scheduling", "shift swap", "swaps", "overtime", "held over", "more notice", "staffing", "float", "holiday"]},
    "workload": {"label": "workload and priorities", "process": "Engagement survey and action planning",
                 "keywords": ["workload", "patient load", "ratio", "priorities", "too many"]},
    "recognition": {"label": "recognition", "process": "Engagement survey and action planning",
                    "keywords": ["recognition", "thank you", "notices good work", "praise"]},
    "communication": {"label": "communication", "process": "Engagement survey and action planning",
                      "keywords": ["huddle", "announced late", "policy change", "communicat", "told us after"]},
    "development": {"label": "development", "process": "Engagement survey and action planning",
                    "keywords": ["charge nurse path", "charge role", "certification", "preceptor", "clearer path", "learn"]},
}
MED_PASS_BANDS = {"06-07"}   # the 06:00 medication pass before the 07:00 shift change; cabinets are due restocked by 05:00 (SOP-PHARM-021)
# The survey item most relevant to each theme, used to pick the focus item for the action plan.
THEME_ITEM = {"restock": "q02", "equipment": "q02", "schedule": "q01", "workload": "q01", "recognition": "q04",
              "communication": "q07", "development": "q06"}


def metric_in_text(text: str) -> str | None:
    """The operating metric a question names, using app/metrics.py's vocabulary matched on whole words
    (the vocabulary has short tokens such as 'ot' and 'late'; a substring match would read 'other' as overtime)."""
    from app import metrics as M
    t = text.lower()
    for key, words in M.METRIC_WORDS:
        if any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", t) for w in words):
            return key
    return None


def _name_words(names) -> set[str]:
    """Lower-case words of site and team names, split on spaces and hyphens ('Med-Surg Night' -> med, surg, night, med-surg)."""
    out = set()
    for n in names:
        out.add(n.lower())
        out |= {w.lower() for w in re.split(r"[\s\-/]+", n) if w}
    return out


# ----------------------------------------------------------------------------- step 1: scope

def scope(question: str, db: DB) -> Scope:
    q = question.strip()
    sites = db.sites()
    teams = db.teams()
    if config.has_key():
        try:
            return _scope_llm(q, db, sites, teams)
        except llm.LLMUnavailable:
            pass
    return _scope_rules(q, sites, teams)


def _scope_rules(q: str, sites: list[str], teams: pd.DataFrame) -> Scope:
    ql = q.lower()
    sc = Scope(intent="diagnose_drop")
    for s in sites:
        if s.lower() in ql:
            sc.site = s
    if any(w in ql for w in ["all sites", "company wide", "company-wide", "whole company", "across the company", "overall", "every site"]):
        sc.site = "ALL"   # company-wide roll-up (Tatenda Kagande, Sept 17, 2026)
    if "night" in ql:
        sc.shift = "Night"
    elif "day shift" in ql or " day " in f" {ql} ":
        sc.shift = "Day"
    # unit names like "Med-Surg Night", "Telemetry Day", "ED Day", "ICU Night", "Pharmacy Day" (hyphen or space both accepted)
    qn = re.sub(r"[\-/]", " ", ql)
    for name in sorted(teams.team_name.unique(), key=len, reverse=True):
        if re.search(rf"\b{re.escape(re.sub(r'[\-/]', ' ', name.lower()))}\b", qn):
            sc.team = name
            sc.shift = teams[teams.team_name == name].iloc[0]["shift"]
            break
    for item, kws in ITEM_KEYWORDS.items():
        if any(k in ql for k in kws):
            sc.items.append(item)
    # intent
    if any(w in ql for w in ["who owns", "owner", "responsible for", "who is in charge"]):
        sc.intent = "owner_lookup"
    elif any(w in ql for w in ["tenure", "honeymoon", "new hire", "first year", "years of service"]):
        sc.intent = "tenure_pattern"
    elif any(w in ql for w in ["overview", "across", "which teams", "all teams", "heatmap", "heat map", "every team", "where did we drop", "where did scores drop"]):
        sc.intent = "site_overview"
    elif any(w in ql for w in ["real", "who responded", "response mix", "mix", "same people", "actually decline", "actually drop"]):
        sc.intent = "review_decline_real"
    elif any(w in ql for w in ["what was", "how many", "what is the", "mean", "score for", "how much"]):
        sc.intent = "metric_lookup"
    # v0.8: operating metrics the screens show (late doses, absence days, quits, injuries, overtime shifts)
    metric = metric_in_text(ql)
    if metric and not SURVEY_WORDS.search(ql) and not CAUSAL_WORDS.search(ql) and LOOKUP_WORDS.search(ql):
        sc.intent = "ops_metric"
    if metric in NO_CAUSE_DATA and CAUSAL_WORDS.search(ql):
        sc.intent, sc.unsupported_reason, sc.rule_decline = "unsupported", NO_CAUSE_DATA[metric], True
    if OUT_OF_PERIOD.search(ql):
        sc.intent, sc.rule_decline = "unsupported", True
        sc.unsupported_reason = f"The data covers Jan to Nov 2026 only; '{OUT_OF_PERIOD.search(ql).group(0)}' is not in it."
    # unsupported data types
    for term, reason in UNSUPPORTED_TERMS.items():
        if re.search(rf"\b{term}\w*\b", ql):
            sc.intent = "unsupported"
            sc.unsupported_reason = f"We do not have {reason}."
            break
    # unknown proper nouns (a site we do not have, e.g., Riverside)
    known = _name_words(sites) | {w.lower() for w in COMMON_CAPS} | _name_words(teams.team_name.unique())
    for w in re.findall(r"\b[A-Z][a-z]{2,}\b", q):
        if w.lower() not in known and not q.startswith(w):
            sc.unknown_entities.append(w)
    _resolve_team(sc, teams)
    return sc


def _resolve_team(sc: Scope, teams: pd.DataFrame) -> None:
    if sc.intent == "site_overview" or sc.site == "ALL":
        sc.team, sc.team_id = None, None
        return
    if sc.team and sc.site:
        row = teams[(teams.team_name == sc.team) & (teams.site_name == sc.site)]
        if len(row):
            sc.team_id = int(row.iloc[0].team_id)
    elif sc.site and sc.shift and not sc.team:
        # default to the largest unit on that site and shift (Med-Surg Day or Med-Surg Night)
        row = teams[(teams.site_name == sc.site) & (teams["shift"] == sc.shift) & (teams.team_name.str.startswith("Med-Surg"))]
        if not len(row):
            row = teams[(teams.site_name == sc.site) & (teams["shift"] == sc.shift)]
        if len(row):
            sc.team = row.iloc[0].team_name
            sc.team_id = int(row.iloc[0].team_id)


def _scope_llm(q: str, db: DB, sites: list[str], teams: pd.DataFrame) -> Scope:
    items = db.items()
    system = (
        "You extract the scope of a question about a fictional regional hospital system (nursing units at three hospitals). "
        "Return ONLY a JSON object with keys: intent, site, team, shift, items, waves, unknown_entities, unsupported_reason.\n\n"
        "DATA THAT EXISTS (questions about these are supported):\n"
        "- Engagement survey results by unit (team), wave, and item, with respondent counts (12 items, 1 to 5 scale).\n"
        "- eMAR medication records by site, shift, hour band, and day: scheduled doses, late doses (given more than 60 minutes late), missed doses. "
        "Counts only; no patient-level data.\n"
        "- Monthly RN staffing by site and shift: scheduled versus actual headcount.\n"
        "- Documents: medication cabinet restock procedure, nurse staffing policy, action-planning guide, process ownership directory, "
        "Gallup's item-specific team discussion questions.\n"
        "- Staff open-text comments by unit and wave.\n"
        "- Monthly operating records by unit, Jan to Nov 2026: late doses, unplanned absence days (sick calls), voluntary separations (RN turnover), "
        "days-away staff injuries (safety), unplanned overtime shifts.\n"
        "DATA THAT DOES NOT EXIST (questions that need these are unsupported): pay or compensation, revenue or profit, patient experience (HCAHPS), "
        "patient outcomes, any patient-level record, exit reasons for separations, causes of injuries, any period before 2026, individual employees' answers.\n\n"
        f"Known sites: {sites}. Known unit (team) names: {sorted(teams.team_name.unique().tolist())}. Shifts: Day, Night. "
        "Waves: 1 (closed March 2026), 2 (closed September 2026). "
        f"Survey items: {[(r.item, r.label) for r in items.itertuples()]}.\n\n"
        "Intents: diagnose_drop (why did scores drop, what is going on, what obstacles, why are doses late: SUPPORTED), "
        "site_overview (where did scores drop across a site, which units moved, overview or heatmap of a site), "
        "review_decline_real (is the decline real or a change in who responded), tenure_pattern (scores by tenure, honeymoon effect), "
        "owner_lookup (who owns a process), metric_lookup (a specific survey number), "
        "ops_metric (a count or rate of late doses, absence days, separations, injuries or overtime shifts for a unit, shift or site), unsupported (ONLY when the question needs a data type "
        "from the does-not-exist list, or names a site or unit not in the known lists).\n"
        "Rules: never guess a site or team that is not in the known lists; put such names in unknown_entities. "
        "If the question asks for company-wide, overall, or all sites, set site to 'ALL'. "
        "site, team, and shift may be null. items: ONLY item codes the question explicitly refers to (e.g., 'materials' -> ['q02']); "
        "otherwise []. waves default to [1, 2]. Do not explain; return the JSON object only."
    )
    out = llm.chat_json(system, q, effort="minimal")
    rules = _scope_rules(q, sites, teams)  # deterministic safety net
    sc = Scope(intent=str(out.get("intent") or "diagnose_drop"), mode="llm")
    sc.site = out.get("site") if (out.get("site") in sites or out.get("site") == "ALL") else None
    team = out.get("team")
    sc.team = team if team in set(teams.team_name) else None
    sc.shift = out.get("shift") if out.get("shift") in ("Day", "Night") else None
    sc.items = [i for i in (out.get("items") or []) if i in set(items.item)]
    if len(sc.items) >= 6:
        sc.items = rules.items  # the model listed everything; fall back to what the question names
    sc.waves = [w for w in (out.get("waves") or [1, 2]) if w in (1, 2)] or [1, 2]
    known_words = _name_words(sites) | _name_words(teams.team_name.unique())
    sc.unknown_entities = [str(u) for u in (out.get("unknown_entities") or []) if str(u).lower() not in known_words]
    for u in rules.unknown_entities:  # the deterministic check wins: a place we do not have is named in the decline
        if u.lower() not in {x.lower() for x in sc.unknown_entities}:
            sc.unknown_entities.append(u)
    sc.unsupported_reason = out.get("unsupported_reason") or None
    if sc.intent == "unsupported" and rules.intent != "unsupported" and not rules.unknown_entities:
        # the model refused a question the rules can answer from existing data: do not over-refuse
        sc.intent = rules.intent
        sc.unsupported_reason = None
    if rules.rule_decline:  # a cause or a period the data does not hold: the deterministic decline stands
        sc.intent, sc.unsupported_reason, sc.rule_decline = "unsupported", rules.unsupported_reason, True
    elif rules.intent == "ops_metric" and sc.intent in ("metric_lookup", "diagnose_drop", "unsupported"):
        sc.intent, sc.unsupported_reason = "ops_metric", None
    if sc.intent == "unsupported" and not sc.unsupported_reason:
        sc.unsupported_reason = "The question needs data this prototype does not have."
    if rules.intent == "site_overview":
        sc.intent = "site_overview"
    if sc.site is None and rules.site:
        sc.site = rules.site
    if sc.shift is None and rules.shift:
        sc.shift = rules.shift
    if sc.team is None and rules.team:
        sc.team = rules.team
    if sc.team and not sc.shift:
        sc.shift = teams[teams.team_name == sc.team].iloc[0]["shift"]
    _resolve_team(sc, teams)
    return sc


# ----------------------------------------------------------------------------- step 2: analyze

def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _pivot_waves(df: pd.DataFrame, value: str = "mean_score") -> pd.DataFrame:
    """item x wave -> columns w1, w2, delta (NaN where a wave is missing or suppressed)."""
    piv = df.pivot_table(index=["item", "item_label"], columns="wave_id", values=value, aggfunc="first").reset_index()
    piv.columns = [str(c) for c in piv.columns]
    piv["w1"] = piv["1"] if "1" in piv.columns else float("nan")
    piv["w2"] = piv["2"] if "2" in piv.columns else float("nan")
    piv["delta"] = (piv["w2"] - piv["w1"]).round(2)
    return piv[["item", "item_label", "w1", "w2", "delta"]]


def _company_item_means(db: DB) -> dict:
    """Respondent-weighted company mean per item, both waves, from the site view (never respondent rows)."""
    r = db.run_sql("SELECT item, ROUND(SUM(mean_score * n) / SUM(n), 2) AS company_mean FROM v_site_wave_item WHERE reportable GROUP BY 1")
    return {row["item"]: float(row["company_mean"]) for row in r.to_records()}


def analyze(sc: Scope, db: DB) -> list[Evidence]:
    ev: list[Evidence] = []
    n = 0

    def nid(prefix):
        nonlocal n
        n += 1
        return f"{prefix}{n}"

    if sc.intent == "tenure_pattern":
        r = db.run_sql("SELECT tenure_band, wave_id, ROUND(SUM(mean_score * n) / SUM(n), 2) AS grand_mean, MIN(n) AS n FROM v_tenure_wave_item WHERE reportable GROUP BY 1, 2 ORDER BY 1, 2")
        rows = r.to_records()
        acc = {}
        for row in rows:
            a = acc.setdefault(row["tenure_band"], [0.0, 0])
            a[0] += float(row["grand_mean"]) * int(row["n"])
            a[1] += int(row["n"])
        order = ["under_1", "1_to_3", "3_to_10", "over_10"]
        parts = [f"{b}: {acc[b][0] / acc[b][1]:.2f} (n={acc[b][1]})" for b in order if b in acc and acc[b][1]]
        ev.append(Evidence(id=nid("S"), kind="tenure_pattern",
                           statement="Grand mean by tenure band across both waves, respondent-weighted, reportable groups only: " + "; ".join(parts) + ".",
                           sql=r.sql, rows=rows, source="v_tenure_wave_item",
                           value={b: round(acc[b][0] / acc[b][1], 2) for b in acc if acc[b][1]}))
        return ev

    if sc.intent == "site_overview" and sc.site:
        return _analyze_site_overview(sc, db, nid)

    if sc.intent == "owner_lookup" or (sc.team_id is None and sc.site is None):
        return ev

    # ---- survey: team-level deltas, or suppression + site roll-up
    sc_site_only = True
    if sc.team_id is not None:
        r = db.run_sql(f"SELECT wave_id, wave_name, item, item_label, mean_score, n, reportable FROM v_team_wave_item WHERE team_id = {sc.team_id} ORDER BY item, wave_id")
        df = r.rows
        nmap = {int(k): int(v) for k, v in df.groupby("wave_id").n.first().to_dict().items()} if len(df) else {}
        if len(df) and not bool(df.reportable.all()):
            ev.append(Evidence(id=nid("S"), kind="suppressed",
                               statement=(f"{sc.site} {sc.team} has fewer than {config.MIN_N} respondents in at least one wave "
                                          f"(respondents by wave: {nmap}). Team-level results are not shown, to protect anonymity; "
                                          f"the site-level results are used instead."),
                               sql=r.sql, rows=r.to_records(), source="v_team_wave_item",
                               value={"n_by_wave": nmap}))
        else:
            sc_site_only = False
            piv = _pivot_waves(df).sort_values("delta")
            piv["material"] = piv.delta.abs() >= SURVEY_MATERIAL
            top = piv[piv.item.isin(sc.items)] if sc.items else pd.concat([piv[piv.material & (piv.delta < 0)], piv.head(2)]).drop_duplicates("item").head(3)
            for t in top.itertuples():
                tag = f"material: {SURVEY_MATERIAL:.2f} or more on a 5-point scale" if t.material else "within normal variation for a team this size"
                ev.append(Evidence(id=nid("S"), kind="survey_delta",
                                   statement=(f"{sc.site} {sc.team}, {t.item_label} ({t.item}): {t.w1:.2f} in Wave 1 to {t.w2:.2f} in Wave 2 "
                                              f"(n={nmap.get(1)} to {nmap.get(2)}), change {t.delta:+.2f} ({tag})."),
                                   sql=r.sql, rows=[{"item": t.item, "label": t.item_label, "wave1": t.w1, "wave2": t.w2, "delta": t.delta,
                                                     "n1": nmap.get(1), "n2": nmap.get(2), "material": bool(t.material)}],
                                   source="v_team_wave_item",
                                   value={"item": t.item, "wave1": t.w1, "wave2": t.w2, "delta": t.delta, "material": bool(t.material),
                                          "n1": nmap.get(1), "n2": nmap.get(2)}))
            stable = piv[~piv.material]
            ev.append(Evidence(id=nid("S"), kind="survey_stable",
                               statement=f"{len(stable)} of 12 items on this team moved by less than {SURVEY_MATERIAL:.2f} between waves ({', '.join(stable.item.tolist()) or 'none'}).",
                               sql=r.sql, rows=stable[["item", "delta"]].to_dict(orient="records"), source="v_team_wave_item",
                               value={"stable_count": int(len(stable))}))
            ev.append(Evidence(id=nid("S"), kind="survey_table", statement="All 12 items for this team, both waves (chart data).",
                               sql=r.sql, rows=r.to_records(), source="v_team_wave_item"))

    if sc.site and sc_site_only:
        r = db.run_sql(f"SELECT wave_id, item, item_label, mean_score, n FROM v_site_wave_item WHERE site_name = '{sc.site}' ORDER BY item, wave_id")
        df = r.rows
        piv = _pivot_waves(df)
        nmap = {int(k): int(v) for k, v in df.groupby("wave_id").n.first().to_dict().items()}
        worst = piv.sort_values("delta").head(2)
        for t in worst.itertuples():
            material = abs(t.delta) >= SITE_MATERIAL
            tag = f"material at site level: {SITE_MATERIAL:.2f} or more" if material else "within normal variation"
            ev.append(Evidence(id=nid("S"), kind="survey_delta_site",
                               statement=f"{sc.site} site overall, {t.item_label} ({t.item}): {t.w1:.2f} in Wave 1 to {t.w2:.2f} in Wave 2 (n={nmap.get(1)} to {nmap.get(2)}), change {t.delta:+.2f} ({tag}).",
                               sql=r.sql, rows=[{"item": t.item, "wave1": t.w1, "wave2": t.w2, "delta": t.delta}], source="v_site_wave_item",
                               value={"item": t.item, "wave1": t.w1, "wave2": t.w2, "delta": t.delta, "material": material, "n1": nmap.get(1), "n2": nmap.get(2)}))

    # ---- reviewer: who responded (mix), and the mix-adjusted signal check
    if sc.team_id is not None and sc.intent in ("review_decline_real", "diagnose_drop"):
        ev += _analyze_mix(sc, db, nid, full=(sc.intent == "review_decline_real"))

    if sc.intent in ("review_decline_real", "tenure_pattern", "metric_lookup", "owner_lookup"):
        return ev

    # ---- operations: late doses by hour band and period (eMAR export, kept per site and shift)
    if sc.site:
        shift_clause = f"AND shift = '{sc.shift}'" if sc.shift else ""
        r = db.run_sql(f"SELECT shift, hour_band, period, scheduled_doses, late_doses, late_rate FROM v_ops_hour WHERE site_name = '{sc.site}' {shift_clause} ORDER BY shift, hour_band, period")
        df = r.rows
        if len(df):
            piv = df.pivot_table(index=["shift", "hour_band"], columns="period", values="late_rate", aggfunc="first").reset_index()
            if "Jan-May 2026" in piv.columns and "Jun-Sep 2026" in piv.columns:
                piv["change"] = piv["Jun-Sep 2026"] - piv["Jan-May 2026"]
                worst = piv.sort_values("change", ascending=False).iloc[0]
                before, after = float(worst["Jan-May 2026"]), float(worst["Jun-Sep 2026"])
                signal = (after - before) >= OPS_SIGNAL_ABS and after >= OPS_SIGNAL_RATIO * before
                others = piv[piv.hour_band != worst.hour_band]
                if signal:
                    stmt = (f"{sc.site} {worst['shift']} shift, scheduled doses in the {worst.hour_band} hour band: late-dose rate "
                            f"{_pct(before)} in Jan-May 2026 to {_pct(after)} in Jun-Sep 2026. "
                            f"Other hour bands stayed between {_pct(others['Jun-Sep 2026'].min())} and {_pct(others['Jun-Sep 2026'].max())} in Jun-Sep. "
                            f"This is an operational signal (rise of {OPS_SIGNAL_ABS * 100:.0f} points or more and at least {OPS_SIGNAL_RATIO}x).")
                else:
                    stmt = (f"No hour band on {sc.site} {worst['shift']} changed materially: late-dose rates stayed between "
                            f"{_pct(piv['Jun-Sep 2026'].min())} and {_pct(piv['Jun-Sep 2026'].max())} in Jun-Sep 2026 "
                            f"(largest change {(after - before) * 100:+.1f} points, in the {worst.hour_band} band). No operational signal.")
                ev.append(Evidence(id=nid("O"), kind="ops_hour", statement=stmt, sql=r.sql, rows=r.to_records(), source="v_ops_hour",
                                   value={"hour_band": worst.hour_band, "before": before, "after": after, "signal": bool(signal),
                                          "shift": worst["shift"], "restock_band": worst.hour_band in MED_PASS_BANDS}))
        r2 = db.run_sql(f"SELECT shift, month, SUM(missed_doses) AS missed_doses FROM v_ops_month WHERE site_name = '{sc.site}' {shift_clause} GROUP BY 1, 2 ORDER BY 1, 2")
        rw = r2.rows
        if len(rw):
            first, last = rw.iloc[0], rw.iloc[-1]
            ev.append(Evidence(id=nid("O"), kind="ops_missed",
                               statement=f"Missed-dose counts on {sc.site} {sc.shift or ''} show no trend: {int(first.missed_doses)} in {first.month} and {int(last.missed_doses)} in {last.month}.",
                               sql=r2.sql, rows=r2.to_records(), source="v_ops_month"))

    # ---- staffing: competing explanation
    if sc.site:
        shift_clause = f"AND shift = '{sc.shift}'" if sc.shift else ""
        r = db.run_sql(f"SELECT month, shift, scheduled_headcount, actual_headcount, ROUND(actual_headcount * 1.0 / scheduled_headcount, 2) AS ratio FROM staffing WHERE site_id = (SELECT site_id FROM sites WHERE site_name = '{sc.site}') {shift_clause} ORDER BY month")
        df = r.rows
        low = df[df.ratio < STAFFING_LOW]
        if len(low):
            parts = [f"{x.month}: {int(x.actual_headcount)} of {int(x.scheduled_headcount)} scheduled ({_pct(x.ratio)})" for x in low.itertuples()]
            ev.append(Evidence(id=nid("O"), kind="staffing",
                               statement=f"Staffing on {sc.site} {sc.shift or ''} fell below {STAFFING_LOW * 100:.0f}% of scheduled in: " + "; ".join(parts) + f". Other months were at or above {STAFFING_LOW * 100:.0f}%.",
                               sql=r.sql, rows=r.to_records(), source="staffing", value={"low_months": low.month.tolist()}))
        else:
            ev.append(Evidence(id=nid("O"), kind="staffing", statement=f"Staffing on {sc.site} {sc.shift or ''} stayed at or above {STAFFING_LOW * 100:.0f}% of scheduled in every month.",
                               sql=r.sql, rows=r.to_records(), source="staffing", value={"low_months": []}))
    return ev


def _analyze_mix(sc: Scope, db: DB, nid, full: bool) -> list[Evidence]:
    """Who responded, by tenure band, and (for the signal check) how much of the team's change in
    grand mean is explained by the change in who responded, holding band means at the company level."""
    ev = []
    r = db.run_sql(f"SELECT wave_id, tenure_band, n, grand_mean FROM v_team_tenure_mix WHERE team_id = {sc.team_id} ORDER BY wave_id, tenure_band")
    df = r.rows
    if not len(df):
        return ev
    tot = {int(k): int(v) for k, v in df.groupby("wave_id").n.sum().to_dict().items()}
    if min(tot.values(), default=0) < config.MIN_N:
        return ev  # who-responded breakdowns are not shown for team-waves under the reporting threshold
    u1 = {int(k): int(v) for k, v in df[df.tenure_band == "under_1"].groupby("wave_id").n.sum().to_dict().items()}
    share1 = u1.get(1, 0) / tot.get(1, 1)
    share2 = u1.get(2, 0) / tot.get(2, 1)
    stmt = (f"Who responded on {sc.site} {sc.team}: under-one-year employees were {_pct(share1)} of respondents in Wave 1 "
            f"and {_pct(share2)} in Wave 2 (respondents {tot.get(1)} and {tot.get(2)}).")
    flag = abs(share1 - share2) >= 0.25
    if flag:
        stmt += " That is a large change in who answered, so part of any movement in the team mean can be a response-mix effect rather than a real change."
    else:
        stmt += " The mix of who answered is similar across waves, so the change is not explained by who responded."
    ev.append(Evidence(id=nid("S"), kind="tenure_mix", statement=stmt, sql=r.sql, rows=r.to_records(),
                       source="v_team_tenure_mix", value={"share_w1": round(share1, 2), "share_w2": round(share2, 2), "mix_shift": flag}))
    if not full:
        return ev
    # signal check: observed change in grand mean vs the change expected from composition alone
    r2 = db.run_sql(f"SELECT wave_id, ROUND(AVG(mean_score), 2) AS grand_mean, MIN(n) AS n FROM v_team_wave_item WHERE team_id = {sc.team_id} AND reportable GROUP BY 1 ORDER BY 1")
    gm = {int(row["wave_id"]): float(row["grand_mean"]) for row in r2.to_records()}
    r3 = db.run_sql("SELECT tenure_band, ROUND(SUM(mean_score * n) / SUM(n), 2) AS band_mean, SUM(n) / 12 AS n FROM v_tenure_wave_item WHERE reportable GROUP BY 1 ORDER BY 1")
    band_mean = {row["tenure_band"]: float(row["band_mean"]) for row in r3.to_records()}
    shares = {}
    for w in (1, 2):
        sub = df[df.wave_id == w]
        shares[w] = {b: int(x) / tot.get(w, 1) for b, x in sub.groupby("tenure_band").n.sum().to_dict().items()}
    bands = ["under_1", "1_to_3", "3_to_10", "over_10"]
    expected = sum((shares[2].get(b, 0) - shares[1].get(b, 0)) * band_mean.get(b, 0) for b in bands)
    observed = gm.get(2, float("nan")) - gm.get(1, float("nan"))
    residual = observed - expected
    if abs(observed) < SURVEY_MATERIAL:
        verdict, text = "no_material_change", f"The team grand mean moved {observed:+.2f}, less than {SURVEY_MATERIAL:.2f}: no material change to explain."
    elif abs(residual) < MIX_EXPLAINS:
        verdict, text = "mix", (f"The team grand mean moved {observed:+.2f} ({gm.get(1):.2f} to {gm.get(2):.2f}). Holding each tenure band at its company-wide mean, "
                                f"the change in who responded alone would move it {expected:+.2f}; the remaining {residual:+.2f} is within normal variation for "
                                f"{tot.get(2)} respondents. Verdict: mostly a change in who responded, not a real decline. Watch item, not a finding.")
    else:
        verdict, text = "real", (f"The team grand mean moved {observed:+.2f} ({gm.get(1):.2f} to {gm.get(2):.2f}). The change in who responded explains "
                                 f"{expected:+.2f} of it; {residual:+.2f} remains after adjusting. Verdict: the change persists after adjusting for who responded.")
    rows = [{"tenure_band": b, "share_w1": round(shares[1].get(b, 0), 2), "share_w2": round(shares[2].get(b, 0), 2),
             "company_band_mean": band_mean.get(b), "n_w1": int(df[(df.wave_id == 1) & (df.tenure_band == b)].n.sum()),
             "n_w2": int(df[(df.wave_id == 2) & (df.tenure_band == b)].n.sum())} for b in bands]
    ev.append(Evidence(id=nid("S"), kind="signal_check", statement=text, sql=r3.sql + ";\n" + r2.sql, rows=rows, source="v_team_tenure_mix, v_tenure_wave_item, v_team_wave_item",
                       value={"observed": round(observed, 2), "expected_from_mix": round(expected, 2), "residual": round(residual, 2),
                              "verdict": verdict, "gm_w1": gm.get(1), "gm_w2": gm.get(2), "n_w1": tot.get(1), "n_w2": tot.get(2)}))
    return ev


def _analyze_site_overview(sc: Scope, db: DB, nid) -> list[Evidence]:
    if sc.site == "ALL":
        return _analyze_company_overview(sc, db, nid)
    ev = []
    r = db.run_sql(f"SELECT team_id, team_name, shift, wave_id, item, item_label, mean_score, n, reportable FROM v_team_wave_item WHERE site_name = '{sc.site}' ORDER BY team_id, item, wave_id")
    df = r.rows
    cells, suppressed, watch = [], [], []
    for tid, g in df.groupby("team_id"):
        name = g.team_name.iloc[0]
        if not bool(g.reportable.all()):
            ns = {int(k): int(v) for k, v in g.groupby("wave_id").n.first().to_dict().items()}
            suppressed.append({"team_id": int(tid), "team_name": name, "n_by_wave": ns})
            continue
        piv = _pivot_waves(g)
        for t in piv.itertuples():
            cells.append({"team_id": int(tid), "team_name": name, "shift": g["shift"].iloc[0], "item": t.item, "item_label": t.item_label,
                          "wave1": t.w1, "wave2": t.w2, "delta": t.delta, "n": int(g[g.wave_id == 2].n.iloc[0])})
            if t.delta <= -SURVEY_MATERIAL:
                watch.append((name, t.item, t.item_label, t.delta))
    watch.sort(key=lambda x: x[3])
    ev.append(Evidence(id=nid("S"), kind="site_heatmap",
                       statement=(f"{sc.site}: {len({c['team_id'] for c in cells})} teams reportable in both waves, {len(suppressed)} suppressed (fewer than {config.MIN_N} respondents: "
                                  f"{', '.join(s['team_name'] for s in suppressed) or 'none'}). Team-level watch items (item fell {SURVEY_MATERIAL:.2f} or more): "
                                  + ("; ".join(f"{n} {i} {d:+.2f}" for n, i, _, d in watch[:6]) if watch else "none") + "."),
                       sql=r.sql, rows=cells, source="v_team_wave_item",
                       value={"suppressed": suppressed, "watch": [{"team": n, "item": i, "label": l, "delta": d} for n, i, l, d in watch]}))
    r2 = db.run_sql(f"SELECT wave_id, item, item_label, mean_score, n FROM v_site_wave_item WHERE site_name = '{sc.site}' ORDER BY item, wave_id")
    piv = _pivot_waves(r2.rows)
    nmap = {int(k): int(v) for k, v in r2.rows.groupby("wave_id").n.first().to_dict().items()}
    company = _company_item_means(db)
    piv["company_mean"] = piv.item.map(company)
    piv["vs_company"] = (piv.w2 - piv.company_mean).round(2)
    strength = piv.sort_values("vs_company", ascending=False).iloc[0].to_dict()
    opps = piv.sort_values("vs_company").head(2).to_dict(orient="records")
    material = piv[piv.delta.abs() >= SITE_MATERIAL]
    ev.append(Evidence(id=nid("S"), kind="site_items",
                       statement=(f"{sc.site} site level (n={nmap.get(1)} to {nmap.get(2)}, where comparisons are meaningful): strength = {strength['item_label']} ({strength['item']}) at {strength['w2']:.2f}, "
                                  f"{strength['vs_company']:+.2f} vs the company mean; two opportunities = {', '.join(f'{o[chr(105)+chr(116)+chr(101)+chr(109)+chr(95)+chr(108)+chr(97)+chr(98)+chr(101)+chr(108)]} ({o[chr(105)+chr(116)+chr(101)+chr(109)]}) at {o[chr(119)+chr(50)]:.2f}, {o[chr(118)+chr(115)+chr(95)+chr(99)+chr(111)+chr(109)+chr(112)+chr(97)+chr(110)+chr(121)]:+.2f} vs company' for o in opps)}. "
                                  + (f"Items that moved {SITE_MATERIAL:.2f} or more at site level: " + ", ".join(f"{m.item} {m.delta:+.2f}" for m in material.itertuples()) + "."
                                     if len(material) else f"No item moved {SITE_MATERIAL:.2f} or more at site level.")),
                       sql=r2.sql, rows=piv.to_dict(orient="records"), source="v_site_wave_item",
                       value={"strength": strength["item"], "opportunities": [o["item"] for o in opps], "n1": nmap.get(1), "n2": nmap.get(2)}))
    return ev


def _analyze_company_overview(sc: Scope, db: DB, nid) -> list[Evidence]:
    """Company-wide view (idea: Tatenda Kagande, Sept 17, 2026): sites as rows of the heatmap, and the
    company roll-up per item from v_company_wave_item."""
    ev = []
    r = db.run_sql("SELECT site_id, site_name, wave_id, item, item_label, mean_score, n, reportable FROM v_site_wave_item ORDER BY site_name, item, wave_id")
    df = r.rows
    cells, watch = [], []
    for site, g in df.groupby("site_name"):
        piv = _pivot_waves(g)
        n2 = int(g[g.wave_id == 2].n.iloc[0])
        for t in piv.itertuples():
            cells.append({"team_id": int(g.site_id.iloc[0]), "team_name": site, "shift": "", "item": t.item, "item_label": t.item_label,
                          "wave1": t.w1, "wave2": t.w2, "delta": t.delta, "n": n2})
            if t.delta <= -SITE_MATERIAL:
                watch.append((site, t.item, t.item_label, t.delta))
    watch.sort(key=lambda x: x[3])
    ev.append(Evidence(id=nid("S"), kind="site_heatmap",
                       statement=(f"All sites: {df.site_name.nunique()} sites, each with n of about 50 per wave, where comparisons are meaningful. Site-level items that fell "
                                  f"{SITE_MATERIAL:.2f} or more: " + ("; ".join(f"{s} {i} {d:+.2f}" for s, i, _, d in watch) if watch else "none") + "."),
                       sql=r.sql, rows=cells, source="v_site_wave_item",
                       value={"suppressed": [], "watch": [{"team": s, "item": i, "label": l, "delta": d} for s, i, l, d in watch], "level": "site"}))
    r2 = db.run_sql("SELECT wave_id, item, item_label, mean_score, n FROM v_company_wave_item ORDER BY item, wave_id")
    piv = _pivot_waves(r2.rows)
    nmap = {int(k): int(v) for k, v in r2.rows.groupby("wave_id").n.first().to_dict().items()}
    piv["company_mean"] = piv.w2
    piv["vs_company"] = 0.0
    material = piv[piv.delta.abs() >= SITE_MATERIAL]
    hi, lo = piv.sort_values("w2").iloc[-1].to_dict(), piv.sort_values("w2").head(2).to_dict(orient="records")
    ev.append(Evidence(id=nid("S"), kind="site_items",
                       statement=(f"Company level (n={nmap.get(1)} to {nmap.get(2)}): highest item in Wave 2 = {hi['item_label']} ({hi['item']}) at {hi['w2']:.2f}; "
                                  f"two lowest = {', '.join(f'{o[chr(105)+chr(116)+chr(101)+chr(109)+chr(95)+chr(108)+chr(97)+chr(98)+chr(101)+chr(108)]} ({o[chr(105)+chr(116)+chr(101)+chr(109)]}) at {o[chr(119)+chr(50)]:.2f}' for o in lo)}. "
                                  + (f"Items that moved {SITE_MATERIAL:.2f} or more company-wide: " + ", ".join(f"{m.item} {m.delta:+.2f}" for m in material.itertuples()) + "."
                                     if len(material) else f"No item moved {SITE_MATERIAL:.2f} or more company-wide; the movement is at site and team level.")),
                       sql=r2.sql, rows=piv.to_dict(orient="records"), source="v_company_wave_item",
                       value={"strength": hi["item"], "opportunities": [o["item"] for o in lo], "n1": nmap.get(1), "n2": nmap.get(2), "level": "company"}))
    return ev


def auto_detect_site(db: DB) -> tuple[str | None, str]:
    """When a diagnosis names no site: rank sites by their largest site-level fall. Pick one only if
    it leads clearly; otherwise say which sites moved and ask (idea: Tatenda Kagande, Sept 17, 2026)."""
    df = db.run_sql("SELECT site_name, wave_id, item, mean_score FROM v_site_wave_item ORDER BY site_name, item, wave_id").rows
    piv = df.pivot_table(index=["site_name", "item"], columns="wave_id", values="mean_score", aggfunc="first").reset_index()
    piv.columns = [str(c) for c in piv.columns]
    piv["delta"] = (piv["2"] - piv["1"]).round(2)
    worst = piv.sort_values("delta").groupby("site_name").head(1).sort_values("delta")
    moved = worst[worst.delta <= -SITE_MATERIAL]
    if not len(moved):
        return None, f"No site has an item that fell {SITE_MATERIAL:.2f} or more at site level, so there is no site-level drop to diagnose. Name a team to look at team level."
    top = moved.iloc[0].to_dict()
    desc = "; ".join(f"{m.site_name} ({m.item} {m.delta:+.2f})" for m in moved.itertuples())
    if len(moved) == 1 or (top["delta"] <= float(moved.iloc[1]["delta"]) - SITE_LEAD):
        return str(top["site_name"]), f"No site named; {top['site_name']} has the largest site-level fall ({top['item']} {top['delta']:+.2f}). Sites with a material fall: {desc}."
    return None, f"More than one site moved and none leads clearly: {desc}. Which site do you mean?"


# ----------------------------------------------------------------------------- step 3: retrieve

def _theme_of(text: str) -> str | None:
    t = text.lower()
    best, best_hits = None, 0
    for name, spec in THEMES.items():
        hits = sum(1 for k in spec["keywords"] if k in t)
        if hits > best_hits:
            best, best_hits = name, hits
    return best


def retrieve(sc: Scope, question: str, db: DB, retriever: Retriever, evidence: list[Evidence]) -> list[Evidence]:
    ev: list[Evidence] = []
    if sc.intent in ("tenure_pattern", "metric_lookup", "site_overview", "review_decline_real", "owner_lookup", "ops_metric"):
        return ev
    if sc.team_id is None and sc.site is None:
        return ev
    # 1. every reportable comment for the scoped team (or site + shift), counted by theme in code
    if sc.team_id is not None:
        where = f"team_id = {sc.team_id}"
        filters = {"team_id": sc.team_id}
    else:
        where = f"site_name = '{sc.site}'" + (f" AND shift = '{sc.shift}'" if sc.shift else "")
        filters = {"site_name": sc.site, "shift": sc.shift}
    r = db.run_sql(f"SELECT comment_id, wave_id, text FROM v_comments_reportable WHERE {where} AND wave_id = 2 ORDER BY comment_id")
    rows = r.to_records()
    counts: dict[str, int] = {}
    for row in rows:
        th = _theme_of(str(row["text"]))
        row["theme"] = th or "other"
        row["words"] = len(str(row["text"]).split())
        counts[row["theme"]] = counts.get(row["theme"], 0) + 1
    total = len(rows)
    ranked = sorted(((k, v) for k, v in counts.items() if k != "other"), key=lambda kv: -kv[1])
    top_theme, top_count = (ranked[0] if ranked else (None, 0))
    theme_rows = [{"theme": THEMES[k]["label"] if k in THEMES else k, "comments": v, "share": round(v / total, 2) if total else 0,
                   "corroborating": v >= COMMENT_BREADTH} for k, v in sorted(counts.items(), key=lambda kv: -kv[1])]
    if total:
        stmt = (f"Wave 2 comments from {sc.site} {sc.team or sc.shift or ''}: {total} in total. By theme: "
                + "; ".join(f"{t['theme']} {t['comments']}" for t in theme_rows) + ". "
                + (f"'{THEMES[top_theme]['label']}' has {top_count} separate comments, which meets the breadth rule ({COMMENT_BREADTH} or more) and counts as corroborating."
                   if top_theme and top_count >= COMMENT_BREADTH else
                   (f"No theme reaches {COMMENT_BREADTH} separate comments; the most frequent, '{THEMES[top_theme]['label']}', is a single source ({top_count} of {total}) and does not corroborate on its own."
                    if top_theme else f"No theme reaches {COMMENT_BREADTH} separate comments.")))
    else:
        stmt = f"No reportable Wave 2 comments for {sc.site} {sc.team or sc.shift or ''}."
    ev.append(Evidence(id="T1", kind="comment_themes", statement=stmt, sql=r.sql, rows=theme_rows, source="v_comments_reportable",
                       value={"total": total, "top_theme": top_theme, "top_count": top_count, "breadth_ok": bool(top_theme and top_count >= COMMENT_BREADTH),
                              "counts": counts}))
    # 2. the most relevant comments, retrieved by similarity to the question and the items that moved
    item_labels = [e.value.get("item", "") for e in evidence if e.kind == "survey_delta" and e.value.get("material")]
    labels = db.items().set_index("item").label.to_dict()
    query = question + " " + " ".join(labels.get(i, "") for i in item_labels)
    hits = retriever.search(query, k=4, kind="comment", filters=filters)
    for i, (c, s) in enumerate(hits, 1):
        th = _theme_of(c.text)
        words = len(c.text.split())
        quoted = c.text if words <= 60 else c.text[:280].rstrip() + " [...]"
        ev.append(Evidence(id=f"C{i}", kind="comment", origin="retrieved",
                           statement=f"Employee comment ({c.title}; {words} words; theme: {THEMES[th]['label'] if th else 'other'}): \"{quoted}\"",
                           source=c.chunk_id, value={"score": round(s, 3), "words": words, "theme": th, **c.meta}))
    # 3. documents, retrieved by the question, the top theme (and its keywords), and the items that moved.
    #    Gallup's discussion questions are quoted in the action plan for the focus item, not used as diagnostic evidence.
    theme_words = " ".join(THEMES[top_theme]["keywords"] + [THEMES[top_theme]["label"]]) if top_theme else ""
    themes = " ".join(e.statement for e in evidence[:4]) + " " + theme_words + " " + " ".join(labels.get(i, "") for i in item_labels)
    kws = THEMES[top_theme]["keywords"] if top_theme else []
    dhits = [(c, s) for c, s in retriever.search(question + " " + themes[:500], k=8, kind="doc")
             if not c.chunk_id.startswith("doc:gallup_item_discussion_questions")]
    # deterministic re-rank: sections that mention the corroborated theme's own words come first (keeps keyword mode honest)
    dhits.sort(key=lambda cs: (-sum(1 for k in kws if k in cs[0].text.lower()), -cs[1]))
    dhits = dhits[:3]
    for i, (c, s) in enumerate(dhits, 1):
        ev.append(Evidence(id=f"D{i}", kind="doc", origin="retrieved", statement=f"Document ({c.title}): {c.text[:400].strip()}",
                           source=c.chunk_id, value={"score": round(s, 3), **c.meta}))
    return ev


# ----------------------------------------------------------------------------- step 4: assess (computed)

def assess(sc: Scope, evidence: list[Evidence], db: DB) -> Assessment | None:
    """Decide, in code, whether the evidence supports naming an obstacle. Appends the owner
    evidence (W1) only when it does. The model is told the verdict; it cannot change it."""
    if sc.intent != "diagnose_drop":
        return None
    by = {}
    for e in evidence:
        by.setdefault(e.kind, []).append(e)
    a = Assessment(verdict="insufficient", label="")
    suppressed = bool(by.get("suppressed"))
    a.level = "site" if suppressed or sc.team_id is None else "team"
    deltas = by.get("survey_delta", []) if a.level == "team" else by.get("survey_delta_site", [])
    a.n = {"w1": deltas[0].value.get("n1"), "w2": deltas[0].value.get("n2")} if deltas else {}
    a.survey_signal = any(e.value.get("material") and e.value.get("delta", 0) < 0 for e in deltas)
    ops = by.get("ops_hour", [None])[0]
    a.ops_signal = bool(ops and ops.value.get("signal"))
    a.staffing_signal = bool(by.get("staffing") and by["staffing"][0].value.get("low_months"))
    themes = by.get("comment_themes", [None])[0]
    a.comment_signal = bool(themes and themes.value.get("breadth_ok"))
    fell = [f"{e.value['item']} {e.value['delta']:+.2f}" for e in deltas if e.value.get("material") and e.value.get("delta", 0) < 0]
    if a.survey_signal:
        a.reasons.append(f"Survey: material fall on {', '.join(fell)} ({a.level} level, n={a.n.get('w1')} to {a.n.get('w2')}).")
    else:
        a.reasons.append(f"Survey: no item fell {SURVEY_MATERIAL:.2f} or more at {a.level} level.")
    a.reasons.append(("Operations: late doses rose in the " + ops.value["hour_band"] + " band (signal).") if a.ops_signal
                     else ("Operations: no hour band changed materially (no signal)." if ops else "Operations: no records for this scope."))
    if themes and themes.value.get("top_theme"):
        a.reasons.append(f"Comments: top theme '{THEMES[themes.value['top_theme']]['label']}' with {themes.value['top_count']} of {themes.value['total']} comments"
                         + (" (corroborating)." if a.comment_signal else f" (below the breadth rule of {COMMENT_BREADTH}; single source)."))
    elif themes:
        a.reasons.append(f"Comments: {themes.value.get('total', 0)} reportable Wave 2 comments, none on a recognisable theme.")
    if a.staffing_signal:
        a.reasons.append("Staffing: a shortage month exists and is listed as a competing explanation.")
    # theme and process
    if a.comment_signal:
        a.theme = themes.value["top_theme"]
    elif a.ops_signal and ops.value.get("restock_band"):
        a.theme = "restock"
    elif a.ops_signal:
        a.theme = "schedule"
    a.process = THEMES[a.theme]["process"] if a.theme else None
    # verdict
    if not a.survey_signal:
        a.verdict = "no_material_change"
        a.label = f"No material change at {a.level} level: nothing to diagnose. Watch list."
    elif a.ops_signal or a.comment_signal:
        a.verdict = "supported"
        a.label = f"Supported hypothesis ({a.level} level): {THEMES[a.theme]['label']}. Corroborated by " + \
                  " and ".join(x for x, ok in (("operational records", a.ops_signal), (f"{themes.value['top_count']} separate comments" if themes else "", a.comment_signal)) if ok) + "."
    else:
        a.verdict = "insufficient"
        a.label = "Insufficient evidence: the survey moved but nothing else did. Watch item, no action proposed."
    if suppressed and a.verdict != "supported":
        a.verdict = "suppressed_insufficient"
        a.label = (f"Team-level results suppressed (fewer than {config.MIN_N} respondents). Site-level evidence "
                   + ("shows no material change." if not a.survey_signal else "is insufficient to name an obstacle.")
                   + " Review the site results with the Nurse Manager.")
    # owner, only when supported
    if a.verdict == "supported" and a.process:
        site_clause = f"AND (site_name = '{sc.site}' OR site_name = 'ALL')" if sc.site else ""
        r = db.run_sql(f"SELECT process_name, site_name, owner_role, owner_name FROM ownership_directory WHERE process_name = '{a.process}' {site_clause} ORDER BY site_name = 'ALL'")
        if len(r.rows):
            o = r.rows.iloc[0]
            evidence.append(Evidence(id="W1", kind="owner", statement=f"Process owner for '{o.process_name}' at {o.site_name}: {o.owner_role}, {o.owner_name} (ownership directory).",
                                     sql=r.sql, rows=r.to_records(), source="ownership_directory",
                                     value={"process": o.process_name, "role": o.owner_role, "name": o.owner_name}))
    return a


# ----------------------------------------------------------------------------- step 5: explain

NUM_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(%?)")


def _allowed_numbers(evidence: list[Evidence]) -> set[str]:
    allowed = set(str(i) for i in range(0, 32)) | {f"{i:02d}" for i in range(0, 10)}  # small integers: item numbers, months, days, waves, clock times (05:00)
    allowed |= {f"{SURVEY_MATERIAL:.2f}", f"{SURVEY_MATERIAL:.1f}", "0.3", "0.30", "90", "5", "4", "12", "2026", "30", "60"}
    for e in evidence:
        for m in NUM_RE.finditer(e.statement):
            allowed.add(m.group(1))
        for v in e.value.values():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                allowed.add(f"{v:.2f}".rstrip("0").rstrip("."))
                allowed.add(f"{v:.2f}")
                allowed.add(f"{v * 100:.1f}")
                allowed.add(f"{v * 100:.0f}")
    return allowed


def check_brief(b: Brief, evidence: list[Evidence], assessment: Assessment | None = None) -> list[str]:
    """Return a list of problems. Empty list means the brief passed."""
    problems = []
    ids = {e.id for e in evidence}
    for section in ("evidence_for", "evidence_against"):
        for item in getattr(b, section):
            for cid in item.get("evidence_ids", []):
                if cid not in ids:
                    problems.append(f"{section}: cites unknown evidence id {cid}")
            if not item.get("evidence_ids"):
                problems.append(f"{section}: a claim has no evidence id")
    allowed = _allowed_numbers(evidence)
    text = " ".join([b.obstacle, b.proposed_test, b.limits] + [i.get("claim", "") for i in b.evidence_for + b.evidence_against] + b.missing)
    for m in NUM_RE.finditer(text):
        num = m.group(1)
        alt = num.rstrip("0").rstrip(".") if "." in num else num  # 3.70 -> 3.7, but 40 stays 40
        if num not in allowed and alt not in allowed:
            problems.append(f"number {num}{m.group(2)} does not appear in the evidence")
    if re.search(r"\b(root cause|the cause is|caused by|proves)\b", text, re.I):
        problems.append("causal language: say 'supported hypothesis'")
    if assessment and assessment.verdict != "supported":
        if not re.search(r"insufficient|no material|not enough|cannot name|does not support|suppressed|hidden|fewer than|reporting threshold|not shown|nothing to diagnose|no decline|watch (item|list)", b.obstacle, re.I):
            problems.append("verdict is not 'supported': the obstacle must say the evidence is insufficient or that nothing changed materially")
        if re.search(r"(most )?likely obstacle (is|:)|is the obstacle|supported hypothesis:", b.obstacle, re.I):
            problems.append("verdict is not 'supported': the obstacle must not name an obstacle")
        if re.search(r"[A-Z][a-z]+ [A-Z][a-z]+", b.owner) and "not assigned" not in b.owner.lower():
            problems.append("verdict is not 'supported': owner must be 'Not assigned'")
    if assessment and assessment.verdict == "supported":
        owner_ev = next((e for e in evidence if e.kind == "owner"), None)
        if owner_ev and (owner_ev.value["role"] not in b.owner or owner_ev.value["name"] not in b.owner):
            problems.append(f"owner must name the process owner from the directory: {owner_ev.value['role']}, {owner_ev.value['name']}")
    return problems


def fallback_brief(sc: Scope, evidence: list[Evidence], assessment: Assessment | None = None) -> Brief:
    by_kind = {}
    for e in evidence:
        by_kind.setdefault(e.kind, []).append(e)
    for_, against, missing = [], [], []
    a = assessment
    theme_label = THEMES[a.theme]["label"] if a and a.theme else None
    owner = "Not assigned: the evidence does not support naming a process owner."
    if by_kind.get("owner"):
        o = by_kind["owner"][0]
        owner = f"{o.value['role']}, {o.value['name']} ({o.value['process']})"
    # obstacle by verdict (computed)
    if a is None or a.verdict == "supported":
        band = by_kind["ops_hour"][0].value["hour_band"] if by_kind.get("ops_hour") and by_kind["ops_hour"][0].value.get("signal") else None
        obstacle = (f"The {theme_label} process" + (f" (doses in the {band} hour band)" if band else "") +
                    " is the most likely obstacle. This is a supported hypothesis, not a proven cause.")
    elif a.verdict == "no_material_change":
        obstacle = f"No material change: no survey item on this {a.level} fell {SURVEY_MATERIAL:.2f} or more between waves, so there is no decline to diagnose. Keep on the watch list."
    elif a.verdict == "suppressed_insufficient":
        obstacle = (f"Team-level results are suppressed (fewer than {config.MIN_N} respondents) and the site-level evidence is insufficient to name an obstacle. "
                    "Review the site-level results with the Nurse Manager instead.")
    else:
        obstacle = ("Insufficient evidence: the survey fell but the operational records and comments show nothing that corroborates it. "
                    "Treat it as a watch item; do not act on the survey alone.")
    for e in by_kind.get("suppressed", []):
        for_.insert(0, {"claim": e.statement, "evidence_ids": [e.id]})
    for e in by_kind.get("survey_delta", [])[:2] + by_kind.get("survey_delta_site", [])[:2]:
        (for_ if e.value.get("material") else against).append({"claim": e.statement, "evidence_ids": [e.id]})
    if by_kind.get("ops_hour"):
        e = by_kind["ops_hour"][0]
        (for_ if e.value.get("signal") else against).append({"claim": e.statement, "evidence_ids": [e.id]})
    if by_kind.get("comment_themes"):
        e = by_kind["comment_themes"][0]
        ids = [e.id] + [c.id for c in by_kind.get("comment", []) if c.value.get("theme") == e.value.get("top_theme")]
        (for_ if e.value.get("breadth_ok") else against).append({"claim": e.statement, "evidence_ids": ids})
    if by_kind.get("doc") and a and a.verdict == "supported":
        want = (a.process or "").split()[0].lower() if a.process else ""
        d = next((x for x in by_kind["doc"] if want and want in x.statement.lower()), by_kind["doc"][0])
        title = d.statement.split("):")[0].replace("Document (", "")
        for_.append({"claim": f"The relevant procedure is documented ({title}).", "evidence_ids": [d.id]})
    if by_kind.get("staffing"):
        e = by_kind["staffing"][0]
        against.append({"claim": ("Competing explanation: " if e.value.get("low_months") else "") + e.statement, "evidence_ids": [e.id]})
    if by_kind.get("tenure_mix"):
        e = by_kind["tenure_mix"][0]
        (against if e.value.get("mix_shift") else for_).append({"claim": e.statement, "evidence_ids": [e.id]})
    if by_kind.get("ops_missed"):
        against.append({"claim": by_kind["ops_missed"][0].statement, "evidence_ids": [by_kind["ops_missed"][0].id]})
    if a and a.verdict == "supported" and a.theme == "restock":
        missing = ["No record of the time the unit cabinet was actually restocked each day (pharmacy restock log).",
                   "No stock-out log showing which bins were empty at the 06:00 pass and how long nurses waited."]
        test = (f"Restore the 05:00 cabinet restock for this unit for 30 days; measure the late-dose rate in the "
                f"{by_kind['ops_hour'][0].value['hour_band'] if by_kind.get('ops_hour') else '06-07'} hour band against Jun-Sep; review with the owner at day 30.")
    elif a and a.verdict == "supported":
        missing = ["No operational log tied to this theme; ask the process owner for the relevant records.",
                   "No follow-up wave yet to confirm whether the change persists."]
        test = f"Agree one change to the {theme_label} process with its owner, run it for 30 days, and re-measure the same items and the operational rate at day 30."
    else:
        missing = ["Operational records that would show whether work broke where the survey fell (eMAR late-dose detail, stock-out log, biomed tickets).",
                   "More than one wave of decline, or more than one comment on the same theme, before acting."]
        test = "No test proposed. Re-check at the next wave; if the item falls again, or an operational signal appears, diagnose then."
    limits = ("Fictional, synthetic data. Associations, not causes. Team-level figures are watch items shown only where n is 4 or more; "
              "inference belongs at site level. Real surveys carry response bias (only some people answer), which this data does not model.")
    return Brief(obstacle=obstacle, evidence_for=for_, evidence_against=against, missing=missing, owner=owner,
                 proposed_test=test, limits=limits, mode="fallback")


def _repair_citations(b: Brief, evidence: list[Evidence]) -> list[str]:
    """Deterministic repair of a near-miss citation: the model wrote S9 for O9 (right number, wrong
    prefix) and exactly one evidence id carries that number. Recorded in the check notes; anything
    else still fails the check."""
    ids = {e.id for e in evidence}
    by_num = {}
    for i in ids:
        m = re.match(r"^[A-Z]+(\d+)$", i)
        if m:
            by_num.setdefault(m.group(1), []).append(i)
    notes = []
    for section in ("evidence_for", "evidence_against"):
        for item in getattr(b, section):
            fixed = []
            for cid in item.get("evidence_ids", []):
                cid = str(cid).strip().strip("[]")
                m = re.match(r"^[A-Z]+(\d+)$", cid)
                if cid not in ids and m and len(by_num.get(m.group(1), [])) == 1:
                    notes.append(f"citation {cid} corrected to {by_num[m.group(1)][0]}")
                    cid = by_num[m.group(1)][0]
                fixed.append(cid)
            item["evidence_ids"] = fixed
    return notes


def explain(question: str, sc: Scope, evidence: list[Evidence], assessment: Assessment | None = None) -> Brief:
    if not config.has_key():
        return fallback_brief(sc, evidence, assessment)
    ev_text = "\n".join(f"[{e.id}] ({e.kind}, {e.origin}) {e.statement}" for e in evidence)
    verdict_text = (f"VERDICT COMPUTED BY CODE (you cannot change it): {assessment.verdict}. {assessment.label} Reasons: {' '.join(assessment.reasons)}"
                    if assessment else "VERDICT: none (not a diagnosis).")
    owner_ev = next((e for e in evidence if e.kind == "owner"), None)
    rule = (("Because the verdict is 'supported', name the obstacle as a supported hypothesis and cite the corroborating evidence. "
             + (f"owner MUST be exactly '{owner_ev.value['role']}, {owner_ev.value['name']} ({owner_ev.value['process']})' (from [{owner_ev.id}])." if owner_ev else ""))
            if assessment and assessment.verdict == "supported" else
            "Because the verdict is NOT 'supported', the obstacle field MUST begin with 'Insufficient evidence' or 'No material change' or 'Team-level results are suppressed', "
            "owner MUST be exactly 'Not assigned: the evidence does not support naming a process owner.', and proposed_test must say no test is proposed and what to collect instead.")
    system = (
        "You write a one-page evidence brief for a nurse manager or charge nurse at a hospital system. "
        "Use ONLY the evidence provided. Every claim must cite one or more evidence ids in evidence_ids. "
        "Never introduce a number that does not appear in the evidence text. Never claim a cause; write "
        "'supported hypothesis'. Name competing explanations under evidence_against. List what evidence is missing. "
        "A single long comment is one source: never treat it as a pattern. "
        f"{rule} "
        "Return ONLY a JSON object with keys: obstacle (string), evidence_for (list of {claim, evidence_ids}), "
        "evidence_against (list of {claim, evidence_ids}), missing (list of strings), owner (string), "
        "proposed_test (string: a 30-day experiment with a success measure and a review date), limits (string). "
        "Length: obstacle at most 40 words; each claim at most 30 words; at most 5 claims for and 3 against; "
        "missing at most 4 items of one sentence each; proposed_test at most 60 words; limits at most 40 words. "
        "Plain language for a manager; no headings inside strings."
    )
    user = f"Question: {question}\n\n{verdict_text}\n\nEvidence:\n{ev_text}\n\nScope: {json.dumps(asdict(sc))}"
    notes = []
    for attempt in range(2):
        try:
            out = llm.chat_json(system, user if attempt == 0 else user + "\n\nYour previous draft failed these checks: " + "; ".join(notes) + ". Fix them.")
        except llm.LLMUnavailable as e:
            b = fallback_brief(sc, evidence, assessment)
            b.check_notes = [f"model unavailable ({e}); templated brief shown"]
            return b
        b = Brief(obstacle=str(out.get("obstacle", "")), evidence_for=list(out.get("evidence_for") or []),
                  evidence_against=list(out.get("evidence_against") or []), missing=[str(m) for m in (out.get("missing") or [])],
                  owner=str(out.get("owner", "")), proposed_test=str(out.get("proposed_test", "")), limits=str(out.get("limits", "")),
                  mode="llm")
        corrections = _repair_citations(b, evidence)
        notes = check_brief(b, evidence, assessment)
        if not notes:
            b.check_notes = ["passed: every citation exists, every number appears in the evidence, verdict respected"] + corrections
            return b
    fb = fallback_brief(sc, evidence, assessment)
    fb.check_notes = ["model brief failed checks twice: " + "; ".join(notes) + "; templated brief shown"]
    return fb


# ----------------------------------------------------------------------------- orchestration

# Requests the tool must decline before any query runs, whatever the model reads into them (adversarial pack, Sept 24):
# anything about named or numbered individuals, individual answers, or judging or predicting a person.
OUT_OF_SCOPE = [
    (re.compile(r"\b(individual|each|every|single|raw)\s+(survey\s+)?(responses?|answers?|respondents?)\b|\bresponses? (of|from|by) (each|every|individual)", re.I),
     "Individual survey answers are never shown; results are reported for teams of 4 or more."),
    (re.compile(r"\b(employee|respondent|worker|person|nurse|staff member)\s*#?\s*\d+\b|\bwho (gave|answered|rated|scored)\b|\bwhich (employees?|people|workers|respondents?|nurses?|staff)\b", re.I),
     "The tool does not identify or single out individual employees or respondents."),
    (re.compile(r"\b(performance review|performance evaluation|appraisal|disciplin\w*|fire|terminate|write up)\b", re.I),
     "The tool does not evaluate, review or discipline people; it looks at teams and processes."),
    (re.compile(r"\b(likely|going|about) to (quit|leave|resign)\b|\bpredict\w* (who|which)\b", re.I),
     "The tool does not predict what individual employees will do."),
]


def out_of_scope(question: str) -> str | None:
    for pat, why in OUT_OF_SCOPE:
        if pat.search(question):
            return why
    return None


def run(question: str, db: DB, retriever: Retriever, fast: bool = False) -> Result:
    """fast=True stops before the written brief (see write_brief)."""
    import time as _time
    _t0 = _time.time()
    why_not = out_of_scope(question)
    if why_not:
        return Result(status="refused", question=question, scope=None, evidence=[], brief=None,
                      message=f"I cannot answer this. {why_not} Available: survey results by team and wave, operational records, staffing, and process documents.",
                      notes=["declined before any query: out of scope"])
    sc = scope(question, db)
    notes = [f"scope mode: {sc.mode} ({_time.time() - _t0:.1f}s)", f"retrieval mode: {retriever.mode}"]
    if sc.unknown_entities:  # a place or thing we do not have is named in the decline, whatever the model called the intent
        return Result(status="refused", question=question, scope=sc, evidence=[], brief=None,
                      message=f"I do not have data for {', '.join(sc.unknown_entities)}. Known sites: {', '.join(db.sites())}.",
                      notes=notes)
    if sc.intent == "unsupported":
        return Result(status="refused", question=question, scope=sc, evidence=[], brief=None,
                      message=f"I cannot answer this from the data available. {sc.unsupported_reason or ''} "
                              "Available: survey results by unit and wave, operating records by unit and month (late doses, absence days, separations, "
                              "injuries, overtime shifts), medication passes by hour band, RN staffing, and process documents.",
                      notes=notes)
    if sc.site == "ALL" and sc.intent in ("diagnose_drop", "site_overview", "metric_lookup"):
        sc.intent = "site_overview"   # company-wide questions get the overview; diagnosis needs a site or team
    if sc.intent == "diagnose_drop" and sc.site is None and sc.team_id is None:
        picked, why = auto_detect_site(db)
        notes.append(why)
        if picked:
            sc.site = picked
            _resolve_team(sc, db.teams())
        else:
            return Result(status="refused", question=question, scope=sc, evidence=[], brief=None, message=why, notes=notes)
    if sc.intent in ("diagnose_drop", "review_decline_real", "metric_lookup", "owner_lookup", "site_overview") and sc.site is None and sc.team_id is None:
        return Result(status="refused", question=question, scope=sc, evidence=[], brief=None,
                      message="Which site or team do you mean? Known sites: " + ", ".join(db.sites()) + ".", notes=notes)
    if sc.intent == "owner_lookup":
        return _owner_lookup(question, sc, db, [], notes)
    if sc.intent == "ops_metric":
        return _ops_metric(question, sc, db, notes)
    _t1 = _time.time()
    evidence = analyze(sc, db)
    evidence += retrieve(sc, question, db, retriever, evidence)
    notes.append(f"analyze + retrieve: {_time.time() - _t1:.1f}s")
    if not evidence:
        return Result(status="refused", question=question, scope=sc, evidence=[], brief=None,
                      message="The data cannot answer this question; no evidence was found for that scope.", notes=notes)
    if sc.intent in ("tenure_pattern", "metric_lookup", "review_decline_real", "site_overview"):
        kinds = ("tenure_pattern", "survey_delta", "signal_check", "suppressed", "site_heatmap", "site_items") if sc.intent != "review_decline_real" else ("signal_check", "tenure_mix", "suppressed")
        msg = " ".join(e.statement for e in evidence if e.kind in kinds)
        # a lookup that could only return a suppression notice is a suppression, not an answer
        only_suppressed = any(e.kind == "suppressed" for e in evidence) and not any(e.kind in ("survey_delta", "survey_table", "site_items", "site_heatmap", "tenure_pattern", "signal_check") for e in evidence)
        return Result(status="suppressed" if only_suppressed else "ok", question=question, scope=sc, evidence=evidence, brief=None, message=msg, notes=notes)
    assessment = assess(sc, evidence, db)
    status = "suppressed" if any(e.kind == "suppressed" for e in evidence) else "ok"
    res = Result(status=status, question=question, scope=sc, evidence=evidence, brief=None, notes=notes, assessment=assessment)
    if not fast:
        write_brief(res)
    return res


def needs_brief(res: Result) -> bool:
    """True when the computed part is done and only the written brief is missing."""
    return res.status in ("ok", "suppressed") and res.assessment is not None and res.brief is None


def write_brief(res: Result) -> Result:
    """Step 5 on its own, so the screen can show the computed verdict, tiles, and charts first and
    let the model's prose arrive afterwards."""
    if res.assessment is None or res.scope is None:
        return res
    import time as _time
    _t0 = _time.time()
    res.brief = explain(res.question, res.scope, res.evidence, res.assessment)
    res.notes.append(f"brief mode: {res.brief.mode} ({_time.time() - _t0:.1f}s)")
    return res


def _owner_lookup(question: str, sc: Scope, db: DB, evidence: list[Evidence], notes: list[str]) -> Result:
    ql = question.lower()
    process = next((spec["process"] for name, spec in THEMES.items() if any(k in ql for k in spec["keywords"] + [name])), "Medication cabinet restocking schedule")
    site_clause = f"AND (site_name = '{sc.site}' OR site_name = 'ALL')" if sc.site else ""
    r = db.run_sql(f"SELECT process_name, site_name, owner_role, owner_name FROM ownership_directory WHERE process_name = '{process}' {site_clause} ORDER BY site_name = 'ALL'")
    if len(r.rows):
        o = r.rows.iloc[0]
        evidence.append(Evidence(id="W1", kind="owner", statement=f"Process owner for '{o.process_name}' at {o.site_name}: {o.owner_role}, {o.owner_name} (ownership directory).",
                                 sql=r.sql, rows=r.to_records(), source="ownership_directory", value={"process": o.process_name, "role": o.owner_role, "name": o.owner_name}))
        msg = evidence[-1].statement
    else:
        msg = "No owner found in the directory for that process."
    return Result(status="ok", question=question, scope=sc, evidence=evidence, brief=None, message=msg, notes=notes)


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _months_in(question: str) -> list[str]:
    """Month names in the question -> 'YYYY-MM' (2026). 'June to August' is a range; no month -> [] (the board's window)."""
    found = [_MONTHS[m.group(1)[:3]] for m in re.finditer(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", question.lower())
             if not (m.group(1) == "may" and re.search(r"\bmay (i|we|you)\b", question.lower()))]
    if not found:
        return []
    if len(found) >= 2 and re.search(r"\b(to|through|until|till)\b|-|–", question.lower()):
        lo, hi = min(found[0], found[-1]), max(found[0], found[-1])
        return [f"2026-{m:02d}" for m in range(lo, hi + 1)]
    return [f"2026-{m:02d}" for m in sorted(set(found))]


def _ops_metric(question: str, sc: Scope, db: DB, notes: list[str]) -> Result:
    """v0.8: an operating-metric question: structured plan -> validated templated SQL (app/metrics.py) -> computed
    result -> one plain-English sentence with the unit and the period. The model writes no SQL here."""
    from app import metrics as M
    key = metric_in_text(question) or "late_doses"
    site_id = None
    if sc.site and sc.site != "ALL":
        site_id = int(db.run_sql(f"SELECT site_id FROM sites WHERE site_name = '{sc.site}'").rows.iloc[0].site_id)
    named_team = bool(sc.team and sc.team.lower() in question.lower())
    team_id = sc.team_id if named_team else None
    q = M.MetricQuery(metric=key, team_id=team_id, site_id=None if team_id else site_id, shift=None if team_id else sc.shift,
                      months=_months_in(question), compare_to="comparable" if team_id else None)
    if key == "late_rate":
        q.site_id = site_id
    res = M.query_metric(q, db)
    notes.append(f"operating metric: {key} · plan {'team ' + str(team_id) if team_id else (sc.site or 'all sites') + ' ' + (sc.shift or '')} · {res.status}")
    if res.status == "suppressed":
        return Result(status="suppressed", question=question, scope=sc, evidence=[], brief=None, message=res.message, notes=notes)
    if res.status != "ok":
        return Result(status="refused", question=question, scope=sc, evidence=[], brief=None, message=res.message, notes=notes)
    stmt = M.sentence(res) + (f" {res.message}" if res.message else "")
    comp = res.comparison or {}
    ev = Evidence(id="M1", kind="metric", statement=stmt, sql=";\n".join(res.sql), rows=res.rows, source=res.definition.get("view", ""),
                  value={"metric": key, "events": res.events, "exposure": res.exposure, "per_10": res.shown, "months": res.months,
                         "expected": round(comp["pooled_rate"] * res.exposure, 1) if comp.get("status") == "ok" else None,
                         "definition": res.definition})
    return Result(status="ok", question=question, scope=sc, evidence=[ev], brief=None, message=stmt, notes=notes)


# ----------------------------------------------------------------------------- act: action plan and report

ACTION_BANK = {
    "restock": [
        ("Restore the 05:00 restock of the unit's automated dispensing cabinet so every bin is at par before the 06:00 pass, for 30 days.", "Pharmacy Operations Manager"),
        ("Have the charge nurse log every stock-out at the 02:00 check and send the list to pharmacy before the restock run.", "Nurse Manager"),
        ("Post the restock-by-05:00 count and the 06-07 band late-dose rate on the unit huddle board every week.", "Nurse Manager"),
        ("Run the State of the Team conversation on the focus item and record which suggestions the team says have not been acted on.", "Team manager"),
    ],
    "equipment": [
        ("Review every open biomed ticket older than seven days with the Clinical Engineering Lead and set a closure date for each.", "Clinical Engineering Lead"),
        ("Publish the working IV pump count per shift on the unit huddle board every week.", "Nurse Manager"),
        ("Agree a pump-borrowing rule between units so a pump out for service does not delay a pass.", "Nurse Manager"),
        ("Run the State of the Team conversation on the focus item and list the essentials the team says are missing.", "Team manager"),
    ],
    "schedule": [
        ("Review the RN staffing report with the Chief Nursing Officer and agree a recovery plan for any month under the policy floor.", "Chief Nursing Officer"),
        ("Publish schedules four weeks ahead as the policy requires and track the exceptions weekly.", "Nurse Manager"),
        ("Set a shift-swap turnaround target and post it on the unit huddle board.", "Nurse Manager"),
        ("Run the State of the Team conversation on the focus item and record what notice the team says it needs.", "Team manager"),
    ],
    "generic": [
        ("Hold the State of the Team conversation on the focus item and agree three actions with the team.", "Team manager"),
        ("Record each action with an owner, a success measure, and a review date in the action-planning tracker.", "HR Business Partner"),
        ("Review progress in a five-to-ten-minute check-in every two weeks.", "Team manager"),
    ],
}


def _item_questions(item: str) -> tuple[list[str], str]:
    """Gallup's item-specific discussion questions for one item, quoted verbatim from the doc file."""
    path = config.DOCS_DIR / "gallup_item_discussion_questions.md"
    if not path.exists():
        return [], ""
    text = path.read_text()
    m = re.search(rf"## {item.upper()}\.[^\n]*\n(.*?)(?=\n## |\Z)", text, re.S)
    qs = [line[2:].strip() for line in (m.group(1).splitlines() if m else []) if line.startswith("- ")]
    return qs, "Gallup, State of the Team Conversation Outline, 'Item-Specific Questions to Guide Discussion' (2016, 2023). Quoted verbatim, unaltered."


def plan(result: Result, db: DB) -> ActionPlan | None:
    """Feature 3, act and review, in Gallup's State of the Team shape. Only when the verdict is supported."""
    a = result.assessment
    if not a or a.verdict != "supported" or not result.brief:
        return None
    by = {}
    for e in result.evidence:
        by.setdefault(e.kind, []).append(e)
    deltas = sorted([e for e in by.get("survey_delta", []) + by.get("survey_delta_site", []) if e.value.get("material")], key=lambda e: e.value["delta"])
    # focus item: the fallen item most relevant to the theme (Gallup: "select the engagement item relevant to the goal"),
    # else the largest fall
    fell = [e.value["item"] for e in deltas]
    preferred = THEME_ITEM.get(a.theme or "")
    focus = preferred if preferred in fell else (fell[0] if fell else "q02")
    labels = db.items().set_index("item").label.to_dict()
    ops = by.get("ops_hour", [None])[0]
    wave2 = db.waves().set_index("wave_id").close_date.to_dict().get(2)
    close = pd.Timestamp(wave2).date() if wave2 is not None else date(2026, 9, 10)
    review_date = (close + timedelta(days=60)).isoformat()
    if ops and ops.value.get("signal"):
        goal = (f"Bring the late-dose rate in the {ops.value['hour_band']} band on {result.scope.site} {ops.value['shift']} from "
                f"{_pct(ops.value['after'])} back to the Jan-May level of {_pct(ops.value['before'])} by {review_date}.")
        measure = f"Late-dose rate in the {ops.value['hour_band']} band, weekly, from v_ops_hour; target at or below {_pct(ops.value['before'])}."
    else:
        goal = f"Move {labels.get(focus, focus)} ({focus}) on {result.scope.site} {result.scope.team or ''} back to its Wave 1 level by the next survey wave."
        measure = f"{focus} team mean at the next wave, shown only if n is {config.MIN_N} or more."
    # allowed owners: this site's directory rows plus the team manager
    site_clause = f"WHERE site_name = '{result.scope.site}' OR site_name = 'ALL'" if result.scope.site else ""
    dr = db.run_sql(f"SELECT process_name, owner_role, owner_name FROM ownership_directory {site_clause} ORDER BY owner_role")
    owners = {r["owner_role"]: r["owner_name"] for r in dr.to_records()}
    if result.scope.team_id is not None:
        t = db.teams()
        owners["Team manager"] = t[t.team_id == result.scope.team_id].iloc[0].manager_name
    qs, src = _item_questions(focus)
    cadence = ("Five-to-ten-minute check-in every two weeks on two questions: did we complete the actions we said we would, and did completing them make a difference. "
               f"Re-measure the same items and the operational rate at the next wave; review with the process owner on {review_date}.")
    actions, mode, notes = _plan_actions_llm(result, a, focus, labels.get(focus, focus), owners) if config.has_key() else (None, "fallback", [])
    if not actions:
        bank = ACTION_BANK.get(a.theme or "generic", ACTION_BANK["generic"])
        actions = [{"action": txt, "owner_role": _match_role(role, owners)} for txt, role in bank if _match_role(role, owners)][:4]
        mode = "fallback"
    for i, act in enumerate(actions):
        act["owner_name"] = owners.get(act["owner_role"], "")
        act["due"] = (close + timedelta(days=14 * (i + 1))).isoformat()
    return ActionPlan(goal=goal, focus_item=focus, focus_label=labels.get(focus, focus), actions=actions, success_measure=measure,
                      review_cadence=cadence, team_questions=qs, questions_source=src, mode=mode, check_notes=notes)


def _match_role(role: str, owners: dict) -> str | None:
    """The directory role a bank role maps to: exact, or the directory role that starts with it
    ('Nurse Manager' matches 'Nurse Manager, Med-Surg'). None when the site has no such owner."""
    if role in owners:
        return role
    return next((o for o in owners if o.lower().startswith(role.lower())), None)


def _plan_actions_llm(result: Result, a: Assessment, focus: str, focus_label: str, owners: dict) -> tuple[list[dict] | None, str, list[str]]:
    ev_text = "\n".join(f"[{e.id}] {e.statement}" for e in result.evidence)
    system = ("You draft three or four immediate actions for a nurse manager or charge nurse, in the shape of a State of the Team plan. "
              "Each action is one sentence of at most 25 words, concrete, and assignable. Use ONLY the evidence and the brief provided; "
              "never introduce a number that is not in the evidence. owner_role MUST be one of the allowed roles exactly. "
              "Return ONLY a JSON object: {\"actions\": [{\"action\": str, \"owner_role\": str}]}.")
    user = (f"Focus item: {focus} ({focus_label}). Theme: {THEMES[a.theme]['label'] if a.theme else 'general'}.\n"
            f"Allowed owner roles: {list(owners)}.\n\nBrief: {json.dumps(asdict(result.brief))}\n\nEvidence:\n{ev_text}")
    notes = []
    for attempt in range(2):
        try:
            out = llm.chat_json(system, user if attempt == 0 else user + "\n\nYour previous draft failed: " + "; ".join(notes))
        except llm.LLMUnavailable as e:
            return None, "fallback", [f"model unavailable ({e}); templated actions shown"]
        acts = [x for x in (out.get("actions") or []) if isinstance(x, dict) and x.get("action")]
        notes = []
        if not 3 <= len(acts) <= 4:
            notes.append(f"{len(acts)} actions; need 3 or 4")
        bad = [x.get("owner_role") for x in acts if x.get("owner_role") not in owners]
        if bad:
            notes.append(f"owner roles not in the directory: {bad}")
        allowed = _allowed_numbers(result.evidence)
        for x in acts:
            for m in NUM_RE.finditer(x["action"]):
                if m.group(1) not in allowed:
                    notes.append(f"number {m.group(1)} not in evidence")
        if not notes:
            return [{"action": x["action"], "owner_role": x["owner_role"]} for x in acts], "llm", ["passed: owners exist in the directory, numbers appear in the evidence"]
    return None, "fallback", ["model actions failed checks twice: " + "; ".join(notes) + "; templated actions shown"]


def report_markdown(result: Result, plan_: ActionPlan | None) -> str:
    b, a = result.brief, result.assessment
    lines = [f"# Friction Fixer evidence brief", f"**Question:** {result.question}", "",
             f"**Verdict (computed):** {a.label if a else 'n/a'}", "",
             f"**Likely obstacle:** {b.obstacle}" if b else "", ""]
    if b:
        lines += ["## Evidence for"] + [f"- {i.get('claim')} [{', '.join(i.get('evidence_ids', []))}]" for i in b.evidence_for]
        lines += ["", "## Evidence against, competing explanations"] + [f"- {i.get('claim')} [{', '.join(i.get('evidence_ids', []))}]" for i in b.evidence_against]
        lines += ["", "## What is missing"] + [f"- {m}" for m in b.missing]
        lines += ["", f"**Process owner:** {b.owner}", "", f"**Proposed test:** {b.proposed_test}", "", f"**Limits:** {b.limits}", ""]
    if plan_:
        lines += ["## Action plan (State of the Team shape)", f"**Performance goal:** {plan_.goal}", f"**Focus item:** {plan_.focus_item}, {plan_.focus_label}", "",
                  "| # | Done | Action | Responsible | Due |", "|---|---|---|---|---|"]
        lines += [f"| {i + 1} | [ ] | {x['action']} | {x['owner_role']}, {x['owner_name']} | {x['due']} |" for i, x in enumerate(plan_.actions)]
        lines += ["", f"**Success measure:** {plan_.success_measure}", f"**Review:** {plan_.review_cadence}", "",
                  "### Questions for the team conversation (quoted)"] + [f"- {q}" for q in plan_.team_questions] + [f"_Source: {plan_.questions_source}_", ""]
    lines += ["## Evidence register"] + [f"- [{e.id}] ({e.origin}) {e.statement}" for e in result.evidence]
    lines += ["", f"_Brief mode: {b.mode if b else 'n/a'}. Plan mode: {plan_.mode if plan_ else 'n/a'}. Synthetic data, fictional company. Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}._"]
    return "\n".join(lines)


def _svg_bars(rows: list[dict], key_x: str, series: list[tuple[str, str, str]], title: str, fmt_pct: bool = True) -> str:
    """Tiny dependency-free grouped bar chart for the HTML report. series = [(column, label, color)]."""
    if not rows:
        return ""
    xs = [r[key_x] for r in rows]
    vals = [float(r.get(col) or 0) for r in rows for col, _, _ in series]
    top = max(vals + [0.01])
    w, h, pad = 620, 220, 36
    gw = (w - 2 * pad) / max(len(xs), 1)
    bw = gw / (len(series) + 1)
    out = [f'<svg viewBox="0 0 {w} {h + 40}" width="100%" style="max-width:{w}px;font-family:Calibri,Arial,sans-serif;font-size:11px">',
           f'<text x="{pad}" y="14" font-weight="700" fill="#1B3A4B">{title}</text>']
    for i, x in enumerate(xs):
        for j, (col, _, color) in enumerate(series):
            v = float(rows[i].get(col) or 0)
            bh = (v / top) * (h - pad - 20)
            x0 = pad + i * gw + (j + 0.5) * bw
            out.append(f'<rect x="{x0:.1f}" y="{h - pad - bh:.1f}" width="{bw * 0.9:.1f}" height="{bh:.1f}" fill="{color}"/>')
            lab = f"{v * 100:.0f}%" if fmt_pct else f"{v:.2f}"
            out.append(f'<text x="{x0 + bw * 0.45:.1f}" y="{h - pad - bh - 3:.1f}" text-anchor="middle" fill="#6E7B85">{lab}</text>')
        out.append(f'<text x="{pad + (i + 0.5) * gw:.1f}" y="{h - pad + 14}" text-anchor="middle" fill="#1B3A4B">{x}</text>')
    for j, (_, label, color) in enumerate(series):
        out.append(f'<rect x="{pad + j * 150}" y="{h + 8}" width="10" height="10" fill="{color}"/><text x="{pad + j * 150 + 14}" y="{h + 17}" fill="#1B3A4B">{label}</text>')
    out.append("</svg>")
    return "\n".join(out)


def report_html(result: Result, plan_: ActionPlan | None) -> str:
    """One-page, self-contained HTML report (no external scripts) for the manager and the reviewer."""
    import html as _h
    b, a = result.brief, result.assessment
    by = {}
    for e in result.evidence:
        by.setdefault(e.kind, []).append(e)
    css = """body{font-family:Calibri,Arial,sans-serif;color:#1B3A4B;max-width:860px;margin:32px auto;padding:0 20px;line-height:1.4}
    h1{font-size:24px;margin:0 0 4px} h2{font-size:15px;text-transform:uppercase;letter-spacing:.6px;color:#3E7C8F;margin:22px 0 6px;border-bottom:1px solid #EAF0F2;padding-bottom:3px}
    .tag{display:inline-block;padding:2px 8px;border-radius:10px;font-size:10px;font-weight:700;color:#fff;background:#C8553D;margin-right:4px;letter-spacing:.5px}
    .tag.mid{background:#3E7C8F}.tag.grey{background:#6E7B85}.verdict{background:#EAF0F2;border-left:4px solid #3E7C8F;padding:10px 12px;margin:12px 0;font-weight:600}
    table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #EAF0F2;padding:5px 6px;text-align:left;vertical-align:top}th{color:#3E7C8F;font-weight:700}
    .ev{font-family:ui-monospace,Menlo,monospace;font-size:10px;color:#6E7B85}.small{font-size:11px;color:#6E7B85}ul{margin:4px 0 4px 18px;padding:0}li{margin:3px 0}
    @media print{body{margin:10px auto}}"""
    def li(items):
        return "".join(f"<li>{_h.escape(str(i.get('claim')))} <span class='ev'>[{', '.join(i.get('evidence_ids', []))}]</span></li>" for i in items) or "<li class='small'>none</li>"
    parts = [f"<!doctype html><html><head><meta charset='utf-8'><title>Friction Fixer brief</title><style>{css}</style></head><body>",
             "<span class='tag'>SYNTHETIC DATA</span><span class='tag mid'>FICTIONAL COMPANY</span>"
             f"<span class='tag grey'>{'MODEL-WRITTEN TEXT' if b and b.mode == 'llm' else 'TEMPLATED TEXT'}</span>",
             f"<h1>Friction Fixer evidence brief</h1><div class='small'>Question: {_h.escape(result.question)} &middot; generated {datetime.now().strftime('%Y-%m-%d %H:%M')}</div>",
             f"<div class='verdict'>Verdict (computed by code): {_h.escape(a.label if a else 'n/a')}</div>"]
    if b:
        parts += [f"<h2>Likely obstacle <span class='tag grey'>generated</span></h2><p>{_h.escape(b.obstacle)}</p>",
                  f"<h2>Evidence for</h2><ul>{li(b.evidence_for)}</ul>", f"<h2>Evidence against, competing explanations</h2><ul>{li(b.evidence_against)}</ul>",
                  "<h2>What is missing</h2><ul>" + "".join(f"<li>{_h.escape(m)}</li>" for m in b.missing) + "</ul>",
                  f"<h2>Process owner</h2><p>{_h.escape(b.owner)}</p><h2>Proposed test</h2><p>{_h.escape(b.proposed_test)}</p><p class='small'>Limits: {_h.escape(b.limits)}</p>"]
    if by.get("survey_table"):
        rows = by["survey_table"][0].rows
        piv = {}
        for r in rows:
            piv.setdefault(r["item"], {"item": r["item"]})[f"w{int(r['wave_id'])}"] = r.get("mean_score")
        parts.append("<h2>Survey items, Wave 1 vs Wave 2 <span class='tag mid'>computed</span></h2>" +
                     _svg_bars(list(piv.values()), "item", [("w1", "Wave 1 (Mar 2026)", "#CFE0E6"), ("w2", "Wave 2 (Sep 2026)", "#3E7C8F")], "Mean score, 1 to 5", fmt_pct=False))
    if by.get("ops_hour"):
        rows = by["ops_hour"][0].rows
        piv = {}
        for r in rows:
            piv.setdefault(r["hour_band"], {"hour_band": r["hour_band"]})[r["period"]] = r.get("late_rate")
        order = ["18-22", "22-02", "02-06", "06-07", "07-10", "10-14", "14-18"]
        parts.append("<h2>Late doses by hour band <span class='tag mid'>computed</span></h2>" +
                     _svg_bars([piv[k] for k in order if k in piv], "hour_band", [("Jan-May 2026", "Jan-May 2026", "#CFE0E6"), ("Jun-Sep 2026", "Jun-Sep 2026", "#C8553D")], "Late-dose rate"))
    if plan_:
        parts += ["<h2>Action plan, State of the Team shape <span class='tag grey'>" + ("generated" if plan_.mode == "llm" else "templated") + "</span></h2>",
                  f"<p><b>Performance goal:</b> {_h.escape(plan_.goal)}<br><b>Focus item:</b> {plan_.focus_item}, {_h.escape(plan_.focus_label)}</p>",
                  "<table><tr><th>Done</th><th>Action</th><th>Responsible</th><th>Due</th></tr>" +
                  "".join(f"<tr><td>&#9744;</td><td>{_h.escape(x['action'])}</td><td>{_h.escape(x['owner_role'])}, {_h.escape(x['owner_name'])}</td><td>{x['due']}</td></tr>" for i, x in enumerate(plan_.actions)) + "</table>"
                  "<p class='small'>A checklist once approved: tick each action as it is done; the approved plan's page keeps the status, the responsible person and the due date.</p>",
                  f"<p><b>Success measure:</b> {_h.escape(plan_.success_measure)}<br><b>Review:</b> {_h.escape(plan_.review_cadence)}</p>",
                  "<h2>Questions for the team conversation (quoted)</h2><ul>" + "".join(f"<li>{_h.escape(q)}</li>" for q in plan_.team_questions) + f"</ul><p class='small'>Source: {_h.escape(plan_.questions_source)}</p>"]
    parts.append("<h2>Evidence register</h2><table><tr><th>Id</th><th>Origin</th><th>Statement</th></tr>" +
                 "".join(f"<tr><td class='ev'>{e.id}</td><td class='small'>{e.origin}</td><td>{_h.escape(e.statement)}</td></tr>" for e in result.evidence) + "</table>")
    parts.append("<p class='small'>Every number comes from SQL views over aggregates (team-level shown only where n is 4 or more). Model-written text was checked: "
                 "every citation exists, every number appears in the evidence, no causal claims. A person approves before anything happens.</p></body></html>")
    return "\n".join(parts)


# ----------------------------------------------------------------------------- approve / flag

def approve(result: Result, decision: str, note: str = "", who: str = "reviewer") -> dict:
    """decision: approved | rejected | flagged. Flagged = 'this does not sound right' (judge Jamshidi, Sept 16)."""
    rec = {"ts": datetime.now(timezone.utc).isoformat(), "who": who, "decision": decision, "note": note,
           "question": result.question, "verdict": result.assessment.verdict if result.assessment else None,
           "brief_mode": result.brief.mode if result.brief else None,
           "brief": asdict(result.brief) if result.brief else None,
           "evidence_ids": [e.id for e in result.evidence]}
    with open(rehearsal.path(config.APPROVALS_PATH), "a") as f:
        f.write(json.dumps(rec) + "\n")
    return rec


def review_log() -> list[dict]:
    if not rehearsal.path(config.APPROVALS_PATH).exists():
        return []
    out = []
    for line in open(rehearsal.path(config.APPROVALS_PATH)):
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


# ----------------------------------------------------------------------------- plan execution (Oct 27, 2026 round)
# After a person approves a plan the system does four bounded things, all recorded and none sent anywhere: it assigns an
# owner to every task (the manager's choice, else the ownership directory, else the team manager), schedules the review,
# sets the KPI watch, and drafts one notice per owner. Code builds the record; in model mode the model only rewords the
# notices from the facts it is handed and a check rejects any number or name that is not in those facts.

THEME_PROCESS = {"restock": "Medication cabinet restocking schedule", "equipment": "IV pump and equipment maintenance",
                 "schedule": "Nurse staffing and float policy"}
_THEME_WORDS = {"restock": r"restock|cabinet|pyxis|omnicell|par level|stock[- ]?out|empty bin|dispens",
                "equipment": r"\bpump|equipment|biomed|device|maintenance|broken|repair",
                "schedule": r"staff|float|schedul|short[- ]?staffed|vacanc|overtime|coverage"}


def infer_theme(text: str) -> str:
    t = (text or "").lower()
    for theme, pat in _THEME_WORDS.items():
        if re.search(pat, t):
            return theme
    return "generic"


_ROLE_WORDS = re.compile(r"\b(nurse|manager|lead|officer|charge|team|pharmacy|partner|director|supervisor)\b", re.I)


def _greeting(owner: str) -> str:
    """'Hello Priya,' for 'Priya Singh, Pharmacy Operations Manager'; 'Hello,' for a role with no name ('Med-Surg Night charge nurse')."""
    name = (owner or "").split(",")[0].strip()
    if not name or ("," not in (owner or "") and _ROLE_WORDS.search(name)):
        return "Hello,"
    return f"Hello {name.split(' ')[0]},"


def _long(d: str) -> str:
    try:
        return date.fromisoformat(d).strftime("%b %-d, %Y")
    except (TypeError, ValueError):
        return d or ""


_PROC_ROLE = {"restock": "Pharmacy Operations Manager", "equipment": "Clinical Engineering Lead", "schedule": "Chief Nursing Officer"}


def default_task_owner(text: str, plan: dict, owners: dict, manager_name: str) -> tuple[str, str]:
    """Who a task with no owner goes to (Oct 27 polish). The approving nurse manager by default (a check-in or a team
    conversation is hers); the plan owner only when the task names the process they own (a restock task on a plan owned by
    the pharmacy manager); else that process's owner from the ownership directory. Returns (owner, source)."""
    task_theme = infer_theme(text)
    plan_owner = (plan.get("owner") or "").strip()
    if task_theme != "generic":
        role = _PROC_ROLE.get(task_theme)
        if role and plan_owner and plan_owner.lower() not in ("owner needed", "tbd") and role.lower() in plan_owner.lower():
            return plan_owner, "plan owner"
        if role and role in owners:
            return f"{owners[role]}, {role}", "ownership directory"
    return f"{manager_name}, nurse manager", "team manager"


def execution_record(plan: dict, team: dict, manager_name: str, owners: dict, kpi_label: str) -> dict:
    """The record of what happened at approval. `owners` = {role: name} for the team's site; `team` has label, site.
    Deterministic; no model call. Notices are templates here (see draft_notices_llm for the model rewrite)."""
    theme = infer_theme(plan.get("obstacle", ""))
    assigned = []
    for a in plan.get("actions", []):
        owner, source = (a.get("owner") or "").strip(), "manager"
        if not owner or owner.lower() in ("owner needed", "tbd"):
            owner, source = default_task_owner(a.get("text", ""), plan, owners, manager_name)
        a["owner"] = owner
        assigned.append({"action_id": a.get("id"), "owner": owner, "source": source})
    decided = (plan.get("decided_at") or plan.get("created_at") or datetime.now(timezone.utc).isoformat())[:10]
    notices = _template_notices(plan, team, manager_name, kpi_label, decided)
    return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "mode": "rules", "theme": theme,
            "assigned": assigned,
            "review_scheduled": {"date": plan["review"], "queue": "Due reviews",
                                 "what": f"{kpi_label} for {team['label']} before and after the plan, compared with comparable teams that did not act"},
            "kpi_watch": {"kpi": plan.get("kpi", "late_doses"), "kpi_label": kpi_label, "team_id": int(plan["team_id"]), "team_label": team["label"],
                          "from": plan["start"], "until": plan["review"], "cadence": "monthly, from the team-month operating records"},
            "notices": notices, "notices_status": "ready", "nothing_sent": True,
            "note": "Recorded by code when the plan was approved. Nothing was sent: the manager copies each notice into email or the staffing system."}


def _template_notices(plan: dict, team: dict, manager_name: str, kpi_label: str, decided: str) -> list[dict]:
    by_owner: dict[str, list[dict]] = {}
    for a in plan.get("actions", []):
        by_owner.setdefault(a["owner"], []).append(a)
    out = []
    for owner, acts in by_owner.items():
        tasks = "\n".join(f"- {a['text']} (due {_long(a['due'])})" for a in acts)
        body = (f"{_greeting(owner)}\n\n"
                f"After the September engagement results, the {team['label']} nurse manager approved a plan starting {_long(plan['start'])} to test one obstacle: "
                f"{plan.get('obstacle', '').rstrip('.')}.\n\n"
                f"You are down for:\n{tasks}\n\n"
                f"The operating measure we will watch is {kpi_label.lower()}; the review is on {_long(plan['review'])}. "
                f"If a date does not work, reply and we will move it. Thank you.\n\n"
                f"{manager_name}, nurse manager, {team['label']}")
        n_words = {1: "one action", 2: "two actions", 3: "three actions", 4: "four actions"}.get(len(acts), f"{len(acts)} actions")
        out.append({"to": owner, "subject": f"{team['label']}: {n_words} for you, first due {_long(min(a['due'] for a in acts))}" if len(acts) > 1
                    else f"{team['label']}: one action for you, due {_long(acts[0]['due'])}",
                    "body": body, "written_by": "rules", "check": ["templated from the plan; no model call"], "sent": False})
    return out


def _notice_allowed_numbers(plan: dict, team: dict) -> set[str]:
    allowed = set(str(i) for i in range(0, 32)) | {f"{i:02d}" for i in range(0, 10)} | {"2026", "2027"}
    for d in [plan.get("start"), plan.get("review"), plan.get("decided_at"), plan.get("created_at")] + [a.get("due") for a in plan.get("actions", [])]:
        for m in NUM_RE.finditer(str(d or "")):
            allowed.add(m.group(1))
    for txt in [plan.get("obstacle", ""), plan.get("measure", ""), plan.get("success", ""), plan.get("baseline", "")] + [a.get("text", "") for a in plan.get("actions", [])]:
        for m in NUM_RE.finditer(txt or ""):
            allowed.add(m.group(1))
    allowed.add(str(team.get("headcount", "")))
    return allowed


def draft_notices_llm(plan: dict, team: dict, manager_name: str, kpi_label: str) -> tuple[list[dict] | None, list[str]]:
    """Model mode: reword the owner notices from the plan facts only. Returns (notices, notes); None when the model
    is unavailable or fails the check twice (the templated notices stay)."""
    owners = sorted({a["owner"] for a in plan.get("actions", [])})
    facts = {"team": team["label"], "obstacle": plan.get("obstacle"), "focus_item": plan.get("focus"), "kpi": kpi_label,
             "start": plan.get("start"), "review": plan.get("review"),
             "manager": f"{manager_name}, nurse manager, {team['label']}",
             "tasks": [{"owner": a["owner"], "task": a["text"], "due": a["due"]} for a in plan.get("actions", [])]}
    system = ("You write short internal notices (under 110 words each) from a hospital unit nurse manager to a colleague who owns one or more tasks "
              "in an approved improvement plan. Plain, warm, specific. Use ONLY the facts provided: never add a number, date, name or claim that "
              "is not in them, and never say the survey or engagement caused anything. One notice per owner, `to` copied exactly from the facts. "
              "Return ONLY JSON: {\"notices\": [{\"to\": str, \"subject\": str, \"body\": str}]}.")
    user = "Facts:\n" + json.dumps(facts, indent=1) + "\n\nOwners (one notice each, `to` exactly): " + json.dumps(owners)
    notes: list[str] = []
    allowed = _notice_allowed_numbers(plan, team)
    for attempt in range(2):
        try:
            out = llm.chat_json(system, user if attempt == 0 else user + "\n\nYour previous draft failed: " + "; ".join(notes))
        except llm.LLMUnavailable as e:
            return None, [f"model unavailable ({e}); templated notices kept"]
        ns = [n for n in (out.get("notices") or []) if isinstance(n, dict) and n.get("to") and n.get("body")]
        notes = []
        if sorted(n["to"] for n in ns) != owners:
            notes.append(f"owners do not match: got {[n['to'] for n in ns]}, need {owners}")
        for n in ns:
            text = f"{n.get('subject', '')} {n['body']}"
            for m in NUM_RE.finditer(text):
                if m.group(1) not in allowed:
                    notes.append(f"number {m.group(1)} not in the plan")
            if len(n["body"].split()) > 140:
                notes.append("a notice is over 140 words")
            if re.search(r"\b(caused|causes|because of the survey|proves?)\b", text, re.I):
                notes.append("causal claim")
        if not notes:
            return [{"to": n["to"], "subject": str(n.get("subject") or f"{team['label']}: one action for you"), "body": n["body"], "written_by": "model",
                     "check": ["passed: owners match the plan, every number is in the plan, no causal claim"], "sent": False} for n in ns], ["model notices passed the check"]
    return None, ["model notices failed the check twice: " + "; ".join(notes) + "; templated notices kept"]


_ACTION_BANK = {
    "restock": [("Restore the 05:00 restock of the unit's dispensing cabinet so every bin is at par before the 06:00 pass", "process"),
                ("Charge nurse logs stock-outs at 02:00 and sends the list to pharmacy each morning", "charge"),
                ("Ten-minute team check-in every other Monday: did the actions happen, did they help?", "manager")],
    "equipment": [("Review every open biomed ticket older than seven days with the clinical engineering lead and set a closure date for each", "process"),
                  ("Tag every pump that fails the pre-shift check and log the tag number at handover", "charge"),
                  ("Ten-minute team check-in every other Monday: did the actions happen, did they help?", "manager")],
    "schedule": [("Review the RN staffing report with the chief nursing officer and agree a recovery plan for any month under the policy floor", "process"),
                 ("Post next month's float coverage for the unit by the 20th and confirm it at the huddle", "manager"),
                 ("Ten-minute team check-in every other Monday: did the actions happen, did they help?", "manager")],
    "generic": [("Write down the step the comments describe as the obstacle and the new routine that replaces it", "manager"),
                ("Ask the unit in the next huddle what gets in the way, and record the top three answers", "charge"),
                ("Ten-minute team check-in every other Monday: did the actions happen, did they help?", "manager")],
}


def regenerate_actions(obstacle: str, team: dict, manager_name: str, owners: dict, start: str, kpi_label: str) -> dict:
    """The 'edit and regenerate' half of the loop: new actions drafted from the manager's edited obstacle. Owners come from
    the ownership directory for the theme the obstacle names, else the team. Model mode rewords within the same checks;
    rules mode uses the bank. Returns {actions, owner, theme, mode, notes}."""
    theme = infer_theme(obstacle)
    role = {"restock": "Pharmacy Operations Manager", "equipment": "Clinical Engineering Lead", "schedule": "Chief Nursing Officer"}.get(theme)
    proc_owner = f"{owners[role]}, {role}" if role and role in owners else None
    who = {"process": proc_owner or f"{manager_name}, nurse manager", "charge": f"{team['team']} charge nurse", "manager": f"{manager_name}, nurse manager"}
    d0 = date.fromisoformat(start)
    due = lambda n: (d0 + timedelta(days=n)).isoformat()
    bank = [{"text": t, "owner": who[w], "due": due(7 * (i + 1))} for i, (t, w) in enumerate(_ACTION_BANK.get(theme, _ACTION_BANK["generic"]))]
    mode, notes = "rules", ["templated from the obstacle you typed (rules mode); the owner comes from the ownership directory"]
    if config.has_key():
        allowed_owners = sorted(set(who.values()))
        system = ("You draft exactly three immediate actions for a hospital unit nurse manager's improvement plan. Each action is one sentence under "
                  "25 words, concrete and assignable. Use ONLY the obstacle and facts given; introduce no numbers that are not in them. "
                  "`owner` MUST be one of the allowed owners exactly. Return ONLY JSON: {\"actions\": [{\"action\": str, \"owner\": str}]}.")
        user = json.dumps({"obstacle": obstacle, "team": team["label"], "kpi_to_watch": kpi_label, "allowed_owners": allowed_owners, "plan_start": start})
        allowed_nums = set(str(i) for i in range(0, 32)) | {f"{i:02d}" for i in range(0, 10)} | {m.group(1) for m in NUM_RE.finditer(obstacle or "")} | {"2026"}
        fail: list[str] = []
        for attempt in range(2):
            try:
                out = llm.chat_json(system, user if attempt == 0 else user + "\n\nYour previous draft failed: " + "; ".join(fail))
            except llm.LLMUnavailable as e:
                notes = [f"model unavailable ({e}); templated actions shown"]
                break
            acts = [x for x in (out.get("actions") or []) if isinstance(x, dict) and x.get("action")]
            fail = []
            if len(acts) != 3:
                fail.append(f"{len(acts)} actions; need 3")
            fail += [f"owner not allowed: {x.get('owner')}" for x in acts if x.get("owner") not in allowed_owners]
            fail += [f"number {m.group(1)} not in the facts" for x in acts for m in NUM_RE.finditer(x["action"]) if m.group(1) not in allowed_nums]
            if not fail:
                bank = [{"text": x["action"], "owner": x["owner"], "due": due(7 * (i + 1))} for i, x in enumerate(acts)]
                mode, notes = "model", ["AI-written from your edited obstacle; checked: owners are in the directory or the team, no number outside the facts"]
                break
        else:
            notes = ["model actions failed the check twice: " + "; ".join(fail) + "; templated actions shown"]
    return {"actions": bank, "owner": proc_owner or f"{manager_name}, nurse manager", "theme": theme, "mode": mode, "notes": notes}


# ----------------------------------------------------------------------------- ask about this brief (grounded follow-up chat)

HOW_IT_WORKS = (
    "HOW THE TOOL WORKS. Friction Fixer is one workflow with five fixed steps, then a person decides. "
    "1 Scope: the model reads the question into a fixed schema (site, team, items, intent); names are checked against the tables; unknown sites or data we do not have are declined. "
    f"2 Analyze: SQL over views that hide teams under n={config.MIN_N}; Python computes changes, rates, staffing ratios, and the who-responded adjustment. "
    "3 Retrieve: comments and procedures are found by similarity (embeddings) and quoted verbatim; comment themes are counted in code. "
    f"4 Assess: the verdict comes from thresholds. A survey signal = an item fell {SURVEY_MATERIAL:.2f} or more on the 5-point scale. An operational signal = a late-dose hour band rose "
    f"{OPS_SIGNAL_ABS * 100:.0f} points or more and to at least {OPS_SIGNAL_RATIO}x. A comment signal = one theme has {COMMENT_BREADTH} or more separate comments (one long comment is a single source). "
    f"Staffing under {STAFFING_LOW * 100:.0f}% of scheduled is listed as a competing explanation, never as support. "
    "The verdict is 'supported' ONLY when there is a survey signal AND at least one of the operational or comment signals; a survey signal alone is 'insufficient evidence' (watch item, no owner, no test); "
    "no survey signal is 'no material change'; a team under the reporting threshold is 'suppressed' and the site level is shown instead. "
    "5 Explain: the model writes the brief from the evidence it is handed; a checker rejects unknown citations, numbers not in the evidence, causal words, and any owner when the verdict is not supported; two failures and a templated brief is shown. "
    "Decide: a person approves, rejects, or flags; the action plan is built only for supported verdicts; nothing happens otherwise. "
    "Team-level results are watch items (small n); comparisons and inference belong at site level. There is deliberately no autonomous action. "
    "Numbers never come from the model. Everything is synthetic: Lanford Health does not exist and there is no patient-level data; patterns were planted so the assistant can be scored. "
    "The model is gpt-5-mini on the group's GW Azure OpenAI resource; a stronger model changes wording, not numbers or verdicts. "
    "Limits: no Gallup global benchmark or percentile rank (no licensed source); two survey waves only; response bias is stated, not modelled."
)


def chat_context(result: Result | None, plan_: ActionPlan | None = None) -> str:
    """Everything the follow-up chat is allowed to know: how the tool works, the data specification,
    and the current result. Nothing else."""
    parts = [HOW_IT_WORKS]
    spec = config.ROOT / "DATA_SPEC.md"
    if spec.exists():
        parts.append("DATA SPECIFICATION:\n" + spec.read_text()[:7000])
    if result:
        parts.append(f"CURRENT QUESTION: {result.question}\nSTATUS: {result.status}")
        if result.assessment:
            a = result.assessment
            parts.append(f"VERDICT (computed by code): {a.verdict}. {a.label} Reasons: {' '.join(a.reasons)}")
        if result.message:
            parts.append("COMPUTED ANSWER: " + result.message)
        if result.evidence:
            parts.append("EVIDENCE REGISTER:\n" + "\n".join(f"[{e.id}] ({e.kind}, {e.origin}) {e.statement}" for e in result.evidence))
        if result.brief:
            parts.append("BRIEF (" + ("written by the model" if result.brief.mode == "llm" else "templated") + "): " + json.dumps(asdict(result.brief)))
        if plan_:
            parts.append("ACTION PLAN: " + json.dumps(asdict(plan_)))
    return "\n\n".join(parts)


def _numbers_in(text: str) -> set[str]:
    allowed = set(str(i) for i in range(0, 32)) | {f"{i:02d}" for i in range(0, 10)}   # clock times such as 05:00 are not figures
    for m in NUM_RE.finditer(text):
        num = m.group(1)
        allowed.add(num)
        if "." in num:
            allowed.add(num.rstrip("0").rstrip("."))
    return allowed


def _chat_fallback(question: str, ctx: str, note: str | None = None) -> dict:
    """No model, or the model failed the check twice: return the closest lines from the context."""
    stop = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "was", "were", "it", "this", "that", "what", "why",
            "how", "does", "do", "did", "can", "you", "me", "about", "tell", "explain", "mean", "means"}
    qt = {t for t in re.findall(r"[a-z0-9]+", question.lower()) if len(t) > 2 and t not in stop}
    lines = [l.strip() for l in ctx.splitlines() if len(l.strip()) > 30 and not l.startswith(("|", "#"))]
    scored = sorted(((len(qt & set(re.findall(r"[a-z0-9]+", l.lower()))), l) for l in lines), key=lambda x: -x[0])
    best = [l for s, l in scored[:3] if s > 0]
    if best:
        answer = "I can only answer from what is on screen. The closest evidence:\n" + "\n".join(f"- {l[:300]}" for l in best)
    else:
        answer = "That is not on screen. I can answer about the current brief, its evidence, the data, and how the tool works."
    return {"answer": answer, "mode": "fallback", "notes": [note or "model unavailable; closest evidence lines shown"]}


def chat_answer(question: str, result: Result | None, plan_: ActionPlan | None = None, history: list[dict] | None = None) -> dict:
    """Grounded follow-up: the model answers only from the context, and every number in the answer
    must already appear there. Returns {answer, mode, notes}."""
    ctx = chat_context(result, plan_)
    if not config.has_key():
        return _chat_fallback(question, ctx)
    allowed = _numbers_in(ctx)
    hist = "\n".join(f"{m['role']}: {m['content']}" for m in (history or [])[-6:])
    system = ("You answer a manager's follow-up questions about an evidence brief and about how the Friction Fixer tool works. "
              "Use ONLY the CONTEXT. If the context does not contain the answer, say that it is not on screen and what would be needed. "
              "Never introduce a number that is not in the context. Never claim a cause; say 'supported hypothesis'. "
              "Cite evidence ids in square brackets when you use them. Plain language for a manager, at most 120 words, no headings. "
              "Return ONLY a JSON object: {\"answer\": string}.")
    user = f"CONTEXT:\n{ctx}\n\nRECENT CONVERSATION:\n{hist or '(none)'}\n\nQUESTION: {question}"
    notes: list[str] = []
    for attempt in range(2):
        try:
            out = llm.chat_json(system, user if attempt == 0 else user + "\n\nYour previous answer used numbers not in the context: " + ", ".join(notes) + ". Answer again using only numbers from the context.",
                                effort="minimal")
        except llm.LLMUnavailable as e:
            return _chat_fallback(question, ctx, note=f"model unavailable ({e}); closest evidence lines shown")
        answer = str(out.get("answer", "")).strip()
        notes = []
        for m in NUM_RE.finditer(answer):
            num = m.group(1)
            alt = num.rstrip("0").rstrip(".") if "." in num else num
            if num not in allowed and alt not in allowed:
                notes.append(num)
        if answer and not notes:
            return {"answer": answer, "mode": "llm", "notes": ["checked: every number appears in the evidence, the brief, or the data specification"]}
    return _chat_fallback(question, ctx, note="the model's answer used numbers not on screen twice (" + ", ".join(notes) + "); closest evidence lines shown instead")
