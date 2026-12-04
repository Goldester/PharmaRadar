"""Two newly transcribed CC BY research observations; not old reviewed indexes.

Only aggregate facts and attributed paraphrases. Source articles retain their
original copyright and license. No national or medicine-specific projection.
"""
from .cohort_reference import validate

CHECKED = "2026-12-04"
CC_BY = "https://creativecommons.org/licenses/by/4.0/"

RECORDS = [
    dict(
        id="KYH-CKD-2015-2018", indications=["N18", "chronic kidney disease", "CKD", "хроническая болезнь почек", "ХБП"],
        territory="RU", geography="Arkhangelsk and Novosibirsk",
        population="Adults aged 40–69 providing both blood and urine samples",
        observation_years=[2015, 2018], metric="prevalence", unit="percent", value=6.5,
        confidence_interval_95=[5.4, 7.7],
        outcome="Composite of reduced eGFR or albuminuria measured at a single assessment",
        method="Cross-sectional survey; direct age/sex standardization to the 2013 European standard population",
        denominator=dict(kind="standardized_population", definition="Age/sex-standardized distribution; regional analytic sample counts reported as 1398 and 548", sample_count=1946),
        limitations="Not a national estimate or confirmed persistent CKD; sample size is not the denominator for the standardized rate. No medicine-specific eligibility or treatment share.",
        source=dict(
            authors="Cook S, Solbu MD, Eggen AE et al.",
            title="Comparing prevalence of chronic kidney disease and its risk factors between population-based surveys in Russia and Norway",
            url="https://doi.org/10.1186/s12882-022-02738-2", publication_date="2022-04-14",
            locator="Methods: Objective 1; Results: Prevalence of CKD; Discussion: generalizability",
            license_url=CC_BY, checked_on=CHECKED,
        ),
    ),
    dict(
        id="UVOS-SLES-2017-2020", indications=["G40", "epilepsy", "эпилепсия"],
        territory="RU", geography="Kirovskii district of Ufa and Karmaskalinsky district, Bashkortostan",
        population="Residents aged 85 years or older answering epilepsy-related interview questions",
        observation_years=[2017, 2020], metric="prevalence", unit="percent", value=1.51,
        confidence_interval_95=[0.90, 2.12], reported_decimals=2,
        outcome="Lifetime self-reported epilepsy symptoms defined by the study questionnaire",
        method="Population-based cross-sectional interview; 23 positive responses among 1523 respondents",
        denominator=dict(kind="observed_sample", definition="Participants with epilepsy-related interview responses", count=1523, numerator_count=23),
        limitations="Lifetime symptom history is not confirmed active epilepsy, current treatment need, a national denominator, or medicine-specific eligibility.",
        source=dict(
            authors="Bikbov MM, Kazakbaeva GM, Iakupova EM, Gilemzianova LI, Insapova AV, Timerbulatova DA, Panda-Jonas S, Jonas JB",
            title="Prevalence and associated factors of self-reported lifetime epilepsy symptoms in an older population in Russia: the Ural Very Old Study",
            url="https://doi.org/10.3389/fneur.2026.1751674", publication_date="2026-02-06",
            locator="Methods: recruitment and questionnaire; Table 1; Results",
            license_url=CC_BY, checked_on=CHECKED,
        ),
    ),
]


def records():
    return [dict(validate(r), provenance="manual_open_publication_transcription") for r in RECORDS]
