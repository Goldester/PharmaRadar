"""Generic abbreviation normalization must not equate clinical subgroups."""
import unittest
from radar.commercial.market_reference import concept,select_distinct

class GenericConceptTests(unittest.TestCase):
    def test_expanded_name_with_exact_initials(self):
        for a,b in (
            ("Paroxysmal Nocturnal Hemoglobinuria (PNH)","Paroxysmal Nocturnal Hemoglobinuria"),
            ("Non-small Cell Lung Cancer (NSCLC)","Non-small Cell Lung Cancer"),
            ("Chronic Kidney Disease (CKD)","Chronic Kidney Disease"),
            ("Type 2 Diabetes Mellitus (T2DM)","Type 2 Diabetes Mellitus"),
            ("Системная красная волчанка (СКВ)","Системная красная волчанка")):
            self.assertEqual(concept(a),concept(b))
    def test_no_collapse_of_qualifiers(self):
        for a,b in (
            ("Non-small Cell Lung Cancer (EGFR mutant)","Non-small Cell Lung Cancer"),
            ("Myasthenia Gravis (generalized)","Myasthenia Gravis"),
            ("Chronic Kidney Disease (stage 4)","Chronic Kidney Disease"),
            ("Type 2 Diabetes Mellitus (T1DM)","Type 2 Diabetes Mellitus")):
            self.assertNotEqual(concept(a),concept(b))
    def test_display_deduplication_preserves_each_protocol_set(self):
        groups=[{"condition":"Paroxysmal Nocturnal Hemoglobinuria (PNH)","trials":[{"nct":"NCT00000001"}]},
                {"condition":"Paroxysmal Nocturnal Hemoglobinuria","trials":[{"nct":"NCT00000002"}]},
                {"condition":"Other disease","trials":[{"nct":"NCT00000003"}]}]
        chosen,deferred=select_distinct(groups,3)
        self.assertEqual(len(chosen),2)
        self.assertEqual(chosen[0]["trials"],groups[0]["trials"])
        self.assertEqual(deferred[0]["trials"],groups[1]["trials"])
        self.assertEqual(deferred[0]["representative"],groups[0]["condition"])
        self.assertEqual(deferred[0]["defer_reason"],"synonym_scope_already_selected")

    def test_bare_acronym_uses_inventory_not_disease_whitelist(self):
        for acronym,expanded in (("NSCLC","Non-Small Cell Lung Cancer"),("ABC","Arbitrary Beta Condition"),("СКВ","Системная красная волчанка")):
            groups=[{"condition":acronym,"trials":[{"nct":"NCT00000001"}]},
                    {"condition":expanded,"trials":[{"nct":"NCT00000002"}]},
                    {"condition":expanded+" (stage 4)","trials":[{"nct":"NCT00000003"}]}]
            chosen,deferred=select_distinct(groups,3)
            self.assertEqual(len(chosen),2)
            self.assertEqual(deferred[0]["defer_reason"],"acronym_scope_candidate_already_selected")
            self.assertEqual(deferred[0]["trials"],groups[1]["trials"])
            self.assertEqual(chosen[0]["trials"],groups[0]["trials"])
    def test_ambiguous_acronym_remains_separate(self):
        groups=[{"condition":x,"trials":[]} for x in ("ABC","Arbitrary Beta Condition","Another Brain Condition")]
        chosen,deferred=select_distinct(groups,3)
        self.assertEqual(chosen,groups)
        self.assertEqual(deferred,[])

if __name__=="__main__":unittest.main()
