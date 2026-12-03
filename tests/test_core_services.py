import unittest
from app.services.resume_analyzer import rule_based_analysis, _normalize_ai_result
from app.services.assessment_fallback import get_fallback_questions, infer_fallback_role
from app.services.interview_generator import fallback_questions

class CareerPathCoreTests(unittest.TestCase):
    def test_skill_match_is_deterministic(self):
        resume = 'Python SQL Excel Power BI Pandas. Built a dashboard project.'
        jd = 'Required: Python, SQL, Excel, Power BI and Pandas.'
        first = rule_based_analysis(resume, jd)
        second = rule_based_analysis(resume, jd)
        self.assertEqual(first['score_dimensions'][0]['score'], 100)
        self.assertEqual(first['match_score'], second['match_score'])
        self.assertEqual(first['matched_skills'], second['matched_skills'])

    def test_missing_skills_are_reported(self):
        result = rule_based_analysis('Java and Spring Boot developer', 'Role requires Python, SQL and Tableau')
        self.assertEqual(result['score_dimensions'][0]['score'], 0)
        self.assertTrue(result['skill_gaps'])

    def test_score_is_bounded(self):
        result = rule_based_analysis('Python SQL', 'Python SQL Excel Power BI Tableau')
        self.assertGreaterEqual(result['match_score'], 0)
        self.assertLessEqual(result['match_score'], 100)

    def test_ai_cannot_override_deterministic_score(self):
        resume = 'Python SQL'
        jd = 'Python SQL Excel Power BI Tableau'
        result = _normalize_ai_result({'match_score': 99, 'strengths': ['Relevant experience']}, resume, jd)
        expected = rule_based_analysis(resume, jd)['match_score']
        self.assertEqual(result['match_score'], expected)
        self.assertEqual(result['analysis_type'], 'hybrid')

    def test_role_family_fallback(self):
        self.assertEqual(infer_fallback_role('Data Analyst with SQL and Power BI'), 'Data Analyst')
        questions, role = get_fallback_questions('Data Analyst with SQL and dashboards')
        self.assertTrue(questions)
        self.assertEqual(role, 'Data Analyst')

    def test_interview_fallback_question_shape(self):
        questions = fallback_questions('Python SQL', 'Python SQL Data Analyst')
        self.assertGreaterEqual(len(questions), 5)
        self.assertTrue(all({'question','category','time_limit'} <= set(q) for q in questions))

if __name__ == '__main__':
    unittest.main()
