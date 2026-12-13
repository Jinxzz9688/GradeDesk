import unittest
import tempfile
from pathlib import Path
from core.equipment import can_scan,can_print,preferences,photo_order
from core.local_preferences import LocalPreferences

class EquipmentTests(unittest.TestCase):
    def test_modes(self):
        for key,scan,printer in [('computer',False,False),('phone',False,False),('mfp',True,True),('scanner',True,False),('printer',False,True)]:
            cfg=dict(items=[key])
            self.assertEqual((can_scan(cfg),can_print(cfg)),(scan,printer))

    def test_upgrade(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'local.json'
            settings=LocalPreferences(path)
            settings.save_equipment(['computer'],[195,270])
            self.assertFalse(can_scan(preferences(LocalPreferences(path))))
            settings.save_equipment(['computer','scanner'],[210,297])
            current=preferences(LocalPreferences(path))
            self.assertTrue(can_scan(current))
            self.assertEqual(current['paper'],[210,297])

    def test_photo_order(self):
        self.assertEqual(photo_order(['10.jpg','2.jpg','1.jpg']),['1.jpg','2.jpg','10.jpg'])
