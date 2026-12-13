import tempfile
import unittest
from pathlib import Path

from core.classrooms import ClassRegister, read_roster, reconcile_students, roster_rows


class ClassroomTests(unittest.TestCase):
    def test_title_rows_and_duplicate_ids(self):
        rows = [['六年级名单'], ['序号', '学生姓名', '备注'], ['001', '同名'], ['002', '同名'], []]
        self.assertEqual(roster_rows(rows), [
            {'number': '001', 'name': '同名'}, {'number': '002', 'name': '同名'}])
        with self.assertRaisesRegex(ValueError, '学号重复'):
            roster_rows(rows + [['００２', '另一个名字']])
        with self.assertRaisesRegex(ValueError, '缺少姓名'):
            roster_rows(rows + [['003']])

    def test_template_round_trip_and_zero_padded_number(self):
        from openpyxl import load_workbook
        template = Path(__file__).resolve().parents[1] / 'assets' / 'roster-template.xlsx'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / '填写后的名单.xlsx'
            book = load_workbook(template)
            try:
                sheet = book['名单']
                self.assertEqual(sheet['A2'].number_format, '@')
                sheet['A2'] = '003'
                sheet['B2'] = '示例甲'
                sheet['A3'] = 4
                sheet['A3'].number_format = '000'
                sheet['B3'] = '示例乙'
                book.save(path)
            finally:
                book.close()
            self.assertEqual(roster_rows(read_roster(path)['名单']), [
                {'number': '003', 'name': '示例甲'}, {'number': '004', 'name': '示例乙'}])

    def test_class_lookup_keeps_rosters_and_updates_separate(self):
        with tempfile.TemporaryDirectory() as folder:
            register = ClassRegister(Path(folder) / 'classes.db')
            one = register.save_name('一班')
            two = register.save_name('二班')
            classes = {c['id']: c for c in register.list()}
            first = reconcile_students([], [{'number': '1', 'name': '示例'}])
            register.replace_students(classes[one], first)
            with self.assertRaisesRegex(ValueError, '其他窗口更新'):
                register.replace_students(classes[one], [])
            self.assertEqual(next(c for c in register.list() if c['id'] == two)['students'], [])
            updated = reconcile_students(first, [{'number': '1', 'name': '修改姓名'}])
            self.assertEqual(updated[0]['id'], first[0]['id'])
            register.archive(one, True)
            self.assertEqual([c['id'] for c in register.list()], [two])
            register.archive(one, False)
            self.assertEqual(next(c for c in register.list() if c['id'] == one)['students'], first)
