import unittest
from app.no_release import placeholder,release_is_empty
from app.organizer_apply import normalize_image_results

class NoReleaseTests(unittest.TestCase):
    def test_explicit_placeholder_only(self):
        for name in ['2024 06 - Example - No Release.7z','Example - no_release.zip','NoRelease.rar','No release this month.7z']:
            self.assertTrue(placeholder(name),name)
        for name in ['Example 2024-06.zip','Unreleased hero.7z','No Release Valve.zip','No picture available.zip','']:
            self.assertFalse(placeholder(name),name)
    def plan(self):
        return {'files':[{'filename':'Example No Release.7z','month':'2024-06','release_directory':'Example 2024-06','telegram_status':'matched'}]}
    def test_mixed_real_files_and_unmatched_names_are_not_exempt(self):
        p=self.plan();self.assertTrue(release_is_empty(p,'Example 2024-06'))
        p['files'].append({**p['files'][0],'filename':'Real models.zip'});self.assertFalse(release_is_empty(p,'Example 2024-06'))
        p=self.plan();p['files'][0]['telegram_status']='unmatched';self.assertFalse(release_is_empty(p,'Example 2024-06'))
        self.assertFalse(release_is_empty({'files':[]},'Example 2024-06'))
    def test_completed_placeholder_is_not_missing_collage_or_warning(self):
        from app.organizer_collages import coverage
        p={**self.plan(),'base':'/unused','creator_folder':'Example'}
        self.assertEqual(coverage(p)['Example 2024-06'],{'state':'not_applicable','count':0})
        group={'month':'2024-06','release_directory':'Example 2024-06','state':'completed','records':p['files'],'image_warnings':[]}
        job={'groups':[group],'state':'completed','collage_results':{'Example 2024-06':{'state':'no_images'}},'collage_warnings':['Example 2024-06: No extracted images are available; collage skipped.'],'message':'Collages: 1 without images.'}
        normalize_image_results(job)
        self.assertEqual(job['collage_results']['Example 2024-06']['state'],'not_applicable');self.assertEqual(job['collage_warnings'],[])
        self.assertIn('0 without images',job['message'])
