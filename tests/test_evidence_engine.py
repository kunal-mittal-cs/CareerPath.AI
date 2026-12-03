import unittest
from app.services.resume_analyzer import rule_based_analysis, _normalize_ai_result
from app.services.assessment_generator import _personalize_fallback_questions
from app.services.interview_generator import fallback_questions
from app.services.interview_evaluator import _fallback_evaluation
class EvidenceEngineTests(unittest.TestCase):
 def setUp(self):
  self.resume='''Kunal Mittal\nEmail: kunal@example.com | Phone: +91 9876543210\nEducation\nB.Tech Computer Science\nSkills\nPython, SQL, Excel, Power BI, Pandas, MySQL\nProjects\nBuilt a Power BI sales dashboard using SQL and Python to analyze customer trends.\nAutomated data cleaning for 12,000 records and reduced manual reporting time by 30%.\nDeveloped a customer churn model using Pandas and scikit-learn.'''
  self.jd='''Data Analyst - Required skills: Python, SQL, Excel, Power BI.\nMust have strong data cleaning and data visualization.\nResponsibilities: analyze customer trends, build dashboards, automate reports, communicate insights to stakeholders.\nBachelor's degree required. Tableau preferred.'''
 def test_five_dimensions_and_weights(self):
  r=rule_based_analysis(self.resume,self.jd); self.assertEqual(sum(x['weight'] for x in r['score_dimensions']),100); self.assertEqual(len(r['score_dimensions']),5); self.assertTrue(0<=r['match_score']<=100)
 def test_evidence_excerpt(self):
  r=rule_based_analysis(self.resume,self.jd); item=next(x for x in r['evidence'] if x['skill'].casefold()=='python'); self.assertEqual(item['status'],'matched'); self.assertTrue(item['excerpt'])
 def test_preferred_weight_lower(self):
  r=rule_based_analysis(self.resume,self.jd); w={x['skill'].casefold():x['weight'] for x in r['evidence']}; self.assertLess(w['tableau'],w['python'])
 def test_ai_cannot_change_score(self):
  b=rule_based_analysis(self.resume,self.jd); h=_normalize_ai_result({'match_score':100,'strengths':['Excellent fit']},self.resume,self.jd); self.assertEqual(b['match_score'],h['match_score']); self.assertEqual(b['score_dimensions'],h['score_dimensions'])
 def test_assessment_fallback_targets_gap(self):
  base=[{'question':f'Generic {i}','options':['A','B','C','D'],'answer_index':0,'explanation':'x'} for i in range(10)]; out=_personalize_fallback_questions(base,['SQL']); self.assertIn('rank employee salaries',out[-1]['question'].casefold()); self.assertEqual(len(out),10)
 def test_interview_fallback_targets_gap(self):
  qs=fallback_questions('Python developer','Python and SQL role',['Power BI']); self.assertTrue(any('Power BI' in q['question'] for q in qs))
 def test_interview_fallback_rubric(self):
  q=[{'question':'Describe how you built a dashboard and measured the result','category':'technical'}]; r=_fallback_evaluation(q,['I built a dashboard project and reduced report time by 20%. The result improved team decisions.']); self.assertIn('rubric',r['question_feedback'][0]); self.assertEqual(r['evaluation_method'],'deterministic_relevance_completeness_specificity_structure_rubric')
if __name__=='__main__':unittest.main()
