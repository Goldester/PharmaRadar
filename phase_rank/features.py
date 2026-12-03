"""Aggregate one dated registry version at a time; each (NCT, molecule) contributes once."""
from datetime import date
import polars as pl

from .extract import DATE, NCT, RESULT, UPDATED, check_unique
from .identity import molecular_programs


ID = "molecule_id"
META = [ID, "display", "as_of"]
AREAS = {
    "oncology":r"cancer|carcinoma|neoplasm|lymphoma|leukemia|myeloma|sarcoma|tumou?r",
    "metabolic":r"diabet|obes|metabolic syndrome|dyslipid",
    "cardiovascular":r"cardiac|coronary|heart failure|cardiovascular|hypertension|myocardial",
    "neurology":r"parkinson|alzheimer|epilep|multiple sclerosis|stroke|migraine",
    "infection":r"infection|infectious|hepatitis|covid|hiv|tuberculosis",
}
STOP = {"recruitment":r"recruit|accrual|enroll|enrol|eligible patient",
        "safety":r"safety|toxic|adverse event", "futility":r"futil|lack of efficacy|inefficac",
        "business":r"funding|financial|business|strategic|commercial|budget"}


def phase_value():
    p = pl.col("phase").str.to_uppercase().str.replace_all(r"[\s_-]", "")
    return (pl.when(p.str.contains("PHASE4")).then(4.0).when(p.str.contains("PHASE3")).then(3.0)
            .when(p.str.contains("PHASE2")).then(2.0).when(p.str.contains("EARLYPHASE1")).then(0.5)
            .when(p.str.contains("PHASE1")).then(1.0).otherwise(None))


def age_years(prefix):
    n = pl.col(prefix+"_age_num").cast(pl.Float64, strict=False)
    unit = pl.col(prefix+"_age_unit").str.to_lowercase()
    return (pl.when(unit.str.starts_with("year")).then(n).when(unit.str.starts_with("month")).then(n/12)
            .when(unit.str.starts_with("week")).then(n*7/365.25).when(unit.str.starts_with("day"))
            .then(n/365.25).when(unit.str.starts_with("hour")).then(n/8766).otherwise(None))


def prepare_trials(s, d):
    days = [DATE, UPDATED, RESULT, "primary_completion_date", "start_date"]
    s = s.with_columns([pl.col(c).str.to_date("%Y-%m-%d",strict=False).alias(c) for c in days])
    now = pl.lit(d)
    if s.filter((pl.col(DATE)>now) | (pl.col(UPDATED)>now)).height:
        raise ValueError("Future study version")
    def age(c):
        return (now - pl.col(c)).dt.total_days()
    s = s.with_columns(phase_value().alias("phase_value"), age(DATE).alias("post_age"), age(UPDATED).alias("update_age"),
                       age_years("minimum").alias("min_age"), age_years("maximum").alias("max_age"),
                       (pl.col(RESULT).is_not_null() & (pl.col(RESULT)<=now)).alias("public_results"),
                       (pl.col("primary_completion_date_type").str.to_uppercase().eq("ACTUAL") &
                        (pl.col("primary_completion_date")<=now)).fill_null(False).alias("actual_primary"),
                       pl.col("conditions").list.join(" | ").fill_null("").alias("condition_text"))
    # Numbers indicating protocol size may be estimated or actual at this cutoff.
    nums = ["enrollment","number_of_arms","number_of_facilities","number_of_sae_subjects",
            "number_of_primary_outcomes_to_measure","number_of_secondary_outcomes_to_measure"]
    s = s.with_columns([pl.col(c).cast(pl.Float64,strict=False).alias(c) for c in nums])
    s = s.with_columns(pl.col("overall_status").str.to_uppercase().str.replace_all(r"[, _-]+","_").alias("status"),
                       pl.col("why_stopped").fill_null("").str.to_lowercase().alias("reason"),
                       pl.col("enrollment_type").str.to_uppercase().eq("ACTUAL").alias("actual_enrollment"))
    sponsors = (s.select(NCT,"leads").explode("leads",empty_as_null=True).drop_nulls("leads").unique()
                .with_columns(pl.len().over("leads").alias("sponsor_portfolio")).group_by(NCT)
                .agg(pl.col("sponsor_portfolio").max()))
    return s.join(sponsors,on=NCT,how="left")


