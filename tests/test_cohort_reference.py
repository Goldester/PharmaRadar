import json
import unittest
from copy import deepcopy
from datetime import date
from radar.commercial.cohort_reference import validate, parse, matching, SCHEMA


class References(unittest.TestCase):
    def setUp(self):
        self.today = date(2026,12,4)
        self.r = dict(id="synthetic", territory="RU", geography="synthetic region", population="synthetic adults",
                      outcome="synthetic outcome", method="sample", limitations="not national", indications=["synthetic"],
                      observation_years=[2000,2001], metric="prevalence", unit="percent", value=12.5,
                      denominator=dict(kind="observed_sample", definition="respondents", count=80, numerator_count=10),
                      reported_decimals=1, confidence_interval_95=[8,18], source=dict(url="https://example.invalid/study",
                      title="Synthetic", authors="Synthetic", locator="Results", publication_date="2002-01-01",
                      license_url="https://creativecommons.org/licenses/by/4.0/", checked_on="2002-02-01"))
    def valid(self, **changes):
        return validate(dict(self.r, **changes), today=self.today)
    def test_no_finance_promotion(self):
        r=self.valid(status="verified", usable_in_financial_model=True, eligible_patients=10)
        self.assertEqual(r["status"],"reference_only")
        self.assertFalse(r["usable_in_financial_model"])
        self.assertNotIn("eligible_patients",r)
    def test_standardized_no_sample_conversion(self):
        r=self.valid(denominator=dict(kind="standardized_population",definition="standard population",sample_count=80))
        self.assertIsNone(r["denominator"]["count"])
        with self.assertRaises(ValueError): self.valid(denominator=dict(kind="standardized_population",definition="standard",count=80))
    def test_inconsistent_rate(self):
        with self.assertRaises(ValueError): self.valid(value=12)
    def test_bad_metric_unit(self):
        with self.assertRaises(ValueError): self.valid(metric="incidence")
    def test_nonfinite_and_ci(self):
        for x in (float("nan"),float("inf"),True,-1,101):
            with self.subTest(x=x),self.assertRaises(ValueError): self.valid(value=x)
        with self.assertRaises(ValueError): self.valid(confidence_interval_95=[13,18])
    def test_dates_and_license(self):
        for change in (dict(publication_date="1999-01-01"),dict(checked_on="2999-01-01"),dict(license_url="https://creativecommons.org/licenses/by-nc/4.0/")):
            with self.subTest(change=change),self.assertRaises(ValueError): self.valid(source=dict(self.r["source"],**change))
    def test_duplicates(self):
        with self.assertRaises(ValueError): parse(json.dumps(dict(schema=SCHEMA,records=[self.r,self.r])).encode(),today=self.today)
    def test_exact_indication(self):
        r=self.valid()
        self.assertEqual(matching([r],"SYNTHETIC",str.casefold),[r])
        self.assertEqual(matching([r],"synthetic subtype",str.casefold),[])
    def test_zero_observed_numerator(self):
        r=self.valid(value=0,denominator=dict(kind="observed_sample",definition="respondents",count=80,numerator_count=0),confidence_interval_95=[0,4])
        self.assertEqual(r["value"],0)

if __name__ == '__main__': unittest.main()
