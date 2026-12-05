import unittest

from radar.commercial.official_statistics import matching
from radar.commercial.official_statistics_dermatology import records


class DermatologyStatisticsTest(unittest.TestCase):
    def test_l20_is_exactly_mapped_and_age_scopes_are_preserved(self):
        rows = records()
        self.assertEqual(len(rows), 11)
        matched = matching(rows, "atopic dermatitis", str.casefold)
        self.assertEqual(len(matched), 11)
        self.assertTrue(all(row["match_scope"] == "exact_asserted_scope" for row in matched))
        self.assertEqual(matching(rows, "L20.9", str.casefold), [])
        child_017 = [x for x in rows if x["population"] == "Дети 0–17 лет"]
        self.assertEqual(len(child_017), 2)
        self.assertEqual({x["metric"]: x["value"] for x in child_017},
                         {"registered_total": 1430.4, "first_diagnosis": 621.0})
        secondary = [x for x in rows if x["source"].get("source_kind") == "secondary_guideline_transcription"]
        self.assertEqual(len(secondary), 3)
        self.assertEqual({(x["population"], x["metric"]): x["value"] for x in secondary}, {
            ("Дети 0–14 лет", "registered_total"): 1464.9,
            ("Подростки 15–17 лет", "registered_total"): 1129.0,
            ("Подростки 15–17 лет", "first_diagnosis"): 364.9,
        })
        self.assertTrue(all(x["eligible_population"] is None for x in secondary))

    def test_adult_prevalence_is_a_rate_not_a_fabricated_patient_count(self):
        row, = [x for x in records()
                if x["population"] == "Взрослое население 18 лет и старше"
                and x["metric"] == "registered_total"]
        self.assertEqual(row["year"], 2023)
        self.assertEqual(row["period"], "2023")
        self.assertIn("Figure 23", row["method"])
        self.assertEqual(row["territory"], "RU")
        self.assertEqual(row["unit"], "per_100000_population")
        self.assertEqual(row["value"], 131.4)
        self.assertEqual(row["source"]["doi"], "10.25208/vdv16795")
        self.assertEqual(row["locator"]["figure"], "23")
        self.assertIsNone(row["eligible_population"])
        self.assertFalse(row["usable_as_eligible_population"])

    def test_child_incidence_count_and_rate_are_distinct_and_dated(self):
        rows = [x for x in records()
                if x["population"] == "Дети 0–14 лет" and x["metric"] == "first_diagnosis"]
        self.assertEqual(len(rows), 4)
        counts = {x["year"]: x["value"] for x in rows if x["unit"] == "persons"}
        rates = {x["year"]: x["value"] for x in rows if x["unit"] == "per_100000_population"}
        prevalence, = [x for x in records()
                       if x["population"] == "Дети 0–14 лет" and x["metric"] == "registered_total"]
        self.assertEqual(prevalence["value"], 1464.9)
        self.assertEqual(prevalence["year"], 2024)
        self.assertEqual(prevalence["source"]["source_kind"], "secondary_guideline_transcription")
        self.assertEqual(counts, {2023: 169659, 2024: 159860})
        self.assertEqual(rates, {2023: 669.7, 2024: 636.3})
        self.assertTrue(all(x["metric"] == "first_diagnosis" for x in rows))
        self.assertTrue(all(x["source"]["provider"] == "minzdrav_cniiioiz" for x in rows))
        self.assertIn("2024-01-01", rows[-1]["source"]["coverage_note"])
        self.assertIn("Херсонскую", rows[-1]["denominator_definition"])
        self.assertTrue(all(x["locator"]["table"] == "5.82" for x in rows))
        self.assertTrue(all(x["eligible_population"] is None for x in rows))


if __name__ == "__main__":
    unittest.main()