def aggregate(trials, links, historical_max, day):
    # Deduplication happens after identity/arm resolution so synonyms and multiple arms never multiply patients.
    df = molecular_programs(links).select(ID,NCT,"display").join(trials,on=NCT,validate="m:1")
    check_unique(df,[ID,NCT])
    C = pl.col
    def count(test, name):
        return test.fill_null(False).sum().alias(name)
    def distinct_list(col, name):
        return C(col).explode(empty_as_null=True).drop_nulls().n_unique().alias(name)
    def flag(col, pattern):
        return C(col).str.to_lowercase().str.contains(pattern)
    def truth(col):
        return C(col).str.to_lowercase().is_in(["true","t","1","yes"])
    p = C("phase_value")
    stopped = C("status").is_in(["TERMINATED","WITHDRAWN","SUSPENDED"])
    pub = C("public_results")
    old = C("post_age")
    f = [C("display").min(), pl.len().alias("trials"),p.max().alias("current_max_phase"),
         C("post_age").min().alias("days_since_last_post"), C("post_age").max().alias("days_since_first_post"),
         C("update_age").min().alias("days_since_update"), C("post_age").median().alias("median_study_age"),
         count(p.is_null(),"unknown_phase"), count(flag("phase",r"/|\|"),"mixed_phase"),
         count(old.is_between(366,730),"posts_previous_365d"),
         count(C("update_age")<=365,"updates_365d"),count(C("actual_primary"),"primary_completed"),
         ((pl.lit(day)-C("primary_completion_date")).dt.total_days().filter(C("actual_primary")).min()
          .alias("days_since_primary_completion")),
         ((C("primary_completion_date")-C("start_date")).dt.total_days()
          .filter(C("actual_primary") & (C("start_date_type").str.to_uppercase()=="ACTUAL")
                  & (C("start_date")<=C("primary_completion_date"))).median().alias("median_actual_duration_days")),
         C("enrollment").median().alias("median_enrollment"),C("enrollment").max().alias("largest_trial"),
         C("enrollment").is_not_null().sum().alias("enrollment_known"),
         C("enrollment").filter(C("actual_enrollment")).sum().alias("actual_patients"),
         C("enrollment").filter(~C("actual_enrollment")).sum().alias("planned_patients"),
         count(C("actual_enrollment"),"actual_enrollment_trials"),count(C("enrollment")>=100,"trials_100_patients"),
         C("min_age").median().alias("median_min_age_years"),count(C("min_age")<18,"pediatric_eligible"),
         count(C("max_age")>=65,"older_adults_eligible"), distinct_list("leads","lead_sponsors"),
         distinct_list("collaborators","collaborators"),count(C("collaborators").list.len()>0,"collaborative_trials"),
         C("sponsor_portfolio").max().alias("largest_lead_portfolio"), C("sponsor_portfolio").median().alias("median_lead_portfolio"),
         distinct_list("countries","countries"),count(C("countries").list.len()>1,"multinational"),
         count(C("countries").list.len()>0,"geography_reported"),C("number_of_facilities").max().alias("max_sites"),
         C("number_of_facilities").median().alias("median_sites"),distinct_list("conditions","indications"),
         count(C("conditions").list.len()>1,"multi_indication"),count(C("condition_text").str.contains("healthy"),"healthy_volunteer_condition"),
         count(C("allocation").str.to_lowercase()=="randomized","randomized"),count(C("allocation").is_not_null(),"allocation_known"),
         count(flag("masking","single|double|triple|quadruple"),"masked"),count(flag("masking","double|triple|quadruple"),"double_or_more_masked"),
         count(flag("intervention_model","parallel"),"parallel"),count(flag("intervention_model","cross"),"crossover"),
         count(flag("primary_purpose","treatment"),"treatment"),count(flag("primary_purpose","prevention"),"prevention"),
         count(truth("has_dmc"),"data_monitoring_committee"),count(truth("is_fda_regulated_drug"),"fda_regulated_trials"),
         C("number_of_arms").median().alias("median_arms"),count(C("number_of_arms")>1,"multiarm"),
         C("number_of_primary_outcomes_to_measure").mean().alias("mean_planned_primary_endpoints"),
         C("number_of_secondary_outcomes_to_measure").mean().alias("mean_planned_secondary_endpoints"),
         count(stopped,"stopped"),count(stopped & (C("reason")!=""),"stopped_reason_known"),
         count(pub,"results_posted"),count(pub & ((pl.lit(day)-C(RESULT)).dt.total_days()<=365),"results_posted_365d"),
         (pl.lit(day)-C(RESULT)).dt.total_days().filter(pub).min().alias("days_since_results"),
         (C(RESULT)-C("primary_completion_date")).dt.total_days().filter(pub & C("actual_primary") &
             (C(RESULT)>=C("primary_completion_date"))).median().alias("median_result_delay_days"),
         count(pub & (C("reported_primary")>0),"with_reported_primary"),
         count(pub & (C("n_analyses")>0),"with_statistical_analysis"),
         count(pub & (C("n_p_values")>0),"with_reported_p_value"),
         count(pub & C("number_of_sae_subjects").is_not_null(),"with_sae_counts"),
         count(pub & (C("number_of_sae_subjects")>0),"with_any_reported_sae")]
    f.extend(count(p==v, "phase_"+k) for v,k in [(0.5,"early1"),(1,"1"),(2,"2"),(3,"3")])
    f.extend(count(old<=n, f"posts_{n}d") for n in (90,365,730))
    f.extend(count(C("status")==s, s.lower()) for s in
             ["NOT_YET_RECRUITING","RECRUITING","ACTIVE_NOT_RECRUITING","ENROLLING_BY_INVITATION",
              "COMPLETED","TERMINATED","SUSPENDED","WITHDRAWN"])
    f.extend(count(C("lead_classes").list.contains(s),name) for s,name in
             [("INDUSTRY","industry_lead"),("NIH","nih_lead"),("OTHER","other_lead")])
    f.extend(count(C("countries").list.contains(s),name) for s,name in
             [("United States","us_trials"),("China","china_trials"),("Japan","japan_trials")])
    f.extend(count(C("condition_text").str.contains(pattern),k+"_trials") for k,pattern in AREAS.items())
    f.extend(count(stopped & C("reason").str.contains(pattern),"stop_"+k) for k,pattern in STOP.items())
    agg = df.group_by(ID).agg(f)
    latest = agg.select(ID,pl.col("current_max_phase").alias("baseline_phase"))
    historical_max = (pl.concat([historical_max,latest]).group_by(ID).agg(pl.col("baseline_phase").max()))
    agg = agg.join(historical_max,on=ID).filter(pl.col("baseline_phase").is_between(0.5,3))
    ratios = ["completed","recruiting","stopped","results_posted","randomized","industry_lead","multinational","unknown_phase"]
    agg = agg.with_columns((pl.col("posts_365d").cast(pl.Int64)-pl.col("posts_previous_365d").cast(pl.Int64)).alias("annual_post_change"),
                           *[(pl.col(k)/pl.col("trials")).alias(k+"_fraction") for k in ratios], pl.lit(day).alias("as_of"))
    return agg.select(*META,pl.exclude(META)).sort(ID), historical_max
